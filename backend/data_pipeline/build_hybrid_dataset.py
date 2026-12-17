"""Hybrid ERA5 Dataset Builder using Open-Meteo Historical Weather API.

Extracts 6-hourly ERA5 reanalysis data for global land points using the
Open-Meteo Historical Weather API, which serves ERA5 data as pre-indexed
point time-series. No global grid download required — returns only the
requested lat/lon point data.

Why not WeatherBench 2 / ARCO-ERA5 Zarr stores?
  Both use chunks=[1, 721, 1440] (entire globe per hour). Extracting point
  time-series requires downloading ~1.5 MB of compressed global raster per
  timestep per variable — 26 GB/year, ~950 GB for 36 years. Not feasible
  from a home connection. Open-Meteo serves the same ERA5 data as indexed
  station time-series, transferring only ~200 KB per point per year.

Variables extracted (9 available):
  temperature_2m           (C)   -> 2m_temperature
  dew_point_2m             (C)   -> 2m_dewpoint_temperature
  surface_pressure         (hPa) -> surface_pressure
  wind_speed_10m           (km/h)-> 10m wind speed
  wind_gusts_10m           (km/h)-> instantaneous_10m_wind_gust
  precipitation            (mm)  -> total_precipitation
  cloud_cover              (%)   -> total_cloud_cover
  soil_moisture_0_to_7cm   (m3/m3) -> volumetric_soil_water_layer_1
  soil_moisture_7_to_28cm  (m3/m3) -> volumetric_soil_water_layer_2
  soil_moisture_28_to_100cm(m3/m3) -> volumetric_soil_water_layer_3

Derived variables:
  wind_speed_10m_kmh       (already in km/h from API)
  relative_humidity_2m     (%) from T and Td via Magnus formula

Placeholder columns (NaN, to be filled later from GEE/ARCO):
  cape                     (J/kg) - convective_available_potential_energy

Coverage: 1940-01-01 to present (including 2024)
"""

from __future__ import annotations

import argparse
import io
import logging
import sys
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
import requests

# Force UTF-8 stdout on Windows
if hasattr(sys.stdout, "buffer") and (
    not sys.stdout.encoding or sys.stdout.encoding.lower() != "utf-8"
):
    sys.stdout = io.TextIOWrapper(
        sys.stdout.buffer, encoding="utf-8", errors="replace"
    )

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

OPEN_METEO_URL = "https://archive-api.open-meteo.com/v1/archive"

# Variables to request from the Open-Meteo Historical API
HOURLY_VARS = [
    "temperature_2m",
    "dew_point_2m",
    "surface_pressure",
    "wind_speed_10m",
    "wind_gusts_10m",
    "precipitation",
    "cloud_cover",
    "soil_moisture_0_to_7cm",
    "soil_moisture_7_to_28cm",
    "soil_moisture_28_to_100cm",
]

# Mapping from Open-Meteo names to our standardized column names
COLUMN_MAP = {
    "temperature_2m": "2m_temperature",
    "dew_point_2m": "2m_dewpoint_temperature",
    "surface_pressure": "surface_pressure",
    "wind_speed_10m": "wind_speed_10m_kmh",
    "wind_gusts_10m": "instantaneous_10m_wind_gust",
    "precipitation": "total_precipitation",
    "cloud_cover": "total_cloud_cover",
    "soil_moisture_0_to_7cm": "volumetric_soil_water_layer_1",
    "soil_moisture_7_to_28cm": "volumetric_soil_water_layer_2",
    "soil_moisture_28_to_100cm": "volumetric_soil_water_layer_3",
}

DEFAULT_OUTPUT_DIR = Path("data/processed")

logger = logging.getLogger("build_hybrid_dataset")


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def setup_logging() -> logging.Logger:
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    fmt = logging.Formatter(
        "[%(asctime)s] %(levelname)s %(message)s", "%H:%M:%S"
    )
    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(fmt)
    logger.addHandler(ch)
    return logger


# ---------------------------------------------------------------------------
# Land point generation
# ---------------------------------------------------------------------------

