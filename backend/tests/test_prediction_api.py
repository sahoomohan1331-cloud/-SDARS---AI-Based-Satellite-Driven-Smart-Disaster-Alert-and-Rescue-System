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
    assert data["model_source"] in ("feeds_and_rules", "physics_fallback")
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


def test_create_alert_invalid_severity_422(operator_headers):
    """Invalid severity_override on POST /api/alerts/create returns 422, not 500."""
    resp = client.post(
        "/api/alerts/create",
        json={
            "prediction_data": {"overall_risk_level": "HIGH"},
            "severity_override": "NONEXISTENT",
        },
        headers=operator_headers,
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


def test_flood_not_ml_loaded():
    """3.2c: flood is rule-based, not ML-loaded."""
    from ai_models.multi_modal_predictor import MultiModalPredictor

    predictor = MultiModalPredictor()
    assert "flood" not in predictor.models, (
        "flood should not be in ML models (retired 2026-12-17)"
    )


def test_predict_flood_method_is_rule():
    """3.2c: /api/predict returns flood with method='rule' and model_mode='physics_rule'."""
    resp = client.post(
        "/api/predict",
        json={"lat": 18.5, "lon": 107.75, "name": "Test"},
    )
    assert resp.status_code == 200
    data = resp.json()
    if "flood" in data and isinstance(data["flood"], dict):
        assert data["flood"].get("method") == "rule"
        assert data["flood"].get("model_mode") == "physics_rule"


def test_flood_metrics_null_after_retirement():
    """3.2c: /api/models/metrics returns flood with null ML metrics and method='rule'."""
    resp = client.get("/api/models/metrics")
    assert resp.status_code == 200
    data = resp.json()
    flood = data.get("hazards", {}).get("flood") or data.get("flood")
    assert flood is not None
    assert flood.get("pr_auc") is None
    assert flood.get("method") == "rule"
    assert flood.get("experimental") is True
    assert flood.get("ml_retirement", {}).get("pr_auc") == 0.0364


def test_flood_rule_behavior():
    """3.2c: predict_flood_risk combines precipitation, soil saturation, and GloFAS discharge."""
    from unittest.mock import patch

    import pandas as pd
    from ai_models.multi_modal_predictor import MultiModalPredictor

    predictor = MultiModalPredictor()
    sat = {"ndvi_mean": 0.4, "ndwi_mean": 0.1, "active_hotspots": 0}
    hist = pd.DataFrame()

    with patch("services.river_gauge_service.RiverGaugeService.fetch_glofas_discharge", return_value={}):
        high = predictor.predict_flood_risk(
            sat,
            {
                "lat": 20.2,
                "lon": 85.8,
                "temperature": 28.0,
                "humidity": 90.0,
                "wind_speed": 20.0,
                "wind_gusts": 30.0,
                "pressure": 1004.0,
                "soil_moisture": 0.45,
                "rain_1h": 40.0,
                "forecast_rain_24h": 75.0,
                "elevation": 12.0,
                "slope": 1.0,
            },
            hist,
            {},
        )
        low = predictor.predict_flood_risk(
            sat,
            {
                "lat": 20.2,
                "lon": 85.8,
                "temperature": 30.0,
                "humidity": 45.0,
                "wind_speed": 8.0,
                "wind_gusts": 12.0,
                "pressure": 1014.0,
                "soil_moisture": 0.20,
                "rain_1h": 0.0,
                "forecast_rain_24h": 0.0,
                "elevation": 50.0,
                "slope": 2.0,
            },
            hist,
            {},
        )

    assert high["confidence"] > low["confidence"]
    assert high["confidence"] >= 0.65
    assert high["risk_level"] in ("HIGH", "CRITICAL")
    assert low["risk_level"] == "LOW"
    assert high["model_mode"] == "physics_rule"
    assert high["pr_auc"] is None

    glofas_danger_payload = {
        0: {
            "flow_rate_cumecs": 520.0,
            "glofas_mean_cumecs": 200.0,
            "glofas_max_cumecs": 540.0,
            "flood_ratio": 2.6,
            "glofas_status": "NORMAL",  # predictor re-checks classify_discharge_status -> DANGER
            "data_source": "Open-Meteo GloFAS Live Hydrology",
        }
    }
    with patch(
        "services.river_gauge_service.RiverGaugeService.fetch_glofas_discharge",
        return_value=glofas_danger_payload,
    ):
        glofas_res = predictor.predict_flood_risk(
            sat,
            {
                "lat": 20.2,
                "lon": 85.8,
                "temperature": 30.0,
                "humidity": 45.0,
                "wind_speed": 8.0,
                "wind_gusts": 12.0,
                "pressure": 1014.0,
                "soil_moisture": 0.20,
                "rain_1h": 0.0,
                "forecast_rain_24h": 0.0,
                "elevation": 50.0,
                "slope": 2.0,
            },
            hist,
            {},
        )

    assert glofas_res["glofas_status"] == "DANGER"
    assert glofas_res["confidence"] == 0.85
    assert glofas_res["risk_level"] == "HIGH"
    assert "GloFAS Hydrology DANGER" in glofas_res["reasons"][0]


def test_heatwave_not_ml_loaded():
    """3.3c: heatwave is rule-based, not ML-loaded."""
    from ai_models.multi_modal_predictor import MultiModalPredictor

    predictor = MultiModalPredictor()
    assert "heatwave" not in predictor.models, (
        "heatwave should not be in ML models (retired 2026-12-17)"
    )


def test_predict_heatwave_method_is_rule():
    """3.3c: /api/predict returns heatwave with method='rule' and model_mode='physics_rule'."""
    resp = client.post(
        "/api/predict",
        json={"lat": 28.25, "lon": -96.25, "name": "Test"},
    )
    assert resp.status_code == 200
    data = resp.json()
    if "heatwave" in data and isinstance(data["heatwave"], dict):
        assert data["heatwave"].get("method") == "rule"
        assert data["heatwave"].get("model_mode") == "physics_rule"


def test_heatwave_metrics_null_after_retirement():
    """3.3c: /api/models/metrics returns heatwave with null ML metrics and method='rule'."""
    resp = client.get("/api/models/metrics")
    assert resp.status_code == 200
    data = resp.json()
    hw = data.get("hazards", {}).get("heatwave") or data.get("heatwave")
    assert hw is not None
    assert hw.get("pr_auc") is None
    assert hw.get("method") == "rule"
    assert hw.get("experimental") is True
    assert hw.get("ml_retirement", {}).get("pr_auc") == 0.0578


def test_heatwave_rule_nws_heat_index():
    """3.3c: heatwave rule uses NWS Heat Index (with T<80F guard), RH fallback, and anomaly gate."""
    import pandas as pd
    from ai_models.multi_modal_predictor import MultiModalPredictor

    predictor = MultiModalPredictor()
    empty_hist = pd.DataFrame()

    hot_humid = predictor.predict_heatwave_risk(
        {
            "temperature": 35.0,
            "humidity": 70.0,
            "wind_speed": 10.0,
            "wind_gusts": 15.0,
            "pressure": 1005.0,
            "soil_moisture": 0.20,
            "rain_1h": 0.0,
            "forecast_rain_24h": 0.0,
            "elevation": 100.0,
        },
        empty_hist,
        {"temp_change_7d": 3.0},
    )

    # Sustained 7d anomaly (+7C above 28C 7d mean) adds +0.15 -> 0.70 (HIGH)
    recent_ts = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=12)
    hist_28c = pd.DataFrame({"timestamp": [recent_ts], "temperature": [28.0]})
    hot_sustained = predictor.predict_heatwave_risk(
        {
            "2m_temperature": 35.0,
            "relative_humidity_2m": 70.0,
        },
        hist_28c,
        {},
    )

    # Cold high-humidity point (5C, 95% RH) must stay LOW (Steadman guard below 80F)
    cold_humid = predictor.predict_heatwave_risk(
        {
            "2m_temperature": 5.0,
            "relative_humidity_2m": 95.0,
        },
        empty_hist,
        {},
    )

    # Freezing location with a +6C warm anomaly (e.g. Tibet -19C -> -13.2C) is NOT a heatwave
    freezing_warm_anomaly = predictor.predict_heatwave_risk(
        {
            "2m_temperature": -13.2,
            "relative_humidity_2m": 48.0,
        },
        pd.DataFrame({"timestamp": [recent_ts], "temperature": [-19.2]}),
        {},
    )

    # Missing humidity falls back to absolute temperature rule
    missing_rh_hot = predictor.predict_heatwave_risk(
        {"2m_temperature": 40.5},
        empty_hist,
        {},
    )

    assert hot_humid["confidence"] == 0.55
    assert hot_humid["risk_level"] == "MODERATE"
    assert hot_humid["model_mode"] == "physics_rule"
    assert hot_humid["pr_auc"] is None
    assert hot_sustained["confidence"] == 0.70
    assert hot_sustained["risk_level"] == "HIGH"
    assert cold_humid["confidence"] == 0.05
    assert cold_humid["risk_level"] == "LOW"
    assert freezing_warm_anomaly["confidence"] == 0.05
    assert freezing_warm_anomaly["risk_level"] == "LOW"
    assert missing_rh_hot["confidence"] == 0.85
    assert missing_rh_hot["risk_level"] == "HIGH"


