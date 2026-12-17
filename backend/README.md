# ORION Backend (`backend/`)

FastAPI backend providing multi-hazard prediction, provenance reporting, live telemetry ingestion, geofenced alerting, evacuation routing, crowd reporting, and SQLite persistence.

## Directory Layout

- `api/`
  - `server.py` — FastAPI application setup, CORS middleware, `/api/health`, `/api/status`, `/api/models/metrics`, `/api/analytics/summary`, weather/search/routing/shelter/alert/zone endpoints, satellite demo placeholder endpoints, and static `frontend/` mount
  - `prediction_routes.py` — `POST /api/predict` (parallel telemetry fetch, `MultiModalPredictor` inference with `PhysicsRulePredictor` fallback, NASA FIRMS override, exposure/vulnerability override tracking, provenance fields, caching) and `GET /api/predictions/history`
  - `disaster_management_routes.py` — crowd reports (`/api/crowd/*`), GloFAS/baseline river gauges (`/api/gauges*`), emergency resources (`/api/resources*`), road statuses (`/api/roads/*`), live vehicle feed (`/api/vehicles/live`), historical disasters (`/api/disasters/historical`)
  - `auth_routes.py` — email OTP login/verification and zone subscription endpoints (`/api/auth/*`)
  - `command_routes.py` — command dispatch and impact assessment routes (`/api/command/*`)
  - `events_routes.py` — live global disaster event feed (`/api/live-disasters` via GDACS / NASA EONET)
- `ai_models/`
  - `multi_modal_predictor.py` — loads the 4 `real_*_model.joblib` XGBoost models (`flood`, `cyclone`, `drought`, `heatwave`), computes rule-based hazards (`fire`, `landslide`, `storm_surge`, `lightning`), and marks all 8 hazards `experimental: true` via `EXPERIMENTAL_HAZARDS`
  - `causal_features.py` — builds the 19-feature causal matrix (`<= t`) used by ML inference
  - `physics_predictor.py` — `PhysicsRulePredictor` fallback over ERA5 observations if ML inference fails
  - `generate_labels.py` & `train_real_models.py` — ERA5 threshold-proxy labeling and temporal split training pipeline writing to `reports/real_metrics.json`
- `services/`
  - `exposure_vulnerability.py`, `terrain_service.py`, `route_optimizer.py`, `real_shelters.py`, `river_gauge_service.py`, `geocoder.py`, `email_service.py`, `alert_manager.py`, `advanced_alert_system.py`, `realtime_monitor.py`, `satellite_visualization.py`
- `data_collectors/`
  - `weather_collector.py` (Open-Meteo + OpenWeather fallback), `satellite_collector.py` (NASA FIRMS / EONET)
- `data_pipeline/`
  - `build_hybrid_dataset.py`, `fetch_history.py`, `fetch_terrain.py`
- `db/`
  - `database.py` — SQLAlchemy ORM models, engine anchored to root `sdars_database.db`, and idempotent SQLite migration helper (`_migrate_predictions_table`)
- `models/`
  - `real_cyclone_model.joblib`, `real_drought_model.joblib`, `real_flood_model.joblib`, `real_heatwave_model.joblib`
- `config.py` — monitored locations, alert thresholds, API host/port settings

## Key API Endpoints

### Predictions & Model Metrics
- `GET /api/health` and `GET /api/status` — service health checks
- `POST /api/predict` — evaluates 8 hazards for `{lat, lon, name}`; returns hazard objects (`risk_level`, `confidence`, `method`, `experimental`), `model_source` (`standard_ml_and_rules` or `physics_fallback`), `pre_override_risk_level`, `override_applied`, and `raw_hazard_confidence`
- `GET /api/predictions/history` — recent stored records from SQLite
- `GET /api/models/metrics` — serves temporal holdout metrics from `reports/real_metrics.json` with `experimental: true` enforced from `EXPERIMENTAL_HAZARDS`
- `GET /api/analytics/summary` — prediction counts and threat tallies queried from SQLite

### Routing, Alerts, Zones & Telemetry
- `POST /api/routes/find`, `POST /api/routes/analyze`, `POST /api/evacuation/plan`, `GET /api/route/hazards`, `GET /api/shelters/nearby`
- `POST /api/zones/create`, `GET /api/zones`, `DELETE /api/zones/{zone_id}`
- `POST /api/alerts/create`, `GET /api/alerts/active`, `GET /api/alerts/history`, `POST /api/alerts/acknowledge`, `POST /api/alerts/test`
- `POST /api/crowd/report`, `GET /api/crowd/reports`, `POST /api/crowd/verify/{report_id}`
- `GET /api/gauges`, `GET /api/resources`, `POST /api/resources/allocate`, `GET /api/roads/status`, `POST /api/roads/report_block`, `GET /api/live-disasters`
- `POST /api/auth/login`, `POST /api/auth/verify`, `POST /api/auth/subscribe`
- `POST /api/satellite/{imagery,ndvi,thermal,timeseries,compare}` & `GET /api/satellite/layers` — mock/demo placeholders when imagery provider credentials are unset

## SQLite Database Schema (`backend/db/database.py`)

`init_db()` creates 10 tables in `sdars_database.db`:
`predictions`, `alerts`, `zones`, `users`, `system_settings`, `crowd_reports`, `river_gauges`, `resources`, `historical_disasters`, `road_statuses`.

`_migrate_predictions_table()` ensures the provenance columns (`pre_override_risk_level`, `override_applied`, `model_source`, `raw_hazard_confidence`) exist on pre-existing `predictions` tables.

## Running & Testing

Install dependencies from the repository root (`pip install -r requirements.txt`), then start the backend either from root (`python run.py` or `python start.py`) or from `backend/`:

```bash
cd backend
python api/server.py
```

Run the test suite from the repository root:

```bash
python -m pytest tests backend/tests -v
```
