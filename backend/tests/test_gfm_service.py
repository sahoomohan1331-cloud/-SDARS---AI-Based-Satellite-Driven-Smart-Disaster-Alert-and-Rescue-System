from datetime import datetime, timedelta, timezone

import pytest
import requests
from fastapi.testclient import TestClient

from api import prediction_routes
from api.rate_limit import limiter
from api.server import app
from services import gfm_service
from services.circuit_breaker import breakers

client = TestClient(app)


@pytest.fixture(autouse=True)
def _isolate_gfm():
    gfm_service.clear_gfm_cache()
    prediction_routes.PREDICTION_CACHE.clear()
    breakers.reset("gfm")
    limiter.reset()
    yield
    gfm_service.clear_gfm_cache()
    prediction_routes.PREDICTION_CACHE.clear()
    breakers.reset("gfm")
    limiter.reset()


class _FakeResp:
    def __init__(self, status_code=200, json_data=None, content=b"{}", headers=None):
        self.status_code = status_code
        self._json = json_data
        self.content = content
        self.headers = headers or {"content-type": "application/json"}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self._json


def _sample_item(age_hours=24, adv_type="image/tiff; application=geotiff; profile=cloud-optimized"):
    dt = (datetime.now(timezone.utc) - timedelta(hours=age_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": "ENSEMBLE_FLOOD_TEST_E033N018T3",
        "properties": {"datetime": dt},
        "assets": {
            "tilejson": {"href": "https://example.org/tilejson.json", "type": "application/json"},
            "thumbnail": {"href": "https://example.org/preview.png", "type": "image/png"},
            "advisory_flags": {"href": "https://example.org/adv", "type": adv_type},
        },
    }


def test_gfm_stac_query_parses_item(monkeypatch):
    item = _sample_item(age_hours=12)
    monkeypatch.setattr(
        gfm_service.requests,
        "post",
        lambda *a, **kw: _FakeResp(json_data={"features": [item]}),
    )
    res = gfm_service.get_gfm_flood_extent(20.2961, 85.8245, days=5)
    assert res["source"] == "Copernicus GFM (Sentinel-1 SAR, 20m)"
    assert res["status"] == "detected"
    assert res["confidence"] == "low"
    assert res["data"]["stac_item_id"] == item["id"]
    assert res["data"]["latest_pass"] == item["properties"]["datetime"]
    assert res["data"]["age_hours"] is not None
    assert res["data"]["assets"]["tilejson"] == "https://example.org/tilejson.json"
    assert res["data"]["flood_detected"] is None
    assert "probability" not in res


def test_gfm_empty_result_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        gfm_service.requests,
        "post",
        lambda *a, **kw: _FakeResp(json_data={"features": []}),
    )
    res = gfm_service.get_gfm_flood_extent(20.2961, 85.8245, days=5)
    assert res["status"] == "unavailable"
    assert res["confidence"] == "unavailable"
    assert res["data"]["latest_pass"] is None


def test_gfm_advisory_flags_used_when_available(monkeypatch):
    item_fresh = _sample_item(age_hours=24, adv_type="application/json")
    monkeypatch.setattr(
        gfm_service.requests,
        "post",
        lambda *a, **kw: _FakeResp(json_data={"features": [item_fresh]}),
    )
    monkeypatch.setattr(
        gfm_service.requests,
        "get",
        lambda *a, **kw: _FakeResp(json_data={"flood_detected": True}),
    )
    res = gfm_service.get_gfm_flood_extent(20.3, 85.8, days=5)
    assert res["status"] == "detected"
    assert res["confidence"] == "high"
    assert res["data"]["flood_detected"] is True

    # Older pass (>72h) with clear flag -> no_flood, medium confidence
    gfm_service.clear_gfm_cache()
    item_old = _sample_item(age_hours=96, adv_type="application/json")
    monkeypatch.setattr(
        gfm_service.requests,
        "post",
        lambda *a, **kw: _FakeResp(json_data={"features": [item_old]}),
    )
    monkeypatch.setattr(
        gfm_service.requests,
        "get",
        lambda *a, **kw: _FakeResp(json_data={"flood_detected": False}),
    )
    res2 = gfm_service.get_gfm_flood_extent(20.3, 85.8, days=7)
    assert res2["status"] == "no_flood"
    assert res2["confidence"] == "medium"
    assert res2["data"]["flood_detected"] is False


