"""
Shared GDACS Tropical Cyclone & Global Disaster Event Service.

Provides:
- Non-blocking async fetch from the GDACS GeoJSON search API with a 15-minute
  in-memory TTL cache and per-event-loop asyncio.Lock to prevent cache stampedes.
- Preserves raw GDACS `iscurrent` and `severitydata.severity` (max_wind_kmh)
  fields and derives Saffir-Simpson category bands.
- Spatial helper for filtering active (`iscurrent == True`) tropical cyclones
  within 1000 km of a target coordinate and testing Polygon/MultiPolygon cone inclusion.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
import weakref
from typing import Any, Dict, List, Optional, Tuple, Union

import httpx

logger = logging.getLogger("orion.gdacs")

GDACS_URL = "https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH?format=geojson"
GDACS_CACHE_TTL_SECONDS = 900  # 15 minutes
MAX_CYCLONE_DISTANCE_KM = 1000.0
MAX_TC_GEOMETRY_FETCHES = 10

GDACS_TYPE_MAP = {
    "TC": "Tropical Cyclone",
    "FL": "Flood",
    "WF": "Wildfire",
    "EQ": "Earthquake",
    "VO": "Volcano",
    "DR": "Drought",
    "TS": "Tsunami",
}

_GDACS_CACHE: Dict[str, Any] = {
    "features": None,
    "fetched_at": 0.0,
}

# Store one asyncio.Lock per running event loop so sequential TestClient/asyncio.run
# calls in tests do not collide with locks bound to closed loops.
_LOOP_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
    weakref.WeakKeyDictionary()
)


def _get_cache_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _LOOP_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _LOOP_LOCKS[loop] = lock
    return lock


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS84 points in kilometers."""
    r_km = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(dlambda / 2.0) ** 2)
    )
    return 2.0 * r_km * math.asin(min(1.0, math.sqrt(a)))


def _derive_saffir_simpson_category(
    max_wind_kmh: Optional[float],
) -> Optional[Union[int, str]]:
    """Map sustained wind speed (km/h) to TD / TS / Saffir-Simpson 1-5."""
    if max_wind_kmh is None:
        return None
    if max_wind_kmh < 63:
        return "TD"
    if max_wind_kmh < 119:
        return "TS"
    if max_wind_kmh < 154:
        return 1
    if max_wind_kmh < 178:
        return 2
    if max_wind_kmh < 210:
        return 3
    if max_wind_kmh < 250:
        return 4
    return 5


def _point_in_ring(lon: float, lat: float, ring: List[Any]) -> bool:
    """Ray-casting point-in-ring check using GeoJSON [lon, lat] coordinate pairs."""
    if not isinstance(ring, list) or len(ring) < 3:
        return False
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi_raw, yi_raw = ring[i][0], ring[i][1]
        xj_raw, yj_raw = ring[j][0], ring[j][1]
        xi, yi = float(xi_raw), float(yi_raw)
        xj, yj = float(xj_raw), float(yj_raw)
        if ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) + 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def _point_in_geojson_polygon(lon: float, lat: float, geometry: Dict[str, Any]) -> bool:
    """Check whether (lon, lat) lies inside a GeoJSON Polygon or MultiPolygon (with holes)."""
    if not isinstance(geometry, dict):
        return False
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    if not coords:
        return False

    polygons = [coords] if gtype == "Polygon" else (coords if gtype == "MultiPolygon" else [])
    for poly in polygons:
        if not isinstance(poly, list) or not poly:
            continue
        if _point_in_ring(lon, lat, poly[0]):
            in_hole = any(_point_in_ring(lon, lat, hole) for hole in poly[1:])
            if not in_hole:
                return True
    return False


def _parse_max_wind_kmh(raw_type: str, severity_data: Any) -> Optional[float]:
    if raw_type != "TC" or not isinstance(severity_data, dict):
        return None
    raw_sev = severity_data.get("severity")
    if raw_sev is None:
        return None
    try:
        return round(float(raw_sev), 1)
    except (TypeError, ValueError):
        return None


