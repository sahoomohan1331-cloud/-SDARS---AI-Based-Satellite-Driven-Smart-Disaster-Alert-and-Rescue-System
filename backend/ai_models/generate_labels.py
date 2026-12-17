"""
Target Label Generator for ERA5 Reanalysis Dataset
Strictly adheres to Scientific Integrity Rule 4 & 5:
- Percentile thresholds calculated EXCLUSIVELY on 1990-2018 historical data to prevent future leakage.
- Binary targets generated for Flood, Heatwave, Cyclone, and Drought.
- Saves clean, labeled dataset to data/processed/training_ready_data.parquet.
"""
import json
import sqlite3
import struct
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

DEFAULT_IBTRACS_PATH = REPO_ROOT / "data" / "raw" / "ibtracs.ALL.list.v04r00.csv"
DEFAULT_DFO_PATH = REPO_ROOT / "data" / "raw" / "dfo_flood_events.gpkg"
DEFAULT_HEATWAVE_CATALOG_PATH = REPO_ROOT / "data" / "raw" / "emdat_archive.xlsx"
LOC_COUNTRY_MAP_PATH = REPO_ROOT / "data" / "processed" / "loc_key_country_map.json"
EMDAT_COUNTRY_ALIASES = {
    "United States": "United States of America",
    "USA": "United States of America",
    "Russia": "Russian Federation",
}


def _to_utc_ns(series: pd.Series) -> np.ndarray:
    """Convert timestamp Series (naive UTC or tz-aware) to epoch nanoseconds int64."""
    return (
        pd.to_datetime(series, errors="coerce", utc=True)
        .dt.tz_convert(None)
        .to_numpy(dtype="datetime64[ns]")
        .astype(np.int64)
    )


