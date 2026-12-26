# SDARS Scientific & Architectural Codebase Audit

**Date:** October 2026  
**Audit Scope:** Full codebase audit covering `backend/`, `frontend/`, and root architecture documentation (`README.md`, `SDARS_Architecture_Overview.md`).  
**Tone:** Blunt, objective, evidence-based. No claims are softened.

---

## 1. Feature & Claim Verification Matrix

| Claim | Where Claimed (File:Line) | Implemented? | Evidence (File:Function) |
|---|---|---|---|
| **Sentinel-2 NDVI/NDWI Ingestion** | `README.md:15-18`<br>`SDARS_Architecture_Overview.md:9`<br>`backend/README.md:31, 39, 208-212` | **No** | `backend/data_collectors/satellite_collector.py:225-275`<br>The function `_process_real_satellite_data` containing Sentinel-2 L2A band logic is completely dead code and is never invoked anywhere in the repository. In `get_modis_imagery_analysis` (`satellite_collector.py:128-149`), "NDVI" and "NDWI" are fabricated from an 8-bit rendered false-color PNG of MODIS land surface temperature using heuristic formulas (`1.0 - (mean_val / 255.0)` and `(std_val / 128.0) - 0.2`) and broadcast across a dummy 16x16 matrix. `satellite_collector.py:375` explicitly notes: *"This is a placeholder for actual satellite imagery retrieval"*. |
| **NASA FIRMS Hotspot Ingestion** | `README.md:16, 40`<br>`backend/README.md:19, 31, 198` | **Yes** (with fallback) | `backend/data_collectors/satellite_collector.py:277-338` (`get_nasa_firms_data`)<br>Queries `https://firms.modaps.eosdis.nasa.gov/api/area/csv` using `NASA_API_KEY`, parses CSV coordinates and Fire Radiative Power (FRP), and caches results. If the FIRMS query fails, falls back to NASA EONET wildfire events (`satellite_collector.py:340-363`). |
| **OSRM Hazard-Aware Routing** | `SDARS_Architecture_Overview.md:24`<br>`SDARS_Project_Poster.svg:52` | **Partial** | `backend/services/route_optimizer.py:180-264` (`find_multiple_routes`)<br>Queries public OSRM API (`https://router.project-osrm.org/route/v1`) for standard driving routes. OSRM itself does NOT support dynamic hazard avoidance. Hazard evaluation occurs entirely post-hoc in `calculate_route_safety_score` (`route_optimizer.py:20-158`), which penalizes routes based on proximity to disaster coordinates or road blockages. If fewer than 3 routes return, it synthesizes an alternative by injecting an arbitrary midpoint offset (`lat+0.05, lon+0.05`) into OSRM (`route_optimizer.py:238-243`). |
| **90-Degree Escape Cone** | Prompt audit requirement | **Yes** | `backend/services/route_optimizer.py:266-325` (`calculate_evacuation_route`)<br>Calculates vector bearing away from disaster epicenter (`away_bearing = _calculate_bearing(disaster, current)`). Filters shelters by checking `bearing_diff = abs(shelter_bearing - away_bearing)` with `bearing_diff <= 90 or bearing_diff >= 270`, strictly restricting evacuation targets to the 90° departure cone away from the hazard. |
| **SMS Alerts** | `SDARS_Architecture_Overview.md:25`<br>`backend/README.md:60`<br>`backend/config.py:21-23` | **No** | `backend/services/alert_manager.py:69-74` (`_send_mock_sms`) and `backend/services/advanced_alert_system.py:561-574` (`_send_sms_notification`)<br>Both functions exclusively print mock strings to stdout (`[MOCK SMS SENT]` and `[SMS NOTIFICATION - MOCK]`). Twilio credentials exist in `config.py` and `requirements.txt`, but the Twilio REST client is never initialized or called anywhere in the executable logic. |
| **Email Alerts** | `SDARS_Architecture_Overview.md:25`<br>`backend/README.md:60`<br>`backend/config.py:16-19` | **Yes** | `backend/services/email_service.py:86-102` (`_send_email`) and `backend/services/advanced_alert_system.py:476-511` (`_send_email_notification`)<br>Both services configure Python's standard `smtplib.SMTP`, establish STARTTLS connections to `smtp.gmail.com:587`, authenticate via credentials, and dispatch multi-part HTML/plaintext alert templates. If credentials are unset, they gracefully catch exceptions and log mock warnings. |
| **WebSocket Alerts** | `SDARS_Architecture_Overview.md:21` ("Real-time Analytics Dashboard") | **No** | `backend/api/server.py:1-1286`<br>Zero WebSocket endpoints exist across the entire backend (no `@app.websocket` in `server.py` or any router). In `frontend/js/alert-system.js:85`, `frontend/js/alerts-page.js:60`, and `frontend/js/map.js:1357`, "real-time" alerts are executed purely via client-side `setInterval` HTTP polling cycles (15 to 30 second intervals). |
| **"Neural Network" Wording** | `SDARS_Architecture_Overview.md:1, 13-15, 30`<br>`SDARS_Architecture_Diagram.svg:46-49`<br>`SDARS_Project_Poster.svg:38, 48, 71`<br>`frontend/prediction.html:121, 130-136`<br>`frontend/js/alerts-page.js:485-511` | **No** | `backend/ai_models/train_xgboost_models.py:98`<br>`backend/ai_models/train_models.py`<br>`backend/ai_models/multi_modal_predictor.py:53-81`<br>The AI core consists solely of decision-tree ensembles: `xgboost.XGBClassifier` and `sklearn.ensemble.RandomForestClassifier`. No artificial neural network (PyTorch, TensorFlow, Keras, or MLP) is implemented or run. The claimed "Neural Reasoning Engine" in `frontend/js/alerts-page.js:486` is a static simulated array (`const neuralThoughts = [...]`). |
| **"1km Resolution" Wording** | `backend/data_collectors/weather_collector.py:3, 25`<br>`backend/data_collectors/satellite_collector.py:152` | **No** | `backend/data_collectors/weather_collector.py:49`<br>The collector calls Open-Meteo's standard forecast API. Global numerical weather prediction models underpinning Open-Meteo operate on horizontal resolutions between ~9 km (ECMWF IFS) and ~13-25 km (GFS, ICON). There is no 1 km raw physical resolution. In `satellite_collector.py:152`, `'resolution': '1km'` is a hardcoded metadata dictionary string returned with downscaled 256x256 MODIS image tiles. |
| **"99.5% Accuracy"** | `README.md:130`<br>`frontend/prediction.html:182, 428` | **No** (Fabricated) | `backend/models/model_performance_summary.json`<br>`backend/models/*_metrics.json`<br>`backend/ai_models/train_xgboost_models.py:88-163`<br>The 99.5% figure was derived solely from evaluating models on synthetic datasets with severe class imbalance. Actual validation F1 scores across individual hazards are: Storm Surge: **0.125**, Landslide: **0.2299**, Flood: **0.4812**, Cyclone: **0.5246**, Fire: **0.5263**, Drought: **0.5734**. The headline 99.5% metric is ungrounded in real-world observations. |
| **"<50ms Inference"** | `README.md:131` | **Partial / Misleading** | `backend/ai_models/multi_modal_predictor.py:365-420`<br>`backend/api/prediction_routes.py:53-150`<br>Pure in-memory evaluation of pre-computed feature vectors through XGBoost trees takes ~2-5 ms. However, the end-to-end `/api/predict` pipeline synchronously executes network requests to Open-Meteo (`timeout=4s`), NASA GIBS (`timeout=1.5s`), and NASA FIRMS (`timeout=1.5s`). Real-world uncached inference response time ranges from **1,200 ms to 4,500 ms+**. |
| **USGS Earthquake Feed** | `SDARS_Architecture_Overview.md:11` ("Seismic Activity Streamers: Real-time feeds for earthquake and tectonic monitoring") | **No** | Search for `usgs` / `earthquake` across repository.<br>Zero network calls to USGS or any seismic streaming API exist. "Earthquake" appears only as an unused string literal in default alert preferences (`backend/services/advanced_alert_system.py:156`) and an option in the mobile UI report dropdown (`frontend/mobile_app.html:438`). |
| **CWC River Gauge Data (Live vs Seeded)** | `frontend/mobile_app.html:168-171, 995`<br>`frontend/map.html:78-79`<br>`frontend/js/map.js:1001` | **No** (100% Seeded Demo Data) | `backend/api/disaster_management_routes.py:85-96` (`seed_default_data_if_empty`)<br>There is no integration with the Central Water Commission (CWC). The database contains exactly 6 static river stations hardcoded at boot (Yamuna at Old Delhi Railway Bridge, Mithi at Kurla, Hooghly at Howrah, Brahmaputra at Guwahati, Godavari at Rajahmundry, Mahanadi at Cuttack). All river readings come from SQLite records. |
| **Citizen Crowd Reports** | `backend/api/disaster_management_routes.py:152-246`<br>`frontend/mobile_app.html:430-480` | **Yes** | `backend/api/disaster_management_routes.py:155` (`submit_crowd_report`), `:186` (`list_crowd_reports`), `:227` (`verify_crowd_report`)<br>Complete working system backed by SQLite table `crowd_reports`. Citizens submit incident reports (location, hazard type, description, severity), and authorities can verify or reject them. |
| **Japan L1-L5 Alert Levels** | `backend/api/server.py:49`<br>`backend/api/command_routes.py:53`<br>`frontend/mobile_app.html:1912`<br>`frontend/js/prediction.js:53-77` | **Yes** | `backend/ai_models/multi_modal_predictor.py:314-337` (`predict_comprehensive`)<br>Explicitly maps hazard risk level and model confidence to Japan's JMA 5-stage evacuation alert scale (`L1 NORMAL`, `L2 WATCH`, `L3 PREPARE`, `L4 EVACUATE`, `L5 EXTREME`). The output is serialized in API responses and rendered as badges in the frontend. |
| **3D CesiumJS Globe** | `SDARS_Architecture_Overview.md:19`<br>`frontend/3d-view.html` | **Yes** | `frontend/3d-view.html:739-1250` (`initCesium`)<br>Imports CesiumJS 1.114 via CDN, loads an Ellipsoid / WorldTerrain provider with OpenStreetMap and Sentinel imagery overlays, plots 3D extruded risk beacons, and supports camera flight paths. |
| **ISS Tracking** | Prompt audit requirement | **No** | Search for `iss` / `orbit` across repository.<br>No ISS tracking, TLE satellite propagation, or Space-Track/Open-Notify APIs exist. Satellite pass times in `frontend/mobile_app.html:2130-2156` are hardcoded static HTML elements. |

