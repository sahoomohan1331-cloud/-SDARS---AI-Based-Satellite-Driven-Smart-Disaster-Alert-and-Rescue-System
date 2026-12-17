"""Fetch IBTrACS best-track archive for cyclone label generation.

Downloads the NOAA IBTrACS v04r00 CSV (~308 MB) to data/raw/.
The file is gitignored — run this script to re-fetch on a fresh clone.

Source: https://www.ncei.noaa.gov/products/international-best-track-archive
"""

import sys
import urllib.request
from pathlib import Path

IBTRACS_URL = (
    "https://www.ncei.noaa.gov/data/"
    "international-best-track-archive-for-climate-stewardship-ibtracs/"
    "v04r00/access/csv/ibtracs.ALL.list.v04r00.csv"
)
OUT_PATH = Path(__file__).resolve().parents[2] / "data" / "raw" / "ibtracs.ALL.list.v04r00.csv"


def fetch(force: bool = False) -> Path:
    """Download the IBTrACS v04r00 CSV to OUT_PATH unless already present."""
    if OUT_PATH.exists() and not force:
        print(f"[+] IBTrACS already present at {OUT_PATH}")
        return OUT_PATH
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    print(f"[*] Downloading IBTrACS to {OUT_PATH}...")
    urllib.request.urlretrieve(IBTRACS_URL, OUT_PATH)
    print(f"[+] Downloaded {OUT_PATH.stat().st_size:,} bytes")
    return OUT_PATH


if __name__ == "__main__":
    fetch(force="--force" in sys.argv)
