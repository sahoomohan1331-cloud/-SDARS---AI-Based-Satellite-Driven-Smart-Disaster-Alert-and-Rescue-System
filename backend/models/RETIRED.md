# Retired Models

## real_cyclone_model.joblib

**Retired:** 2026-12-17
**Size:** 441,631 bytes

**Reason:** After relabeling from IBTrACS v04r00 (independent of ERA5),
cyclone ML achieved AP=0.0623 with no usable operating point. Single-point
25km ERA5 features at 66 grid points cannot learn cyclone prediction
(403 training positives across 24 active locations, ~17 per location).

**Replacement:** Rule-based scoring in `predict_cyclone_risk` with
pressure/gust thresholds (`press < 985 & gusts > 65` -> 0.90; `gusts > 50` -> 0.50;
else 0.08) + tropical-band (`|lat| < 40`) + elevation (`< 500m`) filters.
GDACS live storm tracks remain the authoritative operational source for
cyclone warnings.

**Provenance:** Kept in git so the model file and its training history
stay inspectable. Not loaded by the pipeline. See `AUDIT.md` Section 1.a
for the full diagnostic trail.

## real_flood_model.joblib

**Retired:** 2026-12-17
**Size:** 465,925 bytes

**Reason:** After relabeling from Dartmouth Flood Observatory v0.9.0
(independent of ERA5), flood ML achieved PR-AUC 0.0364 with no usable
operating point. Watershed-integrated flood physics (upstream
precipitation, snowmelt, river basin drainage) cannot be captured from
single-point 25km precipitation + soil columns (66 grid points, 13
active after honest labeling).

**Replacement:** Rule-based scoring in `predict_flood_risk` using GloFAS
river discharge (authoritative — via `river_gauge_service.py`
`classify_discharge_status`: DANGER=0.85, ALERT=0.55) + local
precipitation thresholds (hourly, 24h forecast/observed, 7d/30d causal
rolling sums) + soil moisture saturation gate (`> 0.38`).

**Provenance:** Kept in git for inspection. Not loaded by the pipeline.
See `AUDIT.md` Section 1.b for the diagnostic trail.
