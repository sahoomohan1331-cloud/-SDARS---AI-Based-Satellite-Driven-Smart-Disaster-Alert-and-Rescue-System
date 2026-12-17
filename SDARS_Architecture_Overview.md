# ORION — System Architecture Overview

> Note: Previously documented under the original name SDARS; the platform is now branded **ORION** (some internal configuration, database, and deployment identifiers retain `sdars` for backward compatibility).

## 1. System Topology

```text
+-----------------------------------------------------------------------+
| Frontend Static UI (frontend/)                                        |
| 11 HTML pages | Vanilla JS | Leaflet 1.9.4 | Chart.js | CesiumJS 1.114 |
+-----------------------------------+-----------------------------------+
                                    | HTTP / JSON (/api/*)
                                    v
+-----------------------------------------------------------------------+
| FastAPI Application (backend/api/server.py)                           |
| Routers: prediction_routes | disaster_management_routes | auth_routes |
|          command_routes    | events_routes                            |
+---+---------------------------+-----------------------------------+---+
    |                           |                                   |
    v                           v                                   v
+--------------------+  +------------------------------+  +--------------------+
| Services Layer     |  | AI & Physics Engine          |  | Persistence        |
| (backend/services/)|  | (backend/ai_models/)         |  | (backend/db/)      |
| - exposure_vuln.   |  | - multi_modal_predictor.py   |  | - SQLAlchemy ORM   |
| - terrain_service  |  |   8 rule hazards             |  | - SQLite (10 tbls) |
| - route_optimizer  |  |   (4 ML models retired)      |  |   sdars_database.db|
| - real_shelters    |  |   (0 validated; experimental)|  +--------------------+
| - river_gauge_svc  |  | - physics_predictor.py       |
| - geocoder / email |  |   (ERA5 fallback engine)     |
| - alert_manager    |  +------------------------------+
| - advanced_alerts  |
+---+----------------+
    |
    v
+-----------------------------------------------------------------------+
| External Data & Notification Integrations                             |
| Open-Meteo (Weather/Archive/DEM/GloFAS) | NASA FIRMS | GDACS | EONET   |
| OSM Overpass & Nominatim | OSRM Routing | Gmail SMTP | Cesium Ion     |
+-----------------------------------------------------------------------+
```

## 2. Layer Responsibilities

### Frontend Client (`frontend/`)
- Static multi-page web application (`index.html`, `map.html`, `prediction.html`, `analytics.html`, `zones.html`, `alerts.html`, `navigation.html`, `satellite.html`, `3d-view.html`, `mobile_app.html`, `about.html`).
- `prediction.html` and `analytics.html` display data provenance banners, `EXPERIMENTAL` indicators per hazard, and exposure-override notes returned by `/api/predict`.
- Served on port `5500` alongside backend port `8000` by `start.py`, or mounted directly at `/` by FastAPI via `run.py` / `server.py`.

### FastAPI Backend & Routers (`backend/api/`)
- `server.py` mounts static assets, CORS middleware, `/api/health`, `/api/models/metrics`, `/api/analytics/summary`, routing/shelter/alert/zone routes, and mock satellite placeholder endpoints (`/api/satellite/*` when imagery credentials are unset).
- `prediction_routes.py` executes `POST /api/predict` (gathering telemetry concurrently, invoking ML/rules or fallback, applying exposure/vulnerability adjustment, setting provenance metadata `model_source`, `pre_override_risk_level`, `override_applied`, and logging to SQLite).
- `disaster_management_routes.py`, `auth_routes.py`, `command_routes.py`, and `events_routes.py` handle crowd reports, GloFAS river gauges, resources, blocked roads, OTP authentication, command dispatch, and GDACS/EONET live event feeds.

### Domain Services (`backend/services/`)
- `exposure_vulnerability.py` — combines raw max hazard score with OSM amenity/population vulnerability heuristics to compute `impact_risk_level`.
- `terrain_service.py` — reads elevation/slope from `data/processed/terrain.parquet` and remote DEM lookups without inventing default coastal/mountain slopes offline.
- `route_optimizer.py` & `real_shelters.py` — OSRM evacuation pathfinding and Overpass/cached shelter discovery.
- `river_gauge_service.py` — Open-Meteo GloFAS river discharge monitoring with explicit offline baseline labeling.
- `geocoder.py`, `email_service.py`, `alert_manager.py`, `advanced_alert_system.py` — geocoding and Gmail SMTP alert delivery.

### Rule Engine & Physics Fallback (`backend/ai_models/`)
- `multi_modal_predictor.py` evaluates all 8 hazards (`fire`, `flood`, `cyclone`, `heatwave`, `drought`, `landslide`, `storm_surge`, `lightning`) with deterministic rules. All 4 historical XGBoost models in `backend/models/` (`real_{cyclone,drought,flood,heatwave}_model.joblib`) are retired from live inference and kept only for provenance (`backend/models/RETIRED.md`).
- Zero hazards are validated against historical disasters: relabeled ML checks failed (`AUDIT.md` Sections `1.a–1.d`) and EM-DAT validation of the rule-based hazards also failed (`AUDIT.md` Section `1.e`). All 8 hazards remain flagged `experimental: true` via `EXPERIMENTAL_HAZARDS`.
- `physics_predictor.py` serves as the fallback evaluator (`model_source: "physics_fallback"`) if `MultiModalPredictor` raises an error.

### Persistence (`backend/db/database.py`)
- SQLAlchemy ORM backed by root `sdars_database.db` (10 tables: `predictions`, `alerts`, `zones`, `users`, `system_settings`, `crowd_reports`, `river_gauges`, `resources`, `historical_disasters`, `road_statuses`), including idempotent schema migration for prediction provenance columns.
