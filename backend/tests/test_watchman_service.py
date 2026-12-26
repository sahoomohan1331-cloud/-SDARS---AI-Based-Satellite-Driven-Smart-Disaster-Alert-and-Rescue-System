import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.rate_limit import limiter
from api.server import app
from services import watchman_service
from services.circuit_breaker import breakers

client = TestClient(app)


@pytest.fixture(autouse=True)
def _isolate_watchman_state():
    watchman_service.clear_watchman_caches()
    breakers.reset()
    limiter.reset()
    yield
    watchman_service.clear_watchman_caches()
    breakers.reset()
    limiter.reset()


def test_status_percentile_normal_elevated_extreme():
    high_base = {"mean": 20.0, "std": 5.0, "p01": 8.0, "p05": 12.0, "p95": 30.0, "p99": 35.0}
    low_base = {"mean": 1012.0, "std": 4.0, "p01": 1000.0, "p05": 1005.0, "p95": 1019.0, "p99": 1022.0}

    st, z = watchman_service._status_from_percentile(22.0, high_base, "high_bad")
    assert st == "NORMAL"
    assert z == pytest.approx(0.4, abs=1e-2)

    st, z = watchman_service._status_from_percentile(31.0, high_base, "high_bad")
    assert st == "ELEVATED"
    assert z == pytest.approx(2.2, abs=1e-2)

    st, z = watchman_service._status_from_percentile(36.0, high_base, "high_bad")
    assert st == "EXTREME"
    assert z == pytest.approx(3.2, abs=1e-2)

    st, z = watchman_service._status_from_percentile(1010.0, low_base, "low_bad")
    assert st == "NORMAL"
    assert z == pytest.approx(-0.5, abs=1e-2)

    st, z = watchman_service._status_from_percentile(1004.0, low_base, "low_bad")
    assert st == "ELEVATED"
    assert z == pytest.approx(-2.0, abs=1e-2)

    st, z = watchman_service._status_from_percentile(999.0, low_base, "low_bad")
    assert st == "EXTREME"
    assert z == pytest.approx(-3.25, abs=1e-2)

    assert watchman_service._status_from_percentile(None, high_base, "high_bad") == ("UNAVAILABLE", None)
    assert watchman_service._status_from_percentile(25.0, None, "high_bad") == ("UNAVAILABLE", None)


def _sample_baseline():
    return {
        "temperature_2m": {"mean": 25.0, "std": 2.0, "p01": 19.0, "p05": 21.0, "p95": 29.0, "p99": 32.0},
        "relative_humidity_2m": {"mean": 65.0, "std": 10.0, "p01": 35.0, "p05": 45.0, "p95": 85.0, "p99": 92.0},
        "surface_pressure": {"mean": 1012.0, "std": 3.0, "p01": 1002.0, "p05": 1006.0, "p95": 1018.0, "p99": 1021.0},
        "wind_gusts_10m": {"mean": 22.0, "std": 6.0, "p01": 8.0, "p05": 12.0, "p95": 35.0, "p99": 45.0},
        "precip_sum_24h": {"mean": 2.0, "std": 4.0, "p01": 0.0, "p05": 0.0, "p95": 12.0, "p99": 25.0},
        "precip_sum_7d": {"mean": 12.0, "std": 10.0, "p01": 0.0, "p05": 0.0, "p95": 35.0, "p99": 60.0},
        "precip_sum_30d": {"mean": 45.0, "std": 20.0, "p01": 5.0, "p05": 12.0, "p95": 90.0, "p99": 120.0},
        "soil_moisture_layer3": {"mean": 0.28, "std": 0.05, "p01": 0.14, "p05": 0.18, "p95": 0.37, "p99": 0.42},
        "heat_index": {"mean": 26.0, "std": 2.5, "p01": 19.0, "p05": 21.5, "p95": 31.0, "p99": 34.0},
        "dew_point": {"mean": 18.0, "std": 2.0, "p01": 12.0, "p05": 14.0, "p95": 22.0, "p99": 24.0},
    }


def _sample_current():
    return {
        "weather": {
            "temperature": 26.0,
            "humidity": 62.0,
            "pressure": 1003.0,
            "wind_gusts": 38.0,
            "soil_moisture_layer_3": 0.30,
            "cape": 850.0,
            "lifted_index": -2.1,
            "convective_inhibition": 40.0,
        },
        "precip_sum_24h": 4.0,
        "precip_sum_7d": 18.0,
        "precip_sum_30d": 50.0,
        "glofas": {"flow_rate_cumecs": 120.0, "flood_ratio": 1.1, "glofas_status": "NORMAL"},
        "firms_hotspots": 0,
        "lhasa": {"status": "ok", "probability": 0.12},
        "spei": {"spei_1": -0.2, "spei_class": "NEAR_NORMAL", "source": "open_meteo_fao56"},
        "gdacs": {"active_nearby": False},
        "sachet": {"status": "ok", "active_alert_count": 0},
    }


