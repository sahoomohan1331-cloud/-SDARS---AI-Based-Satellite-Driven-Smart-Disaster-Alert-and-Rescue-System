# ORION — Orbital Risk & Intelligent Observation Network

ORION is a multi-hazard disaster monitoring and decision-support platform combining live meteorological and satellite feeds (Open-Meteo incl. live CAPE/LI/CIN & FAO-56 SPEI-1/SPEI-3, NASA FIRMS, GDACS, NASA EONET, NDMA SACHET CAP v1.2, NASA LHASA v2, OSM Overpass, OSRM, Open-Meteo GloFAS), deterministic rule-based hazard scoring (all marked experimental; own historical XGBoost models retired), and an exposure/vulnerability risk overlay. The backend exposes a FastAPI REST API serving hazard evaluations, geofenced alert dispatch, evacuation routing, and emergency shelter lookup across an 11-page web interface.

## Current status

- All 8 hazards (`flood`, `heatwave`, `cyclone`, `drought`, `fire`, `landslide`, `storm_surge`, `lightning`) are evaluated with deterministic rules and marked `experimental: true` in both `/api/predict` and `/api/models/metrics`.
- **Zero hazards are validated:** all 4 ML models (`cyclone`, `flood`, `heatwave`, `drought`) were retired from live inference after failing independent relabeling checks (`AUDIT.md` Sections `1.a–1.d`, `backend/models/RETIRED.md`), and historical EM-DAT validation of the rule-based hazards (`fire`, `landslide`, `storm_surge`) also failed (`AUDIT.md` Section `1.e`; `lightning` untested).
- Rule status and retired ML post-mortem metrics live in [`reports/real_metrics.json`](reports/real_metrics.json) and are surfaced alongside provenance banners on the prediction and analytics views.
- Exposure and vulnerability weighting in [`backend/services/exposure_vulnerability.py`](backend/services/exposure_vulnerability.py) may adjust the final `overall_risk_level`; `/api/predict` returns `pre_override_risk_level`, `override_applied`, `model_source`, and `raw_hazard_confidence`.
- Grounded system audit findings and known gaps are documented in [`AUDIT.md`](AUDIT.md) and [`BLOCKERS.md`](BLOCKERS.md).

## Prediction architecture

ORION predicts all 8 disasters via two layers:

- **Validated feed predictions (primary)** — 4 hazards use authoritative external forecasts integrated as the headline prediction: cyclone and storm surge via GDACS, flood via GloFAS, fire via NASA FIRMS. In addition, **landslide** surfaces **NASA LHASA v2 (XGBoost NRT)** when synced locally (`method="external_ml"` when overriding the local rule; note this is NASA's external validated model, not ORION's retired own-ML models). All 5 are surfaced in `/api/predict` under `primary_predictor` (source, confidence, data).
- **Additional validated external signals** — **NDMA SACHET CAP v1.2** official India alerts (`GET /api/alerts/official`, `30/min`, attached as `official_alerts` on `/api/predict`), **FAO-56 Penman-Monteith SPEI-1/SPEI-3** drought index (`GET /api/drought/spei`, `20/min`, 5-year Open-Meteo Archive baseline + bounded LRU cache), and **live Open-Meteo CAPE / `lifted_index` / `convective_inhibition`** for lightning.
- **Rule-based local checks (supporting)** — all 8 hazards have deterministic rule scores that confirm external signals locally or provide a fallback when feeds are unavailable. Marked `experimental: true` (see [`AUDIT.md`](AUDIT.md) Sections `1.a–1.e`).

> **LHASA sync note:** NASA LHASA v2 requires a one-time sync via `python backend/data_pipeline/fetch_lhasa.py` (downloads NASA NCCS `.nc4` with no API key; optional `netCDF4` package). Without it, `/api/landslide/lhasa` returns `status='not_synced'` and `primary_predictor['landslide']` reports `confidence='unavailable'`, `data=null`.

When a feed is unavailable, `primary_predictor.<hazard>.confidence` is `"unavailable"` — the rule score becomes the sole signal.

See [`AUDIT.md`](AUDIT.md) Section 2 for the full "prediction via integration" architecture.

## Stack

- **Backend:** FastAPI 0.141.1, Uvicorn 0.51.0, SQLAlchemy 2.0.54, SQLite (WAL) / PostgreSQL via `DATABASE_URL` + Alembic migrations ([`backend/db/database.py`](backend/db/database.py))
- **Rules & Retired Models:** Rule-based hazard scoring across all 8 hazards (`multi_modal_predictor.py`, fallback in `physics_predictor.py` — all experimental and unvalidated); retired provenance `.joblib` artifacts stored in `backend/models/` (see `backend/models/RETIRED.md`)
- **Frontend:** Vanilla HTML/CSS/JS (11 pages), Leaflet 1.9.4, Leaflet Draw 1.0.4, Chart.js 4.4.0, CesiumJS 1.114
- **External data:** Open-Meteo (weather, archive, DEM, GloFAS), NASA FIRMS, GDACS, NASA EONET, NDMA SACHET CAP (official India alerts), Open-Meteo SPEI-1/SPEI-3 drought index (FAO-56), NASA LHASA v2 (XGBoost NRT landslide), live CAPE/LI/CIN in Open-Meteo forecast, OSM Overpass & Nominatim, OSRM, Gmail SMTP

## Run locally

Install pinned runtime dependencies from the repository root:

```bash
pip install -r requirements.txt
```

Start the frontend static server (`http://127.0.0.1:5500`) and FastAPI backend (`http://127.0.0.1:8000`) together:

