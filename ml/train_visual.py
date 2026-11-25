"""Fit the visual head: logistic regression over mean-pooled EfficientNet-B0 embeddings.

Feature extraction goes through `app.ml.features.visual_embedding`, the same
function the serving pipeline calls, so training and inference see identical
frame sampling, downscaling, face boxes and pooling.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Run from anywhere: put the repo root on the path (so `ml.*` resolves) and
# backend/ (so `app.*` resolves, sharing one feature definition with serving).
_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT), str(_ROOT / "backend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import argparse

import joblib
import numpy as np
import torch
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, roc_auc_score
from sklearn.model_selection import train_test_split

from app.inference.signals.scan import scan_video
from app.ml.features import load_visual_backbone, visual_embedding
from ml.dataset import scan_dataset
from ml.metrics import save_metrics


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", default="backend/weights")
    ap.add_argument("--limit", type=int, default=600)
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    samples = scan_dataset(args.data, args.limit)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, transform = load_visual_backbone(device)

    X: list[np.ndarray] = []
    y: list[int] = []
    for i, s in enumerate(samples, 1):
        try:
            scan = scan_video(s.path, window_count=3, window_length=24)
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the run
            print("skip", s.path.name, exc)
            continue
        emb = visual_embedding(scan, model, transform, device)
        if emb is None:
            continue
        X.append(emb[0])
        y.append(s.visual)
        if i % 25 == 0:
            print(f"visual {i}/{len(samples)}")

    X = np.asarray(X)
    y = np.asarray(y)
    tr, te = train_test_split(np.arange(len(y)), test_size=0.2, random_state=42, stratify=y)
    clf = LogisticRegression(max_iter=1000, class_weight="balanced", random_state=42).fit(X[tr], y[tr])
    p = clf.predict_proba(X[te])[:, 1]
    print(classification_report(y[te], (p >= 0.5).astype(int)))
    print("AUC", roc_auc_score(y[te], p))

    joblib.dump(clf, out / "visual_head.joblib")
    np.save(out / "visual_test_labels.npy", y[te])
    np.save(out / "visual_test_scores.npy", p)
    # Persist the metrics, not just print them: an unsaved classification_report
    # is lost the moment the Colab session ends.
    save_metrics("visual head", y[te], p, out / "visual_metrics.json")


if __name__ == "__main__":
    main()