def test_watchman_report_structure_and_honesty(monkeypatch):
    monkeypatch.setattr(watchman_service, "_get_baseline", lambda lat, lon, years=5: _sample_baseline())
    monkeypatch.setattr(watchman_service, "_get_current_signals", lambda lat, lon: _sample_current())

    report = watchman_service.get_watchman_report(20.2961, 85.8245, years=5)

    assert report["mode"] == "watchman_anomaly_experimental"
    assert report["experimental"] is True
    assert "probability" not in report
    assert "note" in report and len(report["note"]) > 0
    assert report["baseline"]["years"] == 5
    assert report["baseline"]["window_days"] == 15

    expected_hazards = {
        "cyclone",
        "flood",
        "fire",
        "landslide",
        "storm_surge",
        "heatwave",
        "drought",
        "lightning",
    }
    assert set(report["hazards"].keys()) == expected_hazards
    assert report["hazards"]["cyclone"]["status"] == "ELEVATED"
    assert report["hazards"]["storm_surge"]["status"] == "NORMAL"
    assert report["data_health"]["open_meteo_archive"] == "ok"
    assert report["data_health"]["cape"] == "stale"

    for hname, hdata in report["hazards"].items():
        assert set(hdata.keys()) == {"status", "drivers", "signals"}, f"unexpected keys in {hname}"
        assert hdata["status"] in {"NORMAL", "ELEVATED", "EXTREME", "UNAVAILABLE"}
        assert "probability" not in hdata
        assert all(not isinstance(v, (int, float)) for k, v in hdata.items() if k == "probability")


def test_watchman_handles_feed_failures(monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("archive down")

    monkeypatch.setattr(watchman_service, "_get_baseline", _boom)
    monkeypatch.setattr(
        watchman_service,
        "_get_current_signals",
        lambda lat, lon: {
            "weather": None,
            "precip_sum_24h": None,
            "precip_sum_7d": None,
            "precip_sum_30d": None,
            "glofas": None,
            "firms_hotspots": None,
            "lhasa": {"status": "not_synced", "probability": None},
            "spei": None,
            "gdacs": None,
            "sachet": None,
        },
    )

    # Also verify no crash when historical df is empty
    assert pd.DataFrame().empty

    report = watchman_service.get_watchman_report(19.0, 84.0, years=5)
    assert report["experimental"] is True
    assert report["hazards"]["cyclone"]["status"] == "UNAVAILABLE"
    assert report["hazards"]["storm_surge"]["status"] == "UNAVAILABLE"
    assert report["hazards"]["heatwave"]["status"] == "UNAVAILABLE"
    assert report["data_health"]["open_meteo_archive"] == "unavailable"
    assert report["data_health"]["gdacs"] == "unavailable"
    assert report["data_health"]["lhasa"] == "unavailable"
    assert report["data_health"]["cape"] == "unavailable"


def test_watchman_route_200_smoke(monkeypatch):
    stub = {
        "mode": "watchman_anomaly_experimental",
        "experimental": True,
        "location": {"lat": 20.3, "lon": 85.8},
        "generated_at": "2026-12-26T00:00:00+00:00",
        "baseline": {"years": 5, "window_days": 15, "source": "open-meteo archive daily"},
        "hazards": {h: {"status": "NORMAL", "drivers": [], "signals": {}} for h in watchman_service.ALL_HAZARDS},
        "data_health": {"open_meteo_archive": "ok"},
        "note": "Statistical anomaly monitor — not a validated disaster forecast.",
    }
    monkeypatch.setattr(watchman_service, "get_watchman_report", lambda lat, lon, years=5: stub)

    resp = client.get("/api/watchman?lat=20.3&lon=85.8&years=5")
    assert resp.status_code == 200
    body = resp.json()
    assert body["mode"] == "watchman_anomaly_experimental"
    assert body["experimental"] is True
    assert len(body["hazards"]) == 8

    bad = client.get("/api/watchman?lat=20.3&lon=85.8&years=99")
    assert bad.status_code == 422


def test_watchman_route_returns_429_when_rate_limited(monkeypatch):
    monkeypatch.setattr(
        watchman_service,
        "get_watchman_report",
        lambda lat, lon, years=5: {
            "mode": "watchman_anomaly_experimental",
            "experimental": True,
            "hazards": {},
            "data_health": {},
            "note": "test",
        },
    )
    seen_429 = False
    for _ in range(25):
        resp = client.get("/api/watchman?lat=20.3&lon=85.8&years=5")
        if resp.status_code == 429:
            seen_429 = True
            assert "Rate limit exceeded" in resp.json().get("detail", "")
            break
    assert seen_429, "Watchman rate limit (20/minute) did not trigger within 25 requests"
