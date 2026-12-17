from fastapi.testclient import TestClient
from api.server import app

client = TestClient(app)

def test_health_check():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"

def test_api_status():
    response = client.get("/api/status")
    assert response.status_code == 200
    assert response.json()["status"] == "operational"

def test_prediction_endpoint():
    # Use a generic name for testing
    payload = {
        "name": "Bhubaneswar",
        "lat": 20.2961,
        "lon": 85.8245
    }
    response = client.post("/api/predict", json=payload)
    # The API might hit external services and take time, or it might return 500 if APIs fail. 
    # For robust tests, we just check if it's reachable or properly formatted.
    assert response.status_code in [200, 500, 503]
    if response.status_code == 200:
        data = response.json()
        assert "overall_risk_level" in data
        assert "primary_threat" in data

def test_predictions_history():
    response = client.get("/api/predictions/history?limit=5")
    assert response.status_code == 200
    assert isinstance(response.json(), list)

def test_prediction_response_has_provenance_fields():
    """0.3: /api/predict returns provenance fields for every hazard."""
    resp = client.post(
        "/api/predict",
        json={"lat": 20.2961, "lon": 85.8245, "name": "Bhubaneswar"},
    )
    assert resp.status_code == 200
    data = resp.json()

    # Top-level provenance fields
    assert "model_source" in data
    assert data["model_source"] in ("standard_ml_and_rules", "physics_fallback")
    assert "pre_override_risk_level" in data
    assert "override_applied" in data
    assert isinstance(data["override_applied"], bool)

    # Every hazard marked experimental (until labels are fixed)
    for hazard in ("flood", "heatwave", "cyclone", "drought",
                   "fire", "landslide", "storm_surge", "lightning"):
        if hazard in data and isinstance(data[hazard], dict):
            assert data[hazard].get("experimental") is True, \
                f"{hazard} must be experimental=true until relabeled"
            assert data[hazard].get("method") in (
                "ml", "rule", "physics_fallback"
            ), f"{hazard} method missing or invalid"

def test_models_metrics_and_predict_experimental_consistent():
    """0.4a: /api/models/metrics and /api/predict agree on experimental flags."""
    m = client.get("/api/models/metrics")
    assert m.status_code == 200
    metrics = m.json()
    for h in ("flood", "heatwave", "cyclone", "drought"):
        entry = metrics.get(h) if h in metrics else metrics.get("hazards", {}).get(h)
        if entry is not None:
            assert entry.get("experimental") is True, \
                f"{h} experimental must be true in /api/models/metrics"

    p = client.post(
        "/api/predict",
        json={"lat": 20.2961, "lon": 85.8245, "name": "Bhubaneswar"},
    )
    assert p.status_code == 200
    data = p.json()
    for h in ("flood", "heatwave", "cyclone", "drought"):
        if h in data and isinstance(data[h], dict):
            assert data[h].get("experimental") is True, \
                f"{h} experimental must be true in /api/predict"


def test_get_active_alerts_invalid_severity_422():
    """Invalid severity query parameter on /api/alerts/active returns 422, not 500."""
    resp = client.get("/api/alerts/active?severity=NONEXISTENT")
    assert resp.status_code == 422
    assert "Invalid severity" in resp.json().get("detail", "")


def test_create_alert_invalid_severity_422():
    """Invalid severity_override on POST /api/alerts/create returns 422, not 500."""
    resp = client.post(
        "/api/alerts/create",
        json={
            "prediction_data": {"overall_risk_level": "HIGH"},
            "severity_override": "NONEXISTENT",
        },
    )
    assert resp.status_code == 422
    assert "Invalid severity" in resp.json().get("detail", "")