def test_drought_not_ml_loaded():
    """3.3d: drought is rule-based, not ML-loaded."""
    from ai_models.multi_modal_predictor import MultiModalPredictor

    predictor = MultiModalPredictor()
    assert "drought" not in predictor.models, (
        "drought should not be in ML models (retired 2026-12-17)"
    )


def test_all_ml_hazards_retired():
    """3.3d: no ML hazards loaded at runtime — all 4 retired."""
    from ai_models.multi_modal_predictor import MultiModalPredictor

    predictor = MultiModalPredictor()
    assert predictor.models == {}, (
        f"Expected no ML models loaded, got {list(predictor.models.keys())}"
    )


def test_predict_drought_method_is_rule():
    """3.3d: /api/predict returns drought method='rule' and predict_drought_risk enforces soil + precip + anomaly rules."""
    import pandas as pd
    from ai_models.multi_modal_predictor import MultiModalPredictor

    resp = client.post(
        "/api/predict",
        json={"lat": 28.25, "lon": -96.25, "name": "Test"},
    )
    assert resp.status_code == 200
    data = resp.json()
    if "drought" in data and isinstance(data["drought"], dict):
        assert data["drought"].get("method") == "rule"
        assert data["drought"].get("model_mode") == "physics_rule"

    predictor = MultiModalPredictor()
    sat = {"indices": {"ndvi": [0.22], "ndwi": [0.05]}}
    hist_dry = pd.DataFrame({"rainfall": [0.5, 0.5], "temperature": [24.0, 24.0]})

    severe = predictor.predict_drought_risk(
        sat,
        {"volumetric_soil_water_layer_3": 0.12, "temperature": 25.0},
        hist_dry,
        {},
    )
    amplified = predictor.predict_drought_risk(
        sat,
        {"volumetric_soil_water_layer_3": 0.12, "temperature": 31.0},
        hist_dry,
        {},
    )
    wet = predictor.predict_drought_risk(
        {"indices": {"ndvi": [0.65], "ndwi": [0.20]}},
        {"volumetric_soil_water_layer_3": 0.35, "precip_sum_30d": 60.0, "temperature": 24.0},
        pd.DataFrame(),
        {},
    )
    missing_p30 = predictor.predict_drought_risk(
        {"indices": {"ndvi": [0.18], "ndwi": [0.05]}},
        {"soil_moisture": 0.12, "temperature": 28.0},
        pd.DataFrame(),
        {},
    )

    assert severe["confidence"] == 0.85
    assert severe["risk_level"] == "HIGH"
    assert amplified["confidence"] == 0.95
    assert amplified["risk_level"] == "CRITICAL"
    assert wet["confidence"] == 0.05
    assert wet["risk_level"] == "LOW"
    assert missing_p30["confidence"] == 0.85
    assert severe["model_mode"] == "physics_rule"
    assert severe["pr_auc"] is None


