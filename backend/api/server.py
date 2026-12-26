"""
FastAPI REST API Server - RELOAD BUMP
Provides endpoints for the frontend to access AI predictions
"""
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, BackgroundTasks, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from slowapi.errors import RateLimitExceeded
from pydantic import BaseModel
from typing import List, Dict, Optional
from datetime import datetime
import sys
import os
import json
import asyncio
import time
import pandas as pd
from sqlalchemy import func, text
from sqlalchemy.orm import Session


# Add parent directory to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Ensure UTF-8 console output on Windows
try:
    if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

from data_collectors.weather_collector import WeatherDataCollector
from data_collectors.satellite_collector import SatelliteDataCollector
from ai_models.multi_modal_predictor import MultiModalPredictor, EXPERIMENTAL_HAZARDS
from ai_models.physics_predictor import physics_predictor
from db.database import (
    init_db,
    get_db,
    get_retention_days,
    log_audit,
    prune_old_predictions,
    PredictionRecord,
    engine,
)
from services.geocoder import geocode_city, reverse_geocode
from services.real_shelters import real_shelter_finder
from services.route_optimizer import route_optimizer
import config
from api.rate_limit import limiter
from api.auth_deps import maybe_decode_bearer, require_admin, require_operator, safe_actor_id
from api.error_logging import (
    logger,
    _log_and_raise,
    init_optional_sentry,
    log_access_event,
    sanitize_request_id,
)
from api.auth_routes import router as auth_router # New Auth Router
from api.disaster_management_routes import router as dm_router, get_effective_road_statuses
from api.command_routes import router as command_router
from api.prediction_routes import router as prediction_router
from api.events_routes import router as events_router

@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_optional_sentry()
    init_db()
    retention_days = get_retention_days()
    dialect_name = getattr(getattr(engine, "dialect", None), "name", "unknown")
    logger.info(
        "Database initialized (dialect=%s, retention_days=%d)",
        dialect_name,
        retention_days,
    )
    try:
        pruned = prune_old_predictions(retention_days=retention_days)
        if pruned:
            logger.info("Startup retention pruned %d prediction record(s)", pruned)
    except Exception as ret_err:
        logger.warning("Startup retention pruning failed: %s", ret_err)
    print(f"[+] System Startup: Database initialized (dialect={dialect_name}).")
    try:
        from services.gdacs_service import get_cached_gdacs_events
        from services.sachet_service import get_cached_sachet_alerts

        async def _warm_gdacs():
            try:
                await get_cached_gdacs_events(timeout=5.0)
            except Exception as warm_err:
                logger.warning("GDACS pre-warm failed: %s", warm_err)

        async def _warm_sachet():
            try:
                await get_cached_sachet_alerts(scope="odisha", timeout=5.0)
            except Exception as warm_err:
                logger.warning("SACHET pre-warm failed: %s", warm_err)

        asyncio.create_task(_warm_gdacs())
        asyncio.create_task(_warm_sachet())
    except Exception as e:
        logger.warning("External feed pre-warm setup failed: %s", e)
    yield


# Initialize FastAPI
app = FastAPI(
    title="ORION - Orbital Risk & Intelligent Observation Network",
    description="Japan-Inspired Intelligent Multi-Hazard Command & Decision Support System",
    version="2.0.0",
    lifespan=lifespan,
)
app.state.limiter = limiter

@app.exception_handler(RateLimitExceeded)
async def _ratelimit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={"detail": "Rate limit exceeded. Please slow down."},
    )


@app.middleware("http")
async def request_id_and_access_log_middleware(request: Request, call_next):
    request_id = sanitize_request_id(request.headers.get("X-Request-ID"))
    request.state.request_id = request_id
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        log_access_event(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            status_code=status_code,
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )

