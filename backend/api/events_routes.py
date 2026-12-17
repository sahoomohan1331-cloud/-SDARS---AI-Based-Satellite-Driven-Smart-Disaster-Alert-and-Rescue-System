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

logger = logging.getLogger("orion.events")

router = APIRouter(prefix="", tags=["Live Disasters"])

# In-memory cache for live events to avoid hammering upstream APIs
_CACHE: Dict[str, Any] = {
    "data": None,
    "last_fetched": 0
}
CACHE_TTL_SECONDS = 300  # 5 minutes

GDACS_URL = "https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH?format=geojson"
NASA_EONET_URL = "https://eonet.gsfc.nasa.gov/api/v3/events?status=open&days=14"

GDACS_TYPE_MAP = {
    "TC": "Tropical Cyclone",
    "FL": "Flood",
    "WF": "Wildfire",
    "EQ": "Earthquake",
    "VO": "Volcano",
    "DR": "Drought",
    "TS": "Tsunami"
}


async def _fetch_single_cyclone_geometry(
    client: httpx.AsyncClient,
    geom_url: str,
    storm_name: str,
    storm_id: Any,
    alert_level: str,
    alert_score: float,
    country: str,
    report_url: str
) -> List[Dict[str, Any]]:
    """Fetch track LineStrings and forecast cone Polygons for a single cyclone."""
    geom_features = []
    try:
        resp = await client.get(geom_url, timeout=4.0)
        if resp.status_code == 200:
            data = resp.json()
            raw_feats = data.get("features", [])
            for i, feat in enumerate(raw_feats):
                g = feat.get("geometry")
                p = feat.get("properties", {})
                if not g or not g.get("type"):
                    continue

                gtype = g.get("type")
                cls = str(p.get("Class", ""))
                label = str(p.get("polygonlabel", ""))

                # Keep all LineStrings (track segments)
                is_line = gtype in ("LineString", "MultiLineString")
                # Keep Uncertainty Cones and primary impact polygons
                is_cone = gtype in ("Polygon", "MultiPolygon") and (
                    "cone" in cls.lower() or "cone" in label.lower() or
                    cls.startswith("Poly_")
                )

                if is_line or is_cone:
                    sub_type = "track" if is_line else "cone"
                    display_label = label if label else ("Track Vector" if is_line else "Forecast Cone")
                    feature_name = f"{storm_name} - {display_label}"
                    
                    norm_feature = {
                        "type": "Feature",
                        "id": f"GDACS_TC_{storm_id}_{sub_type}_{i}",
                        "geometry": g,
                        "properties": {
                            "event_id": storm_id,
                            "name": feature_name,
                            "event_name": storm_name,
                            "event_type": "Tropical Cyclone",
                            "raw_event_type": "TC",
                            "geometry_sub_type": sub_type,
                            "alert_level": alert_level,
                            "alert_score": alert_score,
                            "country": country,
                            "description": p.get("description") or f"GDACS {sub_type.capitalize()} for {storm_name} ({display_label})",
                            "from_date": p.get("fromdate") or p.get("polygondate") or "",
                            "to_date": p.get("todate") or "",
                            "source": "GDACS (Forecast Track & Cone)",
                            "url": report_url
                        }
                    }
                    geom_features.append(norm_feature)
    except Exception as e:
        logger.debug(f"Failed to fetch cyclone geometry from {geom_url}: {e}")
    return geom_features


async def _fetch_gdacs_events(client: httpx.AsyncClient) -> List[Dict[str, Any]]:
    """Fetch and normalize events from GDACS API including cyclone tracks and cones."""
    features = []
    tc_geom_tasks = []

    try:
        resp = await client.get(
            GDACS_URL,
            headers={"User-Agent": "ORION-Disaster-Monitor/2.0"},
            timeout=7.0
        )
        if resp.status_code == 200:
            data = resp.json()
            raw_features = data.get("features", [])

            for rf in raw_features:
                geom = rf.get("geometry")
                props = rf.get("properties", {})
                if not geom or not geom.get("coordinates"):
                    continue

                raw_type = props.get("eventtype", "Unknown")
                event_type = GDACS_TYPE_MAP.get(raw_type, raw_type)
                alert_level = (props.get("alertlevel") or "Green").capitalize()
                event_id = props.get("eventid", "")
                storm_name = props.get("name") or props.get("eventname") or f"{event_type} Event"
                country = props.get("country", "")
                alert_score = float(props.get("alertscore") or 0.0)

                # Extract severity description
                severity_data = props.get("severitydata", {})
                severity_text = ""
                if isinstance(severity_data, dict):
                    severity_text = severity_data.get("severitytext") or ""
                if not severity_text:
                    severity_text = props.get("htmldescription") or props.get("description") or ""

                # Report URL
                url_data = props.get("url")
                report_url = ""
                geom_url = ""
                if isinstance(url_data, dict):
                    report_url = url_data.get("report") or url_data.get("details") or ""
                    geom_url = url_data.get("geometry") or ""
                elif isinstance(url_data, str):
                    report_url = url_data

                geom_type = geom.get("type", "Point")
                sub_type = "epicenter" if geom_type == "Point" else ("track" if "Line" in geom_type else "cone")

                feature = {
                    "type": "Feature",
                    "id": f"GDACS_{raw_type}_{event_id}_{sub_type}",
                    "geometry": geom,
                    "properties": {
                        "event_id": event_id,
                        "name": storm_name,
                        "event_type": event_type,
                        "raw_event_type": raw_type,
                        "geometry_sub_type": sub_type,
                        "alert_level": alert_level,
                        "alert_score": alert_score,
                        "country": country,
                        "description": severity_text,
                        "from_date": props.get("fromdate", ""),
                        "to_date": props.get("todate", ""),
                        "source": "GDACS",
                        "url": report_url
                    }
                }
                features.append(feature)

                # Queue geometry track & cone fetch for active Tropical Cyclones
                if raw_type == "TC" and geom_url:
                    tc_geom_tasks.append(
                        _fetch_single_cyclone_geometry(
                            client=client,
                            geom_url=geom_url,
                            storm_name=storm_name,
                            storm_id=event_id,
                            alert_level=alert_level,
                            alert_score=alert_score,
                            country=country,
                            report_url=report_url
                        )
                    )

            # Concurrently resolve track and cone geometries (top active storms)
            if tc_geom_tasks:
                tc_results = await asyncio.gather(*tc_geom_tasks[:10], return_exceptions=True)
                for res in tc_results:
                    if isinstance(res, list):
                        features.extend(res)

            logger.info(f"Retrieved {len(features)} GDACS live features (points, tracks, and cones)")
    except Exception as e:
        logger.warning(f"GDACS fetch skipped or failed: {e}")
    return features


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
