import sys
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_models.multi_modal_predictor import MultiModalPredictor  # noqa: E402
from api.server import app  # noqa: E402
from data_collectors.satellite_collector import SatelliteDataCollector  # noqa: E402
from services.realtime_monitor import RealTimeMonitor  # noqa: E402
from services.satellite_visualization import SatelliteVisualization  # noqa: E402


def test_realtime_monitor_bridge_has_no_synthetic_indices_or_temps():
    mon = RealTimeMonitor()
    nasa_data = {
        "source": "NASA MODIS (REAL)",
        "data_quality": "REAL_SATELLITE_DATA",
        "analysis": {
            "thermal": {
                "mean_temperature": None,
                "max_temperature": None,
                "std_temperature": None,
                "hotspot_percentage": 0.0,
                "fire_risk": "LOW",
            }
        },
        "natural_events": [],
    }
    res1 = mon._bridge_nasa_to_predictor_format(nasa_data, [], 20.3, 85.8)
    res2 = mon._bridge_nasa_to_predictor_format(nasa_data, [], 20.3, 85.8)

    assert res1 == res2
    assert res1["indices"] == {"ndvi": None, "ndwi": None}
    assert res1["analysis"]["thermal"]["mean_temperature"] is None
    assert res1["analysis"]["thermal"]["max_temperature"] is None
    assert res1["analysis"]["thermal"]["std_temperature"] is None
    assert res1["analysis"]["vegetation_health"] == "Unavailable"
    assert res1["metadata"]["indices_available"] is False


def test_spectral_signature_is_deterministic():
    pred = MultiModalPredictor()
    s1 = pred.generate_spectral_signature("drought", "LOW")
    s2 = pred.generate_spectral_signature("drought", "LOW")
    assert s1 == s2


def test_satellite_metadata_placeholder_is_honest():
    collector = SatelliteDataCollector()
    meta = collector.get_satellite_imagery_metadata(20.3, 85.8, "2026-12-21")
    assert meta["cloud_coverage"] is None
    assert meta["status"] == "unavailable_placeholder"


def test_vehicles_live_is_static_and_marked_simulated(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "true")
    client = TestClient(app)
    r1 = client.get("/api/vehicles/live")
    r2 = client.get("/api/vehicles/live")
    assert r1.status_code == 200
    assert r2.status_code == 200
    d1, d2 = r1.json(), r2.json()
    assert d1["simulated"] is True
    assert d1["telemetry_source"] == "static_seed_demo"
    coords1 = [(v["latitude"], v["longitude"], v["speed_kmh"]) for v in d1["vehicles"]]
    coords2 = [(v["latitude"], v["longitude"], v["speed_kmh"]) for v in d2["vehicles"]]
    assert coords1 == coords2


def test_satellite_visualization_no_fake_hotspots_or_random_jitter():
    viz = SatelliteVisualization()

    thermal = viz.get_thermal_data(20.3, 85.8, 50)
    assert thermal["hotspots"] == []
    assert thermal["count"] == 0
    assert thermal["max_brightness"] is None
    assert thermal["data_source"] == "unavailable_use_api_fires"

    n1 = viz.calculate_ndvi(20.3, 85.8, "2026-12-21")
    n2 = viz.calculate_ndvi(20.3, 85.8, "2026-12-21")
    assert n1 == n2
    assert n1["simulated"] is True
    assert n1["data_source"] == "demo_synthetic"

    ts1 = viz.get_time_series(20.3, 85.8, "2026-01-01", "2026-02-01", "NDVI")
    ts2 = viz.get_time_series(20.3, 85.8, "2026-01-01", "2026-02-01", "NDVI")
    assert ts1 == ts2
    assert ts1["simulated"] is True

    cmp_res = viz.compare_imagery(20.3, 85.8, "2026-01-01", "2026-02-01", "TRUE_COLOR")
    assert cmp_res["changes"]["available"] is False
    assert cmp_res["changes"]["significant_change"] is None
    assert cmp_res["simulated"] is True
    assert cmp_res["before"]["image"]["simulated"] is True