# Enable CORS for frontend (env-driven allowlist)
_cors_raw = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:5500,http://127.0.0.1:5500",
)
_cors_origins = [o.strip() for o in _cors_raw.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include Routers
app.include_router(auth_router, prefix="/api/auth", tags=["Authentication"]) 
app.include_router(dm_router) 
app.include_router(command_router)
app.include_router(prediction_router)
app.include_router(events_router) 

# Initialize services
weather_collector = WeatherDataCollector()
satellite_collector = SatelliteDataCollector()
predictor = MultiModalPredictor()
physics_engine = physics_predictor

# Pydantic models
class Location(BaseModel):
    name: str
    lat: float
    lon: float

class PredictionRequest(BaseModel):
    lat: Optional[float] = None
    lon: Optional[float] = None
    name: str

class DisasterPrediction(BaseModel):
    risk_level: str
    confidence: float
    reasons: List[str]

class SettingsUpdate(BaseModel):
    smtp_server: Optional[str] = None
    smtp_port: Optional[int] = None
    smtp_user: Optional[str] = None
    smtp_password: Optional[str] = None
    alert_email_to: Optional[str] = None

# ... existing code ...

@app.get("/api/settings")
async def get_settings(
    db: Session = Depends(get_db),
    _user=Depends(require_operator),
):
    """Fetch current system configuration with secrets redacted (operator or admin)."""
    from db.database import SystemSettings
    settings = db.query(SystemSettings).all()
    is_admin = _user.get("role") == "admin"
    out = {}
    for s in settings:
        k = str(s.key)
        k_low = k.lower()
        is_secret = any(tok in k_low for tok in ("password", "secret", "token", "key"))
        if is_secret:
            # Never expose DB values for secrets (smtp_password status is reported from env below)
            if k_low != "smtp_password":
                out[k] = "***"
                out[f"{k}_configured"] = bool(s.value)
        elif k == "alert_email_to" and not is_admin:
            out[k] = "***"
            out[f"{k}_configured"] = bool(s.value)
        else:
            out[k] = s.value
    # Security: smtp_password is env-only and always redacted on read
    out["smtp_password"] = "***"  # noqa: S105 - redaction mask, not a password
    out["smtp_password_configured"] = bool(os.getenv("SMTP_PASSWORD"))
    return out

@app.post("/api/settings/update")
async def update_settings(
    request: SettingsUpdate,
    http_request: Request,
    db: Session = Depends(get_db),
    _user=Depends(require_admin),
):
    """Update system configuration dynamically (admin only; smtp_password is env-only)."""
    from db.database import SystemSettings
    
    update_data = request.model_dump(exclude_unset=True)
    # Refuse storing SMTP credentials in plaintext inside system_settings
    if update_data.get("smtp_password"):
        log_audit(
            db,
            _user,
            "settings.update.rejected",
            target_type="settings",
            details={"keys_attempted": sorted(update_data.keys()), "reason": "smtp_password_env_only"},
            status="denied",
            request=http_request,
        )
        raise HTTPException(
            status_code=400,
            detail="smtp_password must be configured via the SMTP_PASSWORD environment variable and cannot be stored in the database.",
        )
    update_data.pop("smtp_password", None)

    for key, value in update_data.items():
        setting = db.query(SystemSettings).filter(SystemSettings.key == key).first()
        if setting:
            setting.value = value
        else:
            setting = SystemSettings(key=key, value=value)
            db.add(setting)
    
    db.commit()
    # Refresh the advanced alert system instance
    advanced_alert_system.load_settings_from_db(db)
    # Security: log key names only, never secret values
    log_audit(
        db,
        _user,
        "settings.update",
        target_type="settings",
        details={"keys_updated": list(update_data.keys())},
        request=http_request,
    )
    return {"status": "success", "message": "Settings updated"}

# API Endpoints

@app.get("/")
async def root():
    """Serve frontend index.html if available, otherwise return API status"""
    _root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    index_path = os.path.join(_root, "frontend", "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {
        "message": "ORION API is running",
        "version": "2.0.0",
        "status": "operational",
        "demo_mode": config.is_demo_mode(),
        "timestamp": datetime.now().isoformat()
    }

_CESIUM_PAGES = frozenset({"3d-view.html"})


def _serve_frontend_page(filename: str):
    _root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    filepath = os.path.join(_root, "frontend", filename)
    if os.path.exists(filepath):
        if filename in _CESIUM_PAGES:
            with open(filepath, "r", encoding="utf-8") as f:
                content = f.read()
            cesium_token = os.getenv("CESIUM_ION_TOKEN", "")
            config_script = (
                f'<script>window.SDARS_CONFIG = window.SDARS_CONFIG || {{}}; '
                f'window.SDARS_CONFIG.CESIUM_ION_TOKEN = {json.dumps(cesium_token)};</script>'
            )
            if "<head>" in content:
                content = content.replace("<head>", f"<head>\n    {config_script}", 1)
            else:
                content = f"{config_script}\n{content}"
            return HTMLResponse(content=content)
        return FileResponse(filepath)
    raise HTTPException(status_code=404, detail=f"Page {filename} not found")

@app.get("/mobile_app.html")
@app.get("/mobile")
async def get_mobile_page():
    return _serve_frontend_page("mobile_app.html")

@app.get("/map.html")
@app.get("/map")
async def get_map_page():
    return _serve_frontend_page("map.html")

@app.get("/3d-view.html")
@app.get("/3d-view")
async def get_3d_page():
    return _serve_frontend_page("3d-view.html")

@app.get("/prediction.html")
@app.get("/prediction")
async def get_prediction_page():
    return _serve_frontend_page("prediction.html")

@app.get("/analytics.html")
@app.get("/analytics")
async def get_analytics_page():
    return _serve_frontend_page("analytics.html")

@app.get("/zones.html")
@app.get("/zones")
async def get_zones_page():
    return _serve_frontend_page("zones.html")

@app.get("/alerts.html")
@app.get("/alerts")
async def get_alerts_page():
    return _serve_frontend_page("alerts.html")

@app.get("/about.html")
@app.get("/about")
async def get_about_page():
    return _serve_frontend_page("about.html")

@app.get("/navigation.html")
@app.get("/navigation")
async def get_navigation_page():
    return _serve_frontend_page("navigation.html")

@app.get("/api")
@app.get("/api/status")
async def api_status():
    """API status endpoint"""
    return {
        "message": "ORION API is running",
        "version": "2.0.0",
        "status": "operational",
        "demo_mode": config.is_demo_mode(),
        "timestamp": datetime.now().isoformat()
    }

@app.get("/api/health")
async def health_check():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "services": {
            "weather_api": bool(config.OPENWEATHER_API_KEY),
            "satellite_api": bool(config.NASA_API_KEY),
            "ai_models": True,
        },
        "timestamp": datetime.now().isoformat()
    }


@app.get("/api/ready")
async def readiness_check():
    """
    Readiness probe: verifies dependencies are usable.
    Returns 200 with per-check breakdown when healthy,
    503 with the same breakdown when any check fails.
    """
    checks = {}
    all_ok = True

    # 1) Database — run SELECT 1
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["db"] = True
    except Exception as e:
        logger.warning("ready check db failed: %s", e)
        checks["db"] = False
        all_ok = False

    # 2) Model files present and non-empty
    model_dir = config.MODELS_DIR
    expected_models = [
        "real_flood_model.joblib",
        "real_heatwave_model.joblib",
        "real_cyclone_model.joblib",
        "real_drought_model.joblib",
    ]
    missing = [
        name for name in expected_models
        if not os.path.exists(os.path.join(model_dir, name))
        or os.path.getsize(os.path.join(model_dir, name)) == 0
    ]
    checks["models"] = len(missing) == 0
    if missing:
        logger.warning("ready check models missing or empty: %s", missing)
        all_ok = False

    # 3) Required env vars
    required_env = ["JWT_SECRET"]
    missing_env = [name for name in required_env if not os.getenv(name)]
    checks["env"] = len(missing_env) == 0
    if missing_env:
        logger.warning("ready check env missing: %s", missing_env)
        all_ok = False

    status_code = 200 if all_ok else 503
    return JSONResponse(
        status_code=status_code,
        content={
            "status": "ready" if all_ok else "degraded",
            "checks": checks,
        },
    )

_cached_ip_location = None