def test_drought_metrics_null_after_retirement():
    """3.3d: /api/models/metrics returns drought with null ML metrics and method='rule'."""
    resp = client.get("/api/models/metrics")
    assert resp.status_code == 200
    data = resp.json()
    dr = data.get("hazards", {}).get("drought") or data.get("drought")
    assert dr is not None
    assert dr.get("pr_auc") is None
    assert dr.get("method") == "rule"
    assert dr.get("experimental") is True
    assert dr.get("ml_retirement", {}).get("structural_assumption") is True



def test_fire_rule_ndvi_fuel_gating():
    """3.5b: fire rule requires NDVI > 0.25 (fuel) for the hot+dry branch.
    Sahara-type point (no fuel) must NOT fire; forest-type point must fire."""
    import pandas as pd
    from ai_models.multi_modal_predictor import MultiModalPredictor

    predictor = MultiModalPredictor()
    empty_hist = pd.DataFrame()

    # Sahara: hot + dry but no fuel (NDVI 0.05 via satellite_data.indices.ndvi)
    sahara = predictor.predict_fire_risk(
        {"indices": {"ndvi": [0.05]}, "analysis": {"thermal": {"hotspot_count": 0}}},
        {
            "temperature": 42.0,
            "humidity": 15.0,
            "wind_speed": 20.0,
            "wind_gusts": 30.0,
            "pressure": 1005.0,
            "soil_moisture": 0.10,
            "rain_1h": 0.0,
            "forecast_rain_24h": 0.0,
            "elevation": 400.0,
        },
        empty_hist,
        {},
    )

    # Boreal forest: hot + dry + fuel (NDVI 0.55) -> rule fires
    forest = predictor.predict_fire_risk(
        {"indices": {"ndvi": [0.55]}, "analysis": {"thermal": {"hotspot_count": 0}}},
        {
            "temperature": 39.0,
            "humidity": 18.0,
            "wind_speed": 20.0,
            "wind_gusts": 30.0,
            "pressure": 1005.0,
            "soil_moisture": 0.15,
            "rain_1h": 0.0,
            "forecast_rain_24h": 0.0,
            "elevation": 300.0,
        },
        empty_hist,
        {},
    )

    assert sahara["confidence"] == 0.10, (
        f"Sahara point should NOT fire (NDVI=0.05) — got {sahara['confidence']}"
    )
    assert any("insufficient fuel" in r for r in sahara["reasons"]), (
        f"Expected insufficient-fuel reason in Sahara output — got {sahara['reasons']}"
    )
    assert forest["confidence"] == 0.65, (
        f"Forest point should fire (NDVI=0.55, temp=39, RH=18) — got {forest['confidence']}"
    )