def generate_land_points(n: int = 2000, seed: int = 42) -> list[tuple[float, float]]:
    """Return n global land-candidate (lat, lon) in -180/180 convention.

    Loads from data/processed/global_land_points.parquet if available.
    Otherwise samples randomly; ocean cells are filtered post-hoc (Open-Meteo
    returns NaN for ocean grid cells on soil moisture variables).
    """
    pts_file = Path("data/processed/global_land_points.parquet")
    if pts_file.exists():
        df = pd.read_parquet(pts_file)
        pts = list(zip(df["lat"].tolist(), df["lon"].tolist()))
        logger.info(
            "Loaded %d pre-saved land points from %s", len(pts), pts_file
        )
        return pts[:n]

    logger.info("Generating %d candidate global points (seed=%d)...", n * 3, seed)
    rng = np.random.default_rng(seed)
    lats = rng.uniform(-56.0, 75.0, n * 3)
    lons = rng.uniform(-180.0, 180.0, n * 3)
    lats = np.round(lats * 4) / 4
    lons = np.round(lons * 4) / 4

    seen: set[tuple[float, float]] = set()
    pts: list[tuple[float, float]] = []
    for la, lo in zip(lats, lons):
        key = (float(la), float(lo))
        if key not in seen:
            seen.add(key)
            pts.append(key)
        if len(pts) >= n:
            break
    logger.info("Generated %d unique candidate grid cells", len(pts))
    return pts


def save_land_points(points: list[tuple[float, float]]) -> None:
    out = Path("data/processed/global_land_points.parquet")
    out.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(points, columns=["lat", "lon"]).to_parquet(out, index=False)
    logger.info("Saved %d land points -> %s", len(points), out)


# ---------------------------------------------------------------------------
# Derived variables
# ---------------------------------------------------------------------------

def calc_relative_humidity(temp_c: np.ndarray, dewpoint_c: np.ndarray) -> np.ndarray:
    """Relative humidity (%) via Magnus formula. Inputs in Celsius."""
    rh = 100.0 * (
        np.exp(17.625 * dewpoint_c / (243.04 + dewpoint_c))
        / np.exp(17.625 * temp_c / (243.04 + temp_c))
    )
    return np.clip(rh, 0.0, 100.0)


# ---------------------------------------------------------------------------
# Open-Meteo API fetch for a single point
# ---------------------------------------------------------------------------

def fetch_point_year(
    lat: float,
    lon: float,
    year: int,
    point_id: str,
    session: requests.Session,
    max_retries: int = 3,
) -> pd.DataFrame | None:
    """Fetch 6-hourly ERA5 data for one point for one year from Open-Meteo.

    Returns a tidy DataFrame or None if the point is over ocean / request fails.
    """
    params = {
        "latitude": round(lat, 4),
        "longitude": round(lon, 4),
        "start_date": f"{year}-01-01",
        "end_date": f"{year}-12-31",
        "hourly": ",".join(HOURLY_VARS),
        "timezone": "UTC",
        "models": "era5",
    }

    for attempt in range(max_retries):
        try:
            resp = session.get(OPEN_METEO_URL, params=params, timeout=30)
            if resp.status_code == 429:
                # Rate limited — back off
                wait = 2 ** (attempt + 1)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            data = resp.json()
            if "error" in data:
                logger.debug("API error for (%.2f,%.2f): %s", lat, lon, data.get("reason", data["error"]))
                return None
            break
        except Exception as exc:
            if attempt == max_retries - 1:
                logger.debug("Request failed for (%.2f,%.2f): %s", lat, lon, exc)
                return None
            time.sleep(1)
    else:
        return None

    hourly = data.get("hourly", {})
    timestamps = hourly.get("time", [])
    if not timestamps:
        return None

    # Build DataFrame
    df = pd.DataFrame({"timestamp_utc": pd.to_datetime(timestamps)})
    df["point_id"] = point_id
    df["lat"] = lat
    df["lon"] = lon

    for om_name, std_name in COLUMN_MAP.items():
        vals = hourly.get(om_name, [])
        if vals:
            df[std_name] = vals
        else:
            df[std_name] = np.nan

    # Filter to 6-hourly (00, 06, 12, 18 UTC)
    df = df[df["timestamp_utc"].dt.hour.isin([0, 6, 12, 18])].copy()

    # Check if this is an ocean cell (all soil moisture NaN)
    soil_cols = [
        "volumetric_soil_water_layer_1",
        "volumetric_soil_water_layer_2",
        "volumetric_soil_water_layer_3",
    ]
    if all(df[c].isna().all() for c in soil_cols if c in df.columns):
        return None  # Ocean cell

    # Derived variables
    if "2m_temperature" in df.columns and "2m_dewpoint_temperature" in df.columns:
        df["relative_humidity_2m"] = calc_relative_humidity(
            df["2m_temperature"].values.astype(float),
            df["2m_dewpoint_temperature"].values.astype(float),
        )

    # Placeholder columns for variables not available from Open-Meteo
    df["convective_available_potential_energy"] = np.nan

    return df


