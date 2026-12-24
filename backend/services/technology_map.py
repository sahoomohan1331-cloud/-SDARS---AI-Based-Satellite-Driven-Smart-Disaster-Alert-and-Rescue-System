"""Technology-chain metadata for all 8 hazards.

Separates physical sensing machines, upstream processing models, and ORION's
fusion/alerting layer from upstream agency provenance labels. ORION consumes
upstream feeds and runs local rule/exposure overlays — it does not operate
satellites or reconnaissance aircraft.
"""

from typing import Any, Dict

DEFAULT_ORION_LAYER = (
    "normalize → local rule + exposure/vulnerability → geofenced alert "
    "→ evacuation route → shelters → mobile/web"
)

HAZARD_TECHNOLOGY: Dict[str, Dict[str, Any]] = {
    "cyclone": {
        "machines": [
            "Geostationary IR/visible/water-vapour imagers",
            "Polar-orbiting microwave radiometers/sounders",
            "Scatterometers",
            "SAR",
            "Aircraft reconnaissance + dropsondes (select basins)",
            "Doppler radar",
        ],
        "processing": (
            "Data assimilation; NWP ensemble; vortex tracking; intensity estimation"
        ),
        "upstream_chain": (
            "Geostationary + polar satellites · microwave/scatterometer · "
            "NWP ensemble → track / cone / intensity"
        ),
        "orion_consumes": (
            "Validated track/cone/intensity + local pressure/gust rule + exposure"
        ),
        "provenance_label": "GDACS",
        "orion_layer": DEFAULT_ORION_LAYER,
    },
    "storm_surge": {
        "machines": [
            "Satellite wind/pressure sensors",
            "Coastal tide gauges/buoys",
            "DEM/bathymetry",
        ],
        "processing": (
            "2D hydrodynamic shallow-water surge model "
            "(wind stress + inverse barometer + tides)"
        ),
        "upstream_chain": (
            "Satellite winds/pressure + coastal tide gauges + bathymetry "
            "→ hydrodynamic surge model"
        ),
        "orion_consumes": "Validated surge/cyclone track + coastal elevation rule",
        "provenance_label": "GDACS",
        "orion_layer": DEFAULT_ORION_LAYER,
    },
    "flood": {
        "machines": [
            "Polar microwave + geostationary IR satellite precipitation",
            "Weather radar",
            "Rain gauges",
            "River-stage gauges",
            "Buoys",
        ],
        "processing": (
            "NWP ensemble + land-surface infiltration + river routing "
            "(hydrological model)"
        ),
        "upstream_chain": (
            "Satellite precipitation + rain/river gauges + NWP ensemble "
            "→ hydrological river routing"
        ),
        "orion_consumes": "Discharge/ratio/status + local rain/soil rule",
        "provenance_label": "GloFAS",
        "orion_layer": DEFAULT_ORION_LAYER,
    },
    "fire": {
        "machines": [
            "Thermal-IR polar satellites",
            "Multispectral land imagers",
            "Weather stations",
        ],
        "processing": (
            "Contextual thermal anomaly detection; fuel/weather risk indices"
        ),
        "upstream_chain": (
            "Thermal-IR polar satellites + multispectral land imager "
            "→ hotspot detection"
        ),
        "orion_consumes": "Hotspot count/distance + NDVI-gated temp/humidity rule",
        "provenance_label": "NASA FIRMS",
        "orion_layer": DEFAULT_ORION_LAYER,
    },
    "landslide": {
        "machines": [
            "Satellite precipitation (microwave/IR)",
            "Soil-moisture sensors",
            "DEM (optical stereo/InSAR)",
            "Multispectral land cover",
            "Rain gauges",
        ],
        "processing": (
            "Gradient-boosted tree susceptibility grid (external ML) "
            "+ slope-stability physics + rainfall thresholds"
        ),
        "upstream_chain": (
            "Satellite rainfall + soil moisture + DEM terrain + land cover "
            "→ ML susceptibility grid"
        ),
        "orion_consumes": "LHASA probability + local slope/soil/rain rule",
        "provenance_label": "NASA LHASA v2 (external XGBoost NRT)",
        "orion_layer": DEFAULT_ORION_LAYER,
    },
    "heatwave": {
        "machines": [
            "Weather stations",
            "Geostationary IR sounders",
            "Satellite land-surface temperature",
        ],
        "processing": (
            "NWP temp/humidity + climatological baselines; heat index"
        ),
        "upstream_chain": (
            "Weather stations / NWP temp-humidity + climatology "
            "→ heat index + sustained anomaly"
        ),
        "orion_consumes": (
            "Open-Meteo temp/humidity + NWS Heat Index rule + anomaly gate"
        ),
        "provenance_label": "rule + NWP forecast",
        "orion_layer": DEFAULT_ORION_LAYER,
    },
    "drought": {
        "machines": [
            "Satellite precipitation",
            "Thermal ET/land-surface temp",
            "Soil-moisture probes",
            "Weather stations",
        ],
        "processing": (
            "FAO-56 Penman-Monteith water balance; SPEI standardization "
            "over 5-year baseline"
        ),
        "upstream_chain": (
            "Satellite/reanalysis precipitation + thermal ET + soil moisture "
            "→ FAO-56 water balance → SPEI"
        ),
        "orion_consumes": (
            "Open-Meteo archive/forecast precip+ET0 (SPEI computed locally) "
            "+ soil/30d rule"
        ),
        "provenance_label": "local SPEI + NWP/reanalysis",
        "orion_layer": DEFAULT_ORION_LAYER,
    },
    "lightning": {
        "machines": [
            "Geostationary lightning mappers",
            "Ground VHF/ELF lightning networks",
            "Doppler radar",
        ],
        "processing": (
            "NWP thermodynamic instability (CAPE/LI/CIN); convective initiation"
        ),
        "upstream_chain": (
            "NWP convective instability (CAPE/LI/CIN) + dew-point proxy "
            "→ lightning rule"
        ),
        "orion_consumes": (
            "Open-Meteo forecast CAPE/LI/CIN + dew-point proxy fallback (rule)"
        ),
        "provenance_label": "rule + NWP forecast",
        "orion_layer": DEFAULT_ORION_LAYER,
    },
}