def label_cyclone_from_ibtracs(
    df: pd.DataFrame,
    ibtracs_path: str | Path = DEFAULT_IBTRACS_PATH,
    radius_km: float = 150.0,
    time_window_hours: float = 3.0,
    wind_threshold_kt: float = 34.0,
) -> np.ndarray:
    """
    Label cyclones from IBTrACS v04r00 best-track archive.

    A (loc_key, timestamp_utc) row is labeled positive iff an IBTrACS track point
    satisfies ALL of:
      - within radius_km of the loc_key's (lat, lon) — haversine distance
      - within +/- time_window_hours of the row's timestamp
      - USA_WIND >= wind_threshold_kt (34 kt = tropical storm strength)

    IBTrACS is an independent label source — built from agency post-storm
    analyses (satellite, radar, recon, ship reports), NOT from ERA5.
    This replaces the previous self-threshold label
    (pressure < 990 AND wind > 80) which was derived from the same
    fields as the feature vector — see AUDIT.md Section 1.

    Expected effect: cyclone model PR-AUC drops from ~0.9997 (circular)
    to a realistic value indicating genuine predictive skill.
    """
    from sklearn.neighbors import BallTree

    csv_path = Path(ibtracs_path)
    if not csv_path.exists() and not csv_path.is_absolute():
        candidate = REPO_ROOT / csv_path
        if candidate.exists():
            csv_path = candidate
    if not csv_path.exists():
        raise FileNotFoundError(
            f"IBTrACS CSV not found at {csv_path}. Run `python backend/data_pipeline/fetch_ibtracs.py` first."
        )

    time_col = "timestamp_utc" if "timestamp_utc" in df.columns else "time"

    tracks = pd.read_csv(
        csv_path,
        skiprows=[1],
        usecols=["ISO_TIME", "LAT", "LON", "USA_WIND"],
        low_memory=False,
    )
    tracks["ISO_TIME"] = pd.to_datetime(tracks["ISO_TIME"], errors="coerce", utc=True)
    tracks["USA_WIND"] = pd.to_numeric(tracks["USA_WIND"], errors="coerce")
    tracks["LAT"] = pd.to_numeric(tracks["LAT"], errors="coerce")
    tracks["LON"] = pd.to_numeric(tracks["LON"], errors="coerce")

    tracks = tracks.dropna(subset=["ISO_TIME", "LAT", "LON", "USA_WIND"])
    tracks = tracks[tracks["USA_WIND"] >= wind_threshold_kt].reset_index(drop=True)
    print(f"[*] IBTrACS: {len(tracks):,} storm points at or above {wind_threshold_kt} kt")

    if tracks.empty:
        raise RuntimeError("IBTrACS yielded zero qualifying storm points — check CSV format")

    if df.empty:
        return np.zeros(0, dtype=np.int8)

    grid = df[["loc_key", "lat", "lon"]].drop_duplicates("loc_key").reset_index(drop=True)
    grid_latlon_rad = np.radians(grid[["lat", "lon"]].to_numpy())
    track_latlon_rad = np.radians(tracks[["LAT", "LON"]].to_numpy())
    tree = BallTree(track_latlon_rad, metric="haversine")
    radius_rad = radius_km / 6371.0

    track_times_all_ns = _to_utc_ns(tracks["ISO_TIME"])
    valid_row_time = df[time_col].notna().to_numpy()
    row_times_all_ns = _to_utc_ns(df[time_col])

    labels = np.zeros(len(df), dtype=np.int8)
    window_ns = int(time_window_hours * 3600 * 1e9)

    neighbors_per_grid = tree.query_radius(grid_latlon_rad, r=radius_rad)

    for i, loc_key in enumerate(grid["loc_key"]):
        idxs = neighbors_per_grid[i]
        if len(idxs) == 0:
            continue
        track_times_ns = np.sort(track_times_all_ns[idxs])

        row_mask = (df["loc_key"] == loc_key).to_numpy() & valid_row_time
        if not row_mask.any():
            continue
        row_times_ns = row_times_all_ns[row_mask]

        pos = np.searchsorted(track_times_ns, row_times_ns)
        pos_prev = np.clip(pos - 1, 0, len(track_times_ns) - 1)
        pos_next = np.clip(pos, 0, len(track_times_ns) - 1)
        diff_prev = np.abs(row_times_ns - track_times_ns[pos_prev])
        diff_next = np.abs(row_times_ns - track_times_ns[pos_next])
        near_any = (diff_prev <= window_ns) | (diff_next <= window_ns)

        labels[row_mask] = near_any.astype(np.int8)

    return labels


def _resolve_repo_path(path: str | Path) -> Path:
    p = Path(path)
    if not p.exists() and not p.is_absolute():
        candidate = REPO_ROOT / p
        if candidate.exists():
            return candidate
    return p


def load_loc_country_map(path: str | Path = LOC_COUNTRY_MAP_PATH) -> dict:
    """Load cached loc_key -> country metadata JSON generated via Nominatim."""
    map_path = _resolve_repo_path(path)
    if not map_path.exists():
        raise FileNotFoundError(
            f"loc_key country map not found at {map_path}."
        )
    with open(map_path, "r", encoding="utf-8") as f:
        return json.load(f)


def _parse_wkb_multipolygon(blob: bytes):
    """Parse GeoPackage StandardGeoPackageBinary into (envelope, polygons)."""
    flags = blob[3]
    env_ind = (flags >> 1) & 7
    env = struct.unpack("<4d", blob[8:40]) if env_ind >= 1 else None
    off = 8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[env_ind]

    polys = []

    def parse_geom(pos: int) -> int:
        bo = "<" if blob[pos] == 1 else ">"
        wtype = struct.unpack(bo + "I", blob[pos + 1 : pos + 5])[0]
        pos += 5
        if wtype == 3:  # WKBPolygon
            n_rings = struct.unpack(bo + "I", blob[pos : pos + 4])[0]
            pos += 4
            rings = []
            for _ in range(n_rings):
                n_pts = struct.unpack(bo + "I", blob[pos : pos + 4])[0]
                pos += 4
                pts = np.frombuffer(blob, dtype=bo + "f8", count=n_pts * 2, offset=pos).reshape(n_pts, 2)
                pos += n_pts * 16
                rings.append(pts)
            polys.append(rings)
        elif wtype == 6:  # WKBMultiPolygon
            n_polys = struct.unpack(bo + "I", blob[pos : pos + 4])[0]
            pos += 4
            for _ in range(n_polys):
                pos = parse_geom(pos)
        else:
            raise ValueError(f"Unsupported WKB geometry type in DFO GPKG: {wtype}")
        return pos

    parse_geom(off)
    return env, polys


