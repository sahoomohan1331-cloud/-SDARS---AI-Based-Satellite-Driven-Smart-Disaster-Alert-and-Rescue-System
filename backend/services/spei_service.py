"""
Real FAO-56 Penman-Monteith Climatic Water-Balance SPEI Service.

Computes Standardized Precipitation-Evapotranspiration Index (SPEI-1 / SPEI-3)
from real Open-Meteo daily `precipitation_sum` and `et0_fao_evapotranspiration`:
  D_i = P_i - ET0_i  (mm/day)
  W_k(t) = sum(D_{t-k+1..t})  for k = 30 (SPEI-1) and k = 90 (SPEI-3)

Each current rolling balance is ranked against the same seasonal window
(+-15 day-of-year around target date, wrapping across year boundary) across
up to 5 years of historical Open-Meteo Archive records using Gringorten
plotting positions and Acklam's rational approximation to the standard normal
inverse CDF. Zero synthetic data and zero external SciPy dependency.

When fewer than MIN_BASELINE_SAMPLES historical seasonal observations exist or
the upstream feed is unavailable, fields are returned as None (never fabricated).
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
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

from services.circuit_breaker import breakers

logger = logging.getLogger("orion.spei")

OPEN_METEO_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
SPEI_CACHE_TTL_SECONDS = 86400  # 24 hours
SPEI_ERROR_TTL_SECONDS = 300    # 5 minutes negative cache on upstream failures
SPEI_CACHE_MAX_ENTRIES = 200
SPEI_BASELINE_YEARS = 5  # 10-yr timed out (>10s); 5-yr completes in ~3.5s with ~155 seasonal samples
SEASONAL_HALF_WINDOW_DAYS = 15
MIN_BASELINE_SAMPLES = 20

_SPEI_CACHE: "OrderedDict[Tuple[float, float], Dict[str, Any]]" = OrderedDict()
_SYNC_CACHE_LOCK = threading.Lock()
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


def norm_ppf(p: float) -> float:
    """Acklam's rational approximation to the standard normal inverse CDF Phi^-1(p)."""
    if not (0.0 < p < 1.0):
        raise ValueError(f"Probability must be strictly in (0, 1), got {p}")

    a = (
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    )

    p_low = 0.02425
    p_high = 1.0 - p_low

    if p < p_low:
        q = math.sqrt(-2.0 * math.log(p))
        return (
            (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5])
            / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
        )
    if p <= p_high:
        q = p - 0.5
        r = q * q
        return (
            (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q
            / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
        )
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(
        (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5])
        / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    )


def classify_spei(spei: Optional[float]) -> Optional[str]:
    """Map SPEI value to standard WMO / GDO dryness categories."""
    if spei is None:
        return None
    if spei <= -2.0:
        return "EXTREME_DROUGHT"
    if spei <= -1.5:
        return "SEVERE_DROUGHT"
    if spei <= -1.0:
        return "MODERATE_DROUGHT"
    if spei <= -0.5:
        return "MILD_DRYNESS"
    if spei < 0.5:
        return "NEAR_NORMAL"
    if spei < 1.5:
        return "MODERATELY_WET"
    return "VERY_WET"


def _doy_distance(doy_a: int, doy_b: int) -> int:
    diff = abs(doy_a - doy_b)
    return min(diff, 366 - diff)


def _empirical_spei(target_val: float, baseline_vals: Sequence[float]) -> Optional[float]:
    n = len(baseline_vals)
    if n < MIN_BASELINE_SAMPLES:
        return None
    less = sum(1 for v in baseline_vals if v < target_val)
    equal = sum(1 for v in baseline_vals if v == target_val)
    rank = less + 0.5 * (equal + 1.0)
    # Gringorten plotting position clamped safely inside (0, 1)
    p = (rank - 0.44) / (n + 0.12)
    p = max(0.002, min(0.998, p))
    return round(norm_ppf(p), 2)


