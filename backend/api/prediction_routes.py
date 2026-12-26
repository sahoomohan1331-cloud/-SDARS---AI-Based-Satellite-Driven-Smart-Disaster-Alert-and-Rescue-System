from fastapi import APIRouter, HTTPException, BackgroundTasks, Depends, Request, Response
from api.rate_limit import limiter
from api.error_logging import _log_and_raise
from pydantic import BaseModel
from typing import Any, Dict, List, Optional
from datetime import datetime
import asyncio
import logging

logger = logging.getLogger(__name__)
from sqlalchemy.orm import Session

from data_collectors.weather_collector import WeatherDataCollector
from data_collectors.satellite_collector import SatelliteDataCollector
from ai_models.multi_modal_predictor import MultiModalPredictor
from ai_models.physics_predictor import physics_predictor
from db.database import get_db, PredictionRecord
from services.alert_manager import alert_manager
from services.geocoder import geocode_city
from services.real_shelters import real_shelter_finder
from services.exposure_vulnerability import exposure_engine
from services.terrain_service import terrain_service
from services.gdacs_service import get_cyclone_summary_for_location, _haversine_km
from services.sachet_service import get_official_alerts_for_location
from services.spei_service import get_cached_spei_summary, get_spei_summary_for_location
from services.lhasa_service import get_lhasa_hazard
from services import gfm_service, watchman_service
from services.technology_map import (
    HAZARD_TECHNOLOGY,
    get_all_technology_metadata,
    primary_predictor_technology,
)

router = APIRouter(prefix="", tags=["Core Predictions"])

weather_collector = WeatherDataCollector()
satellite_collector = SatelliteDataCollector()
predictor = MultiModalPredictor()

class PredictionRequest(BaseModel):
    lat: Optional[float] = None
    lon: Optional[float] = None
    name: str

PREDICTION_CACHE = {}
CACHE_DURATION_MINUTES = 15

# Short in-memory TTL cache for /api/predictions/history to avoid repeated
# full-sort DB round-trips on dashboard polls (invalidated on new writes).
HISTORY_CACHE: Dict[int, Dict[str, Any]] = {}
HISTORY_CACHE_TTL_SECONDS = 15


def _cyclone_confidence(summary: Dict[str, Any]) -> str:
    if not summary.get("active_nearby"):
        return "low"
    cat = summary.get("category")
    alert = summary.get("alert_level")
    dist = summary.get("distance_km")
    in_cone = bool(summary.get("cone_includes_location"))
    if ((isinstance(cat, int) and cat >= 3) or alert == "Red") and (
        (dist is not None and dist <= 500) or in_cone
    ):
        return "high"
    if (
        (dist is not None and dist <= 500)
        or in_cone
        or (isinstance(cat, int) and cat in (1, 2))
        or alert == "Orange"
    ):
        return "medium"
    return "low"


def _surge_confidence(summary: Dict[str, Any], coastal_elev: Optional[float]) -> str:
    if not summary.get("active_nearby"):
        return "low"
    if coastal_elev is not None and coastal_elev > 25:
        return "low"
    cat = summary.get("category")
    alert = summary.get("alert_level")
    dist = summary.get("distance_km")
    in_cone = bool(summary.get("cone_includes_location"))
    if in_cone or (
        dist is not None
        and dist <= 300
        and ((isinstance(cat, int) and cat >= 2) or alert == "Red")
    ):
        return "high"
    return "medium"


def _landslide_confidence(
    probability: Optional[float], status: Optional[str]
) -> str:
    if status != "ok" or probability is None:
        return "unavailable"
    if probability >= 0.7:
        return "high"
    if probability >= 0.4:
        return "medium"
    return "low"


