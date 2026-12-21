import pytest
from fastapi.testclient import TestClient

from api.server import app

client = TestClient(app)

_SATELLITE_CALLS = [
    ("POST", "/api/satellite/imagery", {"lat": 20.3, "lon": 85.8}),
    ("POST", "/api/satellite/ndvi", {"lat": 20.3, "lon": 85.8}),
    ("POST", "/api/satellite/thermal", {"lat": 20.3, "lon": 85.8}),
    (
        "POST",
        "/api/satellite/timeseries",
        {
            "lat": 20.3,
            "lon": 85.8,
            "start_date": "2026-01-01",
            "end_date": "2026-02-01",
        },
    ),
    (
        "POST",
        "/api/satellite/compare",
        {
            "lat": 20.3,
            "lon": 85.8,
            "date1": "2026-01-01",
            "date2": "2026-02-01",
        },
    ),
    ("GET", "/api/satellite/layers", None),
    ("GET", "/api/vehicles/live", None),
]


@pytest.mark.parametrize("mode", [None, "false", "0"])
def test_synthetic_endpoints_return_501_when_demo_mode_disabled(monkeypatch, mode):
    if mode is None:
        monkeypatch.delenv("DEMO_MODE", raising=False)
    else:
        monkeypatch.setenv("DEMO_MODE", mode)

    for method, path, payload in _SATELLITE_CALLS:
        if method == "POST":
            resp = client.post(path, json=payload)
        else:
            resp = client.get(path)
        assert resp.status_code == 501, f"{method} {path} returned {resp.status_code}"
        assert "DEMO_MODE=true" in resp.json().get("detail", "")


def test_synthetic_endpoints_return_200_when_demo_mode_enabled(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "true")

    r_img = client.post("/api/satellite/imagery", json={"lat": 20.3, "lon": 85.8})
    assert r_img.status_code == 200
    assert r_img.json()["data"]["simulated"] is True

    r_ndvi = client.post("/api/satellite/ndvi", json={"lat": 20.3, "lon": 85.8})
    assert r_ndvi.status_code == 200
    assert r_ndvi.json()["data"]["simulated"] is True

    r_thermal = client.post("/api/satellite/thermal", json={"lat": 20.3, "lon": 85.8})
    assert r_thermal.status_code == 200
    assert r_thermal.json()["data"]["data_source"] == "unavailable_use_api_fires"

    r_ts = client.post(
        "/api/satellite/timeseries",
        json={
            "lat": 20.3,
            "lon": 85.8,
            "start_date": "2026-01-01",
            "end_date": "2026-02-01",
        },
    )
    assert r_ts.status_code == 200
    assert r_ts.json()["data"]["simulated"] is True

    r_cmp = client.post(
        "/api/satellite/compare",
        json={
            "lat": 20.3,
            "lon": 85.8,
            "date1": "2026-01-01",
            "date2": "2026-02-01",
        },
    )
    assert r_cmp.status_code == 200
    assert r_cmp.json()["data"]["simulated"] is True

    r_layers = client.get("/api/satellite/layers")
    assert r_layers.status_code == 200
    assert r_layers.json()["count"] > 0

    r_veh = client.get("/api/vehicles/live")
    assert r_veh.status_code == 200
    assert r_veh.json()["simulated"] is True
    assert r_veh.json()["telemetry_source"] == "static_seed_demo"