```bash
python start.py
```

Or run the single-process combined server (serving both API and `frontend/` static files on port `8000`, or `PORT` from env):

```bash
python run.py
```

Interactive OpenAPI documentation is served at `http://127.0.0.1:8000/docs`.

### Database & retention

- **Local default:** SQLite at `sdars_database.db` (repository root) with `PRAGMA journal_mode=WAL` enabled automatically.
- **PostgreSQL / Neon:** set `DATABASE_URL=postgresql://...` (pooled, with `?sslmode=require` for Neon) and optional `DATABASE_URL_UNPOOLED=postgresql://...` (direct endpoint used for Alembic DDL migrations; `pool_recycle=300` handles Neon idle suspend) in `backend/.env` or the runtime environment. Legacy `postgres://` URLs are normalized to `postgresql://`. Never commit or print the connection URL.
- **Migrations:** `init_db()` runs Alembic `upgrade head` (`alembic.ini`, `backend/db/migrations/versions/0001_baseline.py`) on startup, logging only the dialect (`sqlite` / `postgresql`). Manual run from repo root: `alembic upgrade head`.
- **Retention:** `RETENTION_DAYS` (default `90`) controls `prune_old_predictions()`, invoked safely inside server startup `lifespan` (never at module import time). Linked `alerts` rows are kept with `prediction_id = NULL`.

## Tests

Install development tools (`pytest==7.4.3`) from [`requirements-dev.txt`](requirements-dev.txt) and run the test suite from the repository root:

```bash
python -m pytest tests backend/tests -v
```

Runs the automated test suite across `tests/` and `backend/tests/`.

## Local alert testing (MailHog)

To capture outbound alert emails locally without emailing real recipients:

1. Start MailHog:

```bash
docker compose up -d mailhog
```

2. Point local SMTP settings in `backend/.env` at MailHog temporarily:

```env
SMTP_SERVER=127.0.0.1
SMTP_PORT=1025
```

3. Restart `python start.py`, sign in with an email listed in `ADMIN_EMAILS`, and trigger `POST /api/alerts/test` (or use the Alerts page test control — note that `POST /api/alerts/test` is admin-only).
4. Inspect captured messages at `http://localhost:8025` (or run `MAILHOG_ENABLED=true python -m pytest tests/test_alert_delivery.py -v`).
5. Restore your production `SMTP_SERVER` / `SMTP_PORT` values when finished.

> **TLS/AUTH behavior:** When `SMTP_SERVER` is `127.0.0.1` or `localhost`, both `EmailService._send_email()` and `AdvancedAlertSystem._send_email_notification()` automatically skip `starttls()` and `login()` so stock plaintext `mailhog/mailhog` on `:1025` works out of the box. Production SMTP hosts still enforce `starttls()` and `login()`.

### Real SMTP round-trip verification (opt-in)

To verify actual inbox delivery using credentials configured in `backend/.env`:

```bash
REAL_SMTP_E2E=true TEST_EMAIL_INBOX=your_controlled_inbox@example.com python -m pytest tests/test_alert_real_smtp.py -v
```

Confirm manually that the alert email arrives in `TEST_EMAIL_INBOX` with the expected subject, severity, location, and message body. Never point `TEST_EMAIL_INBOX` at real external recipients.

## Architecture and documentation

- Architecture overview: [`SDARS_Architecture_Overview.md`](SDARS_Architecture_Overview.md)
- Backend modules and API reference: [`backend/README.md`](backend/README.md)
- Frontend pages and client scripts: [`frontend/README.md`](frontend/README.md)
- Training and terrain datasets: [`data/DATASETS.md`](data/DATASETS.md) and [`data/README.md`](data/README.md)

## Deployment, observability & API versioning

- **Render (`render.yaml`):** configure `JWT_SECRET`, `ADMIN_EMAILS`, `CORS_ORIGINS`, `DATABASE_URL` (managed PostgreSQL such as Neon with `?sslmode=require` — Render free-tier local disk is ephemeral), and optional `SENTRY_DSN`. `RETENTION_DAYS` defaults to `"90"` and `DEMO_MODE` defaults to `"false"` (returns HTTP `501` on `/api/satellite/*` and `/api/vehicles/live`).
- **Health checks:** `/api/health` (liveness) and `/api/ready` (DB readiness).
- **Observability:** every HTTP response includes an `X-Request-ID` header (sanitized caller value or minted UUID) and emits a single-line JSON access log on `orion.access` containing `request_id`, `method`, `path` (no query string), `status_code`, and `duration_ms` — never headers, bodies, or secrets. Optional Sentry tracking activates only when both `SENTRY_DSN` and the optional `sentry-sdk` package are present (`send_default_pii=False`).
- **Resilience:** `backend/services/circuit_breaker.py` opens per-service breakers after 2 consecutive failures (`120s`–`180s` cooldown) for `overpass_api`, `nominatim`, and `open_meteo_archive`; SPEI adds a 300s negative cache on upstream failures while preserving stale positive payloads.
- **CI security checks:** GitHub Actions runs a `security` job alongside `test` (`pip-audit` runtime dependency audit + `gitleaks` secret scan, report-only).
- **API versioning policy:** `/api/*` is the stable contract consumed by the 11-page web frontend; any future breaking API changes will be introduced under `/api/v2/*` rather than breaking `/api/*` in place.

## Environment variables

Every environment variable referenced in code is documented in [`.env.example`](.env.example). Copy `.env.example` to `.env` before configuring SMTP alerts, NASA FIRMS keys, or Cesium Ion tokens.

## License

MIT License.