def test_gfm_circuit_breaker_and_cache(monkeypatch):
    calls = {"n": 0}

    def _ok_post(*a, **kw):
        calls["n"] += 1
        return _FakeResp(json_data={"features": [_sample_item(age_hours=10)]})

    monkeypatch.setattr(gfm_service.requests, "post", _ok_post)
    r1 = gfm_service.get_gfm_flood_extent(20.2961, 85.8245, days=5)
    r2 = gfm_service.get_gfm_flood_extent(20.2961, 85.8245, days=5)
    assert r1["status"] == "detected"
    assert r2["status"] == "detected"
    assert calls["n"] == 1  # second call served from cache

    # Now simulate 2 consecutive failures on uncached coords to trip breaker
    fail_calls = {"n": 0}

    def _fail_post(*a, **kw):
        fail_calls["n"] += 1
        raise requests.exceptions.ReadTimeout("timeout")

    monkeypatch.setattr(gfm_service.requests, "post", _fail_post)
    f1 = gfm_service.get_gfm_flood_extent(10.1, 70.1, days=5)
    f2 = gfm_service.get_gfm_flood_extent(11.1, 71.1, days=5)
    f3 = gfm_service.get_gfm_flood_extent(12.1, 72.1, days=5)
    assert f1["status"] == "unavailable"
    assert f2["status"] == "unavailable"
    assert f3["status"] == "unavailable"
    assert fail_calls["n"] == 2  # 3rd call fast-failed via open breaker
    assert breakers.is_open("gfm") is True


def test_gfm_route_200_and_validation(monkeypatch):
    stub = {
        "source": gfm_service.GFM_SOURCE_LABEL,
        "status": "detected",
        "confidence": "low",
        "data": {"latest_pass": "2026-12-24T00:04:26Z", "age_hours": 48.0, "stac_item_id": "X", "algorithms": ["DLR", "TUW", "LIST"], "assets": {}, "flood_detected": None, "note": "ok"},
    }
    monkeypatch.setattr(gfm_service, "get_gfm_flood_extent", lambda lat, lon, days=5: stub)

    ok = client.get("/api/flood-extent?lat=20.2961&lon=85.8245&days=5")
    assert ok.status_code == 200
    assert ok.json()["status"] == "detected"

    assert client.get("/api/flood-extent?lat=999&lon=85.8").status_code == 422
    assert client.get("/api/flood-extent?lat=20.3&lon=85.8&days=99").status_code == 422


def test_gfm_route_rate_limit_429(monkeypatch):
    monkeypatch.setattr(gfm_service, "get_gfm_flood_extent", lambda lat, lon, days=5: gfm_service._unavailable_response())
    seen_429 = False
    for _ in range(25):
        resp = client.get("/api/flood-extent?lat=20.3&lon=85.8")
        if resp.status_code == 429:
            seen_429 = True
            assert "Rate limit exceeded" in resp.json().get("detail", "")
            break
    assert seen_429, "GFM rate limit (20/minute) did not trigger within 25 requests"


async def _async_none(*args, **kwargs):
    return None


def test_predict_includes_flood_extent(monkeypatch):
    prediction_routes.PREDICTION_CACHE.clear()
    stub_gfm = {
        "source": gfm_service.GFM_SOURCE_LABEL,
        "status": "detected",
        "confidence": "low",
        "data": {"latest_pass": "2026-12-24T00:04:26Z", "age_hours": 48.0, "stac_item_id": "GFM-1", "algorithms": ["DLR", "TUW", "LIST"], "assets": {"tilejson": "https://example.org/tj"}, "flood_detected": None, "note": gfm_service.GFM_NOTE},
    }
    monkeypatch.setattr(gfm_service, "get_gfm_flood_extent", lambda lat, lon, days=5: stub_gfm)
    monkeypatch.setattr(
        prediction_routes.weather_collector,
        "get_current_weather",
        lambda lat, lon: {
            "temperature": 27.0,
            "humidity": 65.0,
            "pressure": 1012.0,
            "wind_speed": 12.0,
            "wind_gusts": 18.0,
            "rain_1h": 0.0,
            "forecast_rain_24h": 0.0,
            "soil_moisture": 0.25,
            "elevation": 45.0,
            "source": "Open-Meteo",
        },
    )
    monkeypatch.setattr(prediction_routes.satellite_collector, "get_nasa_firms_data", lambda *a, **kw: [])
    monkeypatch.setattr(prediction_routes.satellite_collector, "get_real_satellite_data", lambda *a, **kw: None)
    monkeypatch.setattr(prediction_routes.real_shelter_finder, "get_nearest_shelters", lambda *a, **kw: [])
    monkeypatch.setattr(prediction_routes.weather_collector, "get_historical_weather", lambda *a, **kw: None)
    monkeypatch.setattr(prediction_routes, "get_cyclone_summary_for_location", _async_none)
    monkeypatch.setattr(prediction_routes, "get_official_alerts_for_location", _async_none)
    monkeypatch.setattr(prediction_routes, "get_cached_spei_summary", _async_none)

    resp = client.post("/api/predict", json={"lat": 20.2961, "lon": 85.8245, "name": "Bhubaneswar"})
    assert resp.status_code == 200
    body = resp.json()
    assert "flood_extent" in body
    assert body["flood_extent"]["status"] == "detected"
    assert body["flood_extent"]["source"] == gfm_service.GFM_SOURCE_LABEL
    assert body["primary_predictor"]["flood"]["source"] == "GloFAS"
