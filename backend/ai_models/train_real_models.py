"""
Train Real XGBoost Models for SDARS/ORION Multi-Hazard Prediction
Strictly complies with Scientific Integrity Rules:
1. Grounded numbers only (no fake metrics, written to reports/real_metrics.json).
2. Trained on real ERA5 reanalysis data (data/processed/training_ready_data.parquet).
3. Strict temporal train/test split: Train on 1990-2018, Test on 2019-2025.
4. Scale_pos_weight used for severe class imbalance.
5. Reports PR-AUC, ROC-AUC, Precision, Recall, False-Alarm Rate, and Brier Score per hazard.
"""
import sys
import time
import json
from pathlib import Path
import numpy as np
import pandas as pd
import joblib
import xgboost as xgb
from sklearn.metrics import (
    average_precision_score,
    roc_auc_score,
    precision_score,
    recall_score,
    brier_score_loss,
    confusion_matrix,
)

DATA_PATH = Path("data/processed/training_ready_data.parquet")
MODEL_DIR = Path("backend/models")
REPORT_DIR = Path("reports")
METRICS_FILE = REPORT_DIR / "real_metrics.json"

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_models.causal_features import ALL_CAUSAL_FEATURES  # noqa: E402

FEATURE_COLUMNS = ALL_CAUSAL_FEATURES

HAZARDS = ["heatwave", "drought"]

HAZARD_LABEL_PROVENANCE = {
    "flood": {
        "label_source": "Dartmouth Flood Observatory event catalog",
        "label_method": "0.25deg ERA5 cell overlap with DFO Global Flood Records v0.9.0 MultiPolygons (BeginDate - 3d to EndDate + 7d) on country-mapped points; coverage 1985-01 to 2024-01",
    },
    "heatwave": {
        "label_source": "EM-DAT Archive v1.0 (UCLouvain Dataverse DOI 10.14428/DVN/I0LTPH, 44 heatwave events in 17 mapped countries, 1990-2024)",
        "label_method": "Country-level aliasing: all grid points in the event's country labeled positive within [StartDate - 3d, EndDate + 5d]; missing Start/End Day imputed to month start/end",
    },
    "cyclone": {
        "label_source": "IBTrACS v04r00 best-track archive",
        "label_method": "within 150km haversine and +/-3h, USA_WIND >= 34 kt",
    },
}