def _point_in_ring(x: float, y: float, ring: np.ndarray) -> bool:
    xs = ring[:, 0]
    ys = ring[:, 1]
    x1, y1 = xs[:-1], ys[:-1]
    x2, y2 = xs[1:], ys[1:]
    dy = np.where(y2 != y1, y2 - y1, 1e-18)
    cond = ((y1 > y) != (y2 > y)) & (x < (x2 - x1) * (y - y1) / dy + x1)
    return bool(np.sum(cond) % 2 == 1)


def _point_in_polys(x: float, y: float, polys) -> bool:
    for rings in polys:
        if _point_in_ring(x, y, rings[0]):
            if not any(_point_in_ring(x, y, hole) for hole in rings[1:]):
                return True
    return False


def label_flood_from_dfo(
    df: pd.DataFrame,
    dfo_path: str | Path = DEFAULT_DFO_PATH,
    loc_country_map: dict | None = None,
    onset_margin_days: int = 3,
    recession_margin_days: int = 7,
    cell_half_deg: float = 0.25,
) -> np.ndarray:
    """
    Label floods from Dartmouth Flood Observatory (DFO) event polygons.

    A (loc_key, timestamp_utc) row is labeled positive iff:
      - loc_key maps to a land/coastal country in loc_country_map
      - the 0.25-deg ERA5 cell around (lat, lon) overlaps a DFO flood
        MultiPolygon in Global_Flood_Records.gpkg (Zenodo 19288171, v0.9.0)
      - timestamp_utc lies in [BeginDate - onset_margin_days,
        EndDate + recession_margin_days 23:59:59 UTC]

    Spatial MultiPolygon cell overlap avoids whole-country false positives
    (e.g., Maine flood labeling Texas) while preserving ERA5 grid alignment.
    """
    gpkg_path = _resolve_repo_path(dfo_path)
    if not gpkg_path.exists():
        raise FileNotFoundError(
            f"DFO GeoPackage not found at {gpkg_path}. Run `python backend/data_pipeline/fetch_dfo.py` first."
        )

    if loc_country_map is None:
        loc_country_map = load_loc_country_map()

    if df.empty:
        return np.zeros(0, dtype=np.int8)

    time_col = "timestamp_utc" if "timestamp_utc" in df.columns else "time"

    conn = sqlite3.connect(str(gpkg_path))
    try:
        rows = conn.execute("SELECT geom, BeginDate, EndDate FROM combined_floods").fetchall()
    finally:
        conn.close()

    if not rows:
        raise RuntimeError("DFO GeoPackage yielded zero rows — check GPKG integrity")

    bdates = pd.Series(pd.to_datetime([r[1] for r in rows], errors="coerce", utc=True))
    edates = pd.Series(pd.to_datetime([r[2] for r in rows], errors="coerce", utc=True))
    valid_ev = (bdates.notna() & edates.notna()).to_numpy()
    b_ns_all = _to_utc_ns(bdates[valid_ev] - pd.Timedelta(days=onset_margin_days))
    e_ns_all = _to_utc_ns(
        edates[valid_ev] + pd.Timedelta(days=recession_margin_days, hours=23, minutes=59, seconds=59)
    )
    valid_rows = [r for r, ok in zip(rows, valid_ev) if ok]

    grid = df[["loc_key", "lat", "lon"]].drop_duplicates("loc_key").reset_index(drop=True)
    # Keep only points resolved to a country in loc_country_map (skips open ocean)
    land_mask = [bool((loc_country_map.get(str(lk)) or {}).get("country")) for lk in grid["loc_key"]]
    grid = grid[land_mask].reset_index(drop=True)
    if grid.empty:
        return np.zeros(len(df), dtype=np.int8)

    g_lons = grid["lon"].to_numpy(dtype=float)
    g_lats = grid["lat"].to_numpy(dtype=float)
    loc_keys = [str(lk) for lk in grid["loc_key"]]
    stencil = (-cell_half_deg, 0.0, cell_half_deg) if cell_half_deg > 0 else (0.0,)

    events_per_loc: dict[str, list[tuple[int, int]]] = {lk: [] for lk in loc_keys}
    for idx, (blob, _, _) in enumerate(valid_rows):
        if not blob:
            continue
        env, polys = _parse_wkb_multipolygon(blob)
        if env is None or not polys:
            continue
        minx, maxx, miny, maxy = env
        b_ns = int(b_ns_all[idx])
        e_ns = int(e_ns_all[idx])

        for gi, lk in enumerate(loc_keys):
            glat = g_lats[gi]
            if glat < miny - cell_half_deg or glat > maxy + cell_half_deg:
                continue
            glon = g_lons[gi]
            for test_x in (glon, glon - 360.0, glon + 360.0):
                if (minx - cell_half_deg) <= test_x <= (maxx + cell_half_deg):
                    if any(_point_in_polys(test_x + dx, glat + dy, polys) for dx in stencil for dy in stencil):
                        events_per_loc[lk].append((b_ns, e_ns))
                        break

    row_times_all_ns = _to_utc_ns(df[time_col])
    valid_row_time = df[time_col].notna().to_numpy()
    labels = np.zeros(len(df), dtype=np.int8)

    for lk, intervals in events_per_loc.items():
        if not intervals:
            continue
        row_mask = (df["loc_key"] == lk).to_numpy() & valid_row_time
        if not row_mask.any():
            continue
        rt = row_times_all_ns[row_mask]
        any_active = np.zeros(len(rt), dtype=bool)
        for b_ns, e_ns in intervals:
            any_active |= (rt >= b_ns) & (rt <= e_ns)
        labels[row_mask] = any_active.astype(np.int8)

    print(f"[*] DFO: labeled {int(labels.sum()):,} flood positives across {sum(1 for v in events_per_loc.values() if v)} active loc_keys")
    return labels


