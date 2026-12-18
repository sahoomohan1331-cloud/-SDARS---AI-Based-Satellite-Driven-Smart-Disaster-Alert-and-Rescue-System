"""
Live Disaster Events API Routes
Integrates real-time observational disaster feeds from GDACS (Global Disaster Alert and Coordination System)
and NASA EONET (Earth Observatory Natural Event Tracker).
Provides a unified GeoJSON FeatureCollection with Point epicenters, LineString storm tracks,
and Polygon forecast uncertainty cones for situational awareness on the ORION map.
"""

from fastapi import APIRouter
from typing import Dict, Any, List
from datetime import datetime, timezone
import time
import asyncio
import logging
import httpx

from services.gdacs_service import get_cached_gdacs_events

logger = logging.getLogger("orion.events")

router = APIRouter(prefix="", tags=["Live Disasters"])

# Combined GDACS + EONET GeoJSON cache (5-minute TTL) for the map endpoint.
_CACHE: Dict[str, Any] = {
    "data": None,
    "last_fetched": 0
}
CACHE_TTL_SECONDS = 300  # 5 minutes
NASA_EONET_URL = "https://eonet.gsfc.nasa.gov/api/v3/events?status=open&days=14"


async def _fetch_gdacs_events(client: httpx.AsyncClient) -> List[Dict[str, Any]]:
    """Fetch normalized GDACS events via shared cached service (empty list if offline)."""
    features = await get_cached_gdacs_events(client=client, timeout=7.0)
    return list(features) if features else []


async def _fetch_nasa_eonet_events(client: httpx.AsyncClient) -> List[Dict[str, Any]]:
    """Fetch and normalize open events from NASA EONET API."""
    features = []
    try:
        resp = await client.get(
            NASA_EONET_URL,
            headers={"User-Agent": "ORION-Disaster-Monitor/2.0"},
            timeout=5.0
        )
        if resp.status_code == 200:
            data = resp.json()
            for ev in data.get("events", []):
                geometries = ev.get("geometry", [])
                if not geometries:
                    continue
                latest_geom = geometries[-1]
                coords = latest_geom.get("coordinates", [])
                if not coords or len(coords) < 2:
                    continue

                categories = ev.get("categories", [{}])
                cat_title = categories[0].get("title", "Natural Event") if categories else "Natural Event"
                cat_id = categories[0].get("id", "event") if categories else "event"

                feature = {
                    "type": "Feature",
                    "id": f"EONET_{ev.get('id', '')}",
                    "geometry": {
                        "type": "Point",
                        "coordinates": coords
                    },
                    "properties": {
                        "event_id": ev.get("id"),
                        "name": ev.get("title", "Natural Event"),
                        "event_type": cat_title,
                        "raw_event_type": cat_id,
                        "geometry_sub_type": "epicenter",
                        "alert_level": "Orange",
                        "alert_score": 2.0,
                        "country": "",
                        "description": ev.get("description") or f"{cat_title} event recorded by NASA EONET",
                        "from_date": latest_geom.get("date", ""),
                        "to_date": "",
                        "source": "NASA EONET",
                        "url": ev.get("link", "")
                    }
                }
                features.append(feature)
            logger.info(f"Retrieved {len(features)} NASA EONET live events")
    except Exception as e:
        logger.warning(f"NASA EONET fetch skipped or failed: {e}")
    return features


