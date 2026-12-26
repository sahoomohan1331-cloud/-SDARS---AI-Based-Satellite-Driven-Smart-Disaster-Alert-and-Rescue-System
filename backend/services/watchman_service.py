"""
Watchman — Experimental Statistical Anomaly & Feed-Health Monitor (Path 3 MVP).

Compares current/forecast meteorological and hydrological observations against
a multi-year seasonal baseline (±15 day-of-year window from Open-Meteo Archive
daily data) across all 8 ORION hazards, and reports per-feed data health.

Watchman does NOT predict disasters and NEVER outputs a disaster probability.
It reports statistical anomaly tiers (NORMAL / ELEVATED / EXTREME / UNAVAILABLE)
plus plain-English driver strings and a per-feed data_health map.
"""

from __future__ import annotations

import asyncio
import logging
import math
import threading
import time
import weakref
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Coroutine, Dict, List, Optional, Sequence, Tuple

import requests

from data_collectors.satellite_collector import SatelliteDataCollector
from data_collectors.weather_collector import WeatherDataCollector
from services import gdacs_service, lhasa_service, sachet_service, spei_service
from services.circuit_breaker import breakers
from services.river_gauge_service import RiverGaugeService, classify_discharge_status

logger = logging.getLogger("orion.watchman")

OPEN_METEO_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
BASELINE_CACHE_TTL_SECONDS = 86400.0  # 24 hours
BASELINE_ERROR_TTL_SECONDS = 300.0    # 5 minutes negative cache
BASELINE_CACHE_MAX_ENTRIES = 200
REPORT_CACHE_TTL_SECONDS = 300.0      # 5 minutes
REPORT_CACHE_MAX_ENTRIES = 200
SEASONAL_HALF_WINDOW_DAYS = 15
MIN_BASELINE_SAMPLES = 15

# Verified Open-Meteo Archive daily variables (non-null in ERA5 daily responses).
# CAPE / lifted_index / convective_inhibition are NOT populated in daily archive
# (verified: cape_max returns [None, ...]); reported honestly as unavailable for z-scoring.
ARCHIVE_DAILY_VARS = (
    "temperature_2m_mean",
    "relative_humidity_2m_mean",
    "pressure_msl_mean",
    "wind_gusts_10m_max",
    "precipitation_sum",
    "soil_moisture_28_to_100cm_mean",
)

ALL_HAZARDS = (
    "cyclone",
    "flood",
    "fire",
    "landslide",
    "storm_surge",
    "heatwave",
    "drought",
    "lightning",
)

_STATUS_RANK = {"NORMAL": 0, "ELEVATED": 1, "EXTREME": 2}

_BASELINE_CACHE: "OrderedDict[Tuple[float, float, int], Dict[str, Any]]" = OrderedDict()
_REPORT_CACHE: "OrderedDict[Tuple[float, float, int], Dict[str, Any]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_LOOP_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
    weakref.WeakKeyDictionary()
)

_weather_collector = WeatherDataCollector()
_satellite_collector = SatelliteDataCollector()
_river_gauge_service = RiverGaugeService()


def _get_loop_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _LOOP_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _LOOP_LOCKS[loop] = lock
    return lock


def _cache_get(
    cache: "OrderedDict[Tuple[float, float, int], Dict[str, Any]]",
    key: Tuple[float, float, int],
) -> Tuple[bool, Any]:
    now = time.monotonic()
    with _CACHE_LOCK:
        entry = cache.get(key)
        if entry is None:
            return False, None
        ttl = float(entry["ttl"])
        if (now - float(entry["ts"])) >= ttl:
            cache.pop(key, None)
            return False, None
        cache.move_to_end(key)
        return True, entry["value"]


def _cache_set(
    cache: "OrderedDict[Tuple[float, float, int], Dict[str, Any]]",
    key: Tuple[float, float, int],
    value: Any,
    ttl: float,
    max_entries: int,
) -> None:
    with _CACHE_LOCK:
        cache[key] = {"ts": time.monotonic(), "ttl": ttl, "value": value}
        cache.move_to_end(key)
        while len(cache) > max_entries:
            cache.popitem(last=False)


def clear_watchman_caches() -> None:
    """Clear in-memory baseline and report caches (useful in tests)."""
    with _CACHE_LOCK:
        _BASELINE_CACHE.clear()
        _REPORT_CACHE.clear()