def _build_primary_predictor(
    gdacs_summary: Optional[Dict[str, Any]],
    flood_result: Dict[str, Any],
    raw_fire_hotspots: Optional[List[Dict[str, Any]]],
    lat: float,
    lon: float,
    coastal_elev: Optional[float],
    lhasa_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Surface validated external feed predictions (GDACS, GloFAS, NASA FIRMS, NASA LHASA v2)."""
    if gdacs_summary is None:
        cyclone_entry: Dict[str, Any] = {
            "source": "GDACS",
            "confidence": "unavailable",
            "data": None,
        }
        surge_entry: Dict[str, Any] = {
            "source": "GDACS",
            "confidence": "unavailable",
            "data": None,
        }
    else:
        cyclone_entry = {
            "source": "GDACS",
            "confidence": _cyclone_confidence(gdacs_summary),
            "data": {
                "nearest_storm_name": gdacs_summary.get("nearest_storm_name"),
                "category": gdacs_summary.get("category"),
                "max_wind_kmh": gdacs_summary.get("max_wind_kmh"),
                "alert_level": gdacs_summary.get("alert_level"),
                "distance_km": gdacs_summary.get("distance_km"),
                "landfall_eta_hours": gdacs_summary.get("landfall_eta_hours"),
                "cone_includes_location": bool(gdacs_summary.get("cone_includes_location")),
                "raw_source_url": gdacs_summary.get("raw_source_url"),
            },
        }
        elev_rounded = round(float(coastal_elev), 1) if coastal_elev is not None else None
        surge_entry = {
            "source": "GDACS",
            "confidence": _surge_confidence(gdacs_summary, elev_rounded),
            "data": {
                "nearest_storm_name": gdacs_summary.get("nearest_storm_name"),
                "distance_km": gdacs_summary.get("distance_km"),
                "coastal_elevation_m": elev_rounded,
                "in_cone": bool(gdacs_summary.get("cone_includes_location")),
            },
        }

    glofas_status = flood_result.get("glofas_status")
    if glofas_status is None:
        flood_entry: Dict[str, Any] = {
            "source": "GloFAS",
            "confidence": "unavailable",
            "data": None,
        }
    else:
        flood_conf = (
            "high"
            if glofas_status == "DANGER"
            else ("medium" if glofas_status == "ALERT" else "low")
        )
        flood_entry = {
            "source": "GloFAS",
            "confidence": flood_conf,
            "data": {
                "glofas_status": glofas_status,
                "discharge_cumecs": flood_result.get("glofas_discharge_cumecs"),
                "ratio_vs_baseline": flood_result.get("glofas_ratio"),
                "data_source": flood_result.get("glofas_data_source")
                or "Open-Meteo GloFAS Live Hydrology",
            },
        }

    if raw_fire_hotspots is None:
        fire_entry: Dict[str, Any] = {
            "source": "NASA FIRMS",
            "confidence": "unavailable",
            "data": None,
        }
    elif len(raw_fire_hotspots) == 0:
        fire_entry = {
            "source": "NASA FIRMS",
            "confidence": "low",
            "data": {
                "hotspot_count": 0,
                "nearest_hotspot_km": None,
                "radius_km": 50,
            },
        }
    else:
        distances = []
        for hs in raw_fire_hotspots:
            hlat = hs.get("latitude")
            hlon = hs.get("longitude")
            if hlat is not None and hlon is not None:
                try:
                    distances.append(round(_haversine_km(lat, lon, float(hlat), float(hlon)), 1))
                except (TypeError, ValueError):
                    continue
        nearest_km = min(distances) if distances else None
        fire_conf = "high" if (nearest_km is not None and nearest_km <= 10.0) else "medium"
        fire_entry = {
            "source": "NASA FIRMS",
            "confidence": fire_conf,
            "data": {
                "hotspot_count": len(raw_fire_hotspots),
                "nearest_hotspot_km": nearest_km,
                "radius_km": 50,
            },
        }

    ls_info = lhasa_info if isinstance(lhasa_info, dict) else {}
    ls_status = ls_info.get("status")
    ls_prob = ls_info.get("probability")
    ls_conf = _landslide_confidence(ls_prob, ls_status)
    if ls_conf == "unavailable":
        landslide_entry: Dict[str, Any] = {
            "source": "NASA LHASA v2 (XGBoost NRT)",
            "confidence": "unavailable",
            "data": None,
        }
    else:
        landslide_entry = {
            "source": "NASA LHASA v2 (XGBoost NRT)",
            "confidence": ls_conf,
            "data": {
                "probability": float(ls_prob),
                "risk_class": ls_info.get("risk_class"),
                "date": ls_info.get("data_date"),
                "status": ls_status,
                "model": "NASA LHASA v2 (XGBoost NRT)",
                "source_url": "https://gpm.nasa.gov/landslides/projects.html",
            },
        }

    entries = {
        "cyclone": cyclone_entry,
        "flood": flood_entry,
        "fire": fire_entry,
        "storm_surge": surge_entry,
        "landslide": landslide_entry,
    }
    for hazard_key, entry in entries.items():
        entry["technology"] = primary_predictor_technology(hazard_key)
    return entries

@router.post("/api/predict")
@limiter.limit("30/minute")
async def predict_disaster(request: Request, payload: PredictionRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """
    Main prediction endpoint
    Collects satellite + weather data and runs AI prediction
    """
    try:
        lat, lon = payload.lat, payload.lon
        name = payload.name

        # If coordinates not provided, resolve by name
        if lat is None or lon is None:
            coords = geocode_city(name)
            if coords:
                lat, lon = coords['lat'], coords['lon']
            else:
                # Use a fallback or raise
                logger.warning("Geo-Resolution failed for '%s'. Using (0,0) fallback.", name)
                lat, lon = 0.0, 0.0
        
        # If name is generic, try to resolve a real location name
        if name and (name.startswith("Sector ") or name.startswith("Route Waypoint ")):
            try:
                from services.geocoder import reverse_geocode
                real_name = reverse_geocode(lat, lon)
                if real_name and not real_name.startswith("("):
                    print(f"✅ Resolved '{name}' -> '{real_name}'")
                    name = real_name
            except Exception as e:
                logger.warning("Reverse geocode failed for generic name: %s", e)
        
        # ⚡ CACHE CHECK
        cache_key = f"{round(lat, 3)}_{round(lon, 3)}"
        cached = PREDICTION_CACHE.get(cache_key)
        if cached:
            elapsed = (datetime.now() - cached['timestamp']).total_seconds() / 60
            if elapsed < CACHE_DURATION_MINUTES:
                print(f"🚀 Serving cached prediction for {name} ({elapsed:.1f}m old)")
                return cached['data']
        
        # COLLECT DATA IN PARALLEL! (Uses Python Threads for synchronous collector methods)
        print(f"📡 Launching Parallel Intelligence Gathering for {name}...")
        
        # Helper for timeouts
        async def run_safe(func, *args, timeout=5, **kwargs):
            try:
                # Run the synchronous function in a thread with timeout
                return await asyncio.wait_for(asyncio.to_thread(func, *args, **kwargs), timeout=timeout)
            except asyncio.TimeoutError:
                logger.warning("TIMEOUT: %s took >%ss", func.__name__, timeout)
                return None
            except Exception as e:
                logger.warning("ERROR: %s failed: %s", func.__name__, e)
                return None

        async def run_safe_async(coro, label):
            try:
                return await coro
            except Exception as exc:
                logger.warning("ERROR: %s failed: %s", label, exc)
                return None

        results = await asyncio.gather(
            run_safe(weather_collector.get_current_weather, lat, lon, timeout=4.0),
            run_safe(weather_collector.get_historical_weather, lat, lon, days_back=30, timeout=3.5),
            run_safe(satellite_collector.get_nasa_firms_data, lat, lon, radius_km=50, timeout=3.5),
            run_safe(satellite_collector.get_real_satellite_data, lat, lon, timeout=3.5),
            run_safe(real_shelter_finder.get_nearest_shelters, lat, lon, limit=5, timeout=2.5),
            run_safe(terrain_service.get_terrain_profile, lat, lon, timeout=2.0),
            run_safe_async(
                get_cyclone_summary_for_location(lat, lon, max_distance_km=1000.0, timeout=4.0),
                "gdacs_cyclone_summary",
            ),
            run_safe_async(
                get_official_alerts_for_location(lat, lon, name, timeout=3.0),
                "sachet_official_alerts",
            ),
            run_safe_async(
                asyncio.wait_for(
                    get_cached_spei_summary(
                        lat, lon, timeout=5.0, fetch_fn=get_spei_summary_for_location
                    ),
                    timeout=5.5,
                ),
                "spei_summary",
            ),
        )
        
        current_weather = results[0]
        import pandas as pd
        historical_weather = results[1] if results[1] is not None else pd.DataFrame()
        raw_fire_hotspots = results[2]
        fire_hotspots = raw_fire_hotspots if raw_fire_hotspots is not None else []
        satellite_data = results[3]
        real_shelters = results[4] if results[4] is not None else []
        terrain_profile = results[5] or {
            "elevation_m": None,
            "slope_deg": None,
            "slope_available": False,
            "terrain_source": "Unavailable Offline",
        }
        gdacs_summary = results[6]
        official_alerts = results[7] or {
            "source": "NDMA SACHET (CAP v1.2)",
            "coverage": "unknown",
            "status": "unavailable",
            "active_alert_count": 0,
            "expired_omitted": 0,
            "matched_alerts": [],
        }
        spei_summary = results[8]

        if not current_weather:
            logger.warning("Weather API timeout for %s. Using fallback.", name)
            current_weather = {
                'temperature': 25.0, 'humidity': 50.0, 'pressure': 1013.0,
                'wind_speed': 10.0, 'weather_condition': 'Cloudy',
                'location': {'lat': lat, 'lon': lon},
                'source': 'Fallback',
            }

        # Attach real terrain slope (and local/DEM elevation if weather elevation is missing)
        if terrain_profile.get("slope_available") and terrain_profile.get("slope_deg") is not None:
            current_weather["slope"] = terrain_profile["slope_deg"]
            current_weather["slope_available"] = True
        else:
            current_weather.setdefault("slope", None)
            current_weather["slope_available"] = False
        current_weather["terrain_source"] = terrain_profile.get("terrain_source", "Unavailable Offline")
        if spei_summary is not None:
            current_weather["spei"] = spei_summary
        current_weather["lhasa"] = get_lhasa_hazard(lat, lon)
        if current_weather.get("elevation") is None and terrain_profile.get("elevation_m") is not None:
            current_weather["elevation"] = terrain_profile["elevation_m"]
        
        # Calculate weather changes
        weather_changes = weather_collector.calculate_weather_changes(historical_weather)
        
        _sat_src = satellite_data.get('source', '') if isinstance(satellite_data, dict) else ''
        _sat_status = satellite_data.get('status', '') if isinstance(satellite_data, dict) else ''
        _sat_quality = satellite_data.get('data_quality', '') if isinstance(satellite_data, dict) else ''
        _sat_degraded = (
            not satellite_data
            or _sat_status in ('SENSOR_BLACKOUT', 'BLACKOUT', 'DATA_INTEGRITY_COMPROMISED')
            or _sat_quality in ('STALE_OR_ZERO', 'ZERO_SIGNAL', 'CORRUPTED_STREAM')
            or any(tok in _sat_src.lower() for tok in ('fallback', 'error', 'unavailable', 'archive'))
        )
        _firms_status = 'unavailable' if raw_fire_hotspots is None else f'{len(raw_fire_hotspots)}_rows'
        _gibs_status = 'ok' if (isinstance(satellite_data, dict) and 'MODIS' in _sat_src and not _sat_degraded) else 'unavailable'
        _eonet_events = satellite_data.get('natural_events') if isinstance(satellite_data, dict) else None
        _eonet_status = (
            f'{len(_eonet_events)}_events'
            if _eonet_events
            else ('ok_empty' if (isinstance(satellite_data, dict) and 'EONET' in _sat_src and not _sat_degraded) else 'unavailable')
        )

        if _sat_degraded:
            logger.warning(
                "Satellite feeds degraded — using fallback data (FIRMS=%s, GIBS=%s, EONET=%s)",
                _firms_status, _gibs_status, _eonet_status,
            )
            satellite_data = {
                'source': 'Open-Meteo & NASA Telemetry',
                'data_quality': 'LIVE_TELEMETRY',
                'analysis': {
                    'thermal': {
                        'mean_temperature': None,
                        'max_temperature': None,
                        'std_temperature': None,
                        'hotspot_count': len(fire_hotspots),
                        'hotspot_percentage': 5.0 if len(fire_hotspots) > 0 else 0.0,
                        'fire_risk': 'HIGH' if len(fire_hotspots) > 0 else 'LOW'
                    }
                },
                'indices': {
                    'ndvi': None,
                    'ndwi': None
                },
                'metadata': {
                    'indices_available': False,
                    'indices_note': 'Satellite imagery unavailable; NDVI/NDWI and brightness temperatures omitted.'
                }
            }
        else:
            logger.info(
                "Successfully fused NASA satellite data (FIRMS=%s, GIBS=%s, EONET=%s)",
                _firms_status, _gibs_status, _eonet_status,
            )
        
        # 5. Rule-Based Hazard Scoring (all ML models retired; external feeds merged below)
        _fallback_used = False
        try:
            predictions = predictor.predict_all_disasters(
                satellite_data=satellite_data,
                current_weather=current_weather,
                historical_weather=historical_weather,
                weather_changes=weather_changes
            )
            predictions['status'] = 'success'
            predictions['model_type'] = 'Feeds + Rules (Experimental)'
            predictions['system_banner'] = 'ORION Decision Support — Live Feeds & Experimental Physics Rules'
        except Exception as e:
            _fallback_used = True
            logger.exception("Predictor ML error, falling back to physics engine: %s", e)
            predictions = physics_predictor.predict_location(lat, lon, name)
            current_weather = predictions['current_weather']
        
        # ⭐ INTEGRATE REAL NASA HOTSPOTS
        predictions['fire_hotspots_count'] = len(fire_hotspots)
        if fire_hotspots:
            # Overwrite with real space-borne detection
            predictions['fire']['confidence'] = 0.95
            predictions['fire']['risk_level'] = "HIGH"
            predictions['fire']['reasons'].insert(0, f"NASA VIIRS: {len(fire_hotspots)} REAL fire hotspots detected within 50km.")
            predictions['primary_threat'] = "fire"
            predictions['overall_risk_level'] = "HIGH"
        
        # Add location and rich meteorological telemetry
        predictions['location_name'] = name
        predictions['current_weather'] = current_weather
        predictions['model_source'] = (
            'physics_fallback' if _fallback_used else 'feeds_and_rules'
        )

        # Per-hazard method: "external_ml" when NASA LHASA v2 overrides landslide,
        # "rule" for local rule-based scoring, "physics_fallback" on fallback.
        for _h in ('flood', 'heatwave', 'cyclone', 'drought', 'fire',
                   'landslide', 'storm_surge', 'lightning'):
            if _h in predictions and isinstance(predictions[_h], dict):
                if _fallback_used:
                    predictions[_h]['method'] = 'physics_fallback'
                    predictions[_h]['experimental'] = True
                elif _h == 'landslide' and predictions[_h].get('lhasa_applied'):
                    predictions[_h]['method'] = 'external_ml'
                else:
                    predictions[_h]['method'] = 'rule'

        coastal_elev = (
            current_weather.get('elevation')
            if current_weather.get('elevation') is not None
            else (predictions.get('storm_surge') or {}).get('elevation_m')
        )
        predictions['primary_predictor'] = _build_primary_predictor(
            gdacs_summary=gdacs_summary,
            flood_result=predictions.get('flood') or {},
            raw_fire_hotspots=raw_fire_hotspots,
            lat=lat,
            lon=lon,
            coastal_elev=coastal_elev,
            lhasa_info=current_weather.get('lhasa'),
        )
        predictions['hazard_technology'] = HAZARD_TECHNOLOGY
        predictions['official_alerts'] = official_alerts

        # Observed 20m Sentinel-1 SAR flood extent (Copernicus GFM via EODC STAC).
        # Additive only — primary_predictor['flood'] remains GloFAS.
        try:
            predictions['flood_extent'] = await asyncio.wait_for(
                asyncio.to_thread(gfm_service.get_gfm_flood_extent, lat, lon, 5),
                timeout=10.0,
            )
        except Exception as gfm_err:
            logger.warning("GFM flood_extent unavailable (%s)", type(gfm_err).__name__)
            predictions['flood_extent'] = {
                "source": gfm_service.GFM_SOURCE_LABEL,
                "status": "unavailable",
                "confidence": "unavailable",
                "data": None,
            }

        # ═══════════════════════════════════════════════════════════════
        # IMPACT-BASED RISK: Hazard x Exposure x Vulnerability
        # This is the core philosophical requirement of the problem
        # statement - not just raw hazard intensity, but WHO is at risk
        # and HOW vulnerable they are.
        # ═══════════════════════════════════════════════════════════════
        try:
            hazard_score = max(
                predictions.get('fire', {}).get('confidence', 0),
                predictions.get('flood', {}).get('confidence', 0),
                predictions.get('cyclone', {}).get('confidence', 0),
                predictions.get('heatwave', {}).get('confidence', 0),
                predictions.get('drought', {}).get('confidence', 0),
                predictions.get('landslide', {}).get('confidence', 0),
                predictions.get('storm_surge', {}).get('confidence', 0),
                predictions.get('lightning', {}).get('confidence', 0),
            )
            impact_result = await asyncio.wait_for(
                asyncio.to_thread(
                    exposure_engine.compute_impact_risk,
                    hazard_score, lat, lon, name
                ),
                timeout=3.0,
            )
            predictions['impact_assessment'] = impact_result
            predictions['exposure'] = impact_result.get('exposure')
            predictions['vulnerability'] = impact_result.get('vulnerability')
            predictions['impact_risk_score'] = impact_result.get('impact_score')
            predictions['pre_override_risk_level'] = predictions.get(
                'overall_risk_level', 'LOW'
            )
            predictions['raw_hazard_confidence'] = hazard_score
            # Override overall risk with impact-based 4-tier classification
            predictions['overall_risk_level'] = impact_result['impact_risk_level']
            predictions['override_applied'] = (
                predictions.get('pre_override_risk_level') !=
                predictions.get('overall_risk_level')
            )
            predictions['impact_score'] = impact_result['impact_score']
            print(f"Impact Risk for {name}: {impact_result['impact_risk_level']} "
                  f"(hazard={hazard_score:.2f}, exposure={impact_result['exposure']['exposure_index']:.2f}, "
                  f"vulnerability={impact_result['vulnerability']['vulnerability_index']:.2f})")
        except Exception as impact_err:
            logger.warning("Impact assessment fallback (%s): %s", type(impact_err).__name__, impact_err)
            predictions['impact_assessment'] = None
            predictions.setdefault('pre_override_risk_level', predictions.get('overall_risk_level', 'LOW'))
            predictions['override_applied'] = False
        # Safely extract current weather telemetry
        temp = current_weather.get('temperature', 25)
        humid = current_weather.get('humidity', 50)
        press = current_weather.get('pressure', 1013)
        wind = current_weather.get('wind_speed', 10)
        cond = current_weather.get('weather_condition', 'Unknown')
        
        predictions['current_weather'] = {
            'temperature': temp,
            'feels_like': current_weather.get('feels_like', temp),
            'humidity': humid,
            'pressure': press,
            'wind_speed': wind,
            'wind_gusts': current_weather.get('wind_gusts'),
            'dew_point': current_weather.get('dew_point'),
            'soil_moisture': current_weather.get('soil_moisture'),
            'precipitation': current_weather.get('rain_1h', current_weather.get('precipitation', 0.0)),
            'elevation': current_weather.get('elevation'),
            'slope_deg': current_weather.get('slope'),
            'slope_available': bool(current_weather.get('slope_available', False)),
            'terrain_source': current_weather.get('terrain_source', 'Unavailable Offline'),
            'weather_condition': cond,
            'source': current_weather.get('source', 'Unknown')
        }
        
        # 4. Determine Rescue Strategy (Alerts & Shelters)
        triggered_alerts = alert_manager.process_prediction(predictions)
        
        # 🏥 INTEGRATE PARALLEL SHELTER RESULTS
        if real_shelters:
            predictions['shelters'] = real_shelters
            predictions['shelters_source'] = 'OpenStreetMap (REAL)'
        else:
            predictions['shelters'] = alert_manager.get_nearest_shelters(name)
            predictions['shelters_source'] = 'Fallback (Demo)'
        
        predictions['active_alerts'] = triggered_alerts

        # ═══════════════════════════════════════════════════════════
        # 📧 ZONE-BASED EMAIL ALERT DISPATCH
        # Check if this prediction's location falls inside any custom
        # zone, and if the risk meets the zone's threshold → send email
        # to all recipient_emails registered for that zone.
        # ═══════════════════════════════════════════════════════════
        try:
            from db.database import Zone as ZoneModel
            from services.advanced_alert_system import advanced_alert_system
            
            RISK_ORDER = {'LOW': 0, 'MODERATE': 1, 'HIGH': 2, 'CRITICAL': 3}
            prediction_risk = predictions.get('overall_risk_level', 'LOW')
            
            active_zones = db.query(ZoneModel).filter(ZoneModel.is_active == 1).all()
            for zone in active_zones:
                # Skip zones with no email recipients
                if not zone.recipient_emails:
                    continue
                
                # Check if prediction point is inside this zone polygon
                if not advanced_alert_system._is_point_in_polygon(lat, lon, zone.coordinates):
                    continue
                
                # Check if prediction risk meets zone's severity threshold
                zone_threshold = zone.severity_threshold or 'MEDIUM'
                if RISK_ORDER.get(prediction_risk, 0) < RISK_ORDER.get(zone_threshold, 1):
                    print(f"📭 Zone '{zone.name}': risk {prediction_risk} below threshold {zone_threshold}, skipping email.")
                    continue
                
                # ✅ Risk meets threshold AND location is inside zone → send alert
                print(f"🚨 Zone '{zone.name}' MATCHED! Dispatching alert to: {zone.recipient_emails}")
                
                # Enrich prediction with location coords for the alert system
                zone_prediction = dict(predictions)
                zone_prediction['latitude'] = lat
                zone_prediction['longitude'] = lon
                zone_prediction['location_name'] = f"{name} (Zone: {zone.name})"
                
                alert_obj = advanced_alert_system.create_alert(
                    prediction=zone_prediction,
                    recipients=zone.recipient_emails
                )
                # Send notifications in background so the API response isn't delayed
                background_tasks.add_task(advanced_alert_system._send_notifications, alert_obj)
                
                triggered_alerts.append({
                    "type": "ZONE_EMAIL",
                    "zone": zone.name,
                    "recipients": zone.recipient_emails,
                    "severity": prediction_risk,
                    "timestamp": datetime.now().isoformat()
                })
        except Exception as zone_alert_err:
            logger.warning("Zone alert dispatch error (non-critical): %s", zone_alert_err)

        # ⭐ SAVE TO DATABASE (PERSISTENCE)
        try:
            record = PredictionRecord(
                location_name=name,
                latitude=lat,  # Use resolved coordinates
                longitude=lon, # Use resolved coordinates
                overall_risk=predictions["overall_risk_level"],
                primary_threat=predictions["primary_threat"],
                pre_override_risk_level=predictions.get('pre_override_risk_level'),
                override_applied=predictions.get('override_applied', False),
                model_source=predictions.get('model_source'),
                raw_hazard_confidence=predictions.get('raw_hazard_confidence'),
                weather_data=predictions['current_weather'],
                risk_scores=predictions.get('all_hazard_scores', {
                    "fire": predictions["fire"]["confidence"],
                    "flood": predictions["flood"]["confidence"],
                    "cyclone": predictions["cyclone"]["confidence"],
                    "heatwave": predictions.get("heatwave", {}).get("confidence", 0),
                    "drought": predictions.get("drought", {}).get("confidence", 0),
                    "landslide": predictions.get("landslide", {}).get("confidence", 0),
                    "storm_surge": predictions.get("storm_surge", {}).get("confidence", 0),
                    "lightning": predictions.get("lightning", {}).get("confidence", 0),
                })
            )
            db.add(record)
            db.commit()
            HISTORY_CACHE.clear()
        except Exception as db_err:
            logger.warning("DB error (prediction not saved): %s", db_err)
            
        # ⚡ CACHE UPDATE (only cache if live weather was successfully retrieved)
        if current_weather.get('source') != 'Fallback':
            cache_key = f"{round(lat, 3)}_{round(lon, 3)}"
            PREDICTION_CACHE[cache_key] = {
                'timestamp': datetime.now(),
                'data': predictions
            }
            
        return predictions
        
    except HTTPException as http_e:
        raise http_e
    except Exception as e:
        _log_and_raise(e, "CRITICAL PREDICTION ERROR", detail="Prediction error")


@router.get("/api/hazards/technology")
async def get_hazards_technology(response: Response):
    """Public technology-chain metadata for all 8 hazards plus tracked cities orchestration."""
    response.headers["Cache-Control"] = "public, max-age=3600"
    return get_all_technology_metadata()


@router.get("/api/landslide/lhasa")
@limiter.limit("30/minute")
async def get_landslide_lhasa(request: Request, lat: float, lon: float):
    """Return cached NASA LHASA v2 (XGBoost NRT) landslide probability for a coordinate."""
    return get_lhasa_hazard(lat, lon)


@router.get("/api/drought/spei")
@limiter.limit("20/minute")
async def get_drought_spei(request: Request, lat: float, lon: float):
    """Return cached FAO-56 Penman-Monteith SPEI-1 / SPEI-3 summary for a coordinate."""
    summary = await get_cached_spei_summary(
        lat, lon, timeout=6.0, fetch_fn=get_spei_summary_for_location
    )
    if summary is None:
        return {
            "source": "unavailable",
            "spei_1": None,
            "spei_3": None,
            "spei_class": None,
            "water_balance_30d_mm": None,
            "water_balance_90d_mm": None,
            "baseline_years": 0,
            "location": {"lat": lat, "lon": lon},
        }
    return summary


@router.get("/api/alerts/official")
@limiter.limit("30/minute")
async def get_official_alerts(request: Request, lat: float, lon: float, name: str = ""):
    """Return active, non-expired official NDMA SACHET CAP v1.2 alerts for a coordinate."""
    return await get_official_alerts_for_location(lat=lat, lon=lon, location_name=name, timeout=3.0)


@router.get("/api/flood-extent")
@limiter.limit("20/minute")
async def get_flood_extent(request: Request, lat: float, lon: float, days: int = 5):
    """Return latest observed 20m Sentinel-1 SAR flood extent from Copernicus GFM (EODC STAC)."""
    if lat < -90.0 or lat > 90.0 or lon < -180.0 or lon > 180.0:
        raise HTTPException(status_code=422, detail="lat must be in [-90, 90] and lon in [-180, 180]")
    if days < 1 or days > 30:
        raise HTTPException(status_code=422, detail="days must be between 1 and 30")
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(gfm_service.get_gfm_flood_extent, lat, lon, days),
            timeout=10.0,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("GFM flood-extent route error (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Flood extent feed temporarily unavailable") from None


@router.get("/api/watchman")
@limiter.limit("20/minute")
async def get_watchman(request: Request, lat: float, lon: float, years: int = 5):
    """Return experimental 8-hazard statistical anomaly & feed-health report for a coordinate."""
    if years < 1 or years > 10:
        raise HTTPException(status_code=422, detail="years must be between 1 and 10")
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(watchman_service.get_watchman_report, lat, lon, years),
            timeout=15.0,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Watchman report error (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Watchman report temporarily unavailable") from None


@router.get("/api/predictions/history")
def get_all_predictions(limit: int = 50, db: Session = Depends(get_db)):
    """Fetch recent historical prediction records for map view/list"""
    now = datetime.now()
    cached = HISTORY_CACHE.get(limit)
    if cached and (now - cached["timestamp"]).total_seconds() < HISTORY_CACHE_TTL_SECONDS:
        return cached["data"]

    records = db.query(PredictionRecord).order_by(PredictionRecord.timestamp.desc()).limit(limit).all()
    payload = [
        {
            "id": r.id,
            "timestamp": r.timestamp.isoformat(),
            "name": r.location_name,
            "lat": r.latitude,
            "lon": r.longitude,
            "overall_risk": r.overall_risk,
            "primary_threat": r.primary_threat,
            "risk_scores": r.risk_scores,
            "weather": r.weather_data
        } for r in records
    ]
    HISTORY_CACHE[limit] = {"timestamp": now, "data": payload}
    return payload