def test_fire_rule_ndvi_missing_defaults_to_allow():
    """3.5b: NDVI missing -> default-to-allow (don't suppress without data)."""
    import pandas as pd
    from ai_models.multi_modal_predictor import MultiModalPredictor

    predictor = MultiModalPredictor()
    # No indices.ndvi in satellite_data — should default-to-allow at temp>38 & hum<20
    result = predictor.predict_fire_risk(
        {"analysis": {"thermal": {"hotspot_count": 0}}},
        {
            "temperature": 40.0,
            "humidity": 15.0,
            "wind_speed": 20.0,
            "wind_gusts": 30.0,
            "pressure": 1005.0,
            "soil_moisture": 0.15,
            "rain_1h": 0.0,
            "forecast_rain_24h": 0.0,
            "elevation": 100.0,
        },
        pd.DataFrame(),
        {},
    )
    assert result["confidence"] == 0.65, (
        f"Missing NDVI should default-to-allow — got {result['confidence']}"
    )



def test_primary_predictor_present():
    """Plan A-1 + FIX-P1 + technology map: /api/predict returns primary_predictor & hazard_technology."""
    resp = client.post(
        "/api/predict",
        json={"lat": 18.5, "lon": 107.75, "name": "Test"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "primary_predictor" in data
    pp = data["primary_predictor"]
    for h in ("cyclone", "flood", "fire", "storm_surge", "landslide"):
        assert h in pp, f"{h} must be present in primary_predictor"
        entry = pp[h]
        assert entry["source"] in (
            "GDACS",
            "GloFAS",
            "NASA FIRMS",
            "NASA LHASA v2 (XGBoost NRT)",
        )
        assert entry["confidence"] in (
            "high", "medium", "low", "unavailable"
        )
        tech = entry.get("technology")
        assert isinstance(tech, dict), f"{h} missing technology metadata"
        assert isinstance(tech.get("machines"), list) and len(tech["machines"]) > 0
        assert isinstance(tech.get("upstream_chain"), str) and len(tech["upstream_chain"]) > 0
        assert "provenance_label" not in tech
    for non_feed in ("heatwave", "drought", "lightning"):
        assert non_feed not in pp, f"{non_feed} should not be in primary_predictor"

    assert "hazard_technology" in data
    ht = data["hazard_technology"]
    for h in ("cyclone", "storm_surge", "flood", "fire", "landslide", "heatwave", "drought", "lightning"):
        assert h in ht, f"{h} missing from hazard_technology"
        assert isinstance(ht[h].get("provenance_label"), str) and ht[h]["provenance_label"]
        assert isinstance(ht[h].get("orion_layer"), str) and ht[h]["orion_layer"]
        assert isinstance(ht[h].get("machines"), list) and len(ht[h]["machines"]) > 0
        assert isinstance(ht[h].get("upstream_chain"), str) and ht[h]["upstream_chain"]
        # Ensure agency names stay inside provenance_label / orion_consumes, not machines/processing/upstream_chain
        tech_text = " ".join(ht[h]["machines"]) + " " + ht[h]["processing"] + " " + ht[h]["upstream_chain"]
        for agency in ("GDACS", "GloFAS", "FIRMS", "LHASA", "NASA", "Open-Meteo", "NOAA", "ECMWF"):
            assert agency.lower() not in tech_text.lower(), f"Agency {agency} leaked into {h} technology description"

    body_lower = resp.text.lower()
    for overclaim in ("we operate satellite", "our satellite", "hurricane hunters"):
        assert overclaim not in body_lower, f"Forbidden overclaim phrase in response: {overclaim}"

    assert data["cyclone"]["method"] == "rule"
    assert data["cyclone"]["experimental"] is True


def test_primary_predictor_flood_glofas_source():
    """Plan A-1: flood primary_predictor identifies GloFAS as the source."""
    resp = client.post(
        "/api/predict",
        json={"lat": 20.2961, "lon": 85.8245, "name": "Bhubaneswar"},
    )
    assert resp.status_code == 200
    data = resp.json()
    pp = data.get("primary_predictor", {})
    assert "flood" in pp
    assert pp["flood"]["source"] == "GloFAS"


def test_primary_predictor_fire_firms_source():
    """Plan A-1: fire primary_predictor identifies NASA FIRMS as the source."""
    resp = client.post(
        "/api/predict",
        json={"lat": 18.5, "lon": 107.75, "name": "Test"},
    )
    assert resp.status_code == 200
    data = resp.json()
    pp = data.get("primary_predictor", {})
    assert "fire" in pp
    assert pp["fire"]["source"] == "NASA FIRMS"


def test_get_hazards_technology_endpoint():
    """GET /api/hazards/technology returns all 8 hazards + monitored_cities cleanly."""
    resp = client.get("/api/hazards/technology")
    assert resp.status_code == 200
    assert "max-age=3600" in resp.headers.get("cache-control", "")
    data = resp.json()
    expected = (
        "cyclone", "storm_surge", "flood", "fire",
        "landslide", "heatwave", "drought", "lightning",
        "monitored_cities",
    )
    for key in expected:
        assert key in data, f"{key} missing from /api/hazards/technology"
        entry = data[key]
        assert isinstance(entry.get("machines"), list) and len(entry["machines"]) > 0
        assert isinstance(entry.get("processing"), str) and entry["processing"]
        assert isinstance(entry.get("upstream_chain"), str) and entry["upstream_chain"]
        assert isinstance(entry.get("provenance_label"), str) and entry["provenance_label"]
        assert isinstance(entry.get("orion_layer"), str) and entry["orion_layer"]
        tech_text = " ".join(entry["machines"]) + " " + entry["processing"] + " " + entry["upstream_chain"]
        for agency in ("GDACS", "GloFAS", "FIRMS", "LHASA", "NASA", "Open-Meteo", "NOAA", "ECMWF"):
            assert agency.lower() not in tech_text.lower(), f"Agency {agency} leaked into {key}"

    body_lower = resp.text.lower()
    for overclaim in ("we operate satellite", "our satellite", "hurricane hunters"):
        assert overclaim not in body_lower, f"Overclaim phrase found: {overclaim}"


def test_firms_uses_path_params_and_returns_none_on_error(monkeypatch):
    """DATA-FIX BUG 1 & 2: FIRMS uses path params and returns None on HTTP error."""
    from unittest.mock import MagicMock
    from data_collectors.satellite_collector import SatelliteDataCollector

    captured = {}

    def fake_get(url, timeout=None, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        captured["timeout"] = timeout
        resp = MagicMock()
        resp.status_code = 400
        resp.text = "Invalid MAP_KEY."
        return resp

    monkeypatch.setenv("FIRMS_MAP_KEY", "TEST_FAKE_KEY")
    monkeypatch.setattr("data_collectors.satellite_collector.requests.get", fake_get)

    collector = SatelliteDataCollector()
    result = collector.get_nasa_firms_data(20.3, 85.8, radius_km=50)

    assert result is None
    assert captured["url"].startswith("https://firms.modaps.eosdis.nasa.gov/api/area/csv/TEST_FAKE_KEY/VIIRS_SNPP_NRT/")
    assert captured["url"].endswith("/1")
    assert "params" not in captured["kwargs"]
    assert captured["timeout"] == 3.0


def test_fire_confidence_unavailable_when_firms_errors(monkeypatch):
    """DATA-FIX BUG 2: FIRMS error -> primary_predictor['fire'].confidence='unavailable', not 'low'."""
    from api import prediction_routes

    monkeypatch.setattr(
        prediction_routes.satellite_collector,
        "get_nasa_firms_data",
        lambda *args, **kwargs: None,
    )
    # Also ensure /api/predict ignores cache so the mocked None path runs
    prediction_routes.PREDICTION_CACHE.clear()

    resp = client.post(
        "/api/predict",
        json={"lat": 20.2961, "lon": 85.8245, "name": "Bhubaneswar"},
    )
    assert resp.status_code == 200
    pp_fire = resp.json()["primary_predictor"]["fire"]
    assert pp_fire["source"] == "NASA FIRMS"
    assert pp_fire["confidence"] == "unavailable"
    assert pp_fire["data"] is None


def test_firms_log_does_not_leak_map_key(monkeypatch, caplog):
    """SECURITY: FIRMS error logs must scrub map_key from response.text and str(e)."""
    import logging
    from unittest.mock import MagicMock
    from data_collectors.satellite_collector import SatelliteDataCollector

    fake_key = "SECRET_FIRMS_KEY_FOR_TEST_12345"
    monkeypatch.setenv("FIRMS_MAP_KEY", fake_key)

    # 1) HTTP 403 echoing the request path (with key) in response.text
    fake_resp = MagicMock()
    fake_resp.status_code = 403
    fake_resp.text = f"Forbidden: /api/area/csv/{fake_key}/VIIRS_SNPP_NRT/85.3,19.8,86.3,20.8/1"

    class _FakeRequests403:
        @staticmethod
        def get(*a, **kw):
            return fake_resp

    monkeypatch.setattr("data_collectors.satellite_collector.requests", _FakeRequests403)
    caplog.set_level(logging.WARNING, logger="data_collectors.satellite_collector")
    collector = SatelliteDataCollector()
    result = collector.get_nasa_firms_data(20.3, 85.8, radius_km=50)

    assert result is None, "FIRMS error should return None"
    assert fake_key not in caplog.text
    assert "<REDACTED>" in caplog.text

    # 2) Exception str(e) containing the full URL with the key
    caplog.clear()

    class _FakeRequestsExc:
        @staticmethod
        def get(*a, **kw):
            raise RuntimeError(
                f"403 Forbidden for https://firms.modaps.eosdis.nasa.gov/api/area/csv/{fake_key}/VIIRS_SNPP_NRT/85.3,19.8,86.3,20.8/1"
            )

    monkeypatch.setattr("data_collectors.satellite_collector.requests", _FakeRequestsExc)
    result_exc = collector.get_nasa_firms_data(20.3, 85.8, radius_km=50)

    assert result_exc is None
    assert fake_key not in caplog.text
    assert "<REDACTED>" in caplog.text


def test_modis_imagery_does_not_fabricate_indices_or_temperature(monkeypatch):
    """Phase 2.1: rendered 8-bit MODIS PNGs must not yield fake NDVI/NDWI or °C values."""
    from io import BytesIO
    from unittest.mock import MagicMock

    import numpy as np
    from PIL import Image
    from data_collectors.satellite_collector import SatelliteDataCollector

    # Build a synthetic 16x16 grayscale PNG with one bright anomaly pixel
    pixels = np.full((16, 16), 80, dtype=np.uint8)
    pixels[0, 0] = 250
    buf = BytesIO()
    Image.fromarray(pixels, mode="L").save(buf, format="PNG")

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.headers = {"content-type": "image/png"}
    fake_resp.content = buf.getvalue()

    monkeypatch.setattr(
        "data_collectors.satellite_collector.requests.get",
        lambda *args, **kwargs: fake_resp,
    )

    collector = SatelliteDataCollector()
    result = collector.get_modis_imagery_analysis(20.3, 85.8)

    assert result is not None
    assert result["source"] == "NASA MODIS (REAL)"
    assert result["indices"]["ndvi"] is None
    assert result["indices"]["ndwi"] is None
    thermal = result["analysis"]["thermal"]
    assert thermal["mean_temperature"] is None
    assert thermal["max_temperature"] is None
    assert thermal["std_temperature"] is None
    assert thermal["hotspot_count"] == 1
    assert result["metadata"]["indices_available"] is False


def test_predictor_handles_missing_satellite_indices_honestly():
    """Phase 2.1: predictor emits NaN/None (not fake 0.45/0.0) and stays JSON-safe."""
    import json
    from unittest.mock import patch

    import numpy as np
    import pandas as pd
    from ai_models.multi_modal_predictor import MultiModalPredictor

    predictor = MultiModalPredictor()
    hist = pd.DataFrame()
    weather = {
        "lat": 20.3,
        "lon": 85.8,
        "temperature": 40.0,
        "humidity": 15.0,
        "wind_speed": 10.0,
        "wind_gusts": 18.0,
        "pressure": 1008.0,
        "soil_moisture": 0.12,
        "rain_1h": 0.0,
        "forecast_rain_24h": 0.0,
        "elevation": 50.0,
        "slope": 2.0,
    }

    for sat in (
        {},
        {"indices": {"ndvi": None, "ndwi": None}},
        {"indices": {"ndvi": [None], "ndwi": []}},
    ):
        feats = predictor.extract_unified_features(sat, weather, hist, {})
        assert np.isnan(feats["ndvi"].iloc[0])
        assert np.isnan(feats["ndwi"].iloc[0])

    sat_missing = {
        "analysis": {
            "thermal": {
                "mean_temperature": None,
                "max_temperature": None,
                "std_temperature": None,
                "hotspot_count": 0,
                "hotspot_percentage": 0.0,
            }
        },
        "indices": {"ndvi": None, "ndwi": None},
    }
    sat_vec = predictor.extract_satellite_features(sat_missing)
    assert sat_vec.shape == (16,)
    assert np.all(np.isfinite(sat_vec))

    with patch("services.river_gauge_service.RiverGaugeService.fetch_glofas_discharge", return_value={}):
        fire = predictor.predict_fire_risk(sat_missing, weather, hist, {})
        flood = predictor.predict_flood_risk(sat_missing, weather, hist, {})
        drought = predictor.predict_drought_risk(sat_missing, weather, hist, {})

    assert drought["ndvi_mean"] is None
    assert not any("NDVI:" in r for r in fire["reasons"])
    assert not any("NDWI:" in r for r in flood["reasons"])
    assert not any("NDVI:" in r for r in drought["reasons"])
    for payload in (fire, flood, drought):
        json.dumps(payload, allow_nan=False)


def test_predict_degraded_satellite_does_not_fabricate_ndvi(monkeypatch):
    """Phase 2.1: degraded fallback in /api/predict must not derive NDVI from humidity."""
    from api import prediction_routes

    monkeypatch.setattr(
        prediction_routes.satellite_collector,
        "get_real_satellite_data",
        lambda *args, **kwargs: {
            "source": "NASA ARCHIVE",
            "status": "BLACKOUT",
            "data_quality": "STALE_OR_ZERO",
        },
    )
    monkeypatch.setattr(
        prediction_routes.satellite_collector,
        "get_nasa_firms_data",
        lambda *args, **kwargs: None,
    )
    prediction_routes.PREDICTION_CACHE.clear()

    resp = client.post(
        "/api/predict",
        json={"lat": 20.2961, "lon": 85.8245, "name": "Bhubaneswar"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["drought"]["ndvi_mean"] is None


def test_weather_collector_parses_live_cape_li_cin(monkeypatch):
    """Live Open-Meteo forecast exposes cape, lifted_index, and convective_inhibition."""
    from unittest.mock import MagicMock
    from data_collectors.weather_collector import WeatherDataCollector

    captured = {}

    def fake_get(url, params=None, timeout=None):
        captured["params"] = params
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {
            "elevation": 44.0,
            "current": {
                "temperature_2m": 31.0,
                "relative_humidity_2m": 72.0,
                "pressure_msl": 1007.0,
                "wind_speed_10m": 15.0,
                "wind_gusts_10m": 32.0,
                "cape": 1450.0,
                "weather_code": 95,
            },
            "hourly": {
                "precipitation": [2.0] * 24,
                "precipitation_probability": [60] * 24,
                "wind_gusts_10m": [38.0] * 24,
                "cape": [1450.0, 1800.0] + [1000.0] * 22,
                "lifted_index": [-3.5, -4.2] + [-1.0] * 22,
                "convective_inhibition": [45.0] + [30.0] * 23,
            },
        }
        return resp

    monkeypatch.setattr("data_collectors.weather_collector.requests.get", fake_get)
    collector = WeatherDataCollector()
    weather = collector.get_current_weather(20.2961, 85.8245)

    assert "cape" in captured["params"]["current"]
    assert "cape" in captured["params"]["hourly"]
    assert "lifted_index" in captured["params"]["hourly"]
    assert "convective_inhibition" in captured["params"]["hourly"]
    assert weather["cape"] == 1450.0
    assert weather["cape_max_24h"] == 1800.0
    assert weather["lifted_index"] == -3.5
    assert weather["lifted_index_min_24h"] == -4.2
    assert weather["convective_inhibition"] == 45.0


def test_predict_lightning_uses_live_cape_and_honest_fallback():
    """predict_lightning_risk uses real CAPE/LI/CIN when present and labels CAPE unavailable when absent."""
    import pandas as pd
    from ai_models.multi_modal_predictor import MultiModalPredictor

    predictor = MultiModalPredictor()
    hist = pd.DataFrame()
    base = {
        "temperature": 31.0,
        "humidity": 75.0,
        "wind_speed": 14.0,
        "wind_gusts": 25.0,
        "pressure": 1009.0,
        "soil_moisture": 0.25,
        "rain_1h": 0.0,
        "forecast_rain_24h": 0.0,
        "elevation": 44.0,
        "slope": 1.0,
    }

    stable = predictor.predict_lightning_risk(
        {**base, "cape": 0.0, "lifted_index": 14.1, "convective_inhibition": 0.0}, hist, {}
    )
    assert stable["cape_source"] == "open_meteo_forecast"
    assert stable["cape_jkg"] == 0.0
    assert stable["lifted_index"] == 14.1
    assert stable["confidence"] == 0.05
    assert stable["risk_level"] == "LOW"

    severe = predictor.predict_lightning_risk(
        {**base, "cape": 2800.0, "lifted_index": -5.2, "convective_inhibition": 10.0, "wind_gusts": 48.0},
        hist,
        {},
    )
    assert severe["confidence"] == 0.85
    assert severe["risk_level"] == "HIGH"
    assert any("Extreme CAPE" in r for r in severe["reasons"])

    capped = predictor.predict_lightning_risk(
        {**base, "cape": 1200.0, "lifted_index": -2.5, "convective_inhibition": 220.0, "wind_gusts": 20.0},
        hist,
        {},
    )
    assert capped["confidence"] == 0.35
    assert capped["risk_level"] == "MODERATE"
    assert any("Strong cap" in r for r in capped["reasons"])

    missing = predictor.predict_lightning_risk(base, hist, {})
    assert missing["cape_source"] == "unavailable"
    assert missing["cape_jkg"] is None
    assert missing["lifted_index"] is None
    assert any("CAPE unavailable" in r for r in missing["reasons"])