def label_heatwave_from_external(
    df: pd.DataFrame,
    catalog_path: str | Path = DEFAULT_HEATWAVE_CATALOG_PATH,
    loc_mapping: dict | None = None,
    onset_margin_days: int = 3,
    recession_margin_days: int = 5,
    strict_dates: bool = False,
) -> np.ndarray:
    """
    Label heatwaves from the independent EM-DAT Archive event catalog.

    A (loc_key, timestamp_utc) row is labeled positive iff:
      - the loc_key's country (normalized via EMDAT_COUNTRY_ALIASES) matches
        an EM-DAT `Extreme temperature` / `Heat wave` event
      - timestamp_utc lies in `[StartDate - onset_margin_days,
        EndDate + recession_margin_days 23:59:59 UTC]`

    When `strict_dates=False` (Option A), events missing `Start Day` default to
    day 1 of `Start Month` and events missing `End Day` default to the last day
    of `End Month`. When `strict_dates=True` (Option B sensitivity), events with
    missing `Start Day` or `End Day` are dropped.

    Known approximation: EM-DAT heatwave events are country-level. A country
    event labels all grid points in that country positive within the window
    (cf. Lange et al. 2020, Tellman et al. 2021).
    """
    cat_path = _resolve_repo_path(catalog_path)
    if not cat_path.exists():
        raise FileNotFoundError(
            f"Heatwave catalog not found at {cat_path}. Run `python backend/data_pipeline/fetch_heatwave_catalog.py` first."
        )

    if loc_mapping is None:
        loc_mapping = load_loc_country_map()

    if df.empty:
        return np.zeros(0, dtype=np.int8)

    time_col = "timestamp_utc" if "timestamp_utc" in df.columns else "time"

    emdat = pd.read_excel(cat_path)
    hw = emdat[
        (emdat["Disaster Type"] == "Extreme temperature")
        & (emdat["Disaster Subtype"] == "Heat wave")
    ].copy()

    required_cols = ["Start Year", "Start Month", "End Year", "End Month", "Country"]
    if strict_dates:
        required_cols.extend(["Start Day", "End Day"])
    hw = hw.dropna(subset=required_cols).reset_index(drop=True)

    # Resolve loc_key -> EM-DAT country name
    lk_to_country: dict[str, str] = {}
    for lk in df["loc_key"].dropna().astype(str).unique():
        meta = loc_mapping.get(lk)
        raw_country = meta.get("country") if isinstance(meta, dict) else meta
        if raw_country:
            lk_to_country[lk] = EMDAT_COUNTRY_ALIASES.get(str(raw_country), str(raw_country))

    target_countries = set(lk_to_country.values())
    hw = hw[hw["Country"].isin(target_countries)].reset_index(drop=True)
    if hw.empty:
        return np.zeros(len(df), dtype=np.int8)

    events_by_country: dict[str, list[tuple[int, int]]] = {}
    for _, row in hw.iterrows():
        sy, sm = int(row["Start Year"]), int(row["Start Month"])
        sd = int(row["Start Day"]) if pd.notna(row["Start Day"]) else 1
        ey, emon = int(row["End Year"]), int(row["End Month"])
        start_ts = pd.Timestamp(sy, sm, sd, tz="UTC") - pd.Timedelta(days=onset_margin_days)
        if pd.notna(row["End Day"]):
            end_base = pd.Timestamp(ey, emon, int(row["End Day"]), tz="UTC")
        else:
            end_base = pd.Timestamp(ey, emon, 1, tz="UTC") + pd.offsets.MonthEnd(1)
        end_ts = end_base + pd.Timedelta(days=recession_margin_days, hours=23, minutes=59, seconds=59)
        events_by_country.setdefault(str(row["Country"]), []).append(
            (int(start_ts.value), int(end_ts.value))
        )

    row_times_all_ns = _to_utc_ns(df[time_col])
    valid_row_time = df[time_col].notna().to_numpy()
    labels = np.zeros(len(df), dtype=np.int8)
    active_locs = 0

    for lk, country in lk_to_country.items():
        intervals = events_by_country.get(country)
        if not intervals:
            continue
        row_mask = (df["loc_key"].astype(str) == lk).to_numpy() & valid_row_time
        if not row_mask.any():
            continue
        rt = row_times_all_ns[row_mask]
        any_active = np.zeros(len(rt), dtype=bool)
        for b_ns, e_ns in intervals:
            any_active |= (rt >= b_ns) & (rt <= e_ns)
        if any_active.any():
            active_locs += 1
            labels[row_mask] = any_active.astype(np.int8)

    print(
        f"[*] EM-DAT Heatwave: labeled {int(labels.sum()):,} positives across "
        f"{active_locs} active loc_keys ({len(hw)} events, strict_dates={strict_dates})"
    )
    return labels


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
    
    loc_country_map = load_loc_country_map()
    df["flood_target"] = label_flood_from_dfo(
        df,
        dfo_path=DEFAULT_DFO_PATH,
        loc_country_map=loc_country_map,
    )

    df["heatwave_target"] = label_heatwave_from_external(
        df,
        catalog_path=DEFAULT_HEATWAVE_CATALOG_PATH,
        loc_mapping=loc_country_map,
    )

    df["cyclone_target"] = label_cyclone_from_ibtracs(df)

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

