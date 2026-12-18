"""
Train a ReliefSync analytics model from a CSV you downloaded.

    python ml/train_model.py --csv flood.csv --target FloodProbability --name risk
    python ml/train_model.py --csv relief_demand.csv --target quantity_needed --name demand

What it does (and writes into the model card so nothing is hidden):
  1. profiles the data: rows, columns, missing values, duplicates, constant columns
  2. keeps numeric feature columns (you can pass --features / --drop to choose)
  3. holds out a TEST set (default 20 %) that is never used for training or model choice
  4. compares a baseline, a linear model and two tree ensembles by cross-validation
     on the training part only, and keeps the best one
  5. reports test metrics next to the "always predict the average / majority" baseline
  6. saves  ml_models/<name>_model.joblib  and  ml_models/<name>_model.json (model card)

Task type is detected from the target: 2-class -> classification, a numeric target
with many distinct values -> regression.  Force it with --task.

Use --synthetic if the CSV is generated test data: the card then says
"synthetic - not real-world accuracy" and the app shows that label.
"""

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.dummy import DummyClassifier, DummyRegressor
from sklearn.ensemble import (GradientBoostingClassifier, GradientBoostingRegressor,
                              RandomForestClassifier, RandomForestRegressor)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score,
                             mean_absolute_error, precision_score, r2_score,
                             recall_score, roc_auc_score)
from sklearn.model_selection import cross_val_score, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

MODEL_DIR = Path(__file__).resolve().parent.parent / "ml_models"
SEED = 42


def fail(message):
    print("ERROR:", message)
    sys.exit(1)


def profile(df):
    return {
        "rows": int(len(df)),
        "columns": list(map(str, df.columns)),
        "missing_by_column": {c: int(n) for c, n in df.isna().sum().items() if n},
        "duplicate_rows": int(df.duplicated().sum()),
        "constant_columns": [c for c in df.columns if df[c].nunique(dropna=True) <= 1],
    }


def detect_task(y, forced):
    if forced:
        return forced
    unique = y.nunique()
    if unique == 2:
        return "classification"
    if pd.api.types.is_numeric_dtype(y) and unique > 10:
        return "regression"
    return "classification"


def candidates(task):
    scale = lambda est: Pipeline([("imp", SimpleImputer(strategy="median")),
                                  ("sc", StandardScaler()), ("m", est)])
    tree = lambda est: Pipeline([("imp", SimpleImputer(strategy="median")), ("m", est)])
    if task == "classification":
        return {
            "baseline_majority": Pipeline([("imp", SimpleImputer(strategy="median")),
                                           ("m", DummyClassifier(strategy="most_frequent"))]),
            "logistic_regression": scale(LogisticRegression(max_iter=1000)),
            "random_forest": tree(RandomForestClassifier(n_estimators=200, random_state=SEED, n_jobs=-1)),
            "gradient_boosting": tree(GradientBoostingClassifier(random_state=SEED)),
        }
    return {
        "baseline_mean": Pipeline([("imp", SimpleImputer(strategy="median")),
                                   ("m", DummyRegressor(strategy="mean"))]),
        "ridge_regression": scale(Ridge()),
        "random_forest": tree(RandomForestRegressor(n_estimators=200, random_state=SEED, n_jobs=-1)),
        "gradient_boosting": tree(GradientBoostingRegressor(random_state=SEED)),
    }