def _doy_distance(doy_a: int, doy_b: int) -> int:
    diff = abs(doy_a - doy_b)
    return min(diff, 366 - diff)


def _percentile(sorted_vals: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile for q in [0, 100] on non-empty sorted sequence."""
    n = len(sorted_vals)
    if n == 1:
        return float(sorted_vals[0])
    pos = (q / 100.0) * (n - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return float(sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo]))


def _compute_stats(values: Sequence[Optional[float]]) -> Optional[Dict[str, float]]:
    clean = sorted(float(v) for v in values if v is not None and math.isfinite(float(v)))
    if len(clean) < MIN_BASELINE_SAMPLES:
        return None
    n = len(clean)
    mean = sum(clean) / n
    var = sum((x - mean) ** 2 for x in clean) / n
    std = math.sqrt(var)
    return {
        "mean": round(mean, 3),
        "std": round(std, 3),
        "p01": round(_percentile(clean, 1.0), 3),
        "p05": round(_percentile(clean, 5.0), 3),
        "p95": round(_percentile(clean, 95.0), 3),
        "p99": round(_percentile(clean, 99.0), 3),
        "n": n,
    }


def _compute_heat_index_c(temp_c: Optional[float], rh: Optional[float]) -> Optional[float]:
    """NWS Heat Index (Rothfusz with Steadman guard below 80F), returned in Celsius."""
    if temp_c is None or rh is None:
        return None
    temp_f = temp_c * 9.0 / 5.0 + 32.0
    simple_hi_f = 0.5 * (temp_f + 61.0 + (temp_f - 68.0) * 1.2 + rh * 0.094)
    if temp_f < 80.0 or 0.5 * (simple_hi_f + temp_f) < 80.0:
        hi_f = simple_hi_f
    else:
        hi_f = (
            -42.379
            + 2.04901523 * temp_f
            + 10.14333127 * rh
            - 0.22475541 * temp_f * rh
            - 0.00683783 * temp_f ** 2
            - 0.05481717 * rh ** 2
            + 0.00122874 * temp_f ** 2 * rh
            + 0.00085282 * temp_f * rh ** 2
            - 0.00000199 * temp_f ** 2 * rh ** 2
        )
    return round((hi_f - 32.0) * 5.0 / 9.0, 2)


def _compute_dew_point_c(temp_c: Optional[float], rh: Optional[float]) -> Optional[float]:
    """Simple Magnus-free dew-point proxy matching ORION rule engine."""
    if temp_c is None or rh is None:
        return None
    return round(temp_c - ((100.0 - rh) / 5.0), 2)


def _build_baseline_from_daily(
    daily: Dict[str, Any],
    ref_date: Optional[date] = None,
) -> Optional[Dict[str, Dict[str, float]]]:
    """Build per-signal seasonal baseline stats for the ±15 day-of-year window."""
    times = daily.get("time") or []
    if not times:
        return None

    target_dt = ref_date or date.today()
    target_doy = target_dt.timetuple().tm_yday
    cutoff_year = target_dt.year - 1

    # Collect aligned series sorted by date
    rows: List[Tuple[date, Dict[str, Optional[float]]]] = []
    temps = daily.get("temperature_2m_mean") or []
    hums = daily.get("relative_humidity_2m_mean") or []
    press = daily.get("pressure_msl_mean") or []
    gusts = daily.get("wind_gusts_10m_max") or []
    precips = daily.get("precipitation_sum") or []
    soil3 = daily.get("soil_moisture_28_to_100cm_mean") or []

    for i, ds in enumerate(times):
        try:
            dt = date.fromisoformat(str(ds)[:10])
        except ValueError:
            continue
        t_val = temps[i] if i < len(temps) else None
        h_val = hums[i] if i < len(hums) else None
        p_val = press[i] if i < len(press) else None
        g_val = gusts[i] if i < len(gusts) else None
        r_val = precips[i] if i < len(precips) else None
        s_val = soil3[i] if i < len(soil3) else None
        rows.append(
            (
                dt,
                {
                    "temperature_2m": t_val,
                    "relative_humidity_2m": h_val,
                    "surface_pressure": p_val,
                    "wind_gusts_10m": g_val,
                    "precip_sum_24h": r_val,
                    "soil_moisture_layer3": s_val,
                    "heat_index": _compute_heat_index_c(t_val, h_val),
                    "dew_point": _compute_dew_point_c(t_val, h_val),
                },
            )
        )

    rows.sort(key=lambda item: item[0])

    def _rolling_precip(window: int) -> Dict[date, float]:
        out: Dict[date, float] = {}
        vals: List[Tuple[date, float]] = []
        for dt, rec in rows:
            rv = rec.get("precip_sum_24h")
            if rv is not None and math.isfinite(float(rv)):
                vals.append((dt, float(rv)))
        if len(vals) < window:
            return out
        prefix = [0.0]
        for _, v in vals:
            prefix.append(prefix[-1] + v)
        for idx in range(window - 1, len(vals)):
            end_dt = vals[idx][0]
            start_dt = vals[idx - window + 1][0]
            if (end_dt - start_dt).days <= window + 2:
                out[end_dt] = prefix[idx + 1] - prefix[idx - window + 1]
        return out

    roll_7 = _rolling_precip(7)
    roll_30 = _rolling_precip(30)

    buckets: Dict[str, List[Optional[float]]] = {
        "temperature_2m": [],
        "relative_humidity_2m": [],
        "surface_pressure": [],
        "wind_gusts_10m": [],
        "precip_sum_24h": [],
        "precip_sum_7d": [],
        "precip_sum_30d": [],
        "soil_moisture_layer3": [],
        "heat_index": [],
        "dew_point": [],
    }

    for dt, rec in rows:
        if dt.year > cutoff_year:
            continue
        if _doy_distance(dt.timetuple().tm_yday, target_doy) > SEASONAL_HALF_WINDOW_DAYS:
            continue
        for k in (
            "temperature_2m",
            "relative_humidity_2m",
            "surface_pressure",
            "wind_gusts_10m",
            "precip_sum_24h",
            "soil_moisture_layer3",
            "heat_index",
            "dew_point",
        ):
            buckets[k].append(rec.get(k))
        if dt in roll_7:
            buckets["precip_sum_7d"].append(roll_7[dt])
        if dt in roll_30:
            buckets["precip_sum_30d"].append(roll_30[dt])

    stats: Dict[str, Dict[str, float]] = {}
    for sig, vals in buckets.items():
        computed = _compute_stats(vals)
        if computed is not None:
            stats[sig] = computed

    return stats if stats else None


def _get_baseline(lat: float, lon: float, years: int = 5) -> Optional[Dict[str, Dict[str, float]]]:
    """
    Fetch and cache seasonal daily baselines from Open-Meteo Archive.
    Returns None when breaker is open or upstream archive fetch fails.
    """
    key = (round(float(lat), 1), round(float(lon), 1), int(years))
    hit, cached = _cache_get(_BASELINE_CACHE, key)
    if hit:
        return cached

    if breakers.is_open("open_meteo_archive"):
        logger.debug("Watchman skipping Open-Meteo Archive fetch — breaker open")
        return None

    today = date.today()
    # Fetch trailing `years` full years + 45d buffer for 30d rolling sums around start of year
    start_dt = date(today.year - int(years), 1, 1) - timedelta(days=45)
    end_dt = date(today.year - 1, 12, 31)

    params = {
        "latitude": float(lat),
        "longitude": float(lon),
        "start_date": start_dt.isoformat(),
        "end_date": end_dt.isoformat(),
        "daily": ",".join(ARCHIVE_DAILY_VARS),
        "timezone": "UTC",
    }

    try:
        resp = requests.get(OPEN_METEO_ARCHIVE_URL, params=params, timeout=6.0)
        resp.raise_for_status()
        payload = resp.json()
        daily = payload.get("daily") or {}
        stats = _build_baseline_from_daily(daily, ref_date=today)
        if stats:
            breakers.record_success("open_meteo_archive")
            _cache_set(
                _BASELINE_CACHE,
                key,
                stats,
                ttl=BASELINE_CACHE_TTL_SECONDS,
                max_entries=BASELINE_CACHE_MAX_ENTRIES,
            )
            return stats
        breakers.record_failure("open_meteo_archive")
        _cache_set(
            _BASELINE_CACHE,
            key,
            None,
            ttl=BASELINE_ERROR_TTL_SECONDS,
            max_entries=BASELINE_CACHE_MAX_ENTRIES,
        )
        return None
    except Exception as exc:
        logger.warning("Watchman baseline fetch failed: %s", type(exc).__name__)
        breakers.record_failure("open_meteo_archive")
        _cache_set(
            _BASELINE_CACHE,
            key,
            None,
            ttl=BASELINE_ERROR_TTL_SECONDS,
            max_entries=BASELINE_CACHE_MAX_ENTRIES,
        )
        return None


def _run_coro_sync(coro_factory: Callable[[], Coroutine[Any, Any, Any]]) -> Any:
    """Safely execute an async helper from a sync worker thread."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_factory())
    # Defensive fallback if called from inside an already-running loop
    result_box: List[Any] = []
    err_box: List[BaseException] = []

    def _runner() -> None:
        try:
            result_box.append(asyncio.run(coro_factory()))
        except BaseException as exc:  # pragma: no cover - defensive path
            err_box.append(exc)

    thread = threading.Thread(target=_runner, daemon=True)
    thread.start()
    thread.join(timeout=8.0)
    if err_box:
        raise err_box[0]
    return result_box[0] if result_box else None


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _get_current_signals(lat: float, lon: float) -> Dict[str, Any]:
    """Gather current observations across existing ORION services. Never raises."""
    out: Dict[str, Any] = {
        "weather": None,
        "precip_sum_24h": None,
        "precip_sum_7d": None,
        "precip_sum_30d": None,
        "glofas": None,
        "firms_hotspots": None,
        "lhasa": None,
        "spei": None,
        "gdacs": None,
        "sachet": None,
    }

    # 1) Current weather + forecast (reject offline Simulated Fallback)
    try:
        cw = _weather_collector.get_current_weather(lat, lon)
        if isinstance(cw, dict) and cw.get("source") != "Simulated Fallback":
            out["weather"] = cw
            out["precip_sum_24h"] = _safe_float(cw.get("forecast_rain_24h"))
    except Exception as exc:
        logger.debug("Watchman weather fetch failed: %s", type(exc).__name__)

    # 2) Trailing 30d hourly history for precip rolling sums
    try:
        hist_df = _weather_collector.get_historical_weather(lat, lon, days_back=30)
        if hist_df is not None and not hist_df.empty and "rainfall" in hist_df.columns:
            rain_series = hist_df["rainfall"].dropna()
            if len(rain_series) >= 24:
                obs_24 = float(rain_series.iloc[-24:].sum())
                fc_24 = out["precip_sum_24h"] or 0.0
                out["precip_sum_24h"] = round(max(obs_24, fc_24), 2)
            if len(rain_series) >= 24 * 7:
                out["precip_sum_7d"] = round(float(rain_series.iloc[-168:].sum()), 2)
            if len(rain_series) >= 24 * 20:
                out["precip_sum_30d"] = round(float(rain_series.iloc[-720:].sum()), 2)
    except Exception as exc:
        logger.debug("Watchman historical precip fetch failed: %s", type(exc).__name__)

    # 3) GloFAS river discharge (single-point lookup)
    try:
        live = _river_gauge_service.fetch_glofas_discharge(
            [{"id": 0, "latitude": float(lat), "longitude": float(lon)}],
            timeout=1.5,
        )
        entry = live.get(0) if isinstance(live, dict) else None
        if isinstance(entry, dict):
            flow = _safe_float(entry.get("flow_rate_cumecs"))
            mean = _safe_float(entry.get("glofas_mean_cumecs"))
            status = entry.get("glofas_status")
            if not status and flow is not None and mean:
                status = classify_discharge_status(flow, mean)
            out["glofas"] = {
                "flow_rate_cumecs": flow,
                "flood_ratio": _safe_float(entry.get("flood_ratio")),
                "glofas_status": status,
                "data_source": entry.get("data_source"),
            }
    except Exception as exc:
        logger.debug("Watchman GloFAS fetch failed: %s", type(exc).__name__)

    # 4) NASA FIRMS active thermal hotspots (50 km radius)
    try:
        hotspots = _satellite_collector.get_nasa_firms_data(lat, lon, radius_km=50)
        if hotspots is not None:
            out["firms_hotspots"] = len(hotspots)
    except Exception as exc:
        logger.debug("Watchman FIRMS fetch failed: %s", type(exc).__name__)

    # 5) NASA LHASA v2 local cached grid lookup
    try:
        lh = lhasa_service.get_lhasa_hazard(lat, lon)
        if isinstance(lh, dict):
            out["lhasa"] = lh
    except Exception as exc:
        logger.debug("Watchman LHASA lookup failed: %s", type(exc).__name__)

    # 6) FAO-56 SPEI summary (uses spei_service cache + breaker internally)
    try:
        sp = spei_service.get_spei_summary_for_location(lat, lon, timeout=6.0)
        if isinstance(sp, dict):
            out["spei"] = sp
    except Exception as exc:
        logger.debug("Watchman SPEI fetch failed: %s", type(exc).__name__)

    # 7) GDACS active cyclone proximity
    try:
        gd = _run_coro_sync(
            lambda: gdacs_service.get_cyclone_summary_for_location(lat, lon, max_distance_km=1000.0)
        )
        if isinstance(gd, dict):
            out["gdacs"] = gd
    except Exception as exc:
        logger.debug("Watchman GDACS fetch failed: %s", type(exc).__name__)

    # 8) NDMA SACHET CAP official alerts (for data_health only)
    try:
        sa_res = _run_coro_sync(
            lambda: sachet_service.get_official_alerts_for_location(lat=lat, lon=lon, timeout=3.0)
        )
        if isinstance(sa_res, dict):
            out["sachet"] = sa_res
    except Exception as exc:
        logger.debug("Watchman SACHET fetch failed: %s", type(exc).__name__)

    return out


def _status_from_percentile(
    value: Optional[float],
    baseline: Optional[Dict[str, float]],
    direction: str,
) -> Tuple[str, Optional[float]]:
    """
    Compare a single observation against seasonal baseline percentiles.
    Returns (status, z_score).
    """
    v = _safe_float(value)
    if v is None or not baseline:
        return "UNAVAILABLE", None

    mean = _safe_float(baseline.get("mean"))
    std = _safe_float(baseline.get("std"))
    z = round((v - mean) / std, 2) if (mean is not None and std is not None and std > 0) else None

    if direction == "high_bad":
        p95 = _safe_float(baseline.get("p95"))
        p99 = _safe_float(baseline.get("p99"))
        if p99 is not None and v >= p99:
            return "EXTREME", z
        if p95 is not None and v >= p95:
            return "ELEVATED", z
        return "NORMAL", z
    if direction == "low_bad":
        p05 = _safe_float(baseline.get("p05"))
        p01 = _safe_float(baseline.get("p01"))
        if p01 is not None and v <= p01:
            return "EXTREME", z
        if p05 is not None and v <= p05:
            return "ELEVATED", z
        return "NORMAL", z
    return "UNAVAILABLE", z


def _combine_status(statuses: Sequence[str]) -> str:
    """Return UNAVAILABLE if all signals unavailable; else worst non-UNAVAILABLE status."""
    active = [s for s in statuses if s in _STATUS_RANK]
    if not active:
        return "UNAVAILABLE"
    return max(active, key=lambda s: _STATUS_RANK[s])


def _evaluate_signal(
    name: str,
    unit: str,
    value: Optional[float],
    baseline_map: Optional[Dict[str, Dict[str, float]]],
    direction: str,
    month_label: str,
) -> Tuple[str, Optional[str], Dict[str, Any]]:
    base = baseline_map.get(name) if isinstance(baseline_map, dict) else None
    status, z = _status_from_percentile(value, base, direction)
    sig_meta: Dict[str, Any] = {
        "value": round(float(value), 2) if _safe_float(value) is not None else None,
        "z": z,
        "status": status,
        "p05": base.get("p05") if base else None,
        "p01": base.get("p01") if base else None,
        "p95": base.get("p95") if base else None,
        "p99": base.get("p99") if base else None,
    }
    driver: Optional[str] = None
    if status != "UNAVAILABLE" and _safe_float(value) is not None and (status != "NORMAL" or (z is not None and abs(z) >= 1.5)):
        v = float(value)
        thresh_label = (
            f"p95={base['p95']}" if direction == "high_bad" and base and "p95" in base
            else (f"p05={base['p05']}" if direction == "low_bad" and base and "p05" in base else "")
        )
        if z is not None:
            rel = "above" if z >= 0 else "below"
            driver = f"{name} {v:.1f} {unit} is {abs(z):.1f} SD {rel} {month_label} norm (z={z:+.1f}" + (
                f", {thresh_label})" if thresh_label else ")"
            )
        else:
            driver = f"{name} {v:.1f} {unit} ({status}" + (f", {thresh_label})" if thresh_label else ")")
    return status, driver, sig_meta


def _build_data_health(
    baseline: Optional[Dict[str, Dict[str, float]]],
    current: Dict[str, Any],
) -> Dict[str, str]:
    cw = current.get("weather")
    lh = current.get("lhasa")
    sp = current.get("spei")
    sa = current.get("sachet")

    if breakers.is_open("open_meteo_archive") or baseline is None:
        archive_health = "unavailable"
    else:
        archive_health = "ok"

    forecast_health = "ok" if isinstance(cw, dict) else "unavailable"
    gdacs_health = "ok" if isinstance(current.get("gdacs"), dict) else "unavailable"
    glofas_health = "ok" if isinstance(current.get("glofas"), dict) else "unavailable"
    firms_health = "ok" if current.get("firms_hotspots") is not None else "unavailable"

    if not isinstance(lh, dict):
        lhasa_health = "unavailable"
    elif lh.get("status") == "ok":
        lhasa_health = "ok"
    elif lh.get("status") == "stale":
        lhasa_health = "stale"
    else:
        lhasa_health = "unavailable"

    if not isinstance(sa, dict):
        sachet_health = "unavailable"
    elif sa.get("source") == "unavailable" or sa.get("status") == "unavailable":
        sachet_health = "unavailable"
    else:
        sachet_health = "ok"

    if isinstance(sp, dict) and sp.get("source") not in (None, "unavailable", "insufficient_baseline"):
        spei_health = "ok"
    else:
        spei_health = "unavailable"

    # CAPE live value exists in forecast; archive daily baseline is NOT available (GAP).
    has_live_cape = isinstance(cw, dict) and _safe_float(cw.get("cape")) is not None
    cape_health = "stale" if has_live_cape else "unavailable"

    return {
        "open_meteo_archive": archive_health,
        "open_meteo_forecast": forecast_health,
        "gdacs": gdacs_health,
        "glofas": glofas_health,
        "firms": firms_health,
        "lhasa": lhasa_health,
        "sachet": sachet_health,
        "spei": spei_health,
        "cape": cape_health,
    }


def _evaluate_hazards(
    baseline: Optional[Dict[str, Dict[str, float]]],
    current: Dict[str, Any],
    month_label: str,
) -> Dict[str, Dict[str, Any]]:
    cw = current.get("weather") or {}
    temp = _safe_float(cw.get("temperature"))
    rh = _safe_float(cw.get("humidity"))
    pressure = _safe_float(cw.get("pressure"))
    gusts = _safe_float(cw.get("wind_gusts"))
    soil3 = _safe_float(cw.get("soil_moisture_layer_3", cw.get("soil_moisture")))
    cape = _safe_float(cw.get("cape"))
    li = _safe_float(cw.get("lifted_index"))
    cin = _safe_float(cw.get("convective_inhibition"))
    p24 = _safe_float(current.get("precip_sum_24h"))
    p7 = _safe_float(current.get("precip_sum_7d"))
    p30 = _safe_float(current.get("precip_sum_30d"))

    heat_index = _compute_heat_index_c(temp, rh)
    dew_point = _compute_dew_point_c(temp, rh)

    def _build_entry(
        items: Sequence[Tuple[str, str, Optional[float], str]],
        extra_statuses: Sequence[str] = (),
        extra_drivers: Sequence[str] = (),
    ) -> Dict[str, Any]:
        statuses: List[str] = list(extra_statuses)
        drivers: List[str] = list(extra_drivers)
        signals: Dict[str, Any] = {}
        for name, unit, val, direction in items:
            st, drv, meta = _evaluate_signal(name, unit, val, baseline, direction, month_label)
            statuses.append(st)
            if drv:
                drivers.append(drv)
            signals[name] = meta
        return {
            "status": _combine_status(statuses),
            "drivers": drivers,
            "signals": signals,
        }

    hazards: Dict[str, Dict[str, Any]] = {}

    # 1) Cyclone
    gdacs = current.get("gdacs")
    cyc_extra_drivers: List[str] = []
    if isinstance(gdacs, dict) and gdacs.get("active_nearby"):
        dist = _safe_float(gdacs.get("distance_km"))
        cat = gdacs.get("category")
        cyc_extra_drivers.append(
            f"GDACS active tropical storm {dist:.0f} km away" + (f" (cat {cat})" if cat is not None else "")
            if dist is not None
            else "GDACS active tropical storm nearby"
        )
    hazards["cyclone"] = _build_entry(
        [
            ("surface_pressure", "hPa", pressure, "low_bad"),
            ("wind_gusts_10m", "km/h", gusts, "high_bad"),
        ],
        extra_drivers=cyc_extra_drivers,
    )

    # 2) Flood (GloFAS reported as non-z additional driver)
    glofas = current.get("glofas")
    flood_extra_drivers: List[str] = []
    if isinstance(glofas, dict):
        g_status = glofas.get("glofas_status")
        g_ratio = _safe_float(glofas.get("flood_ratio"))
        if g_status:
            ratio_txt = f" ({g_ratio:.2f}x mean)" if g_ratio is not None else ""
            flood_extra_drivers.append(f"GloFAS river discharge status: {g_status}{ratio_txt}")
    hazards["flood"] = _build_entry(
        [
            ("precip_sum_24h", "mm", p24, "high_bad"),
            ("precip_sum_7d", "mm", p7, "high_bad"),
            ("soil_moisture_layer3", "m3/m3", soil3, "high_bad"),
        ],
        extra_drivers=flood_extra_drivers,
    )

    # 3) Fire (FIRMS raw hotspot count; NDVI not baselined)
    hotspots = current.get("firms_hotspots")
    fire_extra_drivers: List[str] = []
    if hotspots is not None and hotspots > 0:
        fire_extra_drivers.append(f"NASA FIRMS: {hotspots} active thermal hotspot(s) within 50 km")
    fire_extra_drivers.append("NDVI fuel signal unavailable (not baselined in archive daily)")
    hazards["fire"] = _build_entry(
        [
            ("temperature_2m", "C", temp, "high_bad"),
            ("relative_humidity_2m", "%", rh, "low_bad"),
            ("wind_gusts_10m", "km/h", gusts, "high_bad"),
        ],
        extra_drivers=fire_extra_drivers,
    )

    # 4) Landslide (LHASA compared against 0.4 / 0.7 thresholds when status=ok)
    lh = current.get("lhasa")
    ls_extra_statuses: List[str] = []
    ls_extra_drivers: List[str] = []
    if isinstance(lh, dict) and lh.get("status") == "ok":
        lp = _safe_float(lh.get("probability"))
        if lp is not None:
            if lp >= 0.7:
                ls_extra_statuses.append("EXTREME")
            elif lp >= 0.4:
                ls_extra_statuses.append("ELEVATED")
            else:
                ls_extra_statuses.append("NORMAL")
            ls_extra_drivers.append(f"NASA LHASA v2 index={lp:.2f} (threshold check: 0.4/0.7, not seasonal z)")
    elif isinstance(lh, dict) and lh.get("status") == "not_synced":
        ls_extra_drivers.append("NASA LHASA v2 local grid not synced")
    hazards["landslide"] = _build_entry(
        [
            ("precip_sum_24h", "mm", p24, "high_bad"),
            ("precip_sum_7d", "mm", p7, "high_bad"),
            ("soil_moisture_layer3", "m3/m3", soil3, "high_bad"),
        ],
        extra_statuses=ls_extra_statuses,
        extra_drivers=ls_extra_drivers,
    )

    # 5) Storm Surge (non-seasonal threshold check using GDACS proximity/category)
    if not isinstance(gdacs, dict):
        surge_status = "UNAVAILABLE"
        surge_drivers = ["GDACS tropical storm feed unavailable"]
        surge_signals: Dict[str, Any] = {}
    elif not gdacs.get("active_nearby"):
        surge_status = "NORMAL"
        surge_drivers = ["No active tropical storm within 1000 km"]
        surge_signals = {"gdacs_distance_km": {"value": None, "status": "NORMAL"}}
    else:
        dist = _safe_float(gdacs.get("distance_km"))
        cat = _safe_float(gdacs.get("category"))
        if (dist is not None and dist <= 300.0) or (
            cat is not None and cat >= 3 and dist is not None and dist <= 500.0
        ):
            surge_status = "EXTREME"
        else:
            surge_status = "ELEVATED"
        dist_txt = f"{dist:.0f} km" if dist is not None else "unknown distance"
        cat_txt = f", category {int(cat)}" if cat is not None else ""
        surge_drivers = [f"Active tropical storm at {dist_txt}{cat_txt} (threshold logic, no seasonal baseline)"]
        surge_signals = {"gdacs_distance_km": {"value": round(dist, 1) if dist is not None else None, "status": surge_status}}
    hazards["storm_surge"] = {
        "status": surge_status,
        "drivers": surge_drivers,
        "signals": surge_signals,
    }

    # 6) Heatwave
    hazards["heatwave"] = _build_entry(
        [
            ("temperature_2m", "C", temp, "high_bad"),
            ("heat_index", "C", heat_index, "high_bad"),
        ]
    )

    # 7) Drought (SPEI-1 included as non-z standardized driver)
    sp = current.get("spei")
    dr_extra_drivers: List[str] = []
    if isinstance(sp, dict):
        s1 = _safe_float(sp.get("spei_1"))
        if s1 is not None:
            dr_extra_drivers.append(f"Current SPEI-1={s1:+.2f} ({sp.get('spei_class') or 'COMPUTED'}, not z-scored here)")
    hazards["drought"] = _build_entry(
        [
            ("precip_sum_30d", "mm", p30, "low_bad"),
            ("soil_moisture_layer3", "m3/m3", soil3, "low_bad"),
        ],
        extra_drivers=dr_extra_drivers,
    )

    # 8) Lightning (dew_point proxy baselined; CAPE/LI/CIN NOT in Open-Meteo Archive daily)
    lt_extra_drivers: List[str] = []
    if cape is not None:
        lt_extra_drivers.append(f"Current CAPE {cape:.0f} J/kg; no seasonal baseline available in archive daily")
    else:
        lt_extra_drivers.append("CAPE unavailable (neither live nor archive daily baseline available)")
    if li is not None:
        lt_extra_drivers.append(f"Current Lifted Index {li:.1f}; no seasonal baseline available")
    if cin is not None:
        lt_extra_drivers.append(f"Current CIN {cin:.0f} J/kg; no seasonal baseline available")
    hazards["lightning"] = _build_entry(
        [
            ("dew_point", "C", dew_point, "high_bad"),
        ],
        extra_drivers=lt_extra_drivers,
    )

    return hazards


def get_watchman_report(lat: float, lon: float, years: int = 5) -> Dict[str, Any]:
    """
    Build an experimental statistical anomaly & feed-health report for (lat, lon).
    Cached for 5 minutes keyed by (round(lat, 1), round(lon, 1), years).
    Never raises on upstream feed failures and never returns disaster probabilities.
    """
    key = (round(float(lat), 1), round(float(lon), 1), int(years))
    hit, cached = _cache_get(_REPORT_CACHE, key)
    if hit and isinstance(cached, dict):
        return cached

    baseline: Optional[Dict[str, Dict[str, float]]] = None
    try:
        baseline = _get_baseline(lat, lon, years=years)
    except Exception as exc:
        logger.warning("Watchman baseline raised unexpectedly: %s", type(exc).__name__)
        baseline = None

    try:
        current = _get_current_signals(lat, lon)
    except Exception as exc:
        logger.warning("Watchman current signals raised unexpectedly: %s", type(exc).__name__)
        current = {}

    now_utc = datetime.now(timezone.utc)
    month_label = now_utc.strftime("%B")

    hazards = _evaluate_hazards(baseline, current, month_label)
    data_health = _build_data_health(baseline, current)

    report = {
        "mode": "watchman_anomaly_experimental",
        "experimental": True,
        "location": {"lat": float(lat), "lon": float(lon)},
        "generated_at": now_utc.isoformat(),
        "baseline": {
            "years": int(years),
            "window_days": SEASONAL_HALF_WINDOW_DAYS,
            "source": "open-meteo archive daily",
        },
        "hazards": hazards,
        "data_health": data_health,
        "note": "Statistical anomaly monitor — not a validated disaster forecast.",
    }

    _cache_set(
        _REPORT_CACHE,
        key,
        report,
        ttl=REPORT_CACHE_TTL_SECONDS,
        max_entries=REPORT_CACHE_MAX_ENTRIES,
    )
    return report
