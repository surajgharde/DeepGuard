"""Evaluate DeepGuard on a held-out split and write the reportable metrics.

Three input modes, in increasing order of completeness:

  --artifacts backend/weights
        Read the per-branch test predictions that train_visual.py /
        train_audio.py / build_fusion.py saved, and score them. Fastest, but
        only covers whatever those runs left behind.

  --features backend/weights/fusion_features.npz
        Score the shipped fusion head on the feature table, and run the
        seven-combination modality ablation that ml/README.md asks for
        (visual / audio / lipsync / each pair / all three).

  --data /path/to/FakeAVCeleb --limit 400
        Run the real serving pipeline over the dataset, build the feature
        table, then do everything above. This is the only mode that measures
        the system end to end.

Outputs metrics.json plus a Markdown report under research/ (gitignored),
with the table ready to paste into the README.

No metric is estimated, interpolated or assumed anywhere in this file. If a
split cannot support a metric it is reported as n/a.
"""
from __future__ import annotations

import argparse
import json
import sys
from itertools import combinations
from pathlib import Path
from typing import Any

# Run from anywhere: put the repo root on the path (so `ml.*` resolves) and
# backend/ (so `app.*` resolves, sharing one feature definition with serving).
_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT), str(_ROOT / "backend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import warnings

# scipy >= 1.16 no longer accepts lbfgs's `iprint` option, which scikit-learn
# 1.6.1 still passes. The fit is unaffected -- scipy ignores the key -- but it
# emits one OptimizeWarning per fit, which buries the report.
warnings.filterwarnings(
    "ignore", message="Unknown solver options: iprint", category=Warning
)

import numpy as np

from ml.metrics import best_f1_threshold, binary_metrics, confusion_block, markdown_table

BRANCHES = ("visual", "audio", "lipsync")
# Column order written by ml/build_fusion_features.py and consumed by
# app.inference.learned -- keep the three in step.
FEATURE_COLUMNS = ("visual", "audio", "lipsync", "lipsync_available")


# --- inputs -------------------------------------------------------------------


def from_artifacts(weights_dir: Path) -> dict[str, dict[str, Any]]:
    """Metrics for every saved <name>_test_labels / <name>_test_scores pair."""
    rows: dict[str, dict[str, Any]] = {}
    for name in ("visual", "audio"):
        labels = weights_dir / f"{name}_test_labels.npy"
        scores = weights_dir / f"{name}_test_scores.npy"
        if not (labels.exists() and scores.exists()):
            print(f"  - {name}: no saved test predictions, skipped")
            continue
        rows[f"{name} head (own test split)"] = binary_metrics(
            np.load(labels), np.load(scores)
        )
        print(f"  - {name}: scored")

    fusion_test = weights_dir / "fusion_test.npz"
    if fusion_test.exists():
        data = np.load(fusion_test)
        rows["fusion (own test split)"] = binary_metrics(data["y"], data["scores"])
        print("  - fusion: scored")
    else:
        print("  - fusion: no saved test predictions, skipped")
    return rows


def build_features(data_root: str, weights_dir: Path, limit: int) -> tuple[np.ndarray, np.ndarray]:
    """Run the serving pipeline over the dataset and return (X, y)."""
    import joblib
    import torch

    from app.inference.signals.audio import analyse_audio
    from app.inference.signals.lipsync import analyse_lipsync
    from app.inference.signals.scan import scan_video
    from app.ml.features import audio_feature_vector, load_visual_backbone, visual_embedding
    from ml.dataset import scan_dataset

    visual_head = joblib.load(weights_dir / "visual_head.joblib")
    audio_head = joblib.load(weights_dir / "audio_head.joblib")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, transform = load_visual_backbone(device)

    X: list[list[float]] = []
    y: list[int] = []
    samples = scan_dataset(data_root, limit)
    print(f"evaluating {len(samples)} videos with the serving pipeline")
    for i, s in enumerate(samples, 1):
        try:
            scan = scan_video(s.path, window_count=3, window_length=24)
            emb = visual_embedding(scan, model, transform, device)
            visual = float("nan") if emb is None else float(visual_head.predict_proba(emb)[0, 1])

            audio = analyse_audio(s.path)
            waveform = audio.samples_raw if audio.samples_raw is not None else audio.samples
            if audio.available and waveform is not None:
                vec = audio_feature_vector(waveform, audio.sample_rate).reshape(1, -1)
                a = float(audio_head.predict_proba(vec)[0, 1])
            else:
                a = float("nan")

            ls = analyse_lipsync(scan, audio)
            lip = float(ls.score) if ls.available else float("nan")

            if not any(np.isfinite(v) for v in (visual, a, lip)):
                print("  skip", s.path.name, "(no branch measurable)")
                continue
            X.append([visual, a, lip, float(ls.available)])
            y.append(s.overall)
            if i % 25 == 0:
                print(f"  {i}/{len(samples)}")
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the run
            print("  skip", s.path.name, exc)
    return np.asarray(X, dtype=np.float64), np.asarray(y, dtype=np.int64)


# --- scoring ------------------------------------------------------------------


def score_branches(X: np.ndarray, y: np.ndarray) -> dict[str, dict[str, Any]]:
    """Each branch score used directly as a detector, on the rows it could score."""
    rows: dict[str, dict[str, Any]] = {}
    for index, name in enumerate(BRANCHES):
        column = X[:, index]
        usable = np.isfinite(column)
        if usable.sum() < 2 or len(np.unique(y[usable])) < 2:
            print(f"  - {name} branch: too few usable rows, skipped")
            continue
        metrics = binary_metrics(y[usable], column[usable])
        threshold, f1_at_best = best_f1_threshold(y[usable], column[usable])
        metrics["best_f1_threshold"] = threshold
        metrics["best_f1"] = f1_at_best
        metrics["skipped_unmeasurable"] = int((~usable).sum())
        rows[f"{name} branch alone"] = metrics
    return rows


def score_shipped_fusion(X: np.ndarray, y: np.ndarray, weights_dir: Path) -> dict[str, Any] | None:
    """The fusion head as actually shipped, scored on the given table.

    Note this is *not* a clean held-out number unless X is the held-out split:
    the shipped head was fitted on its own training rows.
    """
    import joblib

    path = weights_dir / "fusion_head.joblib"
    if not path.exists():
        print("  - shipped fusion: fusion_head.joblib not found, skipped")
        return None
    fusion = joblib.load(path)
    expected = getattr(fusion, "n_features_in_", None)
    if expected is not None and expected != X.shape[1]:
        print(f"  - shipped fusion: expects {expected} features, table has {X.shape[1]}, skipped")
        return None
    scores = fusion.predict_proba(X)[:, 1]
    return binary_metrics(y, scores)


def ablation(X: np.ndarray, y: np.ndarray, seed: int = 42) -> dict[str, dict[str, Any]]:
    """Seven-combination modality ablation, each refitted on the same split.

    Every combination gets the same estimator as the shipped fusion head
    (median imputer -> scaler -> balanced logistic regression) and the same
    stratified split, so the rows differ only in which modalities they see.
    """
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import train_test_split
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    if len(np.unique(y)) < 2:
        print("  - ablation: labels are single-class, skipped")
        return {}

    train_idx, test_idx = train_test_split(
        np.arange(len(y)), test_size=0.2, random_state=seed, stratify=y
    )
    rows: dict[str, dict[str, Any]] = {}
    for size in (1, 2, 3):
        for combo in combinations(range(len(BRANCHES)), size):
            columns = list(combo)
            # The lip-sync availability flag is only meaningful alongside the
            # lip-sync score, so it rides with it.
            if 2 in combo:
                columns.append(3)
            subset = X[:, columns]
            if np.isfinite(subset).sum() == 0:
                continue
            estimator = Pipeline(
                [
                    ("imputer", SimpleImputer(strategy="median")),
                    ("scaler", StandardScaler()),
                    (
                        "classifier",
                        LogisticRegression(
                            max_iter=2000, class_weight="balanced", random_state=seed
                        ),
                    ),
                ]
            )
            try:
                estimator.fit(subset[train_idx], y[train_idx])
                scores = estimator.predict_proba(subset[test_idx])[:, 1]
            except ValueError as exc:
                print(f"  - ablation {combo}: {exc}")
                continue
            label = " + ".join(BRANCHES[i] for i in combo)
            rows[f"fusion: {label}"] = binary_metrics(y[test_idx], scores)
    return rows


# --- report -------------------------------------------------------------------


def write_report(rows: dict[str, dict[str, Any]], out_dir: Path, source: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "metrics.json").write_text(
        json.dumps({"source": source, "models": rows}, indent=2), encoding="utf-8"
    )

    report = [
        "# DeepGuard evaluation",
        "",
        f"Source: {source}",
        "",
        "Positive class is **manipulated**: precision and recall describe detecting a fake.",
        "Decision threshold is 0.50 unless a row says otherwise.",
        "",
        markdown_table(rows),
        "",
        "## Confusion matrices",
        "",
    ]
    for name, metrics in rows.items():
        report.append(confusion_block(name, metrics))
        report.append("")

    (out_dir / "evaluation.md").write_text("\n".join(report), encoding="utf-8")
    print("\n" + markdown_table(rows))
    print(f"\nwrote {out_dir / 'metrics.json'} and {out_dir / 'evaluation.md'}")


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    source = ap.add_mutually_exclusive_group(required=True)
    source.add_argument("--artifacts", metavar="DIR", help="score saved *_test_*.npy predictions")
    source.add_argument("--features", metavar="NPZ", help="score a fusion feature table")
    source.add_argument("--data", metavar="DIR", help="run the pipeline over a dataset")
    ap.add_argument("--weights", default="backend/weights")
    ap.add_argument("--limit", type=int, default=400)
    ap.add_argument("--out", default="research", help="report directory (default: research/)")
    args = ap.parse_args()

    weights_dir = Path(args.weights)
    rows: dict[str, dict[str, Any]] = {}

    if args.artifacts:
        print(f"reading saved test predictions from {args.artifacts}")
        rows = from_artifacts(Path(args.artifacts))
        label = f"saved test predictions in {args.artifacts}"
        if not rows:
            raise SystemExit(
                f"No saved test predictions found in {args.artifacts}.\n"
                "train_visual.py / train_audio.py / build_fusion.py write them next to the\n"
                "weights; re-run those, or use --features / --data instead."
            )
    else:
        if args.features:
            data = np.load(args.features)
            X = np.asarray(data["X"], dtype=np.float64)
            y = np.asarray(data["y"], dtype=np.int64)
            label = f"feature table {args.features} ({len(y)} videos)"
        else:
            X, y = build_features(args.data, weights_dir, args.limit)
            label = f"serving pipeline over {args.data} ({len(y)} videos)"

        if len(y) == 0:
            raise SystemExit("No videos could be scored; nothing to evaluate.")
        if X.shape[1] != len(FEATURE_COLUMNS):
            raise SystemExit(
                f"feature table has {X.shape[1]} columns, expected {len(FEATURE_COLUMNS)} "
                f"({', '.join(FEATURE_COLUMNS)})"
            )
        print(f"scored {len(y)} videos: {int((y == 0).sum())} real / {int((y == 1).sum())} fake")

        rows.update(score_branches(X, y))
        shipped = score_shipped_fusion(X, y, weights_dir)
        if shipped is not None:
            rows["fusion head as shipped"] = shipped
        rows.update(ablation(X, y))

    write_report(rows, Path(args.out), label)


if __name__ == "__main__":
    main()