async def fetch_single_cyclone_geometry(
    client: httpx.AsyncClient,
    geom_url: str,
    storm_name: str,
    storm_id: Any,
    alert_level: str,
    alert_score: float,
    country: str,
    report_url: str,
    is_current: bool = False,
    max_wind_kmh: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Fetch track LineStrings and forecast cone Polygons for a single cyclone."""
    geom_features: List[Dict[str, Any]] = []
    category = _derive_saffir_simpson_category(max_wind_kmh)
    try:
        resp = await client.get(geom_url, timeout=2.5)
        if resp.status_code != 200:
            return geom_features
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

            is_line = gtype in ("LineString", "MultiLineString")
            is_cone = gtype in ("Polygon", "MultiPolygon") and (
                "cone" in cls.lower()
                or "cone" in label.lower()
                or cls.startswith("Poly_")
            )
            if not (is_line or is_cone):
                continue

            sub_type = "track" if is_line else "cone"
            display_label = label if label else ("Track Vector" if is_line else "Forecast Cone")
            geom_features.append(
                {
                    "type": "Feature",
                    "id": f"GDACS_TC_{storm_id}_{sub_type}_{i}",
                    "geometry": g,
                    "properties": {
                        "event_id": storm_id,
                        "name": f"{storm_name} - {display_label}",
                        "event_name": storm_name,
                        "event_type": "Tropical Cyclone",
                        "raw_event_type": "TC",
                        "geometry_sub_type": sub_type,
                        "alert_level": alert_level,
                        "alert_score": alert_score,
                        "iscurrent": is_current,
                        "max_wind_kmh": max_wind_kmh,
                        "category": category,
                        "country": country,
                        "description": p.get("description")
                        or f"GDACS {sub_type.capitalize()} for {storm_name} ({display_label})",
                        "from_date": p.get("fromdate") or p.get("polygondate") or "",
                        "to_date": p.get("todate") or "",
                        "source": "GDACS (Forecast Track & Cone)",
                        "url": report_url,
                    },
                }
            )
    except Exception as exc:
        logger.debug("Failed to fetch cyclone geometry from %s: %s", geom_url, exc)
    return geom_features


async def _fetch_gdacs_upstream(
    client: httpx.AsyncClient,
    fetch_timeout: float = 2.8,
) -> Optional[List[Dict[str, Any]]]:
    """
    Fetch and normalize events from GDACS API.

    Returns None when the upstream HTTP call fails or returns non-200 so callers
    can distinguish upstream outages ('unavailable') from 200 OK with 0 storms.
    Detailed cyclone track/cone geometry is only fetched for active
    (iscurrent == True) storms, avoiding un-awaited coroutine leaks and redundant
    geometry requests for archived cyclones.
    """
    features: List[Dict[str, Any]] = []
    tc_geom_specs: List[Dict[str, Any]] = []

    try:
        resp = await client.get(
            GDACS_URL,
            headers={"User-Agent": "ORION-Disaster-Monitor/2.0"},
            timeout=fetch_timeout,
        )
        if resp.status_code != 200:
            logger.warning("GDACS HTTP %s", resp.status_code)
            return None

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
            is_current = str(props.get("iscurrent", "")).lower() == "true"

            severity_data = props.get("severitydata", {})
            max_wind_kmh = _parse_max_wind_kmh(raw_type, severity_data)
            category = _derive_saffir_simpson_category(max_wind_kmh)

            severity_text = ""
            if isinstance(severity_data, dict):
                severity_text = severity_data.get("severitytext") or ""
            if not severity_text:
                severity_text = props.get("htmldescription") or props.get("description") or ""

            url_data = props.get("url")
            report_url = ""
            geom_url = ""
            if isinstance(url_data, dict):
                report_url = url_data.get("report") or url_data.get("details") or ""
                geom_url = url_data.get("geometry") or ""
            elif isinstance(url_data, str):
                report_url = url_data

            geom_type = geom.get("type", "Point")
            sub_type = (
                "epicenter"
                if geom_type == "Point"
                else ("track" if "Line" in geom_type else "cone")
            )

            features.append(
                {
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
                        "iscurrent": is_current,
                        "max_wind_kmh": max_wind_kmh,
                        "category": category,
                        "country": country,
                        "description": severity_text,
                        "from_date": props.get("fromdate", ""),
                        "to_date": props.get("todate", ""),
                        "source": "GDACS",
                        "url": report_url,
                    },
                }
            )

            # Queue geometry specs (NOT un-awaited coroutine objects) ONLY for active cyclones
            if (
                raw_type == "TC"
                and is_current
                and geom_url
                and len(tc_geom_specs) < MAX_TC_GEOMETRY_FETCHES
            ):
                tc_geom_specs.append(
                    {
                        "geom_url": geom_url,
                        "storm_name": storm_name,
                        "storm_id": event_id,
                        "alert_level": alert_level,
                        "alert_score": alert_score,
                        "country": country,
                        "report_url": report_url,
                        "is_current": is_current,
                        "max_wind_kmh": max_wind_kmh,
                    }
                )

        if tc_geom_specs:
            tc_coros = [fetch_single_cyclone_geometry(client=client, **spec) for spec in tc_geom_specs]
            tc_results = await asyncio.gather(*tc_coros, return_exceptions=True)
            for res in tc_results:
                if isinstance(res, list):
                    features.extend(res)

        logger.info("Retrieved %d GDACS live features", len(features))
        return features
    except Exception as exc:
        logger.warning("GDACS fetch skipped or failed: %s", exc)
        return None


async def get_cached_gdacs_events(
    client: Optional[httpx.AsyncClient] = None,
    timeout: float = 3.0,
) -> Optional[List[Dict[str, Any]]]:
    """
    Return cached GDACS features (15-minute TTL) or fetch with stampede lock + timeout.

    Returns None when GDACS is unavailable or exceeds the timeout cleanly without
    stalling callers.
    """
    now = time.time()
    if (
        _GDACS_CACHE["features"] is not None
        and (now - _GDACS_CACHE["fetched_at"]) < GDACS_CACHE_TTL_SECONDS
    ):
        return _GDACS_CACHE["features"]

    lock = _get_cache_lock()

    async def _fetch_under_lock() -> Optional[List[Dict[str, Any]]]:
        async with lock:
            inner_now = time.time()
            if (
                _GDACS_CACHE["features"] is not None
                and (inner_now - _GDACS_CACHE["fetched_at"]) < GDACS_CACHE_TTL_SECONDS
            ):
                return _GDACS_CACHE["features"]

            http_timeout = max(0.5, timeout - 0.1)
            if client is not None:
                fetched = await _fetch_gdacs_upstream(client, fetch_timeout=http_timeout)
            else:
                async with httpx.AsyncClient(timeout=timeout) as owned_client:
                    fetched = await _fetch_gdacs_upstream(owned_client, fetch_timeout=http_timeout)

            if fetched is not None:
                _GDACS_CACHE["features"] = fetched
                _GDACS_CACHE["fetched_at"] = time.time()
            return fetched

    try:
        return await asyncio.wait_for(_fetch_under_lock(), timeout=timeout)
    except asyncio.TimeoutError:
        logger.warning("GDACS fetch exceeded %.1fs cold timeout", timeout)
        return None
    except Exception as exc:
        logger.warning("GDACS cached fetch failed: %s", exc)
        return None


async def get_cyclone_summary_for_location(
    lat: float,
    lon: float,
    max_distance_km: float = MAX_CYCLONE_DISTANCE_KM,
    timeout: float = 3.0,
) -> Optional[Dict[str, Any]]:
    """
    Evaluate active (iscurrent == True) GDACS Tropical Cyclones near (lat, lon).

    Returns:
        None if GDACS feed failed/timed out -> caller sets confidence='unavailable'.
        Dict with storm summary if active storm is within max_distance_km or its
        forecast cone includes (lat, lon).
        Dict with active_nearby=False and null storm fields if GDACS succeeded with
        zero nearby active storms -> caller sets confidence='low'.
    """
    features = await get_cached_gdacs_events(timeout=timeout)
    if features is None:
        return None

    cones_by_storm: Dict[Any, List[Dict[str, Any]]] = {}
    active_epicenters: List[Dict[str, Any]] = []

    for feat in features:
        props = feat.get("properties", {})
        if props.get("raw_event_type") != "TC":
            continue
        sub_type = props.get("geometry_sub_type")
        event_id = props.get("event_id")
        if sub_type == "cone":
            cones_by_storm.setdefault(event_id, []).append(feat.get("geometry") or {})
        elif sub_type == "epicenter" and props.get("iscurrent") is True:
            active_epicenters.append(feat)

    best_match: Optional[Tuple[float, Dict[str, Any]]] = None
    for epi in active_epicenters:
        geom = epi.get("geometry") or {}
        coords = geom.get("coordinates") or []
        if len(coords) < 2:
            continue
        storm_lon, storm_lat = float(coords[0]), float(coords[1])
        dist_km = round(_haversine_km(lat, lon, storm_lat, storm_lon), 1)
        props = epi.get("properties", {})
        storm_cones = cones_by_storm.get(props.get("event_id"), [])
        in_cone = any(_point_in_geojson_polygon(lon, lat, cone_g) for cone_g in storm_cones)

        if dist_km <= max_distance_km or in_cone:
            candidate = {
                "available": True,
                "active_nearby": True,
                "nearest_storm_name": props.get("name"),
                "category": props.get("category"),
                "max_wind_kmh": props.get("max_wind_kmh"),
                "alert_level": props.get("alert_level"),
                "distance_km": dist_km,
                # GDACS LineString tracks inherit storm-level from_date/to_date rather
                # than per-waypoint forecast timestamps, so landfall ETA is not derivable.
                "landfall_eta_hours": None,
                "cone_includes_location": in_cone,
                "raw_source_url": props.get("url") or None,
            }
            if best_match is None or dist_km < best_match[0]:
                best_match = (dist_km, candidate)

    if best_match is not None:
        return best_match[1]

    return {
        "available": True,
        "active_nearby": False,
        "nearest_storm_name": None,
        "category": None,
        "max_wind_kmh": None,
        "alert_level": None,
        "distance_km": None,
        "landfall_eta_hours": None,
        "cone_includes_location": False,
        "raw_source_url": None,
    }
