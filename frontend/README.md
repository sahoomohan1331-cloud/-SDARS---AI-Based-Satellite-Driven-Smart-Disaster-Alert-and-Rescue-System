# ORION Web Frontend (`frontend/`)

Multi-page vanilla HTML, CSS, and JavaScript web interface for ORION (`http://127.0.0.1:5500` via `start.py`, or served directly from `/` by FastAPI via `run.py`).

## Pages

- `index.html` — landing dashboard and system overview
- `map.html` — interactive Leaflet tactical hazard map, live disaster feeds, and shelter/road overlays
- `prediction.html` — targeted 8-hazard risk scan (`/api/predict`), data provenance banner, `EXPERIMENTAL` card badges, and exposure-override notes
- `analytics.html` — SQLite prediction analytics, model holdout metrics (`/api/models/metrics`), and data provenance banner
- `zones.html` — custom monitored geofence polygon/circle management (`leaflet-draw`)
- `alerts.html` — active alerts, alert history, and notification status
- `navigation.html` — OSRM evacuation routing with hazard avoidance
- `satellite.html` — satellite layer viewer and mock/demo vegetation & thermal inspection panels
- `3d-view.html` — CesiumJS 3D globe visualization (`CESIUM_ION_TOKEN` injected at runtime by `start.py` / `server.py`)
- `mobile_app.html` — mobile-viewport tactical dashboard
- `about.html` — project methodology and data source notes

## Assets & Stack

- **Stylesheets (`frontend/css/`):** `main.css`, `dashboard.css`, `map.css`, `prediction.css`, `analytics.css`, `zones.css`, `alerts-page.css`, `navigation.css`, `satellite.css`, `about.css`, `mobile.css`
- **Scripts (`frontend/js/`):** `main.js`, `nav.js`, `dashboard.js`, `map.js`, `prediction.js`, `analytics.js`, `zones.js`, `alert-system.js`, `alerts-page.js`, `navigation.js`, `satellite.js`, `location-search.js`, `auth.js`, `lucide.min.js`
- **Libraries (loaded via CDN / local vendor):**
  - Leaflet `1.9.4` and Leaflet Draw `1.0.4`
  - Chart.js (`4.4.0` on `satellite.html`)
  - CesiumJS `1.114` (`3d-view.html`)
  - Lucide SVG icons (`js/lucide.min.js`)

## Running Locally

From the repository root, start both the static frontend server (`:5500`) and FastAPI backend (`:8000`):

```bash
python start.py
```

For single-process hosting (matching `render.yaml`), run:

```bash
python run.py
```

FastAPI mounts `frontend/` directly at `/` on port `8000` (or `PORT` from environment variables). Opening HTML files directly from disk via `file://` is not recommended because API calls target `/api/*` and Cesium token injection requires `start.py` or `server.py`.
