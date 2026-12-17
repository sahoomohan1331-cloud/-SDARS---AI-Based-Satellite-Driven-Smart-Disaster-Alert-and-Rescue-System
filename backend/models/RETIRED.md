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
