"""Causal feature engineering shared between offline ERA5 training and live inference.

Scientific Integrity Rule 5:
Features computed at time `t` MUST ONLY use observations with timestamp <= `t`.
No future lookahead or centered windows are permitted.
"""

from __future__ import annotations

from typing import List

import numpy as np
import pandas as pd

BASE_ERA5_FEATURES: List[str] = [
    "2m_temperature",
    "relative_humidity_2m",
    "surface_pressure",
    "wind_speed_10m_kmh",
    "instantaneous_10m_wind_gust",
    "total_precipitation",
    "volumetric_soil_water_layer_1",
    "volumetric_soil_water_layer_2",
    "volumetric_soil_water_layer_3",
    "total_cloud_cover",
]

CAUSAL_TEMPORAL_FEATURES: List[str] = [
    "precip_sum_7d",
    "precip_sum_30d",
    "temp_mean_7d",
    "temp_anomaly_30d",
    "rh_mean_7d",
    "pressure_change_12h",
    "soil_vertical_gradient",
    "soil1_delta_7d",
    "soil3_anomaly_30d",
]

ALL_CAUSAL_FEATURES: List[str] = BASE_ERA5_FEATURES + CAUSAL_TEMPORAL_FEATURES


def make_loc_key(lat: pd.Series, lon: pd.Series) -> pd.Series:
    """Canonical coordinate location identifier stable across years."""
    return lat.round(3).astype(str) + "_" + lon.round(3).astype(str)


def compute_causal_rolling_features(
    df: pd.DataFrame,
    group_col: str = "loc_key",
    time_col: str = "timestamp_utc",
) -> pd.DataFrame:
    """Compute strictly backward-looking (`<= t`) rolling weather & drought features.

    Expects `df` to contain `BASE_ERA5_FEATURES` plus `time_col` and (optionally) `group_col`.
    Original row ordering is preserved via an index round-trip.
    """
    out = df.copy()
    if group_col not in out.columns:
        out[group_col] = make_loc_key(out["lat"], out["lon"])

    out[time_col] = pd.to_datetime(out[time_col], utc=True)
    out["_orig_order"] = np.arange(len(out))
    out = out.sort_values([group_col, time_col]).reset_index(drop=True)

    # Time-based backward-only rolling windows (closed="both" includes <= t only, never > t)
    # Using a DatetimeIndex grouped series ensures missing years/gaps are respected by calendar time.
    grouped_parts = []
    for _, grp in out.groupby(group_col, sort=False):
        g = grp.set_index(time_col)
        g["precip_sum_7d"] = g["total_precipitation"].rolling("7D", min_periods=1).sum().to_numpy()
        g["precip_sum_30d"] = g["total_precipitation"].rolling("30D", min_periods=1).sum().to_numpy()
        g["temp_mean_7d"] = g["2m_temperature"].rolling("7D", min_periods=1).mean().to_numpy()
        g["rh_mean_7d"] = g["relative_humidity_2m"].rolling("7D", min_periods=1).mean().to_numpy()

        soil1_mean_7d = g["volumetric_soil_water_layer_1"].rolling("7D", min_periods=1).mean().to_numpy()
        g["soil1_delta_7d"] = g["volumetric_soil_water_layer_1"].to_numpy() - soil1_mean_7d
        soil3_mean_30d = g["volumetric_soil_water_layer_3"].rolling("30D", min_periods=1).mean().to_numpy()
        g["soil3_anomaly_30d"] = g["volumetric_soil_water_layer_3"].to_numpy() - soil3_mean_30d
        temp_mean_30d = g["2m_temperature"].rolling("30D", min_periods=1).mean().to_numpy()
        g["temp_anomaly_30d"] = g["2m_temperature"].to_numpy() - temp_mean_30d
        g["soil_vertical_gradient"] = (
            g["volumetric_soil_water_layer_1"].to_numpy() - g["volumetric_soil_water_layer_3"].to_numpy()
        )

        # Past-12h surface pressure change using previous 12h lookback (2 steps at 6h cadence, strictly past)
        past_press_12h = g["surface_pressure"].rolling("18h", min_periods=1).mean().shift(1)
        g["pressure_change_12h"] = (
            g["surface_pressure"] - past_press_12h.fillna(g["surface_pressure"])
        ).to_numpy()

        grouped_parts.append(g.reset_index())

    combined = pd.concat(grouped_parts, ignore_index=True)
    combined = combined.sort_values("_orig_order").drop(columns=["_orig_order"]).reset_index(drop=True)
    return combined


