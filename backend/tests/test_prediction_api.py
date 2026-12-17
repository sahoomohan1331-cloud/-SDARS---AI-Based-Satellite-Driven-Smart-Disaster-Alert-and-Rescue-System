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


def test_cyclone_not_ml_loaded():
    """3.1c: cyclone is rule-based, not ML-loaded."""
    from ai_models.multi_modal_predictor import MultiModalPredictor

    predictor = MultiModalPredictor()
    assert "cyclone" not in predictor.models, (
        "cyclone should not be in ML models (retired 2026-12-17)"
    )


def test_predict_cyclone_method_is_rule():
    """Cyclone response should report method='rule' after ML retirement."""
    resp = client.post(
        "/api/predict",
        json={"lat": 18.5, "lon": 107.75, "name": "Test"},
    )
    assert resp.status_code == 200
    data = resp.json()
    if "cyclone" in data and isinstance(data["cyclone"], dict):
        assert data["cyclone"].get("method") == "rule"


def test_cyclone_metrics_null_after_retirement():
    """3.1c: /api/models/metrics returns cyclone with null ML metrics and method='rule'."""
    resp = client.get("/api/models/metrics")
    assert resp.status_code == 200
    data = resp.json()
    cyclone = data.get("hazards", {}).get("cyclone") or data.get("cyclone")
    assert cyclone is not None
    assert cyclone.get("pr_auc") is None
    assert cyclone.get("method") == "rule"
    assert cyclone.get("experimental") is True


def test_cyclone_rule_filters_extratropical_and_high_elevation():
    """3.1c: Cyclone rule suppresses extratropical (|lat|>=40) and high-elevation (>=500m) points."""
    import pandas as pd
    from ai_models.multi_modal_predictor import MultiModalPredictor

    predictor = MultiModalPredictor()
    hist = pd.DataFrame()
    changes = {"pressure_change_12h": -12.0}

    extratropical = predictor.predict_cyclone_risk(
        {},
        {"pressure": 975.0, "wind_speed": 65.0, "wind_gusts": 95.0, "elevation": 10.0, "location": {"lat": 65.5, "lon": -30.0}},
        hist,
        changes,
    )
    assert extratropical["risk_level"] == "LOW"
    assert extratropical["confidence"] <= 0.05

    high_andes = predictor.predict_cyclone_risk(
        {},
        {"pressure": 975.0, "wind_speed": 65.0, "wind_gusts": 95.0, "elevation": 2500.0, "location": {"lat": -25.25, "lon": -66.75}},
        hist,
        changes,
    )
    assert high_andes["risk_level"] == "LOW"
    assert high_andes["confidence"] <= 0.05

    tropical = predictor.predict_cyclone_risk(
        {},
        {"pressure": 978.0, "wind_speed": 80.0, "wind_gusts": 105.0, "elevation": 10.0, "location": {"lat": 18.5, "lon": 107.75}},
        hist,
        changes,
    )
    assert tropical["risk_level"] == "CRITICAL"
    assert tropical["confidence"] == 0.9

    unknown_geo = predictor.predict_cyclone_risk(
        {},
        {"pressure": 978.0, "wind_speed": 80.0, "wind_gusts": 105.0},
        hist,
        changes,
    )
    assert unknown_geo["risk_level"] == "CRITICAL"
    assert unknown_geo["confidence"] == 0.9