@app.get("/api/geolocation/detect")
async def detect_client_geolocation():
    """Detect regional geolocation based on client or public IP network"""
    global _cached_ip_location
    if _cached_ip_location:
        return _cached_ip_location

    try:
        import urllib.request
        import json
        req = urllib.request.Request(
            "https://ipinfo.io/json",
            headers={"User-Agent": "SDARS/2.0"}
        )
        with urllib.request.urlopen(req, timeout=3.5) as resp:  # noqa: S310 - fixed https://ipinfo.io URL
            data = json.loads(resp.read().decode())
            loc_str = data.get("loc", "").split(",")
            if len(loc_str) == 2:
                _cached_ip_location = {
                    "latitude": float(loc_str[0]),
                    "longitude": float(loc_str[1]),
                    "city": data.get("city", "Bhubaneswar"),
                    "region": data.get("region", "Odisha"),
                    "country": data.get("country", "IN"),
                    "source": "ip_network"
                }
                return _cached_ip_location
    except Exception as e:
        logger.warning(f"IP Geolocation error: {e}")

    return {
        "latitude": 20.2961,
        "longitude": 85.8245,
        "city": "Bhubaneswar",
        "region": "Odisha",
        "country": "IN",
        "source": "default_fallback"
    }

@app.get("/api/geolocation/reverse")
async def reverse_geocode_endpoint(lat: float, lon: float):
    """Reverse geocode coordinates to a clean human-readable city/location name"""
    try:
        name = reverse_geocode(lat, lon)
        if name:
            return {"name": name, "latitude": lat, "longitude": lon}
    except Exception as e:
        logger.warning(f"Reverse geocode error: {e}")
    return {"name": f"{lat:.4f}, {lon:.4f}", "latitude": lat, "longitude": lon}

def _get_lite_risk(lat: float, lon: float) -> Dict:
    """
    EXTREMELY FAST risk check for autocomplete suggestions.
    Checks against active alert zones without hitting external APIs.
    """
    active_alerts = advanced_alert_system.get_active_alerts()
    
    # Simple proximity check (if within ~25km / 0.2 degrees)
    for alert in active_alerts:
        a_loc = alert.get('location', {})
        if a_loc.get('lat') and a_loc.get('lon'):
            dist = ((lat - a_loc['lat'])**2 + (lon - a_loc['lon'])**2)**0.5
            if dist < 0.2:
                return {
                    "level": alert['severity'],
                    "threat": alert['disaster_type'].upper()
                }
    
    return {"level": "NORMAL", "threat": "SAFE"}

@app.get("/api/locations")
async def get_monitored_locations():
    """Get list of monitored locations"""
    return {
        "locations": config.MONITORED_LOCATIONS,
        "count": len(config.MONITORED_LOCATIONS)
    }

# In-memory cache for predictions (Simple optimization for demo)
PREDICTION_CACHE = {}
CACHE_DURATION_MINUTES = 15

@app.get("/api/models/metrics")
async def get_model_metrics():
    """Serve verified temporal holdout evaluation metrics directly from reports/real_metrics.json."""
    _root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    metrics_path = os.path.join(_root, "reports", "real_metrics.json")
    if not os.path.exists(metrics_path):
        raise HTTPException(status_code=404, detail="Verified metrics report not generated yet")
    with open(metrics_path, "r", encoding="utf-8") as f:
        metrics = json.load(f)
    for hazard, meta in metrics.get("hazards", {}).items():
        if isinstance(meta, dict):
            meta["experimental"] = hazard in EXPERIMENTAL_HAZARDS
    return metrics


ANALYTICS_SUMMARY_CACHE: Dict[str, object] = {"ts": 0.0, "data": None}
ANALYTICS_SUMMARY_TTL_SECONDS = 15


@app.get("/api/analytics/summary")
def get_analytics_summary(db: Session = Depends(get_db)):
    """Fetch genuine prediction counts and hazard distribution (threadpool + 15s TTL cache)."""
    now_ts = time.time()
    cached = ANALYTICS_SUMMARY_CACHE.get("data")
    if cached is not None and (now_ts - float(ANALYTICS_SUMMARY_CACHE["ts"])) < ANALYTICS_SUMMARY_TTL_SECONDS:
        return cached

    total_predictions = db.query(func.count(PredictionRecord.id)).scalar() or 0
    elevated_risks = (
        db.query(func.count(PredictionRecord.id))
        .filter(PredictionRecord.overall_risk.in_(["HIGH", "CRITICAL"]))
        .scalar()
        or 0
    )

    active_monitored = len(config.MONITORED_LOCATIONS)

    # Single GROUP BY instead of 8 separate COUNT queries
    threat_rows = (
        db.query(PredictionRecord.primary_threat, func.count(PredictionRecord.id))
        .group_by(PredictionRecord.primary_threat)
        .all()
    )
    threat_counts = {threat: count for threat, count in threat_rows if threat}

    recent_records = db.query(PredictionRecord).order_by(PredictionRecord.timestamp.desc()).limit(10).all()

    payload = {
        "status": "success",
        "total_count": active_monitored,
        "monitored_locations": active_monitored,
        "total_predictions": total_predictions,
        "high_risk_count": elevated_risks,
        "fire_alerts": threat_counts.get("fire", 0),
        "flood_alerts": threat_counts.get("flood", 0),
        "cyclone_alerts": threat_counts.get("cyclone", 0),
        "heatwave_alerts": threat_counts.get("heatwave", 0),
        "landslide_alerts": threat_counts.get("landslide", 0),
        "drought_alerts": threat_counts.get("drought", 0),
        "storm_surge_alerts": threat_counts.get("storm_surge", 0),
        "lightning_alerts": threat_counts.get("lightning", 0),
        "recent_activity": [
            {
                "timestamp": r.timestamp.strftime("%Y-%m-%d %H:%M"),
                "location": r.location_name,
                "event": f"{(r.primary_threat or 'multi').capitalize()} Analysis",
                "risk": r.overall_risk,
                "confidence": f"{int((r.risk_scores or {}).get(r.primary_threat, 0) * 100)}%"
            } for r in recent_records
        ]
    }
    ANALYTICS_SUMMARY_CACHE["ts"] = now_ts
    ANALYTICS_SUMMARY_CACHE["data"] = payload
    return payload


@app.get("/api/weather/{lat}/{lon}")
async def get_weather(lat: float, lon: float):
    """Get current weather for a location"""
    weather = weather_collector.get_current_weather(lat, lon)
    if not weather:
        raise HTTPException(status_code=503, detail="Failed to fetch weather data")
    return weather