def extract_live_causal_row(
    current_weather: dict,
    historical_df: pd.DataFrame | None = None,
    weather_changes: dict | None = None,
) -> pd.DataFrame:
    """Build a single-row DataFrame of `ALL_CAUSAL_FEATURES` for live prediction at time `t`."""
    weather_changes = weather_changes or {}

    temp = float(current_weather.get("temperature", current_weather.get("2m_temperature", 25.0)))
    hum = float(current_weather.get("humidity", current_weather.get("relative_humidity_2m", 50.0)))
    press = float(current_weather.get("pressure", current_weather.get("surface_pressure", 1013.0)))
    wind = float(current_weather.get("wind_speed", current_weather.get("wind_speed_10m_kmh", 10.0)))
    gusts = float(current_weather.get("wind_gusts", current_weather.get("instantaneous_10m_wind_gust", wind)) or wind)
    precip = float(current_weather.get("precipitation", current_weather.get("rain_1h", current_weather.get("total_precipitation", 0.0))) or 0.0)
    sm1 = float(current_weather.get("soil_moisture_layer_1", current_weather.get("volumetric_soil_water_layer_1", current_weather.get("soil_moisture", 0.25))) or 0.25)
    sm2 = float(current_weather.get("soil_moisture_layer_2", current_weather.get("volumetric_soil_water_layer_2", sm1)) or sm1)
    sm3 = float(current_weather.get("soil_moisture_layer_3", current_weather.get("volumetric_soil_water_layer_3", sm1)) or sm1)
    cloud = float(current_weather.get("cloud_cover", current_weather.get("total_cloud_cover", 20.0)) or 20.0)

    precip_7d = precip
    precip_30d = precip
    temp_7d = temp
    temp_anom_30d = 0.0
    rh_7d = hum
    soil1_delta_7d = 0.0
    soil3_anom_30d = 0.0

    if historical_df is not None and not historical_df.empty:
        hist = historical_df.copy()
        if "timestamp" in hist.columns:
            hist["timestamp"] = pd.to_datetime(hist["timestamp"], utc=True, errors="coerce")
            now_ts = pd.Timestamp.now(tz="UTC")
            hist = hist[hist["timestamp"] <= now_ts].sort_values("timestamp")
            cut_7d = now_ts - pd.Timedelta(days=7)
            cut_30d = now_ts - pd.Timedelta(days=30)
            h7 = hist[hist["timestamp"] >= cut_7d]
            h30 = hist[hist["timestamp"] >= cut_30d]
        else:
            h7 = hist.tail(168)
            h30 = hist.tail(720)

        rain_col = "rainfall" if "rainfall" in hist.columns else ("precipitation" if "precipitation" in hist.columns else None)
        if rain_col:
            if not h7.empty:
                precip_7d = float(pd.to_numeric(h7[rain_col], errors="coerce").fillna(0.0).sum()) + precip
            if not h30.empty:
                precip_30d = float(pd.to_numeric(h30[rain_col], errors="coerce").fillna(0.0).sum()) + precip
        if "temperature" in h7.columns and not h7.empty:
            t_mean = pd.to_numeric(h7["temperature"], errors="coerce").mean()
            if pd.notna(t_mean):
                temp_7d = float(t_mean)
        if "temperature" in h30.columns and not h30.empty:
            t30_mean = pd.to_numeric(h30["temperature"], errors="coerce").mean()
            if pd.notna(t30_mean):
                temp_anom_30d = temp - float(t30_mean)
        if "humidity" in h7.columns and not h7.empty:
            r_mean = pd.to_numeric(h7["humidity"], errors="coerce").mean()
            if pd.notna(r_mean):
                rh_7d = float(r_mean)
        if "soil_moisture" in h7.columns and not h7.empty:
            sm_mean = pd.to_numeric(h7["soil_moisture"], errors="coerce").mean()
            if pd.notna(sm_mean):
                soil1_delta_7d = sm1 - float(sm_mean)
        if "soil_moisture_3" in h30.columns and not h30.empty:
            sm3_mean = pd.to_numeric(h30["soil_moisture_3"], errors="coerce").mean()
            if pd.notna(sm3_mean):
                soil3_anom_30d = sm3 - float(sm3_mean)

    press_change_12h = float(weather_changes.get("pressure_change_12h", 0.0) or 0.0)
    soil_vertical_gradient = sm1 - sm3

    row = [
        temp, hum, press, wind, gusts, precip, sm1, sm2, sm3, cloud,
        precip_7d, precip_30d, temp_7d, temp_anom_30d, rh_7d, press_change_12h,
        soil_vertical_gradient, soil1_delta_7d, soil3_anom_30d,
    ]
    return pd.DataFrame([row], columns=ALL_CAUSAL_FEATURES)
