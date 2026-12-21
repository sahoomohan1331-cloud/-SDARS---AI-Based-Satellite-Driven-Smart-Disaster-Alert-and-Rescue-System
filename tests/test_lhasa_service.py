import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_models.multi_modal_predictor import MultiModalPredictor  # noqa: E402
from api import prediction_routes  # noqa: E402
from api.server import app  # noqa: E402
from services import lhasa_service  # noqa: E402


def _write_test_grid(tmp_path: Path, data_date: str, probs: np.ndarray):
    npz_path = tmp_path / "lhasa_latest.npz"
    meta_path = tmp_path / "lhasa_meta.json"
    lats = np.array([19.0, 20.0, 21.0], dtype=np.float64)
    lons = np.array([85.0, 86.0, 87.0], dtype=np.float64)
    np.savez_compressed(npz_path, lat=lats, lon=lons, probability=probs.astype(np.float32))
    meta_path.write_text(json.dumps({"data_date": data_date, "source": "NASA LHASA v2 (XGBoost NRT)"}), encoding="utf-8")
    return npz_path, meta_path


def test_lhasa_not_synced_returns_honest_none(tmp_path):
    res = lhasa_service.get_lhasa_hazard(
        20.3, 85.8, npz_path=tmp_path / "missing.npz", meta_path=tmp_path / "missing.json"
    )
    assert res["status"] == "not_synced"
    assert res["probability"] is None
    assert res["source"] == "unavailable"


def test_lhasa_ok_outside_stale_and_nodata(tmp_path):
    now = datetime(2026, 12, 21, 6, 0, tzinfo=timezone.utc)
    fresh_date = (now - timedelta(hours=24)).strftime("%Y%m%dT%H%M")
    stale_date = (now - timedelta(hours=96)).strftime("%Y%m%dT%H%M")

    probs = np.array([
        [0.02, 0.15, np.nan],
        [0.72, 0.05, 0.91],
        [0.01, 0.03, 0.04],
    ], dtype=np.float32)
    npz_p, meta_p = _write_test_grid(tmp_path, fresh_date, probs)

    ok = lhasa_service.get_lhasa_hazard(20.1, 85.1, npz_path=npz_p, meta_path=meta_p, now_utc=now)
    assert ok["status"] == "ok"
    assert ok["source"] == "nasa_lhasa_nrt_xgboost"
    assert ok["probability"] == 0.72
    assert ok["risk_class"] == "HIGH"

    nodata = lhasa_service.get_lhasa_hazard(19.0, 87.0, npz_path=npz_p, meta_path=meta_p, now_utc=now)
    assert nodata["status"] == "no_data"
    assert nodata["probability"] is None

    outside = lhasa_service.get_lhasa_hazard(51.5, -0.1, npz_path=npz_p, meta_path=meta_p, now_utc=now)
    assert outside["status"] == "outside_coverage"
    assert outside["probability"] is None

    npz_s, meta_s = _write_test_grid(tmp_path, stale_date, probs)
    stale = lhasa_service.get_lhasa_hazard(20.1, 85.1, npz_path=npz_s, meta_path=meta_s, now_utc=now)
    assert stale["status"] == "stale"
    assert stale["probability"] is None


def test_predict_landslide_consumes_fresh_lhasa_and_unavailable():
    predictor = MultiModalPredictor()
    hist = pd.DataFrame()
    sat = {"indices": {"ndvi": None, "ndwi": None}}
    base_weather = {
        "temperature": 26.0,
        "humidity": 75.0,
        "wind_speed": 10.0,
        "pressure": 1010.0,
        "soil_moisture": 0.25,
        "rain_1h": 2.0,
        "forecast_rain_24h": 5.0,
        "elevation": 180.0,
        "slope": 12.0,
        "terrain_source": "SRTM",
    }

    unsynced = predictor.predict_landslide_risk(sat, base_weather, hist, {})
    assert unsynced["lhasa_probability"] is None
    assert unsynced["lhasa_source"] == "unavailable"
    assert unsynced["lhasa_status"] == "not_synced"

    with_lhasa = predictor.predict_landslide_risk(
        sat,
        {
            **base_weather,
            "lhasa": {
                "source": "nasa_lhasa_nrt_xgboost",
                "status": "ok",
                "probability": 0.72,
                "risk_class": "HIGH",
                "data_date": "20261220T0000",
            },
        },
        hist,
        {},
    )
    assert with_lhasa["lhasa_probability"] == 0.72
    assert with_lhasa["lhasa_source"] == "nasa_lhasa_nrt_xgboost"
    assert with_lhasa["confidence"] == 0.72
    assert with_lhasa["risk_level"] == "HIGH"
    assert "NASA LHASA v2" in with_lhasa["reasons"][0]


def test_landslide_lhasa_endpoint(monkeypatch):
    monkeypatch.setattr(
        prediction_routes,
        "get_lhasa_hazard",
        lambda lat, lon: {
            "source": "unavailable",
            "model": "NASA LHASA v2 (XGBoost NRT)",
            "status": "not_synced",
            "probability": None,
            "risk_class": None,
            "data_date": None,
            "location": {"lat": lat, "lon": lon},
        },
    )
    client = TestClient(app)
    r = client.get("/api/landslide/lhasa", params={"lat": 20.2961, "lon": 85.8245})
    assert r.status_code == 200
    assert r.json()["status"] == "not_synced"
    assert r.json()["probability"] is None
