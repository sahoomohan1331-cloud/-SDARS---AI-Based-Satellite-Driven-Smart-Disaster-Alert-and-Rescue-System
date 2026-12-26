# SDARS Technical & Data Blockers Log

In accordance with SDARS Scientific Integrity Rule 3:
> *"If a data source is unavailable or labels for a hazard are too sparse, STOP and describe the problem in BLOCKERS.md. Do not substitute fake or proxy data silently."*

This file documents data unavailability, archived feed gaps, and technical constraints encountered in the historical pipeline.

---

## 1. Lightning Hazard Archive (v1 Deferred)

**Status:** BLOCKED / DEFERRED  
**Impacted Hazard:** Lightning (Hazard 6 of 8)  
**Date Logged:** 2026-10-24  

### Problem Description
Lightning (all 8 hazards, v1): no open, India-wide, hourly lightning archive is accessible. Blitzortung is volunteer-partial. Options for a future version: (a) pay for a commercial feed, (b) use IMD gridded lightning once available, (c) drop the hazard. Marking lightning as deferred for v1, not faked.

### Detail & Investigation
- Ground-based optical/RF detection networks such as Blitzortung rely on enthusiast stations and suffer from severe spatial bias and low detection efficiency across rural and coastal Odisha.
- Satellite optical lightning data (e.g. INSAT-3D/3DR Lightning Detection or MTG LI) is either not published in an open programmatic bulk archive for 1990–2024 or lacks verified ground calibration.
- Rather than training on synthetic lightning strikes or fabricating proxy labels, lightning hazard modeling is explicitly deferred in v1.

---

## 2. Convective Available Potential Energy (CAPE) in Open-Meteo ERA5

**Status:** HISTORICAL ARCHIVE BLOCKED / **LIVE FORECAST UNBLOCKED (2026-12-19)**  
**Impacted Variable:** Atmospheric Instability (`cape`)  
**Date Logged:** 2026-10-24 (updated 2026-12-19)

### Problem Description
Open-Meteo Historical Weather API (`/v1/archive`) queries for variable `cape` return all `null` values across the entire Odisha bounding box (lat 17.8°N to 22.6°N, lon 81.3°E to 87.5°E) for ERA5 / ERA5-Land reanalysis.

### Resolution
- **Historical archive (`weather_6h.parquet`):** Still omitted rather than substituting an arbitrary proxy, so historical ML training remains blocked (see Section 1).
- **Live forecast (`/v1/forecast`):** Live probe on `2026-12-19` for Bhubaneswar (`20.2961, 85.8245`) confirmed both `best_match` and `gfs_seamless` return `24/24` non-null hourly `cape`, `lifted_index`, and `convective_inhibition` (plus `current.cape`) in ~780–915 ms. `WeatherDataCollector.get_current_weather()` and `MultiModalPredictor.predict_lightning_risk()` now consume live CAPE/LI/CIN (falling back explicitly to `"CAPE unavailable"` only when the live feed omits them). Lightning remains marked `experimental` until validated against an independent strike archive.
- **Note:** `lightning_potential` returned `0/24` non-null and `lightning_potential_index` returned HTTP 400 on `/v1/forecast`; neither is used.


---

## 3. Plan B (own ML) — blocked by data availability (2026-12-18)

**Status:** BLOCKED / CLOSED  
**Impacted Hazard:** Heatwave & Own-ML Track (`fire`, `flood`, `cyclone`, `drought`, `heatwave`, `landslide`)  
**Date Logged:** 2026-12-18  

Own ML for heatwave (the most tractable candidate) is blocked by
data availability. No open, global, coordinate-level, impact-based
heatwave catalog exists for 1990–2025 at 66-point coverage:

- EM-DAT heatwave events: `0/344` have lat/lon (`0/44` in-country), `50%` (`6/12`) of `2019–2024` test events have no `Location` text; geocoding gives only `1/12` test events (`2023-0364-USA`, Texas multi-state) overlapping a grid point
- `GDIS` / `SHEDIS-Temperature` (`doi:10.7910/DVN/WNOTTC`): subnational impact-based but end in `2018` (`0` test rows)
- `LLM-GeoDis` (`doi:10.5281/zenodo.24011551`, `46 GB`): inherits EM-DAT's missing-text problem (`1/12` test overlap)
- `PKL2020` / `WEXA` / `Dheed` / `ERA5-HEAT`: temperature-threshold derived -> circular labels
- Attribution studies (`NatVarCausal`): `27` events, too sparse

