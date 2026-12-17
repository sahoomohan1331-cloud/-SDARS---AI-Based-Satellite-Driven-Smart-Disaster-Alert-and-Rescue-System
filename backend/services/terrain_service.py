"""Terrain elevation and slope lookup service for ORION.

Provides real topographic slope (degrees) and elevation (metres) for any coordinate:
1. Fast offline lookup from pre-aggregated NASA SRTM 30 m grid (`data/processed/terrain.parquet`)
   when within covered regional bounds.
2. Live batch 5-point finite-difference DEM gradient via Open-Meteo `/v1/elevation`
   anywhere globally.
3. Explicitly reports `slope_available = False` (`slope_deg = None`) when offline
   outside local SRTM coverage rather than substituting a silent hardcoded default.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd
import requests

logger = logging.getLogger("orion.terrain")

METRES_PER_DEGREE_LAT = 111320.0
OPEN_METEO_ELEVATION_URL = "https://api.open-meteo.com/v1/elevation"


def compute_slope_deg_from_cross(
    elev_n: float,
    elev_s: float,
    elev_e: float,
    elev_w: float,
    center_lat: float,
    delta_deg: float = 0.002,
) -> float:
    """Compute local topographic slope in degrees from N/S/E/W elevation samples."""
    dy = max(2.0 * delta_deg * METRES_PER_DEGREE_LAT, 1.0)
    cos_lat = max(abs(math.cos(math.radians(center_lat))), 1e-4)
    dx = max(2.0 * delta_deg * METRES_PER_DEGREE_LAT * cos_lat, 1.0)

    dz_dy = (float(elev_n) - float(elev_s)) / dy
    dz_dx = (float(elev_e) - float(elev_w)) / dx

    slope_rad = math.atan(math.sqrt(dz_dx ** 2 + dz_dy ** 2))
    return round(math.degrees(slope_rad), 2)


class TerrainService:
    """Offline-capable regional SRTM lookup paired with global DEM gradient lookup."""

    def __init__(self, repo_root: Optional[Path] = None) -> None:
        if repo_root is None:
            repo_root = Path(__file__).resolve().parents[2]
        self.repo_root = Path(repo_root)
        self._regional_grid: Optional[pd.DataFrame] = None
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._load_regional_srtm()

    def _load_regional_srtm(self) -> None:
        meta_path = self.repo_root / "data" / "processed" / "grid_metadata.parquet"
        terrain_path = self.repo_root / "data" / "processed" / "terrain.parquet"
        if not (meta_path.exists() and terrain_path.exists()):
            return
        try:
            meta = pd.read_parquet(meta_path)
            terrain = pd.read_parquet(terrain_path)
            merged = meta.merge(terrain, on="grid_id", how="inner")
            if not merged.empty:
                self._regional_grid = merged
                logger.info("Loaded regional SRTM 30 m grid (%d cells)", len(merged))
        except Exception as exc:
            logger.warning("Failed to load regional SRTM grid: %s", exc)

    def lookup_regional_srtm(
        self, lat: float, lon: float, max_dist_deg: float = 0.35
    ) -> Optional[Dict[str, Any]]:
        """Return nearest precomputed 30 m SRTM terrain record if within `max_dist_deg`."""
        if self._regional_grid is None or self._regional_grid.empty:
            return None

        dlat = self._regional_grid["lat"] - lat
        dlon = (self._regional_grid["lon"] - lon) * math.cos(math.radians(lat))
        dist_deg = (dlat ** 2 + dlon ** 2).pow(0.5)
        idx = dist_deg.idxmin()
        min_dist = float(dist_deg.loc[idx])
        if min_dist > max_dist_deg:
            return None

        row = self._regional_grid.loc[idx]
        return {
            "elevation_m": round(float(row["mean_elevation_m"]), 1),
            "slope_deg": round(float(row["p95_slope_deg"]), 2),
            "max_slope_deg": round(float(row["max_slope_deg"]), 2),
            "slope_available": True,
            "terrain_source": "NASA SRTM 30m Local Grid",
            "grid_id": str(row["grid_id"]),
        }

    def fetch_global_dem_slope(
        self, lat: float, lon: float, delta_deg: float = 0.002, timeout: float = 1.5
    ) -> Optional[Dict[str, Any]]:
        """Compute finite-difference DEM slope via a single Open-Meteo `/v1/elevation` batch request."""
        lats = [lat, lat + delta_deg, lat - delta_deg, lat, lat]
        lons = [lon, lon, lon, lon + delta_deg, lon - delta_deg]
        try:
            resp = requests.get(
                OPEN_METEO_ELEVATION_URL,
                params={
                    "latitude": ",".join(f"{x:.5f}" for x in lats),
                    "longitude": ",".join(f"{x:.5f}" for x in lons),
                },
                timeout=timeout,
            )
            resp.raise_for_status()
            elevs = resp.json().get("elevation", [])
            if len(elevs) != 5 or any(e is None for e in elevs):
                return None
            center_el, elev_n, elev_s, elev_e, elev_w = [float(x) for x in elevs]
            slope_deg = compute_slope_deg_from_cross(
                elev_n, elev_s, elev_e, elev_w, center_lat=lat, delta_deg=delta_deg
            )
            return {
                "elevation_m": round(max(center_el, 0.0), 1),
                "slope_deg": slope_deg,
                "slope_available": True,
                "terrain_source": "Open-Meteo Copernicus DEM",
            }
        except Exception as exc:
            logger.debug("Global DEM elevation query failed for (%s, %s): %s", lat, lon, exc)
            return None

    def get_terrain_profile(self, lat: float, lon: float) -> Dict[str, Any]:
        """Return elevation, real slope, and provenance with explicit unavailability on failure."""
        cache_key = f"{round(lat, 2)}_{round(lon, 2)}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        regional = self.lookup_regional_srtm(lat, lon)
        if regional is not None:
            self._cache[cache_key] = regional
            return regional

        global_dem = self.fetch_global_dem_slope(lat, lon)
        if global_dem is not None:
            self._cache[cache_key] = global_dem
            return global_dem

        return {
            "elevation_m": None,
            "slope_deg": None,
            "slope_available": False,
            "terrain_source": "Unavailable Offline",
        }


terrain_service = TerrainService()
