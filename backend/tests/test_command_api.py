from fastapi.testclient import TestClient
from api.server import app

client = TestClient(app)

def test_command_status():
    response = client.get("/api/command/status")
    assert response.status_code == 200
    assert response.json()["status"] == "OPERATIONAL"

def test_command_impact():
    payload = {
        "latitude": 20.2961,
        "longitude": 85.8245,
        "hazard_type": "flood",
        "risk_score": 0.85,
        "radius_km": 10.0
    }
    response = client.post("/api/command/impact", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert "estimated_affected_population" in data
    assert "infrastructure_at_risk" in data

def test_command_dispatch(admin_headers):
    from db.database import CommandDispatch, SessionLocal

    before_status = client.get("/api/command/status").json()
    before_deployed = before_status["resource_counters"]["rescue_teams_deployed"]

    payload = {
        "action_type": "DEPLOY_RESCUE_TEAM",
        "target_zone": "Coastal Sector 4",
        "latitude": 20.2961,
        "longitude": 85.8245,
        "commander_id": "TEST-CMD-01",
        "notes": "Test dispatch"
    }
    response = client.post("/api/command/dispatch", json=payload, headers=admin_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "DISPATCH_EXECUTED"
    dispatch_id = data["dispatch_id"]

    # Confirm dispatch and counter increment are persisted in SQLAlchemy DB (not RAM)
    after_status = client.get("/api/command/status").json()
    assert after_status["active_dispatches_count"] >= before_status["active_dispatches_count"] + 1
    assert after_status["resource_counters"]["rescue_teams_deployed"] == min(
        before_deployed + 1, after_status["resource_counters"]["total_rescue_teams"]
    )
    db = SessionLocal()
    try:
        row = db.query(CommandDispatch).filter(CommandDispatch.dispatch_id == dispatch_id).first()
        assert row is not None
        assert row.target_zone == "Coastal Sector 4"
    finally:
        db.close()