def _get_fallback_events() -> List[Dict[str, Any]]:
    """Safe fallback events with Point, LineString (Track), and Polygon (Forecast Cone) if offline."""
    return [
        # 1. Cyclone Epicenter Point
        {
            "type": "Feature",
            "id": "OFFLINE_SAMPLE_TC_POINT",
            "geometry": {"type": "Point", "coordinates": [83.8, 12.8]},
            "properties": {
                "event_id": 1001,
                "name": "Tropical Cyclone MURASU-26",
                "event_type": "Tropical Cyclone",
                "raw_event_type": "TC",
                "geometry_sub_type": "epicenter",
                "alert_level": "Red",
                "alert_score": 3.0,
                "country": "India",
                "description": "Tropical Storm (maximum wind speed of 130 km/h)",
                "from_date": "2026-11-01T00:00:00",
                "to_date": "2026-11-01T12:00:00",
                "source": "GDACS (Baseline)",
                "url": "https://www.gdacs.org/"
            }
        },
        # 2. Cyclone Past/Forecast Track LineString
        {
            "type": "Feature",
            "id": "OFFLINE_SAMPLE_TC_TRACK",
            "geometry": {
                "type": "LineString",
                "coordinates": [
                    [86.0, 10.5],
                    [84.8, 11.6],
                    [83.8, 12.8],
                    [82.5, 14.2],
                    [81.2, 15.6],
                    [80.1, 16.8]
                ]
            },
            "properties": {
                "event_id": 1001,
                "name": "Tropical Cyclone MURASU-26 - Forecast Track Vector",
                "event_name": "Tropical Cyclone MURASU-26",
                "event_type": "Tropical Cyclone",
                "raw_event_type": "TC",
                "geometry_sub_type": "track",
                "alert_level": "Red",
                "alert_score": 3.0,
                "country": "India",
                "description": "Projected storm path (past observation to 72h forecast track)",
                "from_date": "2026-11-01T00:00:00",
                "to_date": "2026-11-04T00:00:00",
                "source": "GDACS (Forecast Track)",
                "url": "https://www.gdacs.org/"
            }
        },
        # 3. Cyclone Forecast Uncertainty Cone Polygon
        {
            "type": "Feature",
            "id": "OFFLINE_SAMPLE_TC_CONE",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[
                    [83.8, 12.8],
                    [83.2, 13.5],
                    [82.2, 14.8],
                    [81.0, 16.5],
                    [79.8, 17.5],
                    [79.2, 17.0],
                    [80.4, 15.8],
                    [81.6, 14.5],
                    [82.8, 13.2],
                    [83.8, 12.8]
                ]]
            },
            "properties": {
                "event_id": 1001,
                "name": "Tropical Cyclone MURASU-26 - Uncertainty Forecast Cone",
                "event_name": "Tropical Cyclone MURASU-26",
                "event_type": "Tropical Cyclone",
                "raw_event_type": "TC",
                "geometry_sub_type": "cone",
                "alert_level": "Red",
                "alert_score": 3.0,
                "country": "India",
                "description": "NHC/JTWC 72-hour forecast probability envelope",
                "from_date": "2026-11-01T00:00:00",
                "to_date": "2026-11-04T00:00:00",
                "source": "GDACS (Forecast Cone)",
                "url": "https://www.gdacs.org/"
            }
        },
        # 4. Regional Drought Baseline
        {
            "type": "Feature",
            "id": "OFFLINE_SAMPLE_DROUGHT",
            "geometry": {"type": "Point", "coordinates": [12.876, 48.127]},
            "properties": {
                "event_id": 1002,
                "name": "Central European Drought",
                "event_type": "Drought",
                "raw_event_type": "DR",
                "geometry_sub_type": "epicenter",
                "alert_level": "Orange",
                "alert_score": 2.0,
                "country": "Central Europe",
                "description": "Severe agricultural soil moisture deficit",
                "from_date": "2026-10-15T00:00:00",
                "to_date": "2026-11-01T00:00:00",
                "source": "GDACS (Baseline)",
                "url": "https://www.gdacs.org/"
            }
        }
    ]


@router.get("/api/live-disasters")
async def get_live_disasters():
    """
    Fetch active global disaster events from GDACS and NASA EONET.
    Returns a unified GeoJSON FeatureCollection containing Point epicenters,
    LineString cyclone tracks, and Polygon forecast cones with 5-minute caching.
    """
    now = time.time()
    
    # Check cache first
    if _CACHE["data"] is not None and (now - _CACHE["last_fetched"]) < CACHE_TTL_SECONDS:
        cached_copy = dict(_CACHE["data"])
        cached_copy["metadata"]["cached"] = True
        return cached_copy

    features: List[Dict[str, Any]] = []
    
    try:
        async with httpx.AsyncClient(timeout=9.0) as client:
            results = await asyncio.gather(
                _fetch_gdacs_events(client),
                _fetch_nasa_eonet_events(client),
                return_exceptions=True
            )
            
            # Combine GDACS results
            gdacs_res = results[0]
            if isinstance(gdacs_res, list):
                features.extend(gdacs_res)
                
            # Combine EONET results (deduplicating by title)
            eonet_res = results[1]
            if isinstance(eonet_res, list):
                existing_names = {f["properties"]["name"].lower() for f in features}
                for ef in eonet_res:
                    if ef["properties"]["name"].lower() not in existing_names:
                        features.append(ef)
    except Exception as e:
        logger.warning(f"Error fetching live disasters from upstream: {e}")

    # Fallback to cache if request yielded no events and cache exists
    if not features and _CACHE["data"] is not None:
        stale_copy = dict(_CACHE["data"])
        stale_copy["metadata"]["stale"] = True
        return stale_copy

    # If completely empty (e.g. initial start offline), provide baseline
    if not features:
        features = _get_fallback_events()

    iso_now = datetime.now(timezone.utc).isoformat()
    feature_collection = {
        "type": "FeatureCollection",
        "metadata": {
            "generated_at": iso_now,
            "total_events": len(features),
            "sources": ["GDACS (Points, Tracks, Cones)", "NASA EONET"],
            "cached": False
        },
        "features": features
    }

    # Update cache
    _CACHE["data"] = feature_collection
    _CACHE["last_fetched"] = now

    return feature_collection