@app.get("/api/fires/{lat}/{lon}")
async def get_fire_hotspots(lat: float, lon: float, radius: int = 50):
    """Get active fire hotspots from NASA FIRMS"""
    fires = satellite_collector.get_nasa_firms_data(lat, lon, radius_km=radius)
    if fires is None:
        return {
            "hotspots": [],
            "count": 0,
            "status": "unavailable",
            "timestamp": datetime.now().isoformat()
        }
    return {
        "hotspots": fires,
        "count": len(fires),
        "timestamp": datetime.now().isoformat()
    }

@app.get("/api/forecast/{lat}/{lon}")
async def get_forecast(lat: float, lon: float, days: int = 5):
    """Get weather forecast"""
    forecast = weather_collector.get_forecast_data(lat, lon, days=days)
    return {
        "forecast": forecast,
        "count": len(forecast),
        "days": days
    }

@app.post("/api/monitor/start")
async def start_monitoring(
    http_request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    _user=Depends(require_admin),
):
    """Start background monitoring (admin only)."""
    # This would start the real-time monitor in background
    log_audit(db, _user, "monitor.start", target_type="monitor", request=http_request)
    return {
        "message": "Monitoring started",
        "status": "running",
        "interval": "30 minutes"
    }

@app.get("/api/search/{query}")
async def search_location(query: str):
    """Search for a location by name using multi-tier geocoder (Gazetteer → Open-Meteo → Nominatim)"""
    coords = geocode_city(query)
    if coords:
        return {
            "name": coords.get('display_name', query.title()),
            "lat": coords['lat'],
            "lon": coords['lon'],
            "found": True,
            "source": coords.get('source', 'unknown')
        }
    return {"found": False, "message": "Location not found in registry"}


# In-memory Autocomplete Cache for instant UI responses
AUTOCOMPLETE_CACHE = {}

@app.get("/api/autocomplete/{query}")
@limiter.limit("60/minute")
async def autocomplete_location(request: Request, query: str, limit: int = 5):
    """
    Search for locations with autocomplete suggestions
    Combines local SDARS Gazetteer + OpenStreetMap Nominatim for worldwide coverage
    """
    import requests
    import difflib
    from services.geocoder import SDARS_GAZETTEER
    
    if len(query) < 2:
        return {"suggestions": []}
    
    clean_q = query.lower().strip()
    
    # ⚡ Check memory cache first
    if clean_q in AUTOCOMPLETE_CACHE:
        return AUTOCOMPLETE_CACHE[clean_q]
    
    suggestions = []
    
    # --- TIER 1: Instant Gazetteer Matches (works for Chauliaganj, Patia, Badambadi, Cuttack, BBSR, etc.) ---
    gaz_matches = []
    for key, data in SDARS_GAZETTEER.items():
        if clean_q in key or key.startswith(clean_q):
            gaz_matches.append((key, data))
    
    # Also try fuzzy match if no exact substring
    if not gaz_matches:
        fuzzy = difflib.get_close_matches(clean_q, SDARS_GAZETTEER.keys(), n=limit, cutoff=0.55)
        for f in fuzzy:
            gaz_matches.append((f, SDARS_GAZETTEER[f]))
    
    for _key, data in gaz_matches[:limit]:
        risk_info = _get_lite_risk(data['lat'], data['lon'])
        suggestions.append({
            "name": data['display_name'].split(',')[0],
            "display_name": data['display_name'],
            "lat": data['lat'],
            "lon": data['lon'],
            "country": "India" if "India" in data['display_name'] else "",
            "state": "Odisha" if "Odisha" in data['display_name'] else "",
            "type": "gazetteer",
            "risk_level": risk_info['level'],
            "primary_threat": risk_info['threat']
        })
    
    # --- TIER 2: Fast non-blocking external search only if no local matches found ---
    if not suggestions:
        def fetch_nominatim():
            try:
                response = requests.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={
                        'q': query,
                        'format': 'json',
                        'limit': limit - len(suggestions),
                        'addressdetails': 1
                    },
                    headers={
                        'User-Agent': 'SDARS-DisasterAlertSystem/2.0 (Disaster-Response-Platform)'
                    },
                    timeout=2.0
                )
                if response.status_code == 200:
                    return response.json()
            except Exception as e:
                logger.warning("Autocomplete Nominatim error: %s", e)
            return []

        try:
            results = await asyncio.to_thread(fetch_nominatim)
            seen_coords = {(s['lat'], s['lon']) for s in suggestions}
            
            for result in results:
                rlat = float(result['lat'])
                rlon = float(result['lon'])
                # Skip duplicates from gazetteer
                if any(abs(rlat - sc[0]) < 0.01 and abs(rlon - sc[1]) < 0.01 for sc in seen_coords):
                    continue
                
                address = result.get('address', {})
                name = (
                    address.get('city') or 
                    address.get('town') or 
                    address.get('village') or 
                    address.get('municipality') or
                    address.get('county') or
                    result.get('name', query)
                )
                country = address.get('country', '')
                state = address.get('state', '')
                risk_info = _get_lite_risk(rlat, rlon)
                
                suggestions.append({
                    "name": name,
                    "display_name": result.get('display_name', ''),
                    "lat": rlat,
                    "lon": rlon,
                    "country": country,
                    "state": state,
                    "type": result.get('type', 'place'),
                    "risk_level": risk_info['level'],
                    "primary_threat": risk_info['threat']
                })
        except Exception as e:
            logger.warning("Autocomplete fetch error: %s", e)
    
    res = {"suggestions": suggestions[:limit], "count": len(suggestions[:limit])}
    # Cache result for rapid typing
    AUTOCOMPLETE_CACHE[clean_q] = res
    return res


# ═══════════════════════════════════════════════════════════════
# 🗺️ NAVIGATION & ROUTING ENDPOINTS
# ═══════════════════════════════════════════════════════════════

from pydantic import BaseModel
from typing import Optional, List, Dict

class RouteRequest(BaseModel):
    start_lat: float
    start_lon: float
    end_lat: float
    end_lon: float
    alternatives: Optional[int] = 3