Fire, drought, and landslide face the same or worse data availability and coverage constraints. See `AUDIT.md` Section 2.e for the full exploration.

### What Would Be Needed
Coordinate-level, impact-based catalogs for each hazard (unavailable in the public domain across 1990–2025 at global coverage), denser grid coverage (500+ points coinciding with impact footprints), and hazard-specific structural features.

---

## 4. NASA LHASA v2 Local Grid Sync (Operational Note)

**Status:** OPERATIONAL / REQUIRES ONE-TIME LOCAL SYNC  
**Impacted Hazard:** Landslide (`GET /api/landslide/lhasa` & `primary_predictor['landslide']`)  
**Date Logged:** 2026-12-21

`backend/data_pipeline/fetch_lhasa.py` downloads the NASA NCCS LHASA v2 `.nc4` file (no API key required; optional `netCDF4` dependency) and slices India (`5..38°N, 67..98°E`) to gitignored `data/processed/lhasa_latest.npz` + `lhasa_meta.json`. Until that sync runs locally, `/api/landslide/lhasa` honestly returns `status='not_synced'` and `primary_predictor['landslide']` reports `confidence='unavailable'`, `data=null` (falling back to local slope/soil/rainfall rules). This is not a blocker for the endpoint — it degrades honestly.


## 5. Path 1 flood impact ML — SPARSE / not viable on the 66-point grid (2026-12-26)

EM-DAT viability audit: 1,167 mapped flood events, 248 coordinate-backed.
Coordinate-level labeling attempt (nearest of 66 grid points within threshold,
timestamp in [Start-3d, End+5d]) avoided the country-aliasing failure of the
retired flood ML model (AUDIT.md 1.b).

Result — SPARSE at every threshold:
- <= 50 km:  0 events, 0 active loc_keys, 0 train pos, 0 test pos
- <= 100 km: 7 events, 2 active loc_keys, 324 train pos, 0 test pos
- <= 250 km: 31 events, 6 active loc_keys, 1,932 train pos, 0 test pos
- Median distance from any EM-DAT flood coordinate to nearest grid point: 715.9 km
- Training parquet gap years (1994-2002, 2015, 2021) exclude some real events.

Finding: the 66-point grid has ~1 point per continent; it cannot resolve flood
events at their actual coordinates. Even at 250 km there are 0 test positives
because EM-DAT coordinate-backed records are mostly pre-2019.

Decision: do NOT train a Path 1 flood impact ML model on this data. Flood
stays on GloFAS + local rule + Watchman anomaly monitor.

Unblock path (multi-week data project): fetch weather/satellite features
directly at the 1,006 real EM-DAT flood coordinates (not the 66-point grid)
with continent-scale control locations.


## 6. Prithvi-EO-2.0-300M-TL-Sen1Floods11 flood segmentation — BLOCKED for Render free tier (2026-12-26)

Prithvi-EO-2.0-300M-TL-Sen1Floods11 flood segmentation is **BLOCKED** for Render free tier:
- Weights: `1.28 GB` (`1,276,843,350` bytes `.pt`) + PyTorch/TerraTorch stack exceeds Render free-tier RAM/CPU.
- Inference: no hosted Hugging Face serverless Inference API (`inference=None`).
- Sensor limitation: optical Sentinel-2 is blind under cyclone/monsoon cloud cover (even clear-season Bhubaneswar sample `2026-12-22` had `63.5%` cloud cover).
- Free tile sources confirmed available (Element84 Earth Search, Microsoft Planetary Computer, Copernicus Data Space) for future use when a GPU worker is available.
- Other pre-computed options assessed: NASA OPERA DSWx requires Earthdata login (`SPARSE`); Copernicus EMS activations are event-driven only (`SPARSE`).
- **Alternative chosen:** Copernicus Global Flood Monitoring (GFM) 20 m Sentinel-1 SAR flood extent via EODC STAC API — free, zero-auth, all-weather (see `AUDIT.md` Section `2.f`).