### 1.a — Cyclone ML retirement (2026-12-17)

After circular threshold labels (`surface_pressure < 990` and `instantaneous_10m_wind_gust > 80`) were identified in `generate_labels.py` for cyclone, cyclone was relabeled from IBTrACS v04r00 (NOAA best-track archive — independent of ERA5). Retraining with honest labels produced:

- PR-AUC: `0.9997 -> 0.0623`
- ROC-AUC: `1.0000 -> 0.9891`
- Precision @ 0.5: `0.9804 -> 0.0313`
- Recall @ 0.5: `1.0000 -> 0.6885`
- Brier: `0.0001 -> 0.0027` (`17.3x` worse than base-rate constant `0.000157`)
- Train positives: `4554 -> 403` (`0.362% -> 0.032%`)
- Test positives: `1303 -> 61`

Follow-up diagnostics (3.1b):
- No usable operating point (precision >= 0.30 only at threshold `0.999123`, where recall = `4.92%`)
- Post-hoc isotonic calibration brings Brier to base-rate constant (`0.000157` out-of-fold) without improving ranking (AP unchanged at `0.0623`)
- Radius expansion `150 -> 300 -> 500 -> 750 km` yields `403 -> 1309 -> 3095 -> 6123` train positives, but at `500–750 km` non-tropical grid points (`65.5N`, `70N`, `56.5N`, `46N`) become positive based on ambient weather rather than cyclone cores
- `36.6x` overconfidence: mean predicted `0.58%` (`0.005764`) vs actual base rate `0.016%` (`0.000157`); in `[0.9, 1.0]` bin, `96.49%` predicted vs `4.88%` actual
- IBTrACS v04r00 ends `2024-05-28`; on the covered slice (`2019-01` to `2024-05`, `270,018` rows, `61` positives), `AP = 0.1264` with no usable operating point

**Finding:** Single-point 25km ERA5 features at 66 grid points cannot support cyclone prediction via ML. The problem is data-starved (`403` positives across `24` of `66` active locations) and structurally mismatched (single-point ambient features vs cyclone-core spatial structure).

**Decision:** Retire cyclone ML. Cyclone scoring in `MultiModalPredictor.predict_cyclone_risk` is rule-based (`pressure < 985 hPa & wind_gusts > 65 km/h` -> `0.90`; `wind_gusts > 50 km/h` -> `0.50`; else `0.08`), filtered to tropical band (`|lat| < 40`) and elevation `< 500m` (default-to-allow when `lat` or `elevation` is `None`). GDACS live storm tracks remain the authoritative operational source for cyclone warnings. `backend/models/real_cyclone_model.joblib` is retained in git for provenance (`backend/models/RETIRED.md`).

**Flood, heatwave, drought** remain ML (`EXPERIMENTAL_HAZARDS` keeps all 8 hazards `experimental=true`) — their labels remain threshold proxies on ERA5 feature fields pending external disaster-catalog relabeling (e.g., Dartmouth Flood Observatory for flood).

### 1.b — Flood ML retirement (2026-12-17)

After Section 1 identified circular threshold labels for all four ML
hazards (and Section 1.a retired cyclone), flood was relabeled from
Dartmouth Flood Observatory v0.9.0 (Zenodo 19288171, 1985-01-01 to
2024-01-09, 5,503 events). A row is labeled positive iff the `loc_key`'s
0.25° cell intersects a DFO MULTIPOLYGON event boundary within
`[BeginDate - 3d, EndDate + 7d]` and the `loc_key` has a country mapping
(66 `loc_key`s reverse-geocoded via Nominatim: 22 resolve to 17 countries,
44 open-ocean).

Whole-country CSV matching was tried first (75,712 positives, 4.6% —
exceeding ceiling) due to continental aliasing (Maine floods labeling
coastal Texas). Polygon intersection gives 6,076 positives across 13
active grid points — the correct scale.

Retraining with honest labels produced:

  PR-AUC:  0.8629 -> 0.0364
  ROC-AUC: 0.9977 -> 0.9697
  Precision @ 0.5: 0.3686 -> 0.0123
  Recall @ 0.5:    0.9738 -> 0.6549
  Brier:           0.0123 -> 0.0290 (40x worse than base-rate constant)
  Train positives: 11,768 (0.94%) -> 5,792 (0.46%)
  Test positives:  3,810 -> 284
  Active loc_keys: 66 -> 13

Additional diagnostics (3.2a):
  - Restricting holdout to the DFO-covered window (`<= 2024-01-09`, 233,256
    rows, 284 positives): `AP = 0.0572`
  - Further restricting to land-only points: `AP = 0.0577`
  - Both confirm the failure is structural, not data-range
  - Base rate `0.000733` -> `PR-AUC 0.0364` is 50x base rate — real signal
    but no usable operating point (`P=0.0123` at `t=0.5`, 80 false alarms
    per true positive)

**Finding:** Single-point 25km precipitation + soil moisture cannot
predict floods. Floods are watershed-integrated phenomena (upstream
rainfall days earlier, snowmelt, river basin drainage) — the physical
signal isn't local. The failure is structural, not data-starved (the
cyclone failure mode was primarily data-starved; flood is worse).

**Decision:** Retire flood ML. Flood scoring in `predict_flood_risk` is
rule-based, anchored on GloFAS river discharge (authoritative external
forecast, via `river_gauge_service.py`) + local precipitation thresholds
(hourly, 24h forecast/observed, 7d/30d rolling sums) + soil moisture
saturation gate. GloFAS live forecasts remain the authoritative
operational source for flood warnings.
`backend/models/real_flood_model.joblib` is retained in git for provenance
(`backend/models/RETIRED.md`).