class RouteAnalyzeRequest(BaseModel):
    start_lat: float
    start_lon: float
    end_lat: float
    end_lon: float
    route_points: List[Dict]


class EvacuationRequest(BaseModel):
    current_lat: float
    current_lon: float
    disaster_type: str
    disaster_lat: float
    disaster_lon: float


@app.post("/api/routes/find")
@limiter.limit("20/minute")
async def find_routes(request: Request, payload: RouteRequest):
    """
    Find multiple route alternatives between two points
    Returns routes with basic information (no safety analysis)
    """
    try:
        routes = await route_optimizer.find_multiple_routes(
            payload.start_lat,
            payload.start_lon,
            payload.end_lat,
            payload.end_lon,
            alternatives=payload.alternatives
        )
        
        return {
            "status": "success",
            "routes": routes,
            "count": len(routes),
            "timestamp": datetime.now().isoformat()
        }
    except Exception as e:
        _log_and_raise(e, "Route finding error", detail="Route finding error")


@app.post("/api/routes/analyze")
@limiter.limit("20/minute")
async def analyze_route_safety(request: Request, payload: RouteAnalyzeRequest, db: Session = Depends(get_db)):
    """
    Analyze a specific route for safety
    Probes strategic waypoints along the route concurrently for disaster risks and road blockages
    """
    try:
        start_lat = payload.start_lat
        start_lon = payload.start_lon
        end_lat = payload.end_lat
        end_lon = payload.end_lon
        route_points = payload.route_points
        
        if not route_points:
            route_points = [{"lat": start_lat, "lon": start_lon}, {"lat": end_lat, "lon": end_lon}]
        
        # Sample up to 4 key waypoints along the route for instant parallel analysis
        sample_size = min(4, len(route_points))
        indices = [int(i * (len(route_points) - 1) / max(1, sample_size - 1)) for i in range(sample_size)]
        sampled_points = [route_points[idx] for idx in indices]

        def probe_waypoint(point):
            try:
                plat, plon = point['lat'], point['lon']
                curr_weather = weather_collector.get_current_weather(plat, plon)
                if not curr_weather:
                    curr_weather = {'temperature': 28.0, 'humidity': 65, 'pressure': 1010.0, 'wind_speed': 12.0}
                
                # Live weather correlation profile for highway waypoints
                sat_corr = {
                    'source': 'Open-Meteo Telemetry Correlation',
                    'analysis': {'thermal': {'hotspot_count': 0}},
                    'indices': {'ndvi': None, 'ndwi': None},
                    'metadata': {'indices_available': False},
                }
                light_hist = pd.DataFrame()
                weather_changes = {}

                pred = predictor.predict_all_disasters(
                    satellite_data=sat_corr,
                    current_weather=curr_weather,
                    historical_weather=light_hist,
                    weather_changes=weather_changes
                )
                pred['location'] = point
                return pred
            except Exception:
                return {
                    'overall_risk_level': 'LOW',
                    'primary_threat': 'stable',
                    'confidence': 0.1,
                    'location': point
                }

        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as executor:
            predictions = list(executor.map(probe_waypoint, sampled_points))

        # Calculate overall route safety score factoring in hazard predictions and persistent/crowd road statuses
        effective_roads = get_effective_road_statuses(db)
        safety_analysis = route_optimizer.calculate_route_safety_score(
            predictions,
            road_statuses=effective_roads
        )
        
        return {
            "status": "success",
            "safety_score": safety_analysis['overall_score'],
            "risk_level": safety_analysis['risk_level'],
            "hazard_segments": safety_analysis['hazard_segments'],
            "blocked_roads": safety_analysis.get('blocked_roads', []),
            "detour_recommendations": safety_analysis.get('detour_recommendations', []),
            "recommendations": safety_analysis['recommendations'],
            "safest_time": safety_analysis['safest_time'],
            "analysis_details": safety_analysis['analysis'],
            "waypoints_analyzed": len(predictions),
            "timestamp": datetime.now().isoformat()
        }
        
    except Exception as e:
        _log_and_raise(e, "Route analysis error", detail="Route analysis error")


@app.get("/api/shelters/nearby")
@limiter.limit("20/minute")
async def get_nearby_shelters(request: Request, lat: float, lon: float, radius_km: int = 10, limit: int = 10):
    """
    Get nearby emergency shelters and facilities
    Uses OpenStreetMap data for real locations
    """
    try:
        facilities = real_shelter_finder.find_emergency_facilities(lat, lon, radius_km)
        
        # Get nearest shelters sorted by distance
        nearest_shelters = real_shelter_finder.get_nearest_shelters(lat, lon, limit=limit)
        
        return {
            "status": "success",
            "facilities": facilities,
            "nearest_shelters": nearest_shelters,
            "total_facilities": facilities['total_count'],
            "query_location": {"lat": lat, "lon": lon},
            "radius_km": radius_km,
            "timestamp": datetime.now().isoformat()
        }
        
    except Exception as e:
        _log_and_raise(e, "Shelter lookup error", detail="Shelter lookup error")


@app.post("/api/evacuation/plan")
async def plan_evacuation_route(request: EvacuationRequest):
    """
    Plan optimal evacuation route away from disaster
    
    Finds safest shelters in direction away from disaster epicenter
    """
    try:
        # Get nearby shelters
        shelters = real_shelter_finder.get_nearest_shelters(
            request.current_lat,
            request.current_lon,
            limit=20
        )
        
        # Calculate evacuation route
        # (This logic would be more complex in real scenario)
        evacuation_plan = route_optimizer.calculate_evacuation_route(
            request.current_lat,
            request.current_lon,
            request.disaster_type,
            request.disaster_lat,
            request.disaster_lon,
            shelters
        )
        
        return {
            "status": "success",
            "evacuation_plan": evacuation_plan,
            "disaster_type": request.disaster_type,
            "timestamp": datetime.now().isoformat()
        }
        
    except Exception as e:
        _log_and_raise(e, "Evacuation planning error", detail="Evacuation planning error")


