"""Tests for persistent road statuses, GloFAS river gauges, and real metrics endpoints."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from api.server import app  # noqa: E402
from db.database import Base, get_db  # noqa: E402
from services.river_gauge_service import RiverGaugeService, classify_discharge_status  # noqa: E402


@pytest.fixture()
def isolated_client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_orion.db"
    test_engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    import db.database as db_mod
    monkeypatch.setattr(db_mod, "init_db", lambda: Base.metadata.create_all(bind=test_engine))

    def _override_get_db():
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    test_engine.dispose()


def test_road_block_persists_and_merges_verified_crowd_reports(isolated_client, operator_headers):
    # Submit a persistent road blockage
    resp = isolated_client.post(
        "/api/roads/report_block",
        json={
            "road_name": "NH-16 Khordha Bypass",
            "latitude": 20.18,
            "longitude": 85.62,
            "status": "WATERLOGGED",
            "severity": "HIGH",
            "description": "2 ft stagnant floodwater",
        },
        headers=operator_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["source"] == "field_report"

    # Submit a citizen crowd report and verify it
    crowd_resp = isolated_client.post(
        "/api/crowd/report",
        json={
            "latitude": 20.30,
            "longitude": 85.82,
            "location_name": "Puri Canal Bridge",
            "report_type": "blocked_road",
            "description": "Fallen pylon across southbound lane",
            "severity": "HIGH",
        },
    )
    assert crowd_resp.status_code == 200
    rep_id = crowd_resp.json()["report_id"]

    verify_resp = isolated_client.post(f"/api/crowd/verify/{rep_id}", json={"action": "verify"}, headers=operator_headers)
    assert verify_resp.status_code == 200

    roads_resp = isolated_client.get("/api/roads/status")
    assert roads_resp.status_code == 200
    roads = roads_resp.json()["roads"]
    names = {r["name"]: r for r in roads}
    assert "NH-16 Khordha Bypass" in names
    assert "Puri Canal Bridge" in names
    assert names["Puri Canal Bridge"]["source"] == "verified_crowd_report"


def test_glofas_discharge_classification_and_live_parsing():
    assert classify_discharge_status(100.0, 95.0) == "NORMAL"
    assert classify_discharge_status(150.0, 100.0) == "ALERT"
    assert classify_discharge_status(210.0, 100.0) == "DANGER"

    svc = RiverGaugeService()
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = [
        {"daily": {"river_discharge": [2400.0], "river_discharge_mean": [1000.0], "river_discharge_max": [2600.0]}},
        {"daily": {"river_discharge": [310.0], "river_discharge_mean": [300.0], "river_discharge_max": [330.0]}},
    ]
    with patch("services.river_gauge_service.requests.get", return_value=mock_resp):
        parsed = svc.fetch_glofas_discharge(
            [
                {"id": 1, "latitude": 28.665, "longitude": 77.249},
                {"id": 2, "latitude": 19.072, "longitude": 72.879},
            ]
        )
    assert parsed[1]["glofas_status"] == "DANGER"
    assert parsed[1]["data_source"] == "Open-Meteo GloFAS Live Hydrology"
    assert parsed[2]["glofas_status"] == "NORMAL"


def test_gauges_offline_fallback_is_explicitly_labeled(isolated_client):
    with patch("api.disaster_management_routes.river_gauge_service.fetch_glofas_discharge", return_value={}):
        resp = isolated_client.get("/api/gauges")
    assert resp.status_code == 200
    body = resp.json()
    assert body["live_glofas_stations"] == 0
    assert all(g["data_source"] == "Offline SQLite Demo Baseline" for g in body["gauges"])


def test_models_metrics_and_deterministic_analytics(isolated_client):
    m_resp = isolated_client.get("/api/models/metrics")
    assert m_resp.status_code == 200
    metrics = m_resp.json()
    assert "flood" in metrics["hazards"]
    assert "pr_auc" in metrics["hazards"]["drought"]

    a1 = isolated_client.get("/api/analytics/summary").json()
    a2 = isolated_client.get("/api/analytics/summary").json()
    assert a1["total_count"] == a2["total_count"]
    assert a1["fire_alerts"] == a2["fire_alerts"]