# ---------------------------------------------------------------------------
# Batch extraction with threading
# ---------------------------------------------------------------------------

def extract_year(
    year: int,
    points: list[tuple[float, float]],
    max_workers: int = 8,
) -> pd.DataFrame:
    """Extract 6-hourly ERA5 data for one year across all land points.

    Uses ThreadPoolExecutor for parallel HTTP requests to Open-Meteo.
    Respects rate limits with exponential backoff.
    """
    logger.info("-- Extracting year %d | %d points | %d threads --", year, len(points), max_workers)
    t0 = time.time()

    session = requests.Session()
    adapter = requests.adapters.HTTPAdapter(
        max_retries=3,
        pool_connections=max_workers,
        pool_maxsize=max_workers,
    )
    session.mount("https://", adapter)

    results: list[pd.DataFrame] = []
    land_count = 0
    ocean_count = 0
    fail_count = 0

    def _fetch(args):
        i, (lat, lon) = args
        return i, lat, lon, fetch_point_year(
            lat, lon, year, f"pt_{i:04d}", session
        )

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(_fetch, (i, pt)): i
            for i, pt in enumerate(points)
        }
        done = 0
        for future in as_completed(futures):
            done += 1
            try:
                i, lat, lon, df = future.result()
            except Exception as exc:
                fail_count += 1
                continue

            if df is None:
                ocean_count += 1
            else:
                land_count += 1
                results.append(df)

            if done % 50 == 0 or done == len(points):
                elapsed = time.time() - t0
                rate = done / elapsed if elapsed > 0 else 0
                logger.info(
                    "  Progress: %d/%d (land=%d ocean=%d fail=%d) | %.1f pts/s | %.0fs",
                    done, len(points), land_count, ocean_count, fail_count,
                    rate, elapsed,
                )

    if not results:
        logger.error("No land points extracted for year %d!", year)
        return pd.DataFrame()

    df = pd.concat(results, ignore_index=True)
    elapsed = time.time() - t0
    logger.info(
        "  DONE year %d: %d rows | %d land pts | %.1f s total",
        year, len(df), land_count, elapsed,
    )

    # Save confirmed land points for future runs
    confirmed = df[["lat", "lon"]].drop_duplicates()
    if len(confirmed) > 100:
        save_land_points(list(zip(confirmed["lat"], confirmed["lon"])))

    return df


# ---------------------------------------------------------------------------
# Full pipeline
# ---------------------------------------------------------------------------

