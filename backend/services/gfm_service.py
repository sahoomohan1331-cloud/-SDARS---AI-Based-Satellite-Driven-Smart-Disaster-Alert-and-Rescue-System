"""
Copernicus Global Flood Monitoring (GFM) SAR Flood-Extent Service.

Queries the free, public EODC STAC API (collection ``GFM``) for recent
20 m Sentinel-1 SAR ensemble flood-extent items (DLR / TUW / LIST).
This is a validated external Earth-observation feed — NOT our own ML model.

Note on ``advisory_flags``:
Live EODC GFM responses expose ``advisory_flags`` as a Cloud-Optimized GeoTIFF
(``image/tiff; application=geotiff; profile=cloud-optimized``), not JSON.
When ``advisory_flags`` is not JSON (or cannot be read), we honestly return
``flood_detected=None`` and ``confidence="low"`` with the latest SAR pass
metadata and TiTiler ``tilejson`` / ``thumbnail`` URLs. We never fabricate
a pixel-level ``flood_detected`` flag or a disaster probability.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import weakref
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests

from services.circuit_breaker import breakers

logger = logging.getLogger("orion.gfm")

EODC_STAC_SEARCH_URL = "https://stac.eodc.eu/api/v1/search"
GFM_SOURCE_LABEL = "Copernicus GFM (Sentinel-1 SAR, 20m)"
GFM_ALGORITHMS = ["DLR", "TUW", "LIST"]
GFM_NOTE = "Observed SAR flood extent from Copernicus GFM — validated external system."

GFM_CACHE_TTL_SECONDS = 600.0       # 10 minutes
GFM_ERROR_TTL_SECONDS = 300.0       # 5 minutes negative cache
GFM_CACHE_MAX_ENTRIES = 200
GFM_BREAKER_NAME = "gfm"
GFM_BREAKER_COOLDOWN_SECONDS = 180.0
GFM_ADVISORY_MAX_BYTES = 100 * 1024

_GFM_CACHE: "OrderedDict[Tuple[float, float, int], Dict[str, Any]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_LOOP_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
    weakref.WeakKeyDictionary()
)


def _get_loop_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _LOOP_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _LOOP_LOCKS[loop] = lock
    return lock


def clear_gfm_cache() -> None:
    """Clear in-memory GFM response cache (useful in tests)."""
    with _CACHE_LOCK:
        _GFM_CACHE.clear()


def _cache_get(key: Tuple[float, float, int]) -> Tuple[bool, Optional[Dict[str, Any]]]:
    now = time.monotonic()
    with _CACHE_LOCK:
        entry = _GFM_CACHE.get(key)
        if entry is None:
            return False, None
        if (now - float(entry["ts"])) >= float(entry["ttl"]):
            _GFM_CACHE.pop(key, None)
            return False, None
        _GFM_CACHE.move_to_end(key)
        return True, entry["value"]


def _cache_set(key: Tuple[float, float, int], value: Dict[str, Any], ttl: float) -> None:
    with _CACHE_LOCK:
        _GFM_CACHE[key] = {"ts": time.monotonic(), "ttl": ttl, "value": value}
        _GFM_CACHE.move_to_end(key)
        while len(_GFM_CACHE) > GFM_CACHE_MAX_ENTRIES:
            _GFM_CACHE.popitem(last=False)


def _unavailable_response() -> Dict[str, Any]:
    return {
        "source": GFM_SOURCE_LABEL,
        "status": "unavailable",
        "confidence": "unavailable",
        "data": {
            "latest_pass": None,
            "age_hours": None,
            "stac_item_id": None,
            "algorithms": list(GFM_ALGORITHMS),
            "assets": None,
            "flood_detected": None,
            "note": GFM_NOTE,
        },
    }


def _parse_iso_utc(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    text = str(raw).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _try_parse_advisory_flags_json(asset: Optional[Dict[str, Any]]) -> Optional[bool]:
    """
    If ``advisory_flags`` declares JSON and returns a small (<100KB) JSON object
    with an explicit flood boolean/flag, return True/False. Otherwise return None.
    """
    if not isinstance(asset, dict):
        return None
    href = asset.get("href")
    media_type = str(asset.get("type") or "").lower()
    if not href or "json" not in media_type:
        return None
    try:
        resp = requests.get(
            href,
            headers={"User-Agent": "ORION-HazardMonitor/1.0", "Accept": "application/json"},
            timeout=5.0,
        )
        resp.raise_for_status()
        ct = str(resp.headers.get("content-type") or "").lower()
        if "json" not in ct or len(resp.content) >= GFM_ADVISORY_MAX_BYTES:
            return None
        payload = resp.json()
        if not isinstance(payload, dict):
            return None
        for key in ("flood_detected", "flooded", "flood_flag", "is_flooded"):
            if key in payload and isinstance(payload[key], bool):
                return payload[key]
        status_val = payload.get("status")
        if isinstance(status_val, str):
            norm = status_val.strip().lower()
            if norm in ("flood", "flooded", "detected"):
                return True
            if norm in ("no_flood", "clear", "normal"):
                return False
        return None
    except Exception as exc:
        logger.debug("GFM advisory_flags JSON check skipped: %s", type(exc).__name__)
        return None


def _select_latest_item(features: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not features:
        return None

    def _sort_key(item: Dict[str, Any]) -> Tuple[int, float]:
        dt = _parse_iso_utc((item.get("properties") or {}).get("datetime"))
        return (1, dt.timestamp()) if dt is not None else (0, 0.0)

    return max(features, key=_sort_key)


def get_gfm_flood_extent(lat: float, lon: float, days: int = 5) -> Dict[str, Any]:
    """
    Fetch the latest Copernicus GFM 20m Sentinel-1 SAR flood-extent STAC item
    near ``(lat, lon)`` within the trailing ``days`` window.
    Never raises; returns an honest ``unavailable`` payload on error or no pass.
    """
    key = (round(float(lat), 1), round(float(lon), 1), int(days))
    hit, cached = _cache_get(key)
    if hit and cached is not None:
        return cached

    if breakers.is_open(GFM_BREAKER_NAME):
        logger.debug("GFM breaker open — returning unavailable")
        return _unavailable_response()

    now = datetime.now(timezone.utc)
    start_iso = (now - timedelta(days=int(days))).strftime("%Y-%m-%dT00:00:00Z")
    end_iso = now.strftime("%Y-%m-%dT23:59:59Z")
    body = {
        "collections": ["GFM"],
        "bbox": [float(lon) - 0.1, float(lat) - 0.1, float(lon) + 0.1, float(lat) + 0.1],
        "datetime": f"{start_iso}/{end_iso}",
        "limit": 5,
    }

    try:
        resp = requests.post(
            EODC_STAC_SEARCH_URL,
            json=body,
            headers={"Content-Type": "application/json", "User-Agent": "ORION-HazardMonitor/1.0"},
            timeout=8.0,
        )
        resp.raise_for_status()
        payload = resp.json()
        breakers.record_success(GFM_BREAKER_NAME)
    except Exception as exc:
        logger.warning("GFM STAC search failed: %s", type(exc).__name__)
        breakers.record_failure(GFM_BREAKER_NAME, cooldown_seconds=GFM_BREAKER_COOLDOWN_SECONDS)
        res = _unavailable_response()
        _cache_set(key, res, ttl=GFM_ERROR_TTL_SECONDS)
        return res

    features = payload.get("features") if isinstance(payload, dict) else None
    item = _select_latest_item(features or [])
    if item is None:
        res = _unavailable_response()
        _cache_set(key, res, ttl=GFM_CACHE_TTL_SECONDS)
        return res

    props = item.get("properties") or {}
    latest_pass_raw = props.get("datetime")
    latest_dt = _parse_iso_utc(latest_pass_raw)
    age_hours = round(max(0.0, (now - latest_dt).total_seconds() / 3600.0), 1) if latest_dt else None

    raw_assets = item.get("assets") or {}
    assets_out: Dict[str, str] = {}
    for k in ("tilejson", "thumbnail", "advisory_flags"):
        a = raw_assets.get(k)
        if isinstance(a, dict) and a.get("href"):
            assets_out[k] = str(a["href"])

    flood_flag = _try_parse_advisory_flags_json(raw_assets.get("advisory_flags"))
    if flood_flag is not None:
        status = "detected" if flood_flag else "no_flood"
        if age_hours is not None and age_hours <= 72.0:
            confidence = "high"
        else:
            confidence = "medium"
    else:
        # Honest fallback: SAR item exists near point, but pixel-level flag wasn't JSON-readable
        status = "detected"
        confidence = "low"

    result = {
        "source": GFM_SOURCE_LABEL,
        "status": status,
        "confidence": confidence,
        "data": {
            "latest_pass": latest_pass_raw,
            "age_hours": age_hours,
            "stac_item_id": item.get("id"),
            "algorithms": list(GFM_ALGORITHMS),
            "assets": assets_out if assets_out else None,
            "flood_detected": flood_flag,
            "note": GFM_NOTE,
        },
    }
    _cache_set(key, result, ttl=GFM_CACHE_TTL_SECONDS)
    return result