@app.get("/api/route/hazards")
async def get_route_hazards(
    start_lat: float,
    start_lon: float,
    end_lat: float,
    end_lon: float
):
    """
    Get all known hazards between two points
    Returns fire hotspots, weather warnings, and risk zones
    """
    try:
        # Calculate bounding box for the route
        min_lat = min(start_lat, end_lat)
        max_lat = max(start_lat, end_lat)
        min_lon = min(start_lon, end_lon)
        max_lon = max(start_lon, end_lon)
        
        # Get center point
        center_lat = (start_lat + end_lat) / 2
        center_lon = (start_lon + end_lon) / 2
        
        # Calculate dynamic radius to cover entire route (with 20% margin)
        import math
        dist_km = math.sqrt((start_lat - end_lat)**2 + (start_lon - end_lon)**2) * 111
        dynamic_radius = max(50, (dist_km / 2) * 1.2)
        
        # Limit radius to 400km to avoid API timeouts
        search_radius = min(400, dynamic_radius)
        
        # Get fire hotspots in the area covering the whole route
        fire_hotspots = satellite_collector.get_nasa_firms_data(
            center_lat, center_lon, radius_km=int(search_radius)
        )
        firms_unavailable = fire_hotspots is None
        fire_hotspots = fire_hotspots if fire_hotspots is not None else []
        
        # Get weather for start and end points
        start_weather = weather_collector.get_current_weather(start_lat, start_lon)
        end_weather = weather_collector.get_current_weather(end_lat, end_lon)
        
        return {
            "status": "success",
            "bounding_box": {
                "min_lat": min_lat,
                "max_lat": max_lat,
                "min_lon": min_lon,
                "max_lon": max_lon
            },
            "fire_hotspots": fire_hotspots,
            "fire_count": len(fire_hotspots),
            "firms_status": "unavailable" if firms_unavailable else "ok",
            "start_weather": start_weather,
            "end_weather": end_weather,
            "timestamp": datetime.now().isoformat()
        }
        
    except Exception as e:
        _log_and_raise(e, "Hazard lookup error", detail="Hazard lookup error")


# ═══════════════════════════════════════════════════════════════
# 🚨 ALERT SYSTEM ENDPOINTS
# ═══════════════════════════════════════════════════════════════

from services.advanced_alert_system import advanced_alert_system, AlertSeverity


class AlertRequest(BaseModel):
    prediction_data: Dict
    severity_override: Optional[str] = None


class AcknowledgeAlertRequest(BaseModel):
    alert_id: str
    user_id: Optional[str] = "system"
    email: Optional[str] = None


def _parse_alert_severity(severity: str) -> AlertSeverity:
    """Parse case-insensitive severity string into AlertSeverity, raising 422 on invalid input."""
    try:
        return AlertSeverity[severity.upper()]
    except KeyError:
        valid = ", ".join(m.name for m in AlertSeverity)
        raise HTTPException(
            status_code=422,
            detail=f"Invalid severity '{severity}'. Valid values: {valid}",
        ) from None


@app.post("/api/alerts/create")
async def create_alert(
    request: AlertRequest,
    http_request: Request,
    db: Session = Depends(get_db),
    _user=Depends(require_operator),
):
    """
    Create a new alert from prediction data
    
    Automatically determines severity and notification channels
    """
    try:
        severity = None
        if request.severity_override:
            severity = _parse_alert_severity(request.severity_override)
        
        alert = advanced_alert_system.create_alert(
            prediction=request.prediction_data,
            severity_override=severity
        )
        log_audit(
            db,
            _user,
            "alerts.create",
            target_type="alert",
            target_id=alert.alert_id,
            details={"severity": request.severity_override},
            request=http_request,
        )
        
        return {
            "status": "success",
            "alert": alert.to_dict(),
            "message": "Alert created and notifications sent"
        }
        
    except HTTPException:
        raise
    except Exception as e:
        _log_and_raise(e, "Alert creation error", detail="Alert creation error")


@app.get("/api/alerts/active")
async def get_active_alerts(severity: Optional[str] = None):
    """
    Get all active (unacknowledged) alerts
    
    Optional severity filter: LOW, MEDIUM, HIGH, CRITICAL
    """
    try:
        severity_filter = None
        if severity:
            severity_filter = _parse_alert_severity(severity)
        
        alerts = advanced_alert_system.get_active_alerts(severity_filter)
        
        return {
            "status": "success",
            "count": len(alerts),
            "alerts": alerts
        }
        
    except HTTPException:
        raise
    except Exception as e:
        _log_and_raise(e, "Error fetching alerts", detail="Error fetching alerts")


@app.get("/api/alerts/history")
async def get_alert_history(limit: int = 50):
    """
    Get alert history
    
    Returns acknowledged and unacknowledged alerts, sorted by time
    """
    try:
        history = advanced_alert_system.get_alert_history(limit=limit)
        
        return {
            "status": "success",
            "count": len(history),
            "alerts": history
        }
        
    except Exception as e:
        _log_and_raise(e, "Error fetching history", detail="Error fetching history")


@app.post("/api/alerts/acknowledge")
async def acknowledge_alert(
    request: AcknowledgeAlertRequest,
    http_request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    _user=Depends(require_operator),
):
    """
    Acknowledge an alert
    
    Moves alert from active to history and sends notifications in background
    """
    try:
        success, alert = advanced_alert_system.acknowledge_alert(
            alert_id=request.alert_id,
            user_id=request.user_id,
            email=request.email
        )
        
        if success and alert:
            log_audit(
                db,
                _user,
                "alerts.acknowledge",
                target_type="alert",
                target_id=request.alert_id,
                request=http_request,
            )
            # Send notifications in the background so the user doesn't wait for SMTP
            background_tasks.add_task(advanced_alert_system._send_notifications, alert)
            
            return {
                "status": "success",
                "message": f"Alert {request.alert_id} acknowledged. Notifications queued."
            }
        else:
            raise HTTPException(status_code=404, detail="Alert not found")
            
    except HTTPException:
        raise
    except Exception as e:
        _log_and_raise(e, "Error acknowledging alert", detail="Error acknowledging alert")


