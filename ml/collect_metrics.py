"""Emit one metrics.json holding both the per-head test rows and the ablation.

`ml/evaluate.py` is single-source by design: `--artifacts` scores the
per-head predictions the training runs saved, while `--features` / `--data`
refits the seven-combination modality ablation. Neither mode alone produces
the full object, so a report that needs both ran evaluate.py twice and
stitched the files together by hand. This does the stitching.

    python ml/train_visual.py --data /path/to/FakeAVCeleb --limit 400
    python ml/train_audio.py  --data /path/to/FakeAVCeleb --limit 400
    python ml/build_fusion_features.py --data /path/to/FakeAVCeleb --limit 400
    python ml/build_fusion.py --features backend/weights/fusion_features.npz
    python ml/collect_metrics.py

Rows come from the same functions evaluate.py uses, so no metric is computed
a second way here. A row whose inputs are missing is left out of the file
rather than filled in with a placeholder.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT), str(_ROOT / "backend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np

from ml.evaluate import ablation, from_artifacts, write_report


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--weights", default="backend/weights")
    ap.add_argument("--features", default="backend/weights/fusion_features.npz")
    ap.add_argument("--out", default="research")
    args = ap.parse_args()

    weights_dir = Path(args.weights)
    features = Path(args.features)
    rows: dict[str, dict[str, Any]] = {}
    sources: list[str] = []

    print(f"reading saved test predictions from {weights_dir}")
    head_rows = from_artifacts(weights_dir)
    if head_rows:
        rows.update(head_rows)
        sources.append(f"saved test predictions in {weights_dir}")

    if features.exists():
        data = np.load(features)
        X = np.asarray(data["X"], dtype=np.float64)
        y = np.asarray(data["y"], dtype=np.int64)
        print(f"refitting the ablation on {features} ({len(y)} videos)")
        rows.update(ablation(X, y))
        sources.append(f"feature table {features} ({len(y)} videos)")
    else:
        print(f"  - ablation: {features} not found, skipped")

    if not rows:
        raise SystemExit(
            "Nothing to score. Re-run the training scripts (they save their test\n"
            "predictions next to the weights) and ml/build_fusion_features.py,\n"
            "then run this again."
        )

    write_report(rows, Path(args.out), " + ".join(sources))


if __name__ == "__main__":
    main()
