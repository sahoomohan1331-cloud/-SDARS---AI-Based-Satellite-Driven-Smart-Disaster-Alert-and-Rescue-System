"""Fetch Dartmouth Flood Observatory (DFO) event catalog for flood labeling.

Downloads the official DFO Global Flood Records v0.9.0 GeoPackage (~4.3 MB)
from Zenodo (linked by https://floodobservatory.colorado.edu/wiki/FloodRecords)
to data/raw/. The file is gitignored — run this script on a fresh clone.

Source: https://doi.org/10.5281/zenodo.19288170 (v0.9.0 record 19288171)
Coverage: January 1985 to January 2024 (5,503 flood event MultiPolygons)
"""

import sys
import urllib.request
from pathlib import Path

DFO_URL = "https://zenodo.org/api/records/19288171/files/Global_Flood_Records.gpkg/content"
OUT_PATH = Path(__file__).resolve().parents[2] / "data" / "raw" / "dfo_flood_events.gpkg"


def fetch(force: bool = False) -> Path:
    """Download the DFO Global Flood Records GeoPackage to OUT_PATH unless present."""
    if OUT_PATH.exists() and not force:
        print(f"[+] DFO flood catalog already present at {OUT_PATH}")
        return OUT_PATH
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    print(f"[*] Downloading DFO Global Flood Records to {OUT_PATH}...")
    urllib.request.urlretrieve(DFO_URL, OUT_PATH)
    print(f"[+] Downloaded {OUT_PATH.stat().st_size:,} bytes")
    return OUT_PATH


if __name__ == "__main__":
    fetch(force="--force" in sys.argv)