@app.post("/api/alerts/test")
async def test_alert_system(
    http_request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    _user=Depends(require_admin),
):
    """
    Test the alert system with a mock disaster prediction (admin only).
    Useful for testing notification channels
    """
    try:
        # Mock high-risk fire prediction
        test_prediction = {
            'location_name': 'Tactical Test Sector',
            'latitude': 19.0760,
            'longitude': 72.8777,
            'overall_risk_level': 'HIGH',
            'primary_threat': 'fire',
            'fire': {
                'confidence': 0.85,
                'risk_level': 'HIGH',
                'reasons': [
                    'TEST: High temperature detected',
                    'TEST: Low humidity conditions',
                    'TEST: Strong winds present'
                ]
            },
            'shelters': [
                {'name': 'Test Emergency Center', 'distance_km': 2.5}
            ]
        }
        
        # This will now include matched_zones logic automatically
        alert = advanced_alert_system.create_alert(test_prediction)
        log_audit(
            db,
            _user,
            "alerts.test",
            target_type="alert",
            target_id=alert.alert_id,
            request=http_request,
        )
        
        # ⭐ Trigger actual notification broadcast
        background_tasks.add_task(advanced_alert_system._send_notifications, alert)
        
        return {
            "status": "success",
            "message": "Test alert created and broadcast initiated",
            "alert_id": alert.alert_id,
            "note": "Notifications are being dispatched in the background"
        }
    except Exception as e:
        _log_and_raise(e, "Test alert error", detail="Test alert error")



@app.get("/api/statistics")
async def get_statistics():
    """Get system statistics"""
    active_alerts = advanced_alert_system.get_active_alerts()
    
    return {
        "total_predictions": 0,
        "active_alerts": len(active_alerts),
        "monitored_locations": len(config.MONITORED_LOCATIONS),
        "uptime": "N/A",
        "last_update": datetime.now().isoformat()
    }



# ═══════════════════════════════════════════════════════════════
# 🛰️ SATELLITE VISUALIZATION ENDPOINTS
# ═══════════════════════════════════════════════════════════════

from services.satellite_visualization import satellite_viz


# ═══════════════════════════════════════════════════════════════
# 🗺️ CUSTOM ALERT ZONES
# ═══════════════════════════════════════════════════════════════

class ZoneRequest(BaseModel):
    name: str
    coordinates: List[List[float]]
    severity_threshold: str
    notification_channels: List[str]
    recipient_emails: Optional[List[str]] = []
    user_id: Optional[str] = "default_user"

@app.post("/api/zones/create")
async def create_zone(
    request: ZoneRequest,
    http_request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    _user=Depends(require_operator),
):
    """Create a new persistent alert zone"""
    try:
        from db.database import Zone
        caller_id = safe_actor_id(_user)
        new_zone = Zone(
            name=request.name,
            coordinates=request.coordinates,
            severity_threshold=request.severity_threshold,
            notification_channels=request.notification_channels,
            recipient_emails=request.recipient_emails,
            user_id=request.user_id,
            owner_id=caller_id,
        )
        db.add(new_zone)
        db.commit()
        db.refresh(new_zone)
        log_audit(
            db,
            _user,
            "zone.create",
            target_type="zone",
            target_id=new_zone.id,
            details={
                "zone_name": new_zone.name,
                "recipient_count": len(new_zone.recipient_emails or []),
            },
            request=http_request,
        )

        # ⭐ TRIGGER ACTIVE NOTIFICATION VERIFICATION
        verification_recipients = list(request.recipient_emails) or []
        # If user_email (user_id) is provided and not in list, add it
        if request.user_id and "@" in request.user_id:
            if request.user_id not in verification_recipients:
                verification_recipients.append(request.user_id)
        
        v_results = {"status": "skipped", "success_count": 0, "failure_count": 0}
        if verification_recipients:
            # We await this synchronously to ensure the user knows if the provides emails are valid/sent
            v_report = await advanced_alert_system.send_zone_verification(
                request.name, 
                verification_recipients
            )
            v_results = {
                "status": v_report.get("status"),
                "success_count": len(v_report.get("report", {}).get("successes", [])),
                "failure_count": len(v_report.get("report", {}).get("failures", [])),
                "message": v_report.get("message", "Verification dispatched")
            }

        return {
            "status": "success", 
            "zone_id": new_zone.id, 
            "verification": v_results
        }
    except Exception as e:
        _log_and_raise(e, "Zone creation error", detail="Zone creation error")

@app.get("/api/zones")
async def get_zones(
    db: Session = Depends(get_db),
    _user: Optional[dict] = Depends(maybe_decode_bearer),
):
    """Fetch all active monitoring zones; strip recipient_emails for non-owners."""
    from db.database import Zone
    zones = db.query(Zone).filter(Zone.is_active == 1).all()
    is_admin = _user is not None and _user.get("role") == "admin"
    caller_id = safe_actor_id(_user)
    return {
        "status": "success",
        "zones": [{
            "zone_id": z.id,
            "name": z.name,
            "coordinates": z.coordinates,
            "severity_threshold": z.severity_threshold,
            "notification_channels": z.notification_channels,
            "recipient_emails": (
                (z.recipient_emails or [])
                if (is_admin or (caller_id is not None and z.owner_id is not None and z.owner_id == caller_id))
                else []
            ),
            "created_at": z.created_at.isoformat()
        } for z in zones]
    }

@app.delete("/api/zones/{zone_id}")
async def delete_zone_api(
    zone_id: int,
    http_request: Request,
    db: Session = Depends(get_db),
    _user=Depends(require_operator),
):
    """Deactivate a zone (owner or admin only; legacy owner_id=NULL is admin-only)."""
    from db.database import Zone
    zone = db.query(Zone).filter(Zone.id == zone_id).first()
    if not zone:
        raise HTTPException(status_code=404, detail="Zone not found")
    caller_id = safe_actor_id(_user)
    is_admin = _user.get("role") == "admin"
    is_owner = caller_id is not None and zone.owner_id is not None and zone.owner_id == caller_id
    if not (is_admin or is_owner):
        raise HTTPException(status_code=403, detail="Not the zone owner")
    zone.is_active = 0
    db.commit()
    log_audit(
        db,
        _user,
        "zone.delete",
        target_type="zone",
        target_id=zone_id,
        details={"zone_name": zone.name},
        request=http_request,
    )
    return {"status": "success", "message": "Zone deactivated"}

