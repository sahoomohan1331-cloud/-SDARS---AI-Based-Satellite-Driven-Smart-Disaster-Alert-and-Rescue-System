"""Tests for live & offline terrain slope calculation and landslide slope gating."""

import math
import sys
from pathlib import Path
from unittest.mock import patch

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.terrain_service import (  # noqa: E402
    METRES_PER_DEGREE_LAT,
    TerrainService,
    compute_slope_deg_from_cross,
)
from ai_models.multi_modal_predictor import MultiModalPredictor  # noqa: E402


def test_compute_slope_flat_is_zero():
    assert compute_slope_deg_from_cross(100.0, 100.0, 100.0, 100.0, center_lat=20.0) == 0.0


def test_compute_slope_45_degrees():
    delta_deg = 0.002
    rise = 2.0 * delta_deg * METRES_PER_DEGREE_LAT
    # North minus South = rise -> dz/dy = 1.0 -> atan(1) = 45.0 deg
    slope = compute_slope_deg_from_cross(rise, 0.0, 0.0, 0.0, center_lat=0.0, delta_deg=delta_deg)
    assert math.isclose(slope, 45.0, abs_tol=0.05)


def test_regional_srtm_puri_vs_upland():
    svc = TerrainService(repo_root=REPO_ROOT)
    puri = svc.lookup_regional_srtm(19.8135, 85.8312)
    angul = svc.lookup_regional_srtm(20.8444, 85.1511)
    assert puri is not None
    assert angul is not None
    assert puri["slope_available"] is True
    assert puri["slope_deg"] < 5.0
    assert angul["slope_deg"] > puri["slope_deg"]


def test_offline_outside_regional_bounds_never_fakes_5deg():
    svc = TerrainService(repo_root=REPO_ROOT)
    with patch("services.terrain_service.requests.get", side_effect=OSError("offline")):
        profile = svc.get_terrain_profile(47.3769, 8.5417)  # Zurich, outside Odisha cache
    assert profile["slope_available"] is False
    assert profile["slope_deg"] is None
    assert profile["terrain_source"] == "Unavailable Offline"


def test_landslide_uses_real_gentle_slope_guardrail():
    predictor = MultiModalPredictor()
    res = predictor.predict_landslide_risk(
        satellite_data={},
        current_weather={
            "elevation": 180.0,
            "slope": 1.2,
            "terrain_source": "Open-Meteo Copernicus DEM",
            "soil_moisture": 0.42,
            "rain_1h": 30.0,
            "forecast_rain_24h": 45.0,
        },
        historical_weather=pd.DataFrame(),
        weather_changes={},
    )
    assert res["risk_level"] == "LOW"
    assert res["slope_deg"] == 1.2
    assert "model_accuracy" not in res