def compute_spei_from_series(
    dates: Sequence[str],
    precip_mm: Sequence[Optional[float]],
    et0_mm: Sequence[Optional[float]],
    current_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Compute SPEI-1 (30-day) and SPEI-3 (90-day) from daily P and ET0 series.

    Expects chronologically ordered daily arrays; missing values are skipped per
    window rather than fabricated as zero.
    """
    parsed: List[Tuple[date, float]] = []
    for ds, p_val, e_val in zip(dates, precip_mm, et0_mm):
        if p_val is None or e_val is None:
            continue
        try:
            dt = date.fromisoformat(str(ds)[:10])
            pf = float(p_val)
            ef = float(e_val)
        except (TypeError, ValueError):
            continue
        if math.isfinite(pf) and math.isfinite(ef):
            parsed.append((dt, pf - ef))

    parsed.sort(key=lambda item: item[0])
    if len(parsed) < 30:
        return {
            "spei_1": None,
            "spei_3": None,
            "spei_class": None,
            "water_balance_30d_mm": None,
            "water_balance_90d_mm": None,
            "baseline_years": 0,
            "baseline_samples_30d": 0,
            "baseline_samples_90d": 0,
            "reference_date": None,
            "source": "unavailable",
        }

    # Build strict rolling k-day sums only when consecutive-ish daily samples exist
    def _rolling_sums(window: int) -> List[Tuple[date, float]]:
        out: List[Tuple[date, float]] = []
        if len(parsed) < window:
            return out
        prefix = [0.0]
        for _, d_val in parsed:
            prefix.append(prefix[-1] + d_val)
        for idx in range(window - 1, len(parsed)):
            end_dt = parsed[idx][0]
            start_dt = parsed[idx - window + 1][0]
            # Reject sparse gaps (> 2 missing days inside the window)
            if (end_dt - start_dt).days <= window + 2:
                out.append((end_dt, prefix[idx + 1] - prefix[idx - window + 1]))
        return out

    roll_30 = _rolling_sums(30)
    roll_90 = _rolling_sums(90)

    ref_dt = (
        date.fromisoformat(str(current_date)[:10])
        if current_date
        else parsed[-1][0]
    )
    target_doy = ref_dt.timetuple().tm_yday

    wb_30 = roll_30[-1][1] if roll_30 else None
    wb_90 = roll_90[-1][1] if roll_90 else None
    cutoff_year = ref_dt.year - 1

    base_30 = [
        val for dt, val in roll_30
        if dt.year <= cutoff_year and _doy_distance(dt.timetuple().tm_yday, target_doy) <= SEASONAL_HALF_WINDOW_DAYS
    ]
    base_90 = [
        val for dt, val in roll_90
        if dt.year <= cutoff_year and _doy_distance(dt.timetuple().tm_yday, target_doy) <= SEASONAL_HALF_WINDOW_DAYS
    ]

    spei_1 = _empirical_spei(wb_30, base_30) if wb_30 is not None else None
    spei_3 = _empirical_spei(wb_90, base_90) if wb_90 is not None else None
    primary_spei = spei_1 if spei_1 is not None else spei_3
    years_seen = len({dt.year for dt, _ in parsed if dt.year <= cutoff_year})

    return {
        "spei_1": spei_1,
        "spei_3": spei_3,
        "spei_class": classify_spei(primary_spei),
        "water_balance_30d_mm": round(wb_30, 1) if wb_30 is not None else None,
        "water_balance_90d_mm": round(wb_90, 1) if wb_90 is not None else None,
        "baseline_years": years_seen,
        "baseline_samples_30d": len(base_30),
        "baseline_samples_90d": len(base_90),
        "reference_date": parsed[-1][0].isoformat(),
        "source": "open_meteo_fao56" if (spei_1 is not None or spei_3 is not None) else "insufficient_baseline",
    }


def _merge_daily_records(
    archive_daily: Dict[str, Any],
    recent_daily: Dict[str, Any],
) -> Tuple[List[str], List[Optional[float]], List[Optional[float]]]:
    by_date: Dict[str, Tuple[Optional[float], Optional[float]]] = {}
    for block in (archive_daily, recent_daily):
        times = block.get("time") or []
        precip = block.get("precipitation_sum") or []
        et0 = block.get("et0_fao_evapotranspiration") or []
        for ds, p_val, e_val in zip(times, precip, et0):
            if p_val is not None and e_val is not None:
                by_date[str(ds)[:10]] = (p_val, e_val)
    sorted_dates = sorted(by_date.keys())
    return (
        sorted_dates,
        [by_date[d][0] for d in sorted_dates],
        [by_date[d][1] for d in sorted_dates],
    )


def get_spei_summary_for_location(
    lat: float,
    lon: float,
    timeout: float = 5.0,
) -> Optional[Dict[str, Any]]:
    """
    Fetch Open-Meteo FAO-56 daily P and ET0 (5-year archive + trailing 92 days)
    and return cached SPEI-1 / SPEI-3 summary for (lat, lon).
    """
    cache_key = (round(float(lat), 1), round(float(lon), 1))
    with _SYNC_CACHE_LOCK:
        cached = _SPEI_CACHE.get(cache_key)
        if cached:
            ttl = cached.get("ttl", SPEI_CACHE_TTL_SECONDS)
            if (time.monotonic() - cached["fetched_at"]) < ttl:
                _SPEI_CACHE.move_to_end(cache_key)
                return cached["payload"]

    if breakers.is_open("open_meteo_archive"):
        return cached["payload"] if cached else None

    today = datetime.now(timezone.utc).date()
    start_date = (today - timedelta(days=365 * SPEI_BASELINE_YEARS + 95)).isoformat()
    archive_end = (today - timedelta(days=2)).isoformat()

    try:
        arch_resp = requests.get(
            OPEN_METEO_ARCHIVE_URL,
            params={
                "latitude": lat,
                "longitude": lon,
                "start_date": start_date,
                "end_date": archive_end,
                "daily": "precipitation_sum,et0_fao_evapotranspiration",
                "timezone": "UTC",
            },
            timeout=timeout,
        )
        arch_resp.raise_for_status()
        arch_daily = arch_resp.json().get("daily") or {}

        recent_daily: Dict[str, Any] = {}
        try:
            rec_resp = requests.get(
                OPEN_METEO_FORECAST_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "past_days": 92,
                    "forecast_days": 0,
                    "daily": "precipitation_sum,et0_fao_evapotranspiration",
                    "timezone": "UTC",
                },
                timeout=min(timeout, 2.5),
            )
            if rec_resp.status_code == 200:
                recent_daily = rec_resp.json().get("daily") or {}
        except Exception as rec_exc:
            logger.warning("SPEI recent forecast supplement failed: %s", rec_exc)

        dates, precip, et0 = _merge_daily_records(arch_daily, recent_daily)
        payload = compute_spei_from_series(dates, precip, et0)
        payload["location"] = {"lat": lat, "lon": lon}
        payload["fetched_at"] = datetime.now(timezone.utc).isoformat()
        with _SYNC_CACHE_LOCK:
            _SPEI_CACHE[cache_key] = {
                "fetched_at": time.monotonic(),
                "ttl": SPEI_CACHE_TTL_SECONDS,
                "payload": payload,
            }
            _SPEI_CACHE.move_to_end(cache_key)
            while len(_SPEI_CACHE) > SPEI_CACHE_MAX_ENTRIES:
                _SPEI_CACHE.popitem(last=False)
        breakers.record_success("open_meteo_archive")
        return payload
    except Exception as exc:
        logger.warning("SPEI Open-Meteo fetch failed for (%.2f, %.2f): %s", lat, lon, exc)
        breakers.record_failure("open_meteo_archive", cooldown_seconds=180.0)
        fallback_payload = cached["payload"] if cached else None
        with _SYNC_CACHE_LOCK:
            _SPEI_CACHE[cache_key] = {
                "fetched_at": time.monotonic(),
                "ttl": SPEI_ERROR_TTL_SECONDS,
                "payload": fallback_payload,
            }
            _SPEI_CACHE.move_to_end(cache_key)
            while len(_SPEI_CACHE) > SPEI_CACHE_MAX_ENTRIES:
                _SPEI_CACHE.popitem(last=False)
        return fallback_payload


async def get_cached_spei_summary(
    lat: float,
    lon: float,
    timeout: float = 5.0,
    fetch_fn=None,
) -> Optional[Dict[str, Any]]:
    """Serialize cold SPEI fetches per event loop to prevent upstream stampedes."""
    fn = fetch_fn if fetch_fn is not None else get_spei_summary_for_location
    async with _get_cache_lock():
        return await asyncio.to_thread(fn, lat, lon, timeout)