class SatelliteRequest(BaseModel):
    lat: float
    lon: float
    date: Optional[str] = None
    layer_type: Optional[str] = 'TRUE_COLOR'
    bbox_size: Optional[float] = 0.1


class NDVIRequest(BaseModel):
    lat: float
    lon: float
    date: Optional[str] = None


class ThermalRequest(BaseModel):
    lat: float
    lon: float
    radius_km: Optional[int] = 50


class TimeSeriesRequest(BaseModel):
    lat: float
    lon: float
    start_date: str
    end_date: str
    metric: Optional[str] = 'NDVI'


class CompareRequest(BaseModel):
    lat: float
    lon: float
    date1: str
    date2: str
    layer_type: Optional[str] = 'TRUE_COLOR'


_DEMO_DISABLED_DETAIL = (
    "Synthetic demo endpoint disabled (set DEMO_MODE=true to enable)"
)


def _require_demo_mode() -> None:
    if not config.is_demo_mode():
        raise HTTPException(status_code=501, detail=_DEMO_DISABLED_DETAIL)


@app.post("/api/satellite/imagery")
async def get_satellite_imagery(request: SatelliteRequest):
    """
    Get Sentinel-2 satellite imagery for a location
    
    Layer types: TRUE_COLOR, FALSE_COLOR, NDVI, TEMPERATURE, etc.
    """
    _require_demo_mode()
    try:
        imagery = satellite_viz.get_sentinel_imagery(
            lat=request.lat,
            lon=request.lon,
            date=request.date,
            layer_type=request.layer_type,
            bbox_size=request.bbox_size
        )
        
        return {
            "status": "success",
            "data": imagery
        }
        
    except Exception as e:
        _log_and_raise(e, "Imagery error", detail="Imagery error")


@app.post("/api/satellite/ndvi")
async def calculate_ndvi(request: NDVIRequest):
    """
    Calculate NDVI (Normalized Difference Vegetation Index)
    
    Returns vegetation health analysis and color coding
    """
    _require_demo_mode()
    try:
        ndvi_data = satellite_viz.calculate_ndvi(
            lat=request.lat,
            lon=request.lon,
            date=request.date
        )
        
        return {
            "status": "success",
            "data": ndvi_data
        }
        
    except Exception as e:
        _log_and_raise(e, "NDVI error", detail="NDVI error")


@app.post("/api/satellite/thermal")
async def get_thermal_data(request: ThermalRequest):
    """
    Get thermal hotspot data (fire detection)
    
    Uses NASA FIRMS/VIIRS data
    """
    _require_demo_mode()
    try:
        thermal = satellite_viz.get_thermal_data(
            lat=request.lat,
            lon=request.lon,
            radius_km=request.radius_km
        )
        
        return {
            "status": "success",
            "data": thermal
        }
        
    except Exception as e:
        _log_and_raise(e, "Thermal data error", detail="Thermal data error")


@app.post("/api/satellite/timeseries")
async def get_time_series(request: TimeSeriesRequest):
    """
    Get time-series satellite data
    
    Metrics: NDVI, TEMPERATURE, MOISTURE
    """
    _require_demo_mode()
    try:
        timeseries = satellite_viz.get_time_series(
            lat=request.lat,
            lon=request.lon,
            start_date=request.start_date,
            end_date=request.end_date,
            metric=request.metric
        )
        
        return {
            "status": "success",
            "data": timeseries
        }
        
    except Exception as e:
        _log_and_raise(e, "Time-series error", detail="Time-series error")


@app.post("/api/satellite/compare")
async def compare_imagery(request: CompareRequest):
    """
    Compare satellite imagery between two dates
    
    Useful for before/after disaster analysis
    """
    _require_demo_mode()
    try:
        comparison = satellite_viz.compare_imagery(
            lat=request.lat,
            lon=request.lon,
            date1=request.date1,
            date2=request.date2,
            layer_type=request.layer_type
        )
        
        return {
            "status": "success",
            "data": comparison
        }
        
    except Exception as e:
        _log_and_raise(e, "Comparison error", detail="Comparison error")


@app.get("/api/satellite/layers")
async def get_layer_options():
    """
    Get available satellite layer types
    
    Returns list of supported visualization layers
    """
    _require_demo_mode()
    try:
        layers = satellite_viz.get_layer_options()
        
        return {
            "status": "success",
            "layers": layers,
            "count": len(layers)
        }
        
    except Exception as e:
        _log_and_raise(e, "Layers error", detail="Layers error")


# Mount frontend static directory for full-stack cloud deployment
from fastapi.staticfiles import StaticFiles

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_frontend_dir = os.path.join(_ROOT_DIR, "frontend")
if os.path.exists(_frontend_dir):
    _css_dir = os.path.join(_frontend_dir, "css")
    _js_dir = os.path.join(_frontend_dir, "js")
    if os.path.exists(_css_dir):
        app.mount("/css", StaticFiles(directory=_css_dir), name="css")
    if os.path.exists(_js_dir):
        app.mount("/js", StaticFiles(directory=_js_dir), name="js")
    app.mount("/", StaticFiles(directory=_frontend_dir, html=True), name="frontend")


# Run server
if __name__ == "__main__":
    import uvicorn
    
    print(f"""
    ╔══════════════════════════════════════════════════════════╗
    ║                                                          ║
    ║   🛰️  ORION API SERVER                                   ║
    ║   AI-Based Disaster Prediction System                   ║
    ║                                                          ║
    ╚══════════════════════════════════════════════════════════╝
    
    Server starting on http://{config.API_HOST}:{config.API_PORT}
    API Documentation: http://{config.API_HOST}:{config.API_PORT}/docs
    
    Endpoints:
    • POST /api/predict - Run disaster prediction
    • GET  /api/weather/{{lat}}/{{lon}} - Get weather data
    • GET  /api/fires/{{lat}}/{{lon}} - Get fire hotspots
    • GET  /api/locations - Get monitored locations
    
    Press Ctrl+C to stop
    """)
    
    uvicorn.run(
        app,
        host=config.API_HOST,
        port=config.API_PORT,
        log_level="info"
    )
