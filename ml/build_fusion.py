"""Fit the four-input fusion head and save it as `fusion_head.joblib`.

The estimator is a Pipeline of median imputer -> standard scaler -> logistic
regression, which is what `app.inference.learned` loads and what the imputed
NaN columns from `build_fusion_features.py` require. The output filename
matters: the serving pipeline looks for `fusion_head.joblib` and refuses to
start on anything with a different feature count.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Run from anywhere: put the repo root on the path (so `ml.*` resolves) and
# backend/ (so `app.*` resolves, sharing one feature definition with serving).
_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT), str(_ROOT / "backend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import joblib
import warnings

# scipy >= 1.16 no longer accepts lbfgs's `iprint` option, which scikit-learn
# 1.6.1 still passes. The fit is unaffected -- scipy ignores the key -- but it
# emits one OptimizeWarning per fit, which buries the report.
warnings.filterwarnings(
    "ignore", message="Unknown solver options: iprint", category=Warning
)

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from ml.metrics import save_metrics

EXPECTED_FEATURES = 4


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--features", required=True)
    ap.add_argument("--out", default="backend/weights")
    args = ap.parse_args()

    data = np.load(args.features)
    X = np.asarray(data["X"], dtype=np.float64)
    y = np.asarray(data["y"])
    if X.shape[1] != EXPECTED_FEATURES:
        raise SystemExit(
            f"{args.features} has {X.shape[1]} feature columns, expected {EXPECTED_FEATURES} "
            "(visual, audio, lipsync, lipsync_available). Rebuild it with build_fusion_features.py."
        )

    tr, te = train_test_split(np.arange(len(y)), test_size=0.2, random_state=42, stratify=y)
    clf = Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            (
                "classifier",
                LogisticRegression(max_iter=2000, class_weight="balanced", random_state=42),
            ),
        ]
    ).fit(X[tr], y[tr])

    p = clf.predict_proba(X[te])[:, 1]
    print(classification_report(y[te], (p >= 0.5).astype(int)))
    print("AUC", roc_auc_score(y[te], p))

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump(clf, out / "fusion_head.joblib")
    np.savez(out / "fusion_test.npz", X=X[te], y=y[te], scores=p)
    save_metrics("fusion head", y[te], p, out / "fusion_metrics.json")
    print("saved", out / "fusion_head.joblib")


if __name__ == "__main__":
    main()