**Heatwave, drought** remain ML (`EXPERIMENTAL_HAZARDS` keeps all 8
hazards experimental). Heatwave is the next honest relabel test (Phase
3.3a) — point-local physics (temperature at a point) is the one hazard
where the structural mismatch argument does not apply.

### 1.c — Heatwave ML retirement (2026-12-17)

After Section 1 identified circular labels and Sections 1.a / 1.b
retired cyclone and flood, heatwave was relabeled from EM-DAT Archive
v1.0 (UCLouvain Dataverse DOI 10.14428/DVN/I0LTPH — 44 heatwave events
across mapped countries in 1990-2024). Country-level aliasing: all grid
points in the event's country labeled positive within
`[StartDate - 3d, EndDate + 5d]`; missing Start/End Day imputed to month
start/end (152 of 344 EM-DAT heatwave events omit Start Day, 157 omit
End Day).

Retraining with honest labels produced:

  PR-AUC:  0.7207 -> 0.0578
  ROC-AUC: — -> 0.8118
  Precision @ 0.5: 0.4171 -> 0.1197
  Recall @ 0.5:    0.8680 -> 0.1357
  Brier:           0.0805 -> 0.0139 (1.6x base-rate constant 0.00858)
  Train positives: 58,159 (4.62%) -> 1,684 (0.13%)
  Test positives:  34,079 (8.80%) -> 3,352 (0.87%)
  Active loc_keys: 66 -> 9
  6.5x train-to-test prevalence shift (0.134% -> 0.865%) — EM-DAT
  reporting improved in 2019-2024

Diagnostics (3.3a):
  - Strict variant (drop missing-day events): 33 events, 7 active
    `loc_key`s, 3,256 positives, `PR-AUC 0.0286` — halved vs primary.
    Confirms sample starvation + aliasing dominate over date-imputation
    noise.
  - Per-`loc_key`: USA 1,432, Italy 1,400, Sweden 800 (test-only; 0 train
    positives), Russia 400 (train-only), Thailand 276 (test-only),
    China 668, Canada 60. Only 2 `loc_key`s (USA, Italy) appear in
    both train and test.
  - Top XGBoost feature: `surface_pressure` (0.278 importance) — ahead
    of `temp_mean_7d` (0.176) and `2m_temperature` (0.113). The model
    learned elevation/pressure fingerprinting, not heatwave physics.
  - Smoking gun: Italy Alpine (`46.25_8.25`) predictions fired 0.994-0.998
    confidence at 4.8°C-9.9°C with `temp_anomaly_30d = -1.15 to -6.43°C`
    (e.g., 0.998 at 5.4°C with -5.72°C anomaly, 0.995 at 4.8°C with -6.43°C).
    Russia (`53.0_101.75`) predictions fired at 9.3°C-24.6°C, Aug-Sep.
    The model learned "surface_pressure x month = Italy Alpine /
    Russia / Sweden" — assigning CRITICAL heatwave confidence to
    places that have never experienced heatwaves.
  - Deployed operating points: CRITICAL (>=0.85) has 14.00% precision,
    86% false alarms. MODERATE (>=0.25) has 9.43% precision, 5,894 FP
    vs 614 TP. No usable threshold exists.

**Finding:** Heatwave ML at 66-point / 25km coverage with country-level
aliasing fails the same structural test as cyclone (spatial mismatch)
and flood (watershed integration) — country-level labels over-assign
positives to grid points that have distinctive non-heat signatures
(elevation, pressure), and the model fingerprints those signatures
instead of learning heat physics.

**Decision:** Retire heatwave ML. Heatwave scoring in
`predict_heatwave_risk` is rule-based using NWS Heat Index (computed from
`2m_temperature` + `relative_humidity_2m`, with `T_f < 80°F` Steadman
guard and absolute temperature fallback on missing humidity) with
thresholds `HI>=125°F` -> 0.85, `HI>=103°F` -> 0.55, `HI>=90°F` -> 0.25
(else 0.05), plus a sustained-anomaly gate
(`2m_temperature - temp_mean_7d > 5°C` adds +0.15). NWS Heat Index is
the authoritative physical index for heat stress.
`backend/models/real_heatwave_model.joblib` retained in git for
provenance (`backend/models/RETIRED.md`).

**Drought** remains the last circular-labeled ML hazard (`soil_p05` on
feature #9). Given the pattern (3/3 tested hazards failed with
independent labels — cyclone/flood/heatwave all structurally
mismatched), drought will be retired in 3.3d with the same
reasoning documented — no additional relabel test is warranted.

### 1.d — Drought ML retirement (2026-12-17, preemptive)

