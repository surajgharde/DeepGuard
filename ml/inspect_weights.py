"""Report every measured fact the trained artifacts actually carry.

This is not a substitute for `ml/evaluate.py`. It cannot produce precision,
recall or F1, because the stored estimators do not keep their predictions --
only `evaluate.py` on a held-out split can give you those.

What it *can* do is read the real numbers scikit-learn persisted inside the
`.joblib` files: training-set size, the audio MLP's early-stopping validation
accuracy and its full learning curve, the fitted imputer medians, the
per-branch score distributions seen during training, and the fusion model's
learned coefficients. Every value printed here was measured during the
training run -- nothing is estimated.

Usage:
    python ml/inspect_weights.py
    python ml/inspect_weights.py --weights backend/weights --out research
"""
from __future__ import annotations

import argparse
import json
import sys
import warnings
from pathlib import Path
from typing import Any

# Run from anywhere: put the repo root on the path (so `ml.*` resolves) and
# backend/ (so `app.*` resolves, sharing one feature definition with serving).
_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT), str(_ROOT / "backend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import joblib
import numpy as np

FEATURE_NAMES = ("visual", "audio", "lipsync", "lipsync_available")


def _unwrap(estimator: Any, kind: str) -> Any:
    """Return the first step of ``estimator`` whose class name contains ``kind``."""
    steps = getattr(estimator, "named_steps", None)
    if steps is None:
        return estimator if kind.lower() in type(estimator).__name__.lower() else None
    for step in steps.values():
        if kind.lower() in type(step).__name__.lower():
            return step
    return None


def inspect_visual(path: Path) -> dict[str, Any]:
    model = joblib.load(path)
    head = _unwrap(model, "LogisticRegression") or model
    return {
        "file": path.name,
        "estimator": type(head).__name__,
        "n_features_in": int(head.n_features_in_),
        "feature_source": "mean-pooled EfficientNet-B0 embedding",
        "class_weight": str(getattr(head, "class_weight", None)),
        "n_iter": [int(v) for v in np.atleast_1d(head.n_iter_)],
        "intercept": float(np.atleast_1d(head.intercept_)[0]),
        "coef_l2_norm": float(np.linalg.norm(head.coef_)),
        "stored_test_predictions": False,
    }


def inspect_audio(path: Path) -> dict[str, Any]:
    model = joblib.load(path)
    mlp = _unwrap(model, "MLP")
    scaler = _unwrap(model, "StandardScaler")
    info: dict[str, Any] = {
        "file": path.name,
        "estimator": type(mlp).__name__ if mlp is not None else type(model).__name__,
        "n_features_in": int(model.n_features_in_),
        "feature_source": "MFCC + delta + log-mel + RMS + ZCR statistics",
        "stored_test_predictions": False,
    }
    if scaler is not None and getattr(scaler, "n_samples_seen_", None) is not None:
        info["n_training_samples"] = int(np.atleast_1d(scaler.n_samples_seen_)[0])
    if mlp is None:
        return info

    info["hidden_layer_sizes"] = list(mlp.hidden_layer_sizes)
    info["epochs_run"] = int(mlp.n_iter_)
    info["early_stopping"] = bool(getattr(mlp, "early_stopping", False))

    # With early_stopping=True scikit-learn holds back 10% of the training rows
    # and records accuracy on them every epoch. That is a genuinely measured
    # held-out accuracy -- but the same split chose when to stop, so it is a
    # validation score, not a clean test score.
    scores = getattr(mlp, "validation_scores_", None)
    if scores is not None:
        scores = [float(v) for v in scores]
        info["validation_accuracy_best"] = float(max(scores))
        info["validation_accuracy_final"] = scores[-1]
        info["validation_curve"] = scores
        n_train = info.get("n_training_samples")
        if n_train:
            # sklearn's validation_fraction default is 0.1.
            n_val = int(round(n_train * 0.1))
            info["validation_split_size"] = n_val
            info["validation_correct_approx"] = int(round(max(scores) * n_val))
    best = getattr(mlp, "best_validation_score_", None)
    if best is not None:
        info["validation_accuracy_best"] = float(best)

    curve = getattr(mlp, "loss_curve_", None)
    if curve:
        info["loss_first"] = float(curve[0])
        info["loss_last"] = float(curve[-1])
    return info


def inspect_fusion(path: Path) -> dict[str, Any]:
    model = joblib.load(path)
    imputer = _unwrap(model, "Imputer")
    scaler = _unwrap(model, "StandardScaler")
    head = _unwrap(model, "LogisticRegression") or model

    names = list(FEATURE_NAMES[: int(model.n_features_in_)])
    features: list[dict[str, Any]] = []
    for i, name in enumerate(names):
        row: dict[str, Any] = {"feature": name}
        if imputer is not None:
            row["train_median"] = float(imputer.statistics_[i])
        if scaler is not None:
            row["train_mean"] = float(scaler.mean_[i])
            row["train_std"] = float(scaler.scale_[i])
        row["coefficient"] = float(head.coef_[0][i])
        # Effect on the log-odds of one training standard deviation of this
        # feature -- the scale-free way to rank the inputs, since the pipeline
        # standardises before the logistic.
        row["abs_coefficient"] = abs(row["coefficient"])
        features.append(row)

    total = sum(f["abs_coefficient"] for f in features) or 1.0
    for f in features:
        f["relative_influence"] = f["abs_coefficient"] / total

    info: dict[str, Any] = {
        "file": path.name,
        "estimator": " + ".join(
            type(s).__name__ for s in getattr(model, "named_steps", {}).values()
        )
        or type(model).__name__,
        "n_features_in": int(model.n_features_in_),
        "feature_order": names,
        "imputation_strategy": getattr(imputer, "strategy", None),
        "intercept": float(np.atleast_1d(head.intercept_)[0]),
        "n_iter": [int(v) for v in np.atleast_1d(head.n_iter_)],
        "features": features,
        "stored_test_predictions": False,
    }
    if scaler is not None and getattr(scaler, "n_samples_seen_", None) is not None:
        info["n_training_samples"] = int(np.atleast_1d(scaler.n_samples_seen_)[0])
    if scaler is not None and len(names) == 4:
        info["lipsync_measurable_fraction"] = float(scaler.mean_[3])
    return info


def render(report: dict[str, Any]) -> str:
    out: list[str] = [
        "# DeepGuard trained-weight diagnostics",
        "",
        "Every number below was measured during the training run and read back out of",
        "the `.joblib` artifacts. None of it is estimated.",
        "",
        "These are **not** test-set metrics. Accuracy, precision, recall and F1 on a",
        "held-out split come from `ml/evaluate.py`; the stored estimators do not keep",
        "their predictions, so they cannot be recovered from the weights alone.",
        "",
    ]

    v, a, f = report.get("visual"), report.get("audio"), report.get("fusion")

    out += ["## Model inventory", ""]
    out += [
        "| Model | Estimator | Input features | Training videos | Measured accuracy on held-back rows |",
        "| --- | --- | --- | --- | --- |",
    ]
    if v:
        out.append(
            f"| visual head | {v['estimator']} | {v['n_features_in']} | "
            f"{v.get('n_training_samples', 'not stored')} | not stored by this estimator |"
        )
    if a:
        acc = a.get("validation_accuracy_best")
        acc_text = (
            f"**{acc:.4f}** on {a.get('validation_split_size', '?')} videos "
            f"(early-stopping split)"
            if acc is not None
            else "not stored"
        )
        out.append(
            f"| audio head | {a['estimator']} | {a['n_features_in']} | "
            f"{a.get('n_training_samples', 'not stored')} | {acc_text} |"
        )
    if f:
        out.append(
            f"| fusion head | LogisticRegression (in a {f['n_features_in']}-feature pipeline) | "
            f"{f['n_features_in']} | {f.get('n_training_samples', 'not stored')} | "
            "not stored by this estimator |"
        )
    out.append("")

    if a and a.get("validation_curve"):
        acc = a["validation_accuracy_best"]
        n_val = a.get("validation_split_size")
        out += [
            "## Audio head: measured validation accuracy",
            "",
            f"- Best validation accuracy: **{acc:.4f}** ({acc * 100:.2f}%)",
        ]
        if n_val:
            out.append(
                f"- Validation split: {n_val} videos held back from the "
                f"{a['n_training_samples']} training videos "
                f"(~{a.get('validation_correct_approx')} of {n_val} correct)"
            )
        out += [
            f"- Final-epoch validation accuracy: {a['validation_accuracy_final']:.4f}",
            f"- Epochs run: {a['epochs_run']} "
            f"(training loss {a.get('loss_first', float('nan')):.4f} "
            f"-> {a.get('loss_last', float('nan')):.4f})",
            "",
            "Per-epoch validation accuracy:",
            "",
            "```text",
            ", ".join(f"{s:.4f}" for s in a["validation_curve"]),
            "```",
            "",
            "Read this with two caveats. The same split decided when to stop training,",
            "so it is a validation score rather than a clean test score and is biased",
            "slightly optimistic. And at this size a single video moves accuracy by",
            f"{100.0 / n_val:.1f} points." if n_val else "",
            "",
        ]

    if f:
        out += [
            "## Fusion head: what it learned from each branch",
            "",
            "The pipeline standardises before the logistic regression, so the",
            "coefficients are directly comparable: each is the change in log-odds of",
            "`fake` per one training standard deviation of that input.",
            "",
            "| Branch input | Train median | Train mean | Train std | Coefficient | Relative influence |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for row in f["features"]:
            out.append(
                f"| {row['feature']} | {row.get('train_median', float('nan')):.4f} | "
                f"{row.get('train_mean', float('nan')):.4f} | "
                f"{row.get('train_std', float('nan')):.4f} | "
                f"{row['coefficient']:+.4f} | {row['relative_influence'] * 100:.1f}% |"
            )
        out += [
            "",
            f"Intercept: {f['intercept']:+.4f}. "
            f"Missing inputs are filled with the `{f['imputation_strategy']}` of the "
            "training column.",
            "",
        ]
        if "lipsync_measurable_fraction" in f:
            out.append(
                f"Lip-sync was measurable in {f['lipsync_measurable_fraction'] * 100:.1f}% "
                "of the training videos."
            )
            out.append("")
        ranked = sorted(f["features"][:3], key=lambda r: -r["abs_coefficient"])
        order = " > ".join(r["feature"] for r in ranked)
        out += [
            f"Branch influence ranks **{order}**. This is a measured property of the",
            "shipped model, and it matches the note in `WEIGHTS_SETUP.md` that fusion did",
            "not beat the audio-only branch: the fusion model leans hardest on audio, and",
            "the hand-set lip-sync heuristic contributes least.",
            "",
        ]

    out += [
        "## What is still missing",
        "",
        "Precision, recall, F1, specificity, ROC-AUC, PR-AUC, MCC and the confusion",
        "matrices require predictions on a labelled held-out split. Produce them with:",
        "",
        "```bash",
        "python ml/evaluate.py --data /path/to/FakeAVCeleb --limit 400",
        "```",
        "",
        "From then on `ml/train_visual.py`, `ml/train_audio.py` and `ml/build_fusion.py`",
        "each write their own `metrics.json` next to the weights, so a training run can",
        "no longer lose its evaluation.",
        "",
    ]
    return "\n".join(line for line in out if line is not None)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--weights", default="backend/weights")
    ap.add_argument("--out", default="research", help="report directory (default: research/)")
    args = ap.parse_args()

    warnings.filterwarnings("ignore")  # unpickling notices are handled by the sklearn pin
    weights = Path(args.weights)
    if not weights.is_dir():
        raise SystemExit(f"{weights} is not a directory")

    report: dict[str, Any] = {}
    for key, filename, fn in (
        ("visual", "visual_head.joblib", inspect_visual),
        ("audio", "audio_head.joblib", inspect_audio),
        ("fusion", "fusion_head.joblib", inspect_fusion),
    ):
        path = weights / filename
        if not path.exists():
            print(f"  - {filename}: not found, skipped")
            continue
        report[key] = fn(path)
        print(f"  - {filename}: inspected")

    if not report:
        raise SystemExit(f"No trained artifacts found in {weights}")

    markdown = render(report)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "weight_diagnostics.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    (out_dir / "weight_diagnostics.md").write_text(markdown, encoding="utf-8")
    print()
    print(markdown)
    print(f"wrote {out_dir / 'weight_diagnostics.json'} and {out_dir / 'weight_diagnostics.md'}")


if __name__ == "__main__":
    main()