def run_extraction(
    start_year: int = 1990,
    end_year: int = 2025,
    n_points: int = 2000,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    seed: int = 42,
    max_workers: int = 8,
) -> None:
    """Extract hybrid ERA5 data for all years. Resume-safe."""
    output_dir.mkdir(parents=True, exist_ok=True)
    points = generate_land_points(n=n_points, seed=seed)

    total_rows = 0
    for year in range(start_year, end_year + 1):
        out_file = output_dir / f"hybrid_era5_{year}.parquet"
        if out_file.exists():
            mb = out_file.stat().st_size / 1024 / 1024
            logger.info("Year %d exists (%s, %.1f MB) -- skipping.", year, out_file.name, mb)
            continue

        df = extract_year(year, points, max_workers=max_workers)
        if df.empty:
            continue

        df.to_parquet(out_file, index=False)
        mb = out_file.stat().st_size / 1024 / 1024
        total_rows += len(df)
        logger.info("Saved %s (%d rows, %.1f MB)", out_file.name, len(df), mb)

    logger.info("=" * 60)
    logger.info("Pipeline complete: %d total rows", total_rows)


# ---------------------------------------------------------------------------
# Test run
# ---------------------------------------------------------------------------

def run_test(
    n_points: int = 100,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    max_workers: int = 8,
) -> None:
    """Smoke test: 100 global land points for year 2024."""
    logger.info("=" * 60)
    logger.info("HYBRID ERA5 TEST: %d points, year 2024, %d threads", n_points, max_workers)
    logger.info("=" * 60)

    output_dir.mkdir(parents=True, exist_ok=True)
    out_file = output_dir / "global_hybrid_2024.parquet"

    points = generate_land_points(n=n_points, seed=42)
    df = extract_year(2024, points, max_workers=max_workers)

    if df.empty:
        logger.error("Test produced no data.")
        return

    df.to_parquet(out_file, index=False)
    mb = out_file.stat().st_size / 1024 / 1024

    print("\n" + "=" * 60)
    print("TEST COMPLETE -- global_hybrid_2024.parquet")
    print("=" * 60)
    print(f"Total rows   : {len(df):,}")
    print(f"Land points  : {df['point_id'].nunique()}")
    print(f"Columns ({len(df.columns)}): {df.columns.tolist()}")
    print(f"Output size  : {mb:.2f} MB")
    print(f"Path         : {out_file.resolve()}")
    print()
    print("First 5 rows:")
    pd.set_option("display.max_columns", 20)
    pd.set_option("display.width", 220)
    print(df.head(5).to_string(index=False))
    print()
    print("Variable ranges (min -> max):")
    for col in df.select_dtypes(include=[np.number]).columns:
        mn = df[col].min()
        mx = df[col].max()
        nn = df[col].notna().sum()
        print(f"  {col:<48} {mn:12.4f} -> {mx:12.4f}  ({nn:,} non-null)")
    print("=" * 60)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Hybrid ERA5 Dataset Builder (Open-Meteo + placeholders)"
    )
    parser.add_argument(
        "--test-run", action="store_true",
        help="100 points for 2024, saves global_hybrid_2024.parquet",
    )
    parser.add_argument(
        "--extract-all", action="store_true",
        help="Extract 36 years (1990-2025), one parquet per year",
    )
    parser.add_argument(
        "--extract-years", nargs=2, type=int, metavar=("START", "END"),
        help="Extract year range, e.g. --extract-years 1990 2025",
    )
    parser.add_argument(
        "--points", type=int, default=2000,
        help="Number of global land points (default: 2000)",
    )
    parser.add_argument(
        "--workers", type=int, default=8,
        help="Parallel HTTP threads (default: 8)",
    )
    parser.add_argument(
        "--output-dir", type=str, default="data/processed",
    )
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    setup_logging()
    out = Path(args.output_dir)

    if args.test_run:
        run_test(n_points=100, output_dir=out, max_workers=args.workers)
    elif args.extract_all or args.extract_years:
        sy = args.extract_years[0] if args.extract_years else 1990
        ey = args.extract_years[1] if args.extract_years else 2025
        run_extraction(
            start_year=sy, end_year=ey,
            n_points=args.points, output_dir=out,
            seed=args.seed, max_workers=args.workers,
        )
    else:
        parser.print_help()
        print("\nQuick start:  python backend/data_pipeline/build_hybrid_dataset.py --test-run")


if __name__ == "__main__":
    main()
