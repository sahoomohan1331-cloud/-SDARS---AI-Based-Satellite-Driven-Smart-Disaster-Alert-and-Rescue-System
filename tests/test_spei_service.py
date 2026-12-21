import math
import sys
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_models.multi_modal_predictor import MultiModalPredictor  # noqa: E402
from api import prediction_routes  # noqa: E402
from api.server import app  # noqa: E402
from services import spei_service  # noqa: E402


def _build_synthetic_years(years=6, current_deficit=0.0):
    """Deterministic multi-year series for unit testing SPEI math (test fixture only)."""
    start = date(2020, 1, 1)
    end = date(2020 + years, 12, 15)
    dates, precip, et0 = [], [], []
    d = start
    idx = 0
    while d <= end:
        # Smooth seasonal variation: dry winters, wet summers
        doy = d.timetuple().tm_yday
        base_p = 5.0 + 4.0 * math.sin(2.0 * math.pi * doy / 365.0)
        base_e = 4.0 - 1.0 * math.sin(2.0 * math.pi * doy / 365.0)
        # Small year-to-year spread so baseline isn't degenerate
        yr_jitter = ((d.year % 5) - 2) * 0.4
        p_val = max(0.0, base_p + yr_jitter)
        e_val = max(0.5, base_e)
        if d > end - timedelta(days=95):
            p_val = max(0.0, p_val - current_deficit)
        dates.append(d.isoformat())
        precip.append(round(p_val, 3))
        et0.append(round(e_val, 3))
        d += timedelta(days=1)
        idx += 1
    return dates, precip, et0


def test_norm_ppf_matches_standard_quantiles():
    assert abs(spei_service.norm_ppf(0.5) - 0.0) < 1e-6
    assert abs(spei_service.norm_ppf(0.975) - 1.95996) < 1e-3
    assert abs(spei_service.norm_ppf(0.025) + 1.95996) < 1e-3
    assert abs(spei_service.norm_ppf(0.005) + 2.57583) < 1e-3


def test_compute_spei_detects_dry_and_wet_anomalies():
    dates_n, p_n, e_n = _build_synthetic_years(years=6, current_deficit=0.0)
    normal = spei_service.compute_spei_from_series(dates_n, p_n, e_n)
    assert normal["source"] == "open_meteo_fao56"
    assert normal["spei_1"] is not None
    assert abs(normal["spei_1"]) < 0.8

    dates_d, p_d, e_d = _build_synthetic_years(years=6, current_deficit=4.5)
    dry = spei_service.compute_spei_from_series(dates_d, p_d, e_d)
    assert dry["spei_1"] <= -1.5
    assert dry["spei_3"] <= -1.5
    assert dry["spei_class"] in ("SEVERE_DROUGHT", "EXTREME_DROUGHT")

    dates_w, p_w, e_w = _build_synthetic_years(years=6, current_deficit=-5.0)
    wet = spei_service.compute_spei_from_series(dates_w, p_w, e_w)
    assert wet["spei_1"] >= 1.5
    assert wet["spei_class"] == "VERY_WET"


def test_compute_spei_returns_none_when_baseline_insufficient():
    dates = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(45)]
    res = spei_service.compute_spei_from_series(dates, [1.0] * 45, [3.0] * 45)
    assert res["spei_1"] is None
    assert res["spei_3"] is None
    assert res["spei_class"] is None
    assert res["source"] == "insufficient_baseline"


def test_predict_drought_uses_spei_and_handles_unavailable():
    predictor = MultiModalPredictor()
    hist = pd.DataFrame()
    sat = {"indices": {"ndvi": None, "ndwi": None}}
    base_weather = {
        "temperature": 31.0,
        "humidity": 55.0,
        "wind_speed": 10.0,
        "pressure": 1012.0,
        "soil_moisture": 0.28,
        "rain_1h": 0.0,
        "elevation": 44.0,
        "slope": 1.0,
    }

    without_spei = predictor.predict_drought_risk(sat, base_weather, hist, {})
    assert without_spei["spei_source"] == "unavailable"
    assert without_spei["spei_1"] is None
    assert without_spei["confidence"] == 0.05

    with_spei = predictor.predict_drought_risk(
        sat,
        {
            **base_weather,
            "spei": {
                "spei_1": -1.85,
                "spei_3": -1.60,
                "spei_class": "SEVERE_DROUGHT",
                "water_balance_30d_mm": -95.2,
                "water_balance_90d_mm": -210.4,
                "baseline_years": 10,
                "source": "open_meteo_fao56",
            },
        },
        hist,
        {},
    )
    assert with_spei["spei_source"] == "open_meteo_fao56"
    assert with_spei["spei_1"] == -1.85
    assert with_spei["spei_class"] == "SEVERE_DROUGHT"
    assert with_spei["confidence"] >= 0.60
    assert with_spei["risk_level"] in ("HIGH", "CRITICAL")
    assert any("FAO-56 SPEI-1" in r for r in with_spei["reasons"])


def test_spei_endpoint_and_cache(monkeypatch):
    spei_service._SPEI_CACHE.clear()
    dates, precip, et0 = _build_synthetic_years(years=6, current_deficit=0.0)
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append(url)
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status = MagicMock()
        if "archive-api" in url:
            resp.json.return_value = {
                "daily": {
                    "time": dates[:-10],
                    "precipitation_sum": precip[:-10],
                    "et0_fao_evapotranspiration": et0[:-10],
                }
            }
        else:
            resp.json.return_value = {
                "daily": {
                    "time": dates[-20:],
                    "precipitation_sum": precip[-20:],
                    "et0_fao_evapotranspiration": et0[-20:],
                }
            }
        return resp

    monkeypatch.setattr(spei_service.requests, "get", fake_get)
    monkeypatch.setattr(prediction_routes, "get_spei_summary_for_location", spei_service.get_spei_summary_for_location)
    client = TestClient(app)

    r1 = client.get("/api/drought/spei", params={"lat": 20.2961, "lon": 85.8245})
    assert r1.status_code == 200
    assert r1.json()["source"] == "open_meteo_fao56"
    assert len(calls) == 2

    # Second call hits 24h TTL cache (zero extra HTTP calls)
    r2 = client.get("/api/drought/spei", params={"lat": 20.2961, "lon": 85.8245})
    assert r2.status_code == 200
    assert len(calls) == 2