def importances(pipe, features, x_test, y_test, task):
    from sklearn.inspection import permutation_importance
    scoring = "f1_macro" if task == "classification" else "r2"
    r = permutation_importance(pipe, x_test, y_test, n_repeats=5, random_state=SEED, scoring=scoring)
    vals = np.clip(r.importances_mean, 0, None)
    total = vals.sum() or 1.0
    return {f: round(float(v / total), 4) for f, v in sorted(zip(features, vals), key=lambda t: -t[1])}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--name", default="risk", choices=["risk", "demand"])
    ap.add_argument("--task", choices=["classification", "regression"])
    ap.add_argument("--features", help="comma separated feature columns (default: all numeric)")
    ap.add_argument("--drop", default="", help="comma separated columns to ignore (ids, names...)")
    ap.add_argument("--positive-label", help="class treated as 'risk' for a 2-class target")
    ap.add_argument("--test-size", type=float, default=0.2)
    ap.add_argument("--min-rows", type=int, default=200,
                    help="minimum usable rows (default 200). Lower it only for a small real dataset; the model card then warns.")
    ap.add_argument("--source", default="", help="where the data came from (url / paper)")
    ap.add_argument("--licence", default="", help="licence of the dataset")
    ap.add_argument("--note", action="append", default=[], help="extra limitation to record in the model card (repeatable)")
    ap.add_argument("--synthetic", action="store_true", help="CSV is generated test data")
    a = ap.parse_args()

    path = Path(a.csv)
    if not path.is_file():
        fail(f"CSV not found: {path}")
    df = pd.read_csv(path)
    if a.target not in df.columns:
        fail(f"Target column '{a.target}' not in CSV. Columns: {list(df.columns)}")

    prof = profile(df)
    df = df.dropna(subset=[a.target]).drop_duplicates()
    drop = {c.strip() for c in a.drop.split(",") if c.strip()} | {a.target}
    if a.features:
        features = [c.strip() for c in a.features.split(",")]
        bad = [c for c in features if c not in df.columns]
        if bad:
            fail(f"Unknown feature columns: {bad}")
    else:
        features = [c for c in df.columns
                    if c not in drop and pd.api.types.is_numeric_dtype(df[c]) and df[c].nunique() > 1]
    if len(features) < 2:
        fail("Need at least 2 numeric feature columns.")
    if len(df) < a.min_rows:
        fail(f"Only {len(df)} usable rows - too few to train and test honestly (need {a.min_rows}+).")

    y = df[a.target]
    task = detect_task(y, a.task)
    classes = None
    if task == "classification":
        if y.nunique() == 2 and a.positive_label is not None:
            y = (y.astype(str) == a.positive_label).astype(int)
            classes = ["not_" + a.positive_label, a.positive_label]
        else:
            codes, uniques = pd.factorize(y)
            y = pd.Series(codes, index=y.index)
            classes = [str(u) for u in uniques]
        stratify = y
    else:
        y = y.astype(float)
        stratify = None

    x = df[features].astype(float)
    x_tr, x_te, y_tr, y_te = train_test_split(x, y, test_size=a.test_size, random_state=SEED, stratify=stratify)

    scoring = "f1_macro" if task == "classification" else "r2"
    cv_scores, fitted = {}, {}
    for name, pipe in candidates(task).items():
        s = cross_val_score(pipe, x_tr, y_tr, cv=5, scoring=scoring)
        cv_scores[name] = {"mean": round(float(s.mean()), 4), "std": round(float(s.std()), 4)}
        fitted[name] = pipe
    real = [n for n in cv_scores if not n.startswith("baseline")]
    best = max(real, key=lambda n: cv_scores[n]["mean"])
    final = fitted[best].fit(x_tr, y_tr)
    base_name = [n for n in fitted if n.startswith("baseline")][0]
    base = fitted[base_name].fit(x_tr, y_tr)

    pred, base_pred = final.predict(x_te), base.predict(x_te)
    if task == "classification":
        avg = "binary" if len(classes) == 2 else "macro"
        metrics = {
            "accuracy": round(float(accuracy_score(y_te, pred)), 4),
            "precision": round(float(precision_score(y_te, pred, average=avg, zero_division=0)), 4),
            "recall": round(float(recall_score(y_te, pred, average=avg, zero_division=0)), 4),
            "f1": round(float(f1_score(y_te, pred, average=avg, zero_division=0)), 4),
            "confusion_matrix": confusion_matrix(y_te, pred).tolist(),
        }
        if len(classes) == 2 and hasattr(final, "predict_proba"):
            metrics["roc_auc"] = round(float(roc_auc_score(y_te, final.predict_proba(x_te)[:, 1])), 4)
        baseline = {"model": base_name, "accuracy": round(float(accuracy_score(y_te, base_pred)), 4),
                    "f1": round(float(f1_score(y_te, base_pred, average=avg, zero_division=0)), 4)}
    else:
        metrics = {"r2": round(float(r2_score(y_te, pred)), 4),
                   "mae": round(float(mean_absolute_error(y_te, pred)), 4)}
        baseline = {"model": base_name, "r2": round(float(r2_score(y_te, base_pred)), 4),
                    "mae": round(float(mean_absolute_error(y_te, base_pred)), 4)}

    stats = {f: {"mean": round(float(x_tr[f].mean()), 4), "std": round(float(x_tr[f].std() or 1.0), 4),
                 "min": round(float(x_tr[f].min()), 4), "max": round(float(x_tr[f].max()), 4)}
             for f in features}
    card = {
        "name": a.name, "task": task, "target": a.target,
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "version": f"{a.name}-{datetime.now(timezone.utc):%Y%m%d}-{best}",
        "algorithm": best, "sklearn_version": __import__("sklearn").__version__, "classes": classes, "positive_label": a.positive_label,
        "features": features, "feature_stats": stats,
        "target_range": None if task == "classification" else
            {"min": round(float(y_tr.min()), 4), "max": round(float(y_tr.max()), 4)},
        "feature_importance": importances(final, features, x_te, y_te, task),
        "data": {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                 "source": a.source or "not stated", "licence": a.licence or "not stated",
                 "synthetic": bool(a.synthetic), **prof,
                 "rows_used": int(len(df)), "train_rows": int(len(x_tr)), "test_rows": int(len(x_te))},
        "cross_validation_train_only": cv_scores,
        "test_metrics": metrics, "test_baseline": baseline,
        "split": f"random {int((1-a.test_size)*100)}/{int(a.test_size*100)}, seed {SEED}, "
                 "test rows never used for training or model choice",
        "limitations": [
            "Random split: rows from the same event/place can appear in both train and test, "
            "which makes scores optimistic for new places.",
            "The model only knows the feature columns above; it cannot see anything else.",
            "Predictions are estimates, not confirmed outcomes.",
        ] + a.note + (["SYNTHETIC DATA: these scores say nothing about real-world accuracy."] if a.synthetic else []),
    }
    MODEL_DIR.mkdir(exist_ok=True)
    joblib.dump(final, MODEL_DIR / f"{a.name}_model.joblib")
    (MODEL_DIR / f"{a.name}_model.json").write_text(json.dumps(card, indent=2), encoding="utf-8")

    print(f"Task: {task} | rows used: {len(df)} | features: {len(features)}")
    print(f"Best by cross-validation: {best}  {cv_scores[best]}")
    print("Test metrics:", metrics)
    print("Baseline on test:", baseline)
    print(f"Saved to {MODEL_DIR}/{a.name}_model.(joblib|json)")


if __name__ == "__main__":
    main()
