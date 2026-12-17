"""Live hydrological river discharge service using Open-Meteo GloFAS v4.

Queries real daily GloFAS river discharge (`river_discharge`, `river_discharge_mean`,
`river_discharge_max` in m^3/s) for monitored river coordinates, with an explicit
fallback flag when offline.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List

import requests

logger = logging.getLogger("orion.gauges")

OPEN_METEO_FLOOD_URL = "https://flood-api.open-meteo.com/v1/flood"
_CACHE_TTL_SECONDS = 900  # 15 minutes


def classify_discharge_status(discharge_m3s: float, mean_m3s: float) -> str:
    """Classify river flood status from current vs long-term GloFAS mean discharge."""
    if mean_m3s > 0:
        ratio = discharge_m3s / mean_m3s
        if ratio >= 2.0:
            return "DANGER"
        if ratio >= 1.4:
            return "ALERT"
    return "NORMAL"


class RiverGaugeService:
    """Batches GloFAS hydrology queries across river stations and caches results."""

    def __init__(self) -> None:
        self._cache: Dict[str, Any] = {"timestamp": 0.0, "data": {}}

    def fetch_glofas_discharge(
        self, stations: List[Dict[str, Any]], timeout: float = 2.0
    ) -> Dict[int, Dict[str, Any]]:
        """Return mapping of station_id -> live GloFAS discharge telemetry (or {} offline)."""
        if not stations:
            return {}

        now = time.time()
        cached_keys = set(self._cache.get("data", {}).keys())
        station_ids = {s["id"] for s in stations}
        if (now - self._cache.get("timestamp", 0.0)) < _CACHE_TTL_SECONDS and station_ids.issubset(cached_keys):
            return self._cache["data"]

        lats = ",".join(f"{float(s['latitude']):.4f}" for s in stations)
        lons = ",".join(f"{float(s['longitude']):.4f}" for s in stations)

        try:
            resp = requests.get(
                OPEN_METEO_FLOOD_URL,
                params={
                    "latitude": lats,
                    "longitude": lons,
                    "daily": "river_discharge,river_discharge_mean,river_discharge_max",
                    "past_days": 1,
                    "forecast_days": 1,
                },
                timeout=timeout,
            )
            resp.raise_for_status()
            payload = resp.json()

            # Single-point queries return dict; multi-point queries return list[dict]
            items = payload if isinstance(payload, list) else [payload]
            if len(items) != len(stations):
                return {}

            live_map: Dict[int, Dict[str, Any]] = {}
            for station, item in zip(stations, items):
                daily = item.get("daily", {})
                discharges = [v for v in (daily.get("river_discharge") or []) if v is not None]
                means = [v for v in (daily.get("river_discharge_mean") or []) if v is not None]
                maxes = [v for v in (daily.get("river_discharge_max") or []) if v is not None]

                if not discharges:
                    continue

                curr_q = float(discharges[-1])
                mean_q = float(means[-1]) if means else 0.0
                max_q = float(maxes[-1]) if maxes else curr_q
                flood_ratio = round(curr_q / mean_q, 2) if mean_q > 0 else None

                live_map[station["id"]] = {
                    "flow_rate_cumecs": round(curr_q, 2),
                    "glofas_mean_cumecs": round(mean_q, 2) if mean_q > 0 else None,
                    "glofas_max_cumecs": round(max_q, 2),
                    "flood_ratio": flood_ratio,
                    "glofas_status": classify_discharge_status(curr_q, mean_q),
                    "data_source": "Open-Meteo GloFAS Live Hydrology",
                }

            if live_map:
                self._cache = {"timestamp": now, "data": live_map}
            return live_map
        except Exception as exc:
            logger.debug("GloFAS hydrological API unavailable (%s); using SQLite baseline", exc)
            return {}


river_gauge_service = RiverGaugeService()
