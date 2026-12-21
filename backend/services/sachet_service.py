"""
Shared NDMA SACHET (India CAP v1.2) Official Disaster Alert Service.

Fetches active official warnings issued by IMD, CWC, INCOIS, DGRE, and FSI
via the public NDMA SACHET feeds:
- Feed listing pages currently return HTML (text/html) containing
  FetchXMLFile?identifier=<digits> links; XML <item><link> feeds are also supported.
- Individual alert XML files conform to OASIS CAP v1.2 and return ETags, so we
  cache parsed alerts per identifier and send If-None-Match on refresh.
- Expired (cap:expires <= now), cancelled (msgType == Cancel), and non-Actual
  alerts are strictly excluded so stale advisories are never reported as active.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import weakref
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger("orion.sachet")

SACHET_BASE_URL = "https://sachet.ndma.gov.in/cap_public_website"
SACHET_INDIA_RSS_URL = f"{SACHET_BASE_URL}/rss/rss_india.xml"
SACHET_ODISHA_RSS_URL = f"{SACHET_BASE_URL}/rss/rss_odisha.xml"
SACHET_CACHE_TTL_SECONDS = 600  # 10 minutes
MAX_ALERT_XML_FETCHES = 10

_CAP_NS = {"cap": "urn:oasis:names:tc:emergency:cap:1.2"}
_IDENTIFIER_RE = re.compile(r"FetchXMLFile\?identifier=(\d+)")
_SAFE_USER_AGENT = "ORION-HazardMonitor/1.0"

_HAZARD_KEYWORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("storm_surge", ("storm surge", "coastal flooding", "high wave", "swell surge")),
    ("cyclone", ("cyclone", "cyclonic", "tropical storm", "deep depression")),
    ("flood", ("flood", "inundation", "river ", "above normal")),
    ("heatwave", ("heat wave", "heatwave", "extreme heat", "severe heat")),
    ("lightning", ("lightning", "thunderstorm", "squall", "thundersquall")),
    ("landslide", ("landslide", "mudslide", "landslip", "avalanche")),
    ("drought", ("drought", "dry spell")),
    ("fire", ("forest fire", "wildfire", "bushfire")),
)

_SACHET_CACHE: Dict[str, Dict[str, Any]] = {}
_XML_CACHE: Dict[str, Dict[str, Any]] = {}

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


def is_in_india(lat: float, lon: float) -> bool:
    return 6.0 <= lat <= 37.5 and 68.0 <= lon <= 97.5


def is_in_odisha(lat: float, lon: float) -> bool:
    return 17.7 <= lat <= 22.7 and 81.2 <= lon <= 87.6


def _xml_text(elem: ET.Element, tag: str) -> str:
    found = elem.find(f"cap:{tag}", _CAP_NS)
    if found is None:
        found = elem.find(tag)
    return (found.text or "").strip() if found is not None else ""


def parse_sachet_feed_identifiers(body: str, limit: int = MAX_ALERT_XML_FETCHES) -> List[str]:
    """Extract unique numeric SACHET alert identifiers from HTML or RSS feed body."""
    seen: set[str] = set()
    ids: List[str] = []
    for match in _IDENTIFIER_RE.finditer(body or ""):
        ident = match.group(1)
        if ident not in seen:
            seen.add(ident)
            ids.append(ident)
            if len(ids) >= limit:
                break
    return ids


def _parse_iso_datetime(raw: str) -> Optional[datetime]:
    if not raw:
        return None
    normalized = raw.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_cap_polygons(info_elem: ET.Element) -> List[List[Tuple[float, float]]]:
    """Parse CAP <polygon> elements formatted as 'lat,lon lat,lon ...'."""
    polygons: List[List[Tuple[float, float]]] = []
    area_elems = info_elem.findall("cap:area", _CAP_NS) or info_elem.findall("area")
    for area in area_elems:
        poly_elems = area.findall("cap:polygon", _CAP_NS) or area.findall("polygon")
        for poly in poly_elems:
            raw = (poly.text or "").strip()
            if not raw:
                continue
            pts: List[Tuple[float, float]] = []
            for pair in raw.split():
                parts = pair.split(",")
                if len(parts) != 2:
                    continue
                try:
                    pts.append((float(parts[0]), float(parts[1])))
                except ValueError:
                    continue
            if len(pts) >= 3:
                polygons.append(pts)
    return polygons


def _point_in_latlon_ring(lat: float, lon: float, ring: List[Tuple[float, float]]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        yi, xi = ring[i]
        yj, xj = ring[j]
        if ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) + 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def map_cap_event_to_hazards(event: str, headline: str = "") -> List[str]:
    """Map official CAP event/headline text to ORION hazard keys."""
    haystack = f" {event} {headline} ".lower()
    matched = [
        hazard
        for hazard, keywords in _HAZARD_KEYWORDS
        if any(kw in haystack for kw in keywords)
    ]
    return matched


def parse_cap_alert_xml(xml_bytes: bytes) -> Optional[Dict[str, Any]]:
    """Parse OASIS CAP v1.2 XML safely into a normalized dictionary."""
    if not xml_bytes:
        return None
    head = xml_bytes[:512].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
        logger.warning("Rejected CAP XML containing DTD/ENTITY declaration")
        return None
    try:
        root = ET.fromstring(xml_bytes)  # noqa: S314 - DOCTYPE/ENTITY explicitly rejected above
    except ET.ParseError as exc:
        logger.warning("Failed to parse CAP XML: %s", exc)
        return None

    info = root.find("cap:info", _CAP_NS)
    if info is None:
        info = root.find("info")
    if info is None:
        return None

    area_descs: List[str] = []
    area_elems = info.findall("cap:area", _CAP_NS) or info.findall("area")
    for area in area_elems:
        desc = _xml_text(area, "areaDesc")
        if desc:
            area_descs.append(desc)

    event = _xml_text(info, "event")
    headline = _xml_text(info, "headline")
    expires_raw = _xml_text(info, "expires")
    polygons = _parse_cap_polygons(info)

    return {
        "identifier": _xml_text(root, "identifier"),
        "sender": _xml_text(root, "sender"),
        "sent": _xml_text(root, "sent"),
        "status": _xml_text(root, "status"),
        "msg_type": _xml_text(root, "msgType"),
        "event": event,
        "hazards": map_cap_event_to_hazards(event, headline),
        "urgency": _xml_text(info, "urgency"),
        "severity": _xml_text(info, "severity"),
        "certainty": _xml_text(info, "certainty"),
        "effective": _xml_text(info, "effective"),
        "onset": _xml_text(info, "onset"),
        "expires": expires_raw,
        "headline": headline,
        "description": _xml_text(info, "description"),
        "instruction": _xml_text(info, "instruction"),
        "area_desc": "; ".join(area_descs),
        "polygons": polygons,
    }


def is_alert_active(alert: Dict[str, Any], now_utc: Optional[datetime] = None) -> bool:
    """Return True only for non-expired Actual non-Cancel CAP alerts."""
    if not alert:
        return False
    status = (alert.get("status") or "").lower()
    if status and status != "actual":
        return False
    msg_type = (alert.get("msg_type") or "").lower()
    if msg_type == "cancel":
        return False
    expires_dt = _parse_iso_datetime(alert.get("expires") or "")
    if expires_dt is None:
        return False
    ref_now = now_utc or datetime.now(timezone.utc)
    return expires_dt > ref_now


def _public_alert_view(alert: Dict[str, Any], match_type: Optional[str] = None) -> Dict[str, Any]:
    view = {
        "identifier": alert.get("identifier"),
        "sender": alert.get("sender"),
        "event": alert.get("event"),
        "hazards": alert.get("hazards") or [],
        "severity": alert.get("severity"),
        "urgency": alert.get("urgency"),
        "certainty": alert.get("certainty"),
        "effective": alert.get("effective"),
        "expires": alert.get("expires"),
        "headline": alert.get("headline"),
        "description": alert.get("description"),
        "instruction": alert.get("instruction"),
        "area_desc": alert.get("area_desc"),
        "has_polygon": bool(alert.get("polygons")),
    }
    if match_type is not None:
        view["match_type"] = match_type
    return view


def match_alerts_for_location(
    alerts: List[Dict[str, Any]],
    lat: float,
    lon: float,
    location_name: str = "",
) -> List[Dict[str, Any]]:
    """Match active CAP alerts to (lat, lon, location_name) via polygon or locality text."""
    # Only match tokens from the first comma-separated locality segment so a shared
    # state/country suffix (e.g. "Bhubaneswar, Odisha") never matches a different district.
    primary_locality = (location_name or "").split(",", 1)[0]
    tokens = [
        tok
        for tok in re.split(r"[/\-\s]+", primary_locality.lower())
        if len(tok) >= 4
        and tok not in {"india", "city", "town", "district", "state", "sector", "odisha"}
    ]
    matched: List[Dict[str, Any]] = []
    for alert in alerts:
        polygons = alert.get("polygons") or []
        if polygons and any(_point_in_latlon_ring(lat, lon, ring) for ring in polygons):
            matched.append(_public_alert_view(alert, match_type="polygon"))
            continue
        if tokens:
            area_haystack = f"{alert.get('area_desc', '')} {alert.get('headline', '')}".lower()
            if any(re.search(rf"\b{re.escape(tok)}\b", area_haystack) for tok in tokens):
                matched.append(_public_alert_view(alert, match_type="area_text"))
    return matched


async def _fetch_single_cap_alert(
    client: httpx.AsyncClient,
    identifier: str,
) -> Optional[Dict[str, Any]]:
    cached = _XML_CACHE.get(identifier)
    headers = {"User-Agent": _SAFE_USER_AGENT}
    if cached and cached.get("etag"):
        headers["If-None-Match"] = cached["etag"]
    url = f"{SACHET_BASE_URL}/FetchXMLFile?identifier={identifier}"
    try:
        resp = await client.get(url, headers=headers)
        if resp.status_code == 304 and cached and cached.get("alert") is not None:
            return cached["alert"]
        if resp.status_code != 200:
            return None
        parsed = parse_cap_alert_xml(resp.content)
        if parsed is not None:
            _XML_CACHE[identifier] = {
                "etag": resp.headers.get("ETag"),
                "alert": parsed,
            }
        return parsed
    except Exception as exc:
        logger.warning("SACHET CAP XML fetch failed for %s: %s", identifier, exc)
        return None


async def get_cached_sachet_alerts(
    scope: str = "odisha",
    timeout: float = 3.0,
) -> Optional[Dict[str, Any]]:
    """
    Fetch and cache active SACHET CAP alerts for 'odisha' or 'india'.
    Returns dict with {'alerts', 'expired_omitted', 'scope', 'fetched_at'} or None on error.
    """
    norm_scope = "odisha" if scope == "odisha" else "india"
    now_ts = time.monotonic()
    entry = _SACHET_CACHE.get(norm_scope)
    if entry and (now_ts - entry["fetched_at"]) < SACHET_CACHE_TTL_SECONDS:
        return entry["payload"]

    lock = _get_cache_lock()
    try:
        async with asyncio.timeout(timeout):
            async with lock:
                entry = _SACHET_CACHE.get(norm_scope)
                if entry and (time.monotonic() - entry["fetched_at"]) < SACHET_CACHE_TTL_SECONDS:
                    return entry["payload"]
                feed_url = SACHET_ODISHA_RSS_URL if norm_scope == "odisha" else SACHET_INDIA_RSS_URL
                async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                    feed_resp = await client.get(feed_url, headers={"User-Agent": _SAFE_USER_AGENT})
                    if feed_resp.status_code != 200:
                        logger.warning("SACHET %s feed returned HTTP %s", norm_scope, feed_resp.status_code)
                        return entry["payload"] if entry else None
                    identifiers = parse_sachet_feed_identifiers(feed_resp.text, limit=MAX_ALERT_XML_FETCHES)
                    fetched = await asyncio.gather(
                        *[_fetch_single_cap_alert(client, ident) for ident in identifiers]
                    )

                now_utc = datetime.now(timezone.utc)
                active_alerts: List[Dict[str, Any]] = []
                expired_omitted = 0
                for item in fetched:
                    if item is None:
                        continue
                    if is_alert_active(item, now_utc=now_utc):
                        active_alerts.append(item)
                    else:
                        expired_omitted += 1

                payload = {
                    "scope": norm_scope,
                    "source_url": feed_url,
                    "alerts": active_alerts,
                    "expired_omitted": expired_omitted,
                    "fetched_at": datetime.now(timezone.utc).isoformat(),
                }
                _SACHET_CACHE[norm_scope] = {
                    "fetched_at": time.monotonic(),
                    "payload": payload,
                }
                return payload
    except TimeoutError:
        logger.warning("SACHET %s fetch timed out after %.1fs", norm_scope, timeout)
        return entry["payload"] if entry else None
    except Exception as exc:
        logger.warning("SACHET %s fetch error: %s", norm_scope, exc)
        return entry["payload"] if entry else None


async def get_official_alerts_for_location(
    lat: float,
    lon: float,
    location_name: str = "",
    timeout: float = 3.0,
) -> Dict[str, Any]:
    """Return structured official NDMA SACHET CAP alert summary for a coordinate."""
    if not is_in_india(lat, lon):
        return {
            "source": "NDMA SACHET (CAP v1.2)",
            "coverage": "outside_india",
            "status": "outside_coverage",
            "active_alert_count": 0,
            "expired_omitted": 0,
            "matched_alerts": [],
        }

    scope = "odisha" if is_in_odisha(lat, lon) else "india"
    cached = await get_cached_sachet_alerts(scope=scope, timeout=timeout)
    if cached is None:
        return {
            "source": "NDMA SACHET (CAP v1.2)",
            "coverage": scope,
            "status": "unavailable",
            "active_alert_count": 0,
            "expired_omitted": 0,
            "matched_alerts": [],
        }

    active_alerts = cached.get("alerts") or []
    matched = match_alerts_for_location(active_alerts, lat, lon, location_name)
    return {
        "source": "NDMA SACHET (CAP v1.2)",
        "coverage": scope,
        "status": "ok",
        "fetched_at": cached.get("fetched_at"),
        "active_alert_count": len(active_alerts),
        "expired_omitted": int(cached.get("expired_omitted") or 0),
        "matched_alerts": matched,
    }
