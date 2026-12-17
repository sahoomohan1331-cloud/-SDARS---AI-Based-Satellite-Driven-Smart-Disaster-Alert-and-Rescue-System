"""
Target Label Generator for ERA5 Reanalysis Dataset
Strictly adheres to Scientific Integrity Rule 4 & 5:
- Percentile thresholds calculated EXCLUSIVELY on 1990-2018 historical data to prevent future leakage.
- Binary targets generated for Flood, Heatwave, Cyclone, and Drought.
- Saves clean, labeled dataset to data/processed/training_ready_data.parquet.
"""
import os
import sys
import time
from pathlib import Path
import numpy as np
import pandas as pd

DATA_DIR = Path("data/processed")
OUTPUT_FILE = DATA_DIR / "training_ready_data.parquet"

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_models.causal_features import compute_causal_rolling_features, make_loc_key  # noqa: E402


def generate_labels() -> pd.DataFrame:
    t0 = time.time()
    print("=" * 60)
    print("ORION TARGET LABEL GENERATOR")
    print("=" * 60)

    # 1. Load all hybrid ERA5 parquet files
    files = sorted(DATA_DIR.glob("hybrid_era5_*.parquet"))
    if not files:
        raise FileNotFoundError(f"No hybrid_era5_*.parquet files found in {DATA_DIR}")

    print(f"[*] Discovered {len(files)} hybrid ERA5 files in {DATA_DIR}")
    dfs = []
    for f in files:
        dfs.append(pd.read_parquet(f))
    df = pd.concat(dfs, ignore_index=True)
    print(f"[*] Combined dataset: {len(df):,} rows across {df['point_id'].nunique()} raw point_id labels")

    # 2. Canonical location key (lat_lon) to avoid ID-swap mismatches across years, plus year split
    df["loc_key"] = make_loc_key(df["lat"], df["lon"])
    df["year"] = df["timestamp_utc"].dt.year
    train_mask = df["year"] <= 2018
    train_df = df[train_mask]
    test_df = df[~train_mask]

    print(
        f"[*] Canonical Locations: {df['loc_key'].nunique()} | "
        f"Temporal Split: Train (1990-2018): {len(train_df):,} rows | Test (2019-2025): {len(test_df):,} rows"
    )

    # 3. Calculate location-specific thresholds ONLY on 1990-2018 to eliminate data leakage
    print("[*] Calculating per-location physical percentiles (1990-2018 baseline)...")
    thresholds = (
        train_df.groupby("loc_key")
        .agg(
            precip_p99=("total_precipitation", lambda x: float(np.nanpercentile(x, 99))),
            temp_p95=("2m_temperature", lambda x: float(np.nanpercentile(x, 95))),
            soil_p05=("volumetric_soil_water_layer_3", lambda x: float(np.nanpercentile(x, 5))),
            soil_max_train=("volumetric_soil_water_layer_3", "max"),
        )
        .reset_index()
    )

    # Merge thresholds back by canonical loc_key
    df = df.merge(thresholds, on="loc_key", how="left")

    # Fallback only if a coordinate was never seen during 1990-2018
    global_precip_p99 = float(np.nanpercentile(train_df["total_precipitation"], 99))
    global_temp_p95 = float(np.nanpercentile(train_df["2m_temperature"], 95))
    global_soil_p05 = float(np.nanpercentile(train_df["volumetric_soil_water_layer_3"], 5))

    df["precip_p99"] = df["precip_p99"].fillna(global_precip_p99)
    df["temp_p95"] = df["temp_p95"].fillna(global_temp_p95)
    df["soil_p05"] = df["soil_p05"].fillna(global_soil_p05)
    df["soil_max_train"] = df["soil_max_train"].fillna(df["volumetric_soil_water_layer_3"])

    # Compute strictly backward-looking causal temporal features (<= t only)
    print("[*] Computing strictly causal temporal features (<= t)...")
    df = compute_causal_rolling_features(df, group_col="loc_key", time_col="timestamp_utc")

    # 4. Generate Ground-Truth Target Columns
    print("[*] Generating binary classification targets...")
    
    # Flood: precipitation exceeds 99th percentile of location historical baseline
    df["flood_target"] = (
        (df["total_precipitation"] > df["precip_p99"]) & (df["total_precipitation"] > 0.0)
    ).astype(np.int8)

    # Heatwave: temperature exceeds 95th percentile of location historical baseline
    df["heatwave_target"] = (
        df["2m_temperature"] > df["temp_p95"]
    ).astype(np.int8)

    # Cyclone: barometric pressure < 990 hPa AND wind gusts > 80 km/h
    # Note: Column in dataset is instantaneous_10m_wind_gust
    df["cyclone_target"] = (
        (df["surface_pressure"] < 990.0) & (df["instantaneous_10m_wind_gust"] > 80.0)
    ).astype(np.int8)

    # Drought: deep soil moisture falls below 5th percentile on actual soil-bearing land points
    df["is_soil_land"] = (df["soil_max_train"] > 0.01).astype(np.int8)
    df["drought_target"] = (
        (df["is_soil_land"] == 1) & (df["volumetric_soil_water_layer_3"] < df["soil_p05"])
    ).astype(np.int8)

    # Drop intermediate threshold columns before saving
    clean_cols = [c for c in df.columns if c not in ["precip_p99", "temp_p95", "soil_p05", "soil_max_train"]]
    df = df[clean_cols]

    # 5. Save to processed parquet
    print(f"[*] Saving labeled dataset -> {OUTPUT_FILE}...")
    df.to_parquet(OUTPUT_FILE, index=False)
    size_mb = OUTPUT_FILE.stat().st_size / (1024 * 1024)
    print(f"[+] Successfully saved {OUTPUT_FILE.name} ({len(df):,} rows, {size_mb:.1f} MB)")

    # 6. Display Distribution Summary
    train_slice = df[df["year"] <= 2018]
    test_slice = df[df["year"] > 2018]

    print("\n" + "=" * 60)
    print("TARGET LABEL DISTRIBUTION AUDIT")
    print("=" * 60)
    for hazard in ["flood", "heatwave", "cyclone", "drought"]:
        t_col = f"{hazard}_target"
        tr_pos = int(train_slice[t_col].sum())
        tr_rate = tr_pos / len(train_slice) * 100
        te_pos = int(test_slice[t_col].sum())
        te_rate = te_pos / len(test_slice) * 100
        print(f"  {hazard.upper():<10} | Train: {tr_pos:6,d} ({tr_rate:5.2f}%) | Test: {te_pos:6,d} ({te_rate:5.2f}%)")

    elapsed = time.time() - t0
    print(f"\n[*] Execution time: {elapsed:.2f}s")
    return df


if __name__ == "__main__":
    generate_labels()

