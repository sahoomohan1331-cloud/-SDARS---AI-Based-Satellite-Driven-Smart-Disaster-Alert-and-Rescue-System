"""Fetch independent EM-DAT Archive event catalog for heatwave labeling.

Downloads the official public EM-DAT Emergency Events Database Archive
(`260430_emdat_archive.xlsx`, ~8.1 MB) from Open Data @ UCLouvain Dataverse
to `data/raw/emdat_archive.xlsx`. The file is gitignored — run this script
on a fresh clone.

Source: https://doi.org/10.14428/DVN/I0LTPH (datafile 38893)
Coverage: 1900 to 2024 (global multi-hazard event records; 344 heatwave events 1936-2024)
"""

import sys
import urllib.request
from pathlib import Path

HEATWAVE_URL = "https://dataverse.uclouvain.be/api/access/datafile/38893"
OUT_PATH = Path(__file__).resolve().parents[2] / "data" / "raw" / "emdat_archive.xlsx"


def fetch(force: bool = False) -> Path:
    """Download the EM-DAT Archive workbook to OUT_PATH unless already present."""
    if OUT_PATH.exists() and not force:
        print(f"[+] EM-DAT catalog already present at {OUT_PATH}")
        return OUT_PATH
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    print(f"[*] Downloading EM-DAT Archive to {OUT_PATH}...")
    urllib.request.urlretrieve(HEATWAVE_URL, OUT_PATH)
    print(f"[+] Downloaded {OUT_PATH.stat().st_size:,} bytes")
    return OUT_PATH


if __name__ == "__main__":
    fetch(force="--force" in sys.argv)