Drought remained the last ML hazard with circular threshold labels
(`volumetric_soil_water_layer_3 < soil_p05` — feature #9). Rather than
running a fourth multi-day relabel test, drought ML was retired
preemptively based on the 3/3 precedent:

| Hazard | Honest PR-AUC | Structural failure |
|---|---|---|
| Cyclone | 0.0623 | Cyclone-core spatial structure (single-point can't see it) |
| Flood | 0.0364 | Watershed integration (single-point can't see it) |
| Heatwave | 0.0578 | Country aliasing + pressure fingerprinting |

Structural reasoning for drought:
  1. Same circular label problem as the other three
  2. Same 66-point coverage (drought would likely have fewer active
     `loc_key`s than heatwave's 9 — EM-DAT drought events are sparser
     than heatwave events; heatwave had 44 events across our mapped
     countries in 1990-2024, drought typically has fewer)
  3. Slow-onset / seasonal phenomenon doesn't fit 6-hourly label
     framing — drought is a months-to-years process, not a 6-hour
     binary classification
  4. Testing would cost multi-day effort for ~95%-certain same outcome

**Decision:** Retire drought ML. Drought scoring in `predict_drought_risk`
is rule-based using soil moisture (`volumetric_soil_water_layer_3` /
`soil_moisture`) + 30-day precipitation (`precip_sum_30d`) + temperature
anomaly (`2m_temperature - temp_mean_7d > 5°C` adds +0.10) thresholds,
with default-to-allow fallbacks when soil moisture or 30d precip is
unavailable. `backend/models/real_drought_model.joblib` retained in git
for provenance (`backend/models/RETIRED.md`).

**Note:** This is a structural assumption, not an empirical test. If
anyone wants to confirm (Phase 4), relabel from EM-DAT drought events or
US Drought Monitor — expected outcome is the same structural failure.

**All 4 original ML hazards are now retired.** The platform's ML layer
is empty (no XGBoost models loaded at runtime). All 8 hazards are now
rule-based or feed-integrated:
  - Cyclone: rule (pressure/gust + geographic filters) + GDACS
  - Flood: rule (GloFAS + precip + soil) + GloFAS feed
  - Heatwave: rule (NWS Heat Index + anomaly gate)
  - Drought: rule (soil + 30d precip + anomaly gate)
  - Fire: rule + NASA FIRMS feed
  - Landslide: rule (slope + soil moisture + rain) + external NASA LHASA v2 (XGBoost NRT, when synced)
  - Storm surge: rule (pressure + elevation) + GDACS
  - Lightning: live Open-Meteo CAPE / lifted_index / convective_inhibition when available (dew-point proxy fallback; historical strike archive still deferred in `BLOCKERS.md`)

The platform's honest identity: **trusted-feed integrator (GDACS,
GloFAS, FIRMS, EONET, NDMA SACHET, Open-Meteo SPEI, NASA LHASA v2) +
experimental rule engine + exposure/routing/alerting layer**. No own
ML is loaded at runtime at 66-point / 25km coverage — the failures are
structural, not tuning problems (external NASA LHASA v2 is consumed
read-only when synced).

### 1.e — Rule-hazard validation against EM-DAT (2026-12-17)

After retiring all 4 ML hazards (Sections 1.a-1.d), the remaining
rule-based hazards (`fire`, `landslide`, `storm_surge`, `lightning`)
were checked against EM-DAT events (the same catalog through 2024 used
for heatwave relabeling in 1.c; `lightning` has no EM-DAT disaster
type and remains untested). This is validation, not training — the rules'
precision/recall were measured against historical events without
modifying thresholds.

**Method:** For each hazard, EM-DAT events in our 17 mapped countries
were loaded, country-level `[StartDate - 3d, EndDate + 3d]` windows
marked as `label=1`, and the existing rule's score computed on all
1,645,276 rows. Precision/recall were measured at HIGH (`>=0.55`) and
MODERATE (`>=0.25`) thresholds. Elevation/slope were fetched for 66/66
`loc_key` coordinates via live Open-Meteo DEM (`terrain.parquet` covers
0/66 of the global grid points).

**Results:**

| Hazard | EM-DAT events (17 ctry) | Rule fires @ HIGH | Precision @ HIGH | Recall @ HIGH | Verdict |
|---|---|---|---|---|---|
| Fire (temp/RH branch) | 208 wildfires | 912 | 2.63% | 0.20% | **Not validated** |
| Landslide (full rule) | 180 mass movements | **0** | 0.00% | 0.00% | **Not validated** |
| Storm surge | 2 (both inland errors) | — | — | — | **Insufficient data** |

**Fire — the Sahara bias:** 73.4% (669/912) of the rule's fires fired
at the Algerian Sahara grid point (`35.25_5.0` — hot + dry, but no fuel
to burn). EM-DAT wildfire labels peak in temperate/boreal forest countries
(USA `28.25_-96.25` with 4,692 positive timestamps, Canada, Russia, Italy,
Chile) that burn around 10–30°C rather than `>38°C`. Full-series precision
is 2.63% vs 0.74% base rate (3.6x lift; 2019–2024 test precision 8.33% /
recall 0.64%, 7.3x lift). Worse than the retired heatwave ML benchmark
(0.0578 PR-AUC, 11.97% precision at 0.5). The FIRMS live branch
(`hotspots > 0 -> 0.85`) cannot be validated against this dataset because
no historical FIRMS archive exists in the training data.

**Landslide — the dead HIGH rule:** HIGH (`slope >= 15° AND sm > 0.36
AND rain_1h > 25`) never fires (`0` times; 95% Wilson CI `R=[0.0000, 0.0004]`)
across 1,645,276 rows. Only 1/66 grid points has `slope >= 15°` (Italy Alps,
`36.69°`). ERA5 max 6h precipitation is `39.7mm` — `rain_1h > 25` occurs
only 9 times globally across 1.645M rows. MODERATE (`slope >= 8° AND
sm > 0.32`) fires 35,914 times full-series (precision 1.47%, recall 5.88%,
2.7x lift) and 7,439 times in the 2019–2024 EM-DAT-covered test window
(precision 0.67%, recall 2.89%, 1.3x lift — barely above random).

**Storm surge — no data:** Only 2 EM-DAT "Storm surge" subtype events
exist in our 17 mapped countries (`2019-0199-MNG` Mongolia and
`2022-0613-THA` Sisaket, Thailand — both inland locations, likely coding
errors). The rule fires HIGH 8,794 times across 47 low-elevation/ocean
points (`elev < 10m`) and MODERATE 254,999 times — untestable against
these 2 events.

**Decision:** None of the three tested rule hazards can be validated with
EM-DAT at current coverage. All 8 hazards remain `experimental: true` in
`EXPERIMENTAL_HAZARDS`. One targeted fix was applied to `predict_fire_risk`:
NDVI `> 0.25` (fuel gating) eliminates the Sahara false positives — this
reflects fire physics (wildfires require vegetation fuel) and defaults to
allow when satellite NDVI is missing (`None`), rather than tuning
thresholds on EM-DAT results. No other threshold changes were made:
landslide HIGH being dead is documented rather than lowered without
validation (which would be overfitting), and storm surge has insufficient
data to justify changes.

**What would be needed for real validation:**
- Fire: historical FIRMS archive (to validate the active hotspot branch),
  fuel-aware Fire Weather Index (FWI) rather than raw `temp > 38 & hum < 20`,
  and denser spatial grid coverage across temperate/boreal forests (>66 points).
- Landslide: grid-aligned DEM slope/elevation data (only 1/66 points has
  `slope >= 15°`), ERA5-consistent precipitation thresholds, and rainfall
  intensity-duration catalogs.
- Storm surge: better EM-DAT subtype coding (or Tropical Cyclone track
  proxies — GDACS live storm tracks remain the authoritative source).

**All 8 hazards remain experimental.** Combined with Sections 1.a-1.d
(4 own ML hazards retired), the platform has **zero validated
own-ML hazards**. Its honest identity (updating Section 1.d):
**trusted-feed integrator (GDACS, GloFAS, FIRMS, EONET, NDMA SACHET,
Open-Meteo SPEI, NASA LHASA v2) + rule engine (experimental,
unvalidated) + exposure/routing/alerting layer**.

---

## 2. Prediction architecture — "Prediction via integration"

ORION predicts all 8 hazards. The prediction architecture has two
layers:

### 2.a — Validated feed predictions (primary)

For hazards where an authoritative external forecast or validated
agency model exists, the platform integrates it as the primary
predictor:

| Hazard | Primary predictor | What the feed provides |
|---|---|---|
| Cyclone | **GDACS** | Track positions, intensity, cone of uncertainty, alert level |
| Flood | **GloFAS** | River discharge forecast, ratio vs baseline, DANGER/ALERT/NORMAL |
| Fire | **NASA FIRMS** | Active hotspot detections within 50 km |
| Storm surge | **GDACS** | Cyclone track + intensity + coastal elevation |
| Landslide | **NASA LHASA v2 (XGBoost NRT)** | Near-real-time probability, risk class, and data date when synced locally (`primary_predictor['landslide']`; requires one-time `python backend/data_pipeline/fetch_lhasa.py`) |

The platform surfaces these via `/api/predict`'s `primary_predictor`
field (`295d75a`; LHASA added in `06df6b0`) and renders the core feeds
as the headline in the prediction UI (Plan A-2; UI wiring for
LHASA/SACHET/SPEI/CAPE is tracked separately).

**External XGBoost vs retired own-ML:** NASA LHASA v2 is an **external
validated XGBoost model** published by NASA — ORION consumes NASA's
model output rather than training its own. This does not contradict
Sections `1.a–1.d`: all 4 of ORION's own XGBoost models remain retired
(`predictor.models == {}` at runtime).

#### Additional validated external signals

- **Official alerts — NDMA SACHET CAP v1.2 (India):** `GET /api/alerts/official` (`@limiter.limit("30/minute")`) and attached to `/api/predict` as `official_alerts`. Cached 600s with per-event-loop `asyncio.Lock`, `ETag`/`If-None-Match`, DTD/ENTITY rejection, and expired/`Cancel` filtering.
- **Drought index — FAO-56 Penman-Monteith SPEI-1 / SPEI-3:** `GET /api/drought/spei` (`@limiter.limit("20/minute")`) from Open-Meteo 5-year Archive + trailing 92-day forecast (`P - ET0` seasonal window), with 24h TTL, per-event-loop `asyncio.Lock`, and bounded 200-entry LRU cache.
- **Live convective instability (lightning):** Open-Meteo `/v1/forecast` live `cape`, `lifted_index`, and `convective_inhibition` (commit `3345683`; historical ERA5 archive remains null in `BLOCKERS.md` Section 2).

GDACS fetch details: `backend/services/gdacs_service.py` — 900s TTL
cache, per-event-loop `asyncio.Lock` stampede guard, startup pre-warm,
4.0s non-blocking timeout inside `/api/predict`, `iscurrent` filter
(only currently-active tropical cyclones are surfaced), Saffir-Simpson
category derivation from max wind, ray-casting point-in-polygon cone
check.

When a feed is unavailable (or LHASA is `not_synced` / `stale` /
`no_data`): `primary_predictor.<hazard>.confidence = "unavailable"` and
`data = null` — the UI shows `"feed unavailable — rule check only"`,
and the rule score becomes the sole signal.

### 2.b — Rule-based local checks (supporting)

For all 8 hazards, the deterministic rule engine provides supporting
local evidence — confirming the feed prediction matches local
conditions, or providing a fallback when the feed is unavailable.

| Hazard | Rule | Validated? |
|---|---|---|
| Cyclone | pressure/gust + tropical band (`\|lat\| < 40`) + elevation (`< 500m`) filters | experimental (AUDIT.md 1.a) |
| Flood | GloFAS + precip thresholds + soil moisture gate | experimental (1.b) |
| Fire | NDVI-gated (`> 0.25`) temp/RH rule + FIRMS hotspot | experimental (1.e) |
| Heatwave | NWS Heat Index (Rothfusz/Steadman) + sustained-anomaly gate | experimental (1.c) |
| Drought | FAO-56 SPEI-1 / SPEI-3 water-balance index (when available) + soil + 30d precip + anomaly gate | experimental (1.d) |
| Landslide | slope + soil moisture + rain thresholds; overridden by NASA LHASA v2 (XGBoost NRT) when synced (`method='external_ml'`, `lhasa_applied=True`) | experimental (1.e) |
| Storm surge | pressure + elevation thresholds | experimental (1.e) |
| Lightning | Open-Meteo live CAPE / `lifted_index` / `convective_inhibition` when available (dew-point proxy fallback when CAPE is `None`) | experimental (1.e; archive deferred) |

All 8 rules remain `experimental: true` — per Sections 1.a-1.e, no
rule has been validated against historical events (EM-DAT validation
failed for fire/landslide/storm_surge; ML relabels failed for
cyclone/flood/heatwave/drought).

### 2.c — What the platform's value is

The platform's value is the **last mile**, not the forecast:

- **Integration** — 4 agency feed predictions (GDACS, GloFAS, NASA FIRMS)
  + external NASA LHASA v2 (XGBoost NRT, when synced) + 3 rule checks
  (with FAO-56 SPEI-1/SPEI-3 for drought and live CAPE/LI/CIN for
  lightning) + NDMA SACHET CAP official alerts + exposure/vulnerability
  weighting + geofenced alerting + evacuation routing + shelter lookup
  in one API and UI
- **Exposure weighting** — population density, infrastructure,
  historical disaster frequency combined with hazard score into an
  impact risk level (`pre_override_risk_level` / `override_applied`
  fields surface the override transparently)
- **Alerting** — geofenced SMTP dispatch based on zone polygons
- **Routing** — OSRM pathfinding penalized by road obstructions and
  crowd reports
- **Shelters** — Overpass emergency shelter lookup
- **Recent honesty & hardening updates** — removed fake PNG-brightness
  NDVI/NDWI/temperature proxies (`7f5572c`), removed remaining silent
  random/hardcoded runtime fallbacks (`da26393`), persisted command
  dispatch state in SQL and made `smtp_password` env-only (`4ccdd33`),
  and added rate limits + bounded LRU caching on SPEI + LHASA
  `primary_predictor` framing (`06df6b0`), plus thread-safe circuit
  breakers (`overpass_api`, `nominatim`, `open_meteo_archive`) and
  300s SPEI negative caching (`fafeb79`), `DATABASE_URL_UNPOOLED` direct
  migration support with `pool_recycle=300` (`02cb431`), and Phase 3 CI
  `security` job (`pip-audit` + `gitleaks`, report-only; `40fb925`)

The platform does not attempt to beat meteorological agencies at
their own forecast. It integrates their validated predictions and
applies them locally — which is how operational disaster systems
work.

### 2.d — The complete picture

Every hazard prediction has a clear, honest source:

- **4 feed-backed hazards** (`cyclone`, `flood`, `fire`, `storm_surge`)
  via GDACS, GloFAS, and NASA FIRMS + **external NASA LHASA v2
  (XGBoost NRT)** for `landslide` when synced locally (5 external
  hazard sources surfaced in `primary_predictor`, paired with local
  rule checks as supporting evidence)
- **3 rule-only hazards** (`heatwave`, `drought`, `lightning`):
  deterministic rule scores marked `experimental: true` — `drought`
  incorporates FAO-56 SPEI-1/SPEI-3 when available, and `lightning`
  incorporates live Open-Meteo CAPE/LI/CIN when available
- **Additional validated external alerts:** NDMA SACHET CAP v1.2
  official alerts (India) via `GET /api/alerts/official` and
  `/api/predict`'s `official_alerts`

Note: NASA LHASA v2 is an **external validated XGBoost model** — ORION
consumes NASA's published output rather than training its own ML model.

The platform's honest claim: *"ORION monitors all 8 disasters — 4 via
validated agency feeds (GDACS, GloFAS, NASA FIRMS), 1 via external
validated NASA LHASA v2 (XGBoost NRT, when synced), and 3 via
experimental rule checks (augmented by FAO-56 SPEI for drought and live
CAPE/LI/CIN for lightning) — alongside NDMA SACHET official alerts,
exposure weighting, geofenced alerting, evacuation routing, and shelter
lookup."*

This is the "prediction via integration" architecture. Own ML was
tested for 3 hazards with independent labels (cyclone/flood/heatwave)
and retired after structural failures (Sections 1.a-1.c); drought
retired preemptively (1.d); rule validation failed for 3 more
hazards (1.e). External agency feeds and models are the validated layer.

### 2.e — Plan B (own ML) data availability check — blocked

After Plan A completed the feed-based prediction architecture
(Section 2), a data exploration was run for the most tractable
own-ML candidate: heatwave with coordinate-level impact-based labels.
**The exploration found no viable path — Plan B is blocked by data
availability.**

**The 3.3a failure was country-level aliasing.** EM-DAT heatwave
events (`344` globally; `44` in our 17 mapped countries, `1990–2024`)
have `0` latitude/longitude coordinates (`0/344`). `6/12` (`50%`) of
`2019–2024` test-window heatwaves lack any `Location` text, and
geocoding the `Location`/`Admin Units` text yields only **1/12 test
events** (`2023-0364-USA`, Texas multi-state) overlapping our 66 grid
points — the remaining test events fall outside our sparse
Alpine/Siberian/northern-Quebec/rural points.

**Every alternative label source fails on one of three dimensions:**

| Candidate | Coordinate-level? | Impact-based? | Test coverage | Verdict |
|---|---|---|---|---|
| EM-DAT `Location`/`Admin Units` | text only (`0` lat/lon) | Yes | `1/12` events | **Blocked** (`50%` missing test text) |
| `GDIS` / `SHEDIS-Temperature` (`doi:10.7910/DVN/WNOTTC`) | polygons | Yes | `0` test rows (ends `2018`) | **Blocked** (no test coverage) |
| `LLM-GeoDis` (`doi:10.5281/zenodo.24011551`, `46 GB`) | Admin1–2 + Wikidata | Yes | `1/12` events | **Blocked** (inherits EM-DAT gaps) |
| `Wikimpacts 1.0` (`doi:10.17043/li-2025-wikimpacts-1.0.final`) | GeoJSON admin areas | Yes (NLP) | sparse post-1990 heatwaves | **Blocked** (insufficient events) |
| `PKL2020` / `WEXA` / `Dheed` / `ERA5-HEAT` | gridded | **No** (temp-threshold) | full | **Blocked** (circular labels) |
| Attribution studies (`NatVarCausal`) | analogue domains | No | `27` events | **Blocked** (too sparse) |
| `MCC` / Zhao et al. mortality | city / `0.5°` grid | restricted / modeled | — | **Blocked** (not public / modeled) |

**Finding:** No open, global, coordinate-level, impact-based
heatwave catalog exists for `1990–2025` at 66-point coverage.
Training on temperature-derived gridded labels would recreate the
circular-label problem documented in Section 1.c (heatwave ML
PR-AUC `0.7207 -> 0.0578` after honest relabeling).

**This closes Plan B for all 4 own-ML candidates** (heatwave was
the most tractable — point-local physics, 58k positives originally,
clear failure diagnosis from `3.3a`). Fire needs a coordinate-level
impact-based fire catalog (EM-DAT fire events share the same
country-aliasing problem); drought needs coordinate-level drought
impact events (SPEI is temperature/precip-derived -> circular);
landslide needs DEM slope coverage (`1/66` points >= 15 deg) and
rainfall intensity-duration data. All are structurally blocked at
this data scale.

**The complete project state:**

- **Plan A (prediction via integration)** — **complete.** All 8
  hazards evaluated: 4 via validated agency feeds (GDACS, GloFAS,
  NASA FIRMS), 1 via external NASA LHASA v2 (XGBoost NRT, when synced),
  and 3 via experimental rule checks (with FAO-56 SPEI-1/SPEI-3 for
  drought and live CAPE/LI/CIN for lightning), plus NDMA SACHET
  official alerts, exposure weighting, geofenced alerting, evacuation
  routing, and shelter lookup. Documented in Section 2.
- **Plan B (own ML)** — **closed.** 3 hazards tested with independent
  labels -> all failed structurally (Sections 1.a–1.c); 1 retired
  preemptively (1.d); 3 rule validations failed (1.e); the last
  remaining own-ML candidate (heatwave at coordinate resolution) is
  blocked by data availability (this section).
- **No validated own-ML hazard exists.** All 8 remain
  `experimental: true` in `EXPERIMENTAL_HAZARDS`.

**What would be needed to make own ML viable:**
1. A coordinate-level, impact-based catalog for each hazard (does
   not exist in the public domain at this coverage)
2. Denser grid coverage (`>66` points — likely `500–2,000`) to
   coincide with where impact events actually occur
3. Hazard-specific structural features (spatial gradients for
   cyclone, watershed integration for flood, fuel indices for fire,
   DEM slope for landslide)

**The honest platform identity:** trusted-feed integrator (GDACS,
GloFAS, FIRMS, EONET, NDMA SACHET, Open-Meteo SPEI, NASA LHASA v2) +
rule engine (experimental, unvalidated) + exposure/routing/alerting
layer. Own ML is not used for prediction at 66-point / 25km coverage —
the failures are structural, not tuning problems, and the last viable
data path is blocked (external NASA LHASA v2 is consumed read-only when
synced).

---

## 3. Contradictions Between Documentation and Code

1. **Neural Network vs. Decision Trees / Random Forests / Keras .h5**
   - *Documentation:* `SDARS_Architecture_Overview.md:14` states: *"Hazard Prediction Model: A multi-layered neural network that calculates risk levels..."*
   - *Configuration:* `backend/config.py:39-41` specifies Keras file paths: `fire_detection_model.h5`, `flood_detection_model.h5`, `cyclone_prediction_model.h5`.
   - *Codebase Reality:* No neural networks or `.h5` model files exist. `backend/ai_models/multi_modal_predictor.py` exclusively loads Scikit-Learn Random Forests (`*_risk_model.joblib`) and XGBoost classifiers (`*_model.joblib`).

2. **Claimed 99.5% Model Accuracy vs. Real Validation Metrics**
   - *Documentation:* `README.md:130` claims: `Model Accuracy: ~99.5% (Physics-Calibrated validation)`. `frontend/prediction.html:182` renders hardcoded text `Acc: 99.5% | F1: 98.5%`.
   - *Codebase Reality:* Real test metrics in `backend/models/model_performance_summary.json` reveal that several hazard models perform exceptionally poorly:
     - Storm Surge: F1 score of **0.125** (Recall: 0.0769)
     - Landslide: F1 score of **0.2299** (Recall: 0.1370)
     - Flood: F1 score of **0.4812**
     - Cyclone: F1 score of **0.5246**
     - Fire: F1 score of **0.5263**
     The 99.5% figure was fabricated from trivial true-negative accuracy on heavily imbalanced synthetic sets.

3. **Sentinel-2 Satellite Integration vs. Unimplemented Placeholder**
   - *Documentation:* `backend/README.md:31` and `SDARS_Architecture_Overview.md:9` claim live Sentinel Hub satellite image ingestion.
   - *Documentation Contradiction:* `README.md:139` contradicts this under Future Contributions: *"1. Real Sentinel-2 satellite imagery API integration [needed]"*.
   - *Codebase Reality:* `backend/data_collectors/satellite_collector.py` contains unused Sentinel credentials. Function `_process_real_satellite_data` is uncalled dead code. Line 375 admits it is an unintegrated placeholder.

4. **Seismic Monitoring vs. Zero Implementation**
   - *Documentation:* `SDARS_Architecture_Overview.md:11` claims: *"Seismic Activity Streamers: Real-time feeds for earthquake and tectonic monitoring."*
   - *Codebase Reality:* No seismic API or USGS feed exists anywhere in the repository.

5. **MongoDB vs. SQLite**
   - *Documentation:* `backend/config.py:29-30` configures `MONGODB_URI = 'mongodb://localhost:27017/'` and `DATABASE_NAME = 'sdars_db'`. `backend/README.md:283` lists MongoDB integration as a future feature.
   - *Codebase Reality:* The application relies entirely on SQLite (`sdars_database.db`) accessed via SQLAlchemy in `backend/db/database.py`. MongoDB is never connected.

6. **Automated 15-Minute Data Ingestion vs. On-Demand Polling**
   - *Documentation:* `SDARS_Architecture_Overview.md:29` claims: *"Raw satellite and weather data are pulled every 15 minutes."*
   - *Codebase Reality:* No background cron job, Celery worker, or scheduled task exists to ingest data every 15 minutes. Ingestion happens strictly on-demand when a user initiates a request.

7. **AI Evacuation Router vs. Heuristic Post-Scoring of OSRM**
   - *Documentation:* `SDARS_Architecture_Overview.md:24` claims: *"AI-Powered Safety Router: A custom routing engine that analyzes disaster risk along paths and avoids hazard zones."*
   - *Documentation Contradiction:* `README.md:141` lists *"Evacuation route optimization AI"* under Contributing / Future Work.
   - *Codebase Reality:* `route_optimizer.py` does not contain a custom AI pathfinder. It fetches default driving paths from public OSRM and evaluates waypoint safety post-hoc using Euclidean distance checks against active hazard zones.

8. **"Neural Reasoning Engine" vs. Static Mock Array**
   - *Documentation:* `SDARS_Architecture_Overview.md:15` claims: *"Neural Reasoning Engine: Generates the 'Reasoning Log' which translates complex AI weights into human-readable logical steps for responders."*
   - *Codebase Reality:* `frontend/js/alerts-page.js:486` populates the log using a static, hardcoded array of mock strings (`const neuralThoughts = [...]`). In `multi_modal_predictor.py`, reasoning output is produced by standard procedural `if/elif` string concatenation.

---

## 4. Analysis of the 13 Multi-Modal Model Features

The unified feature extraction schema in `backend/ai_models/multi_modal_predictor.py:82-118` builds a 13-feature vector:
`['temp', 'hum', 'wind', 'wind_gusts', 'pressure', 'soil_moisture', 'rain_1h', 'forecast_rain_24h', 'elevation', 'slope', 'ndvi', 'ndwi', 'hotspots']`

| # | Feature Name | Source During Live Inference | Status | Implementation Details & Fallback Behavior |
|---|---|---|---|---|
| 1 | `temp` | Open-Meteo API | **Live** | Fetched from `current.temperature_2m` (`weather_collector.py:70`). Falls back to `25.0`°C if API fails. |
| 2 | `hum` | Open-Meteo API | **Live** | Fetched from `current.relative_humidity_2m` (`weather_collector.py:73`). Falls back to `50.0`% if API fails. |
| 3 | `wind` | Open-Meteo API | **Live** | Fetched from `current.wind_speed_10m` (`weather_collector.py:74`). Falls back to `10.0` km/h if API fails. |
| 4 | `wind_gusts` | Open-Meteo API | **Live** | Fetched from `current.wind_gusts_10m` (`weather_collector.py:76`). Falls back to current `wind_speed` or `10.0` km/h. |
| 5 | `pressure` | Open-Meteo API | **Live** | Fetched from `current.pressure_msl` (`weather_collector.py:72`). Falls back to `1013.0` hPa. |
| 6 | `soil_moisture` | Open-Meteo API | **Live** | Fetched from `current.soil_moisture_0_to_1cm` (`weather_collector.py:78`) via ECMWF land-surface model. Falls back to `0.25` m³/m³. |
| 7 | `rain_1h` | Open-Meteo API | **Live** | Fetched from `current.rain` (`weather_collector.py:87`). Falls back to `0.0` mm. |
| 8 | `forecast_rain_24h` | Open-Meteo API | **Live** | Sum of first 24 hours of `hourly.precipitation` (`weather_collector.py:62, 81`). Falls back to `0.0` mm. |
| 9 | `elevation` | Open-Meteo API | **Live** | Fetched from Open-Meteo response metadata `data.get('elevation')` (`weather_collector.py:65, 80`). Falls back to `50.0` m. |
| 10 | `slope` | **Hardcoded Placeholder** | **Placeholder** | `multi_modal_predictor.py:98` reads `slope = float(current_weather.get('slope', 5.0))`. `weather_collector.py` never computes or returns `slope`. Therefore, **`slope` is permanently hardcoded to `5.0`** across all live predictions, rendering mountain slope differentiation inert. |
| 11 | `ndvi` | NASA GIBS (Proxy) | **Proxy / Synthetic** | `satellite_collector.py:128` computes `ndvi_stat = float(np.clip(1.0 - (mean_val / 255.0), -1.0, 1.0))` using the mean pixel value of an 8-bit rendered MODIS surface temperature PNG tile. It does not use Red and Near-Infrared bands. If the GIBS tile fetch fails, it defaults to `[0.45]`. |
| 12 | `ndwi` | NASA GIBS (Proxy) | **Proxy / Synthetic** | `satellite_collector.py:129` computes `ndwi_stat = float(np.clip((std_val / 128.0) - 0.2, -1.0, 1.0))` from the standard deviation of MODIS temperature pixels. It does not use Green and NIR reflectance bands. If GIBS fails, it defaults to `[0.0]`. |
| 13 | `hotspots` | NASA GIBS / FIRMS | **Partial Live** | Extracted from `thermal.get('hotspot_count', 0)` based on pixels exceeding `mean + 2*std` in the MODIS temperature tile, or active fire counts from FIRMS/EONET. Falls back to `0`. |

---

## 5. External API Catalog, Timeouts, and Failure Behavior

| API Endpoint | Where Called (File:Line) | Purpose | Timeout | Failure & Error Handling Behavior |
|---|---|---|---|---|
| `https://api.open-meteo.com/v1/forecast` | `backend/data_collectors/weather_collector.py:49` | Current weather, hourly rain, soil moisture, elevation | `4.0s` | Catches exceptions; attempts secondary fallback to OpenWeatherMap. If OpenWeatherMap fails or has no key, falls back to neutral hardcoded defaults (`temp=25.0`, `pressure=1013.0`, `humidity=50.0`, `wind=10.0`). |
| `https://api.openweathermap.org/data/2.5/weather` | `backend/data_collectors/weather_collector.py:99` | Secondary weather fallback | `5.0s` | Catches exceptions silently; falls back to hardcoded neutral dictionary. |
| `https://archive-api.open-meteo.com/v1/archive` | `backend/data_collectors/weather_collector.py:164` | Historical 7-day weather time-series | `10.0s` | Catches exceptions; generates a fully synthetic randomized Pandas DataFrame using `25 + np.random.randn()`. |
| `https://api.open-meteo.com/v1/elevation` | `backend/services/exposure_vulnerability.py:315` | Elevation query for vulnerability indexing | `1.2s` | Catches exceptions silently; falls back to `None` and assumes baseline elevation of 100m. |
| `https://geocoding-api.open-meteo.com/v1/search` | `backend/services/geocoder.py:347` | Place name to coordinate geocoding | `4.0s` | Catches exceptions; proceeds to next tier (Nominatim). |
| `https://gibs.earthdata.nasa.gov/wms/epsg4326/best/wms.cgi` | `backend/data_collectors/satellite_collector.py:100` | NASA GIBS WMS MODIS land surface temp raster tiles | `1.5s` | Catches exceptions; returns dictionary with `'status': 'SENSOR_BLACKOUT'`, `'data_quality': 'ZERO_SIGNAL'`. |
| `https://eonet.gsfc.nasa.gov/api/v3/events` | `backend/data_collectors/satellite_collector.py:45` | NASA EONET natural disaster event feed | `1.5s` | Catches exceptions; logs warning and returns an empty list `[]`. |
| `https://firms.modaps.eosdis.nasa.gov/api/area/csv` | `backend/data_collectors/satellite_collector.py:304` | Active VIIRS/MODIS fire hotspot CSV data | `1.5s` | Catches exceptions; initiates fallback query to NASA EONET wildfire events. If EONET fails, returns `[]`. |
| `https://router.project-osrm.org/route/v1` | `backend/services/route_optimizer.py:210, 246` | Driving routes and navigation steps | `10.0s` (async) | Catches exceptions; logs error message; returns whatever routes succeeded, or attempts single alternative midpoint waypoint detour. |
| `https://overpass-api.de/api/interpreter` | `backend/services/real_shelters.py:53`<br>`backend/services/exposure_vulnerability.py:91` | OpenStreetMap emergency shelter & hospital queries | `1.5s` | Catches exceptions; initiates Tier 2 Nominatim search. If Nominatim fails, generates synthetic mock facilities with offset coordinates (`_get_fallback_facilities`). |
| `https://nominatim.openstreetmap.org/search` | `backend/services/real_shelters.py:143`<br>`backend/services/geocoder.py:381`<br>`backend/api/server.py:463` | Location search and secondary facility fallback | `1.2s` (geocoder)<br>`10.0s` (shelters) | Catches exceptions; returns `None` or falls back to synthetic mock facility generation. |
| `https://nominatim.openstreetmap.org/reverse` | `backend/services/exposure_vulnerability.py:123, 232` | Reverse geocoding for country/city boundary detection | `1.2s` | Catches exceptions silently; falls back to default national population density heuristics. |
| `https://geocode.arcgis.com/.../findAddressCandidates` | `backend/services/geocoder.py:323` | ArcGIS World Geocoding for Indian village/street search | `5.0s` | Catches exceptions; falls back to Open-Meteo Geocoding. |
| `https://ipinfo.io/json` | `backend/api/server.py:236` | Client public IP network geolocation detection | `3.5s` | Catches exceptions; logs warning and falls back to default coordinates for Bhubaneswar, Odisha (`20.2961, 85.8245`). |

---

## 6. Database Audit: `sdars_database.db` (Seed vs. Live Data)

The system maintains two SQLite database files: `sdars_database.db` (root) and `backend/sdars_database.db`. Both share identical schemas managed by SQLAlchemy in `backend/db/database.py`.

| Table Name | Row Count (Root / Backend) | Classification | Analysis: Demo Seed vs. Live Data |
|---|---|---|---|
| `river_gauges` | 6 / 6 | **100% Demo Seed Data** | All 6 records are hardcoded in `backend/api/disaster_management_routes.py:85-96` (`seed_default_data_if_empty`). Stations: Yamuna (Delhi), Mithi (Mumbai), Hooghly (Kolkata), Brahmaputra (Guwahati), Godavari (Rajahmundry), Mahanadi (Cuttack). No live CWC connection exists. Data updates occur only if `/gauges/simulate_reading` is triggered manually. |
| `resources` | 7 / 7 | **100% Demo Seed Data** | All 7 emergency facilities and fleets (e.g., Central Flood Evacuation Shelter, AIIMS Trauma Hub, NDRF 8th Battalion) are hardcoded in `disaster_management_routes.py:99-110`. |
| `historical_disasters` | 6 / 6 | **100% Static Benchmark Data** | 6 curated historical disaster events (Cyclone Fani 2019, Kerala Floods 2018, Wayanad Landslides 2024, Maharashtra Heatwave 2022, Cyclone Amphan 2020, Chennai Floods 2015) seeded in `disaster_management_routes.py:113-123`. Used as static reference benchmarks. |
| `crowd_reports` | 3 / 6 | **Mixed (Seed + Local User Tests)** | The first 3 rows (Kashmere Gate, BKC Junction, Park Street) are hardcoded demo seed records created by `seed_default_data_if_empty`. Remaining records represent local user submissions during testing of `/crowd/report`. |
| `predictions` | 322 / 1,137 | **Logged Execution Runs** | Contains historical logs from testing the `/api/predict` endpoint or running `realtime_monitor.py`. While the underlying weather snapshots represent live data captured at query time from Open-Meteo, the accompanying disaster probability scores were generated by models trained exclusively on synthetic data. |
| `zones` | 1 / 12 | **User-Created Interactive Data** | Polygons created and stored by users using the interactive drawing tools on `frontend/zones.html` via `/api/zones`. |
| `users` | 0 / 0 | **Empty Table** | Authentication in `backend/api/auth_routes.py` uses ephemeral mock OTP codes (`123456`). No user accounts are persisted. |
| `system_settings` | 0 / 0 | **Empty Table** | System settings are read from environment variables (`.env`) or default configuration dicts. The table is never written to. |
| `alerts` | 0 / 0 | **Empty Table** | Runtime alert instances generated by `advanced_alert_system.py` are retained in-memory or logged to stdout; they are not committed to SQLite. |

---

## 7. Recent hardening & features (Dec 2026)

Appended snapshot of verified changes shipped through `8b1b3ad` (CI #44 green):

- **`9ee1754` — Technology-chain metadata & UI:** Added `/api/hazards/technology` and `primary_predictor` technology-chain headlines (`machines -> processing -> upstream_chain`) with provenance badges across the 8 hazards; removed agency names from machine labels.
- **`70d66ec` — Dashboard technology popups:** Added hover/focus `hazardTechPopover` details for all 8 hazard tiles plus tracked cities on the dashboard.
- **`13dd604` — Backend API & DB performance (`perf(api,db)`):** Moved blocking SQLAlchemy routes (`/api/analytics/summary`, `/api/predictions/history`, `/api/gauges`, `/api/crowd/reports`, `/api/resources`) to threadpool `def` handlers with short in-memory TTL caches and single `GROUP BY` aggregation; added explicit `User-Agent`/`Accept` headers for Overpass (fixes HTTP `406`); added `index=True` on 5 `timestamp` columns and Alembic migration `0002_add_timestamp_indexes`.
- **`ae523b2` — Wording alignment & predict dedupe:** Standardized UI copy to `Experimental Rule Engine` across `about.html`, `analytics.html`, `analytics.js`, `prediction.html`, and `prediction.js`, and added an in-flight `_activePredictionKey` guard in `prediction.js`.
- **`ea2ff9a` — Dashboard polish & progressive scan:** Added `TECH` corner badges on `[data-tech-key]` tiles, shared `fetchSharedPredictionHistory()`, parallel progressive region scanning, hidden-tab polling pauses, `--` KPI placeholders (removing static initial counts), and updated `test_dashboard_no_auto_18_city_predict_storm`.
- **`8b1b3ad` — Migration test alignment:** Updated `backend/tests/test_db_phase2a.py` to expect Alembic head `0002_add_timestamp_indexes` and assert all 5 SQLite timestamp indexes via `PRAGMA index_list`.
- **Mobile P0–P1 (`orion-mobile` / `mobile_app.html`):**
  - `fc47daa`: Fixed evacuation routing API, Cesium token scope, GPS defaults, and offline SOS fallback.
  - `64bdde1`: Added OTP login modal, `fetchJson` resilience, `primary_predictor` headlines, native ergonomics, and map/a11y fixes (removed `user-scalable=no`).
  - `e086b09`: Hardened WebView origin allowlist and verified live CORS behavior.
- **Neon Postgres:** Applied `0002_add_timestamp_indexes` to live Neon (`alembic current` → `0002_add_timestamp_indexes (head)`) with all 5 indexes confirmed in `pg_indexes`: `ix_predictions_timestamp`, `ix_alerts_timestamp`, `ix_crowd_reports_timestamp`, `ix_river_gauges_timestamp`, `ix_road_statuses_timestamp`.
- **Render deployment:** Verified live at `8b1b3ad` with `CORS_ORIGINS` active (`https://orion-6iiz.onrender.com` and `http://localhost:5500` echoed, `https://evil.example.com` absent, preflight `OPTIONS /api/predict` HTTP `200`).

### Watchman anomaly monitor (experimental)

- **Purpose:** Path 3 MVP statistical anomaly and feed-health monitor ([`backend/services/watchman_service.py`](backend/services/watchman_service.py)) covering all 8 hazards for one coordinate. Uses no disaster labels; compares live/forecast signals to a 5-year seasonal baseline (±15 day-of-year window) from Open-Meteo Archive daily data (`temperature_2m_mean`, `relative_humidity_2m_mean`, `pressure_msl_mean`, `wind_gusts_10m_max`, `precipitation_sum`, `soil_moisture_28_to_100cm_mean`).
- **Endpoint:** `GET /api/watchman?lat=&lon=&years=5` (rate-limited `20/minute`; `years` validated `1–10`; bounded 5-min report cache + 24-hr baseline LRU cache + `open_meteo_archive` circuit breaker reuse; scrubbed `503` on unexpected failure).
- **Honest limits & gaps:** `experimental: true`; outputs only `NORMAL` / `ELEVATED` / `EXTREME` / `UNAVAILABLE` per hazard plus `data_health` — **never** a disaster probability or validated forecast.
  - **`storm_surge` and `lightning`:** `storm_surge` uses GDACS proximity/category threshold logic (no seasonal z-score). Open-Meteo Archive daily returns `null` for `cape_max` (and lacks daily LI/CIN), so `lightning` baselines the derived `dew_point` proxy only and reports live CAPE/LI/CIN as non-z driver hints (`data_health.cape` is `stale` when live CAPE exists, else `unavailable`).
  - **Other non-baselined drivers:** GloFAS river discharge ratio (`flood`), FIRMS hotspot counts (`fire`; NDVI unbaselined), LHASA index checked against `0.4`/`0.7` (`landslide`), and FAO-56 SPEI-1 (`drought`) are surfaced as raw/threshold drivers alongside seasonal signals.
  - UI surfacing is optional follow-up work.

### 2.f — Copernicus GFM SAR flood-extent feed

- **Purpose:** Observed 20 m Sentinel-1 SAR flood-extent feed ([`backend/services/gfm_service.py`](backend/services/gfm_service.py)) queried from the free, public EODC STAC API (`https://stac.eodc.eu/api/v1/search`, collection `GFM`, 3-algorithm ensemble `DLR`/`TUW`/`LIST`, 5–8 h NRT latency). Complements GloFAS predicted discharge, local precipitation/soil rules, and the Watchman anomaly monitor.
- **Endpoints:** `GET /api/flood-extent?lat=&lon=&days=5` (rate-limited `20/minute`, `lat`/`lon`/`days` validated → `422`, scrubbed `503` on failure) and attached to `POST /api/predict` as top-level `flood_extent` (with `asyncio.wait_for(..., timeout=10.0)` so slow upstream calls never stall predictions). `primary_predictor['flood']` remains GloFAS.
- **Honest limits:** Validated external system, no own ML, flood hazard level stays `experimental: true`. Live EODC `advisory_flags` is a Cloud-Optimized GeoTIFF (`image/tiff`), not JSON — so pixel-level `flood_detected` is returned as `null` with `confidence="low"` and TiTiler `tilejson`/`thumbnail` URLs (never fabricated). SAR penetrates monsoon/cyclone clouds where optical Sentinel-2 / Prithvi are blocked (see `BLOCKERS.md` Section 6).
- **Architecture:** Same "prediction via integration" pattern as GDACS, GloFAS, FIRMS, LHASA v2, and SACHET. Bounded 10-min LRU cache (5-min negative cache on errors) + circuit breaker `"gfm"` (threshold `2`, cooldown `180s`).