def primary_predictor_technology(hazard: str) -> Dict[str, Any]:
    """Return technology-chain subset for primary_predictor entries (no duplicate provenance_label)."""
    meta = HAZARD_TECHNOLOGY[hazard]
    return {
        "machines": list(meta["machines"]),
        "processing": meta["processing"],
        "upstream_chain": meta["upstream_chain"],
        "orion_consumes": meta["orion_consumes"],
    }


MONITORED_CITIES_TECHNOLOGY: Dict[str, Any] = {
    "machines": [
        "18 configured global city watchpoints (latitude/longitude coordinates)",
        "Browser/native device location bridge (optional on-demand scan)",
    ],
    "processing": (
        "On-demand parallel fetch orchestration with TTL caches, per-upstream "
        "circuit breakers, and SQLAlchemy history persistence"
    ),
    "upstream_chain": (
        "Configured watchpoints → async fan-out with TTL caches + circuit breakers "
        "→ cached hazard snapshots + live history feed"
    ),
    "orion_consumes": (
        "Cached DB prediction snapshots + on-demand multi-hazard scans "
        "+ exposure/vulnerability overlay"
    ),
    "provenance_label": "ORION config + upstream feeds",
    "orion_layer": (
        "caches + circuit breakers → exposure/vulnerability → geofenced alerts "
        "→ evacuation routing → shelters → mobile/web"
    ),
}


def get_all_technology_metadata() -> Dict[str, Dict[str, Any]]:
    """Return all 8 hazard technology entries plus monitored_cities for /api/hazards/technology."""
    return {
        **HAZARD_TECHNOLOGY,
        "monitored_cities": MONITORED_CITIES_TECHNOLOGY,
    }
