"""Leakage and causality unit tests for time-series disaster features.

Enforces Scientific Integrity Rule 5:
Features at time t may only use information available at or before t.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_models.causal_features import (  # noqa: E402
    ALL_CAUSAL_FEATURES,
    CAUSAL_TEMPORAL_FEATURES,
    compute_causal_rolling_features,
    extract_live_causal_row,
    make_loc_key,
)


def _sample_timeseries() -> pd.DataFrame:
    dates = pd.date_range("2024-01-01", periods=160, freq="6h", tz="UTC")
    rng = np.random.default_rng(7)
    return pd.DataFrame(
        {
            "loc_key": ["20.176_85.619"] * len(dates),
            "lat": [20.176] * len(dates),
            "lon": [85.619] * len(dates),
            "timestamp_utc": dates,
            "2m_temperature": 26.0 + rng.normal(0.0, 2.0, len(dates)),
            "relative_humidity_2m": 65.0 + rng.normal(0.0, 5.0, len(dates)),
            "surface_pressure": 1012.0 + rng.normal(0.0, 2.0, len(dates)),
            "wind_speed_10m_kmh": 12.0 + rng.uniform(0.0, 10.0, len(dates)),
            "instantaneous_10m_wind_gust": 18.0 + rng.uniform(0.0, 15.0, len(dates)),
            "total_precipitation": rng.exponential(1.2, len(dates)),
            "volumetric_soil_water_layer_1": np.clip(0.25 + rng.normal(0.0, 0.03, len(dates)), 0.05, 0.5),
            "volumetric_soil_water_layer_2": np.clip(0.27 + rng.normal(0.0, 0.02, len(dates)), 0.05, 0.5),
            "volumetric_soil_water_layer_3": np.clip(0.29 + rng.normal(0.0, 0.01, len(dates)), 0.05, 0.5),
            "total_cloud_cover": rng.uniform(0.0, 100.0, len(dates)),
        }
    )


def test_no_future_leakage_in_causal_features():
    """Perturbing all rows after cutoff timestamp t must NOT alter any feature <= t."""
    base_df = _sample_timeseries()
    cutoff_idx = 80
    cutoff_ts = base_df.loc[cutoff_idx, "timestamp_utc"]

    perturbed_df = base_df.copy()
    future_mask = perturbed_df["timestamp_utc"] > cutoff_ts
    perturbed_df.loc[future_mask, "total_precipitation"] = 999.0
    perturbed_df.loc[future_mask, "2m_temperature"] = -40.0
    perturbed_df.loc[future_mask, "surface_pressure"] = 920.0
    perturbed_df.loc[future_mask, "volumetric_soil_water_layer_1"] = 0.01
    perturbed_df.loc[future_mask, "volumetric_soil_water_layer_3"] = 0.01

    feat_base = compute_causal_rolling_features(base_df)
    feat_pert = compute_causal_rolling_features(perturbed_df)

    past_mask = feat_base["timestamp_utc"] <= cutoff_ts
    for col in ALL_CAUSAL_FEATURES:
        np.testing.assert_allclose(
            feat_base.loc[past_mask, col].to_numpy(),
            feat_pert.loc[past_mask, col].to_numpy(),
            rtol=0.0,
            atol=1e-12,
            err_msg=f"Future data leaked into feature {col}!",
        )


def test_causal_features_accumulate_over_past_only():
    df = _sample_timeseries()
    out = compute_causal_rolling_features(df)
    assert all(col in out.columns for col in CAUSAL_TEMPORAL_FEATURES)
    assert (out["precip_sum_7d"] + 1e-9 >= out["total_precipitation"]).all()
    assert (out["precip_sum_30d"] + 1e-9 >= out["precip_sum_7d"]).all()


def test_canonical_loc_key_stability():
    k1 = make_loc_key(pd.Series([20.17591]), pd.Series([85.61942]))
    k2 = make_loc_key(pd.Series([20.17589]), pd.Series([85.61941]))
    assert k1.iloc[0] == k2.iloc[0] == "20.176_85.619"


def test_live_causal_row_schema():
    row = extract_live_causal_row({"temperature": 31.0, "humidity": 70.0})
    assert list(row.columns) == ALL_CAUSAL_FEATURES
    assert len(row) == 1