def train_models():
    t_start = time.time()
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    print("=" * 70)
    print("ORION REAL MULTI-HAZARD XGBOOST TRAINING PIPELINE")
    print("=" * 70)

    if not DATA_PATH.exists():
        raise FileNotFoundError(f"Training dataset not found at {DATA_PATH}. Run generate_labels.py first.")

    print(f"[*] Loading training-ready dataset: {DATA_PATH} ...")
    df = pd.read_parquet(DATA_PATH)
    print(f"[*] Loaded {len(df):,} total records.")

    # 1. Strict Temporal Split
    print("[*] Performing strict temporal split: Train (1990-2018) | Test (2019-2025)...")
    train_mask = df["year"] <= 2018
    test_mask = df["year"] > 2018

    X_train = df.loc[train_mask, FEATURE_COLUMNS].copy()
    X_test = df.loc[test_mask, FEATURE_COLUMNS].copy()

    print(f"[*] Training features shape: {X_train.shape}")
    print(f"[*] Testing features shape:  {X_test.shape}")

    existing_retired = {}
    if METRICS_FILE.exists():
        try:
            with open(METRICS_FILE, "r", encoding="utf-8") as f:
                existing_retired = {
                    k: v
                    for k, v in json.load(f).get("hazards", {}).items()
                    if isinstance(v, dict) and v.get("method") == "rule" and k not in HAZARDS
                }
        except Exception:
            existing_retired = {}

    metrics_report = {
        "timestamp_utc": pd.Timestamp.utcnow().isoformat(),
        "train_period": "1990-2018",
        "test_period": "2019-2025",
        "train_samples": len(X_train),
        "test_samples": len(X_test),
        "feature_count": len(FEATURE_COLUMNS),
        "features": FEATURE_COLUMNS,
        "hazards": {},
    }

    # 2. Train and Evaluate each Hazard
    for hazard in HAZARDS:
        h_t0 = time.time()
        target_col = f"{hazard}_target"

        # Restrict drought training & evaluation to soil-bearing terrestrial points
        if hazard == "drought" and "is_soil_land" in df.columns:
            h_train_mask = train_mask & (df["is_soil_land"] == 1)
            h_test_mask = test_mask & (df["is_soil_land"] == 1)
            X_tr_h = df.loc[h_train_mask, FEATURE_COLUMNS]
            X_te_h = df.loc[h_test_mask, FEATURE_COLUMNS]
            eval_scope = "terrestrial_soil_points"
        else:
            h_train_mask = train_mask
            h_test_mask = test_mask
            X_tr_h = X_train
            X_te_h = X_test
            eval_scope = "all_global_points"

        y_train = df.loc[h_train_mask, target_col].values.astype(int)
        y_test = df.loc[h_test_mask, target_col].values.astype(int)

        pos_train = int(np.sum(y_train))
        neg_train = int(len(y_train) - pos_train)
        pos_test = int(np.sum(y_test))
        neg_test = int(len(y_test) - pos_test)

        if pos_train == 0:
            print(f"[!] Warning: No positive cases for {hazard} in training set. Skipping.")
            continue

        scale_pos_weight = float(neg_train / pos_train)

        print("\n" + "-" * 70)
        print(f"TRAINING: {hazard.upper()} MODEL ({eval_scope})")
        print(f"  Train: {pos_train:,} positive / {neg_train:,} negative (scale_pos_weight: {scale_pos_weight:.2f})")
        print(f"  Test:  {pos_test:,} positive / {neg_test:,} negative ({pos_test / len(y_test) * 100:.2f}% prevalence)")

        # Initialize XGBoost Classifier with calibrated parameters
        model = xgb.XGBClassifier(
            n_estimators=120,
            max_depth=6,
            learning_rate=0.08,
            subsample=0.85,
            colsample_bytree=0.85,
            scale_pos_weight=scale_pos_weight,
            random_state=42,
            n_jobs=-1,
            eval_metric="logloss",
        )

        model.fit(X_tr_h, y_train)

        # Predict probabilities on unseen future test set (2019-2025)
        y_prob = model.predict_proba(X_te_h)[:, 1]
        y_pred = (y_prob >= 0.5).astype(int)

        # Compute scientific integrity metrics
        pr_auc = float(average_precision_score(y_test, y_prob))
        roc_auc = float(roc_auc_score(y_test, y_prob))
        precision = float(precision_score(y_test, y_pred, zero_division=0))
        recall = float(recall_score(y_test, y_pred, zero_division=0))
        brier = float(brier_score_loss(y_test, y_prob))

        # Confusion matrix for false alarm rate
        tn, fp, fn, tp = confusion_matrix(y_test, y_pred, labels=[0, 1]).ravel()
        far = float(fp / (fp + tn)) if (fp + tn) > 0 else 0.0

        h_elapsed = time.time() - h_t0
        is_experimental = bool(pr_auc < 0.45 or roc_auc < 0.70)

        # Save model artifact
        model_path = MODEL_DIR / f"real_{hazard}_model.joblib"
        joblib.dump(model, model_path)
        print(f"  [+] Saved model: {model_path.name} (experimental={is_experimental})")

        # Store metrics
        hazard_metrics = {
            "model_path": str(model_path),
            "eval_scope": eval_scope,
            **HAZARD_LABEL_PROVENANCE.get(hazard, {}),
            "experimental": is_experimental,
            "train_pos": pos_train,
            "train_neg": neg_train,
            "test_pos": pos_test,
            "test_neg": neg_test,
            "test_prevalence_pct": round(pos_test / len(y_test) * 100, 2),
            "pr_auc": round(pr_auc, 4),
            "roc_auc": round(roc_auc, 4),
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "false_alarm_rate": round(far, 4),
            "brier_score": round(brier, 4),
            "training_time_s": round(h_elapsed, 2),
        }
        metrics_report["hazards"][hazard] = hazard_metrics

        print(f"  RESULTS [{hazard.upper()}]:")
        print(f"    PR-AUC:           {pr_auc:.4f}")
        print(f"    ROC-AUC:          {roc_auc:.4f}")
        print(f"    Precision:        {precision:.4f}")
        print(f"    Recall:           {recall:.4f}")
        print(f"    False Alarm Rate: {far:.4f}")
        print(f"    Brier Score:      {brier:.4f}")
        print(f"    Train Time:       {h_elapsed:.2f}s")

    # Preserve retired hazard metadata entries (e.g. cyclone) in stable order
    ordered_hazards = {}
    for h in ["flood", "heatwave", "cyclone", "drought"]:
        if h in metrics_report["hazards"]:
            ordered_hazards[h] = metrics_report["hazards"][h]
        elif h in existing_retired:
            ordered_hazards[h] = existing_retired[h]
    metrics_report["hazards"] = ordered_hazards

    # 3. Save comprehensive metrics report
    with open(METRICS_FILE, "w", encoding="utf-8") as f:
        json.dump(metrics_report, f, indent=2)

    print("\n" + "=" * 70)
    print(f"[+] All models trained & saved. Metrics saved -> {METRICS_FILE}")
    print(f"[*] Total training duration: {time.time() - t_start:.2f}s")
    print("=" * 70)

    # Print summary table
    print("\nFINAL REAL ML METRICS SUMMARY (Test Set: 2019-2025):")
    print(f"{'Hazard':<12} | {'PR-AUC':<8} | {'ROC-AUC':<8} | {'Precision':<9} | {'Recall':<8} | {'Brier':<8}")
    print("-" * 65)
    for h, m in metrics_report["hazards"].items():
        if m.get("pr_auc") is None:
            print(f"{h.upper():<12} | {'retired':<8} | {'retired':<8} | {'rule':<9} | {'rule':<8} | {'--':<8}")
        else:
            print(f"{h.upper():<12} | {m['pr_auc']:<8.4f} | {m['roc_auc']:<8.4f} | {m['precision']:<9.4f} | {m['recall']:<8.4f} | {m['brier_score']:<8.4f}")

    return metrics_report


if __name__ == "__main__":
    train_models()

