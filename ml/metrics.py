"""Classification metrics for DeepGuard, in one place.

Every number the project reports comes from here, computed on held-out
predictions. Nothing in this module invents or estimates a score: give it
labels and probabilities and it reports what they say.
"""
from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    confusion_matrix,
    f1_score,
    matthews_corrcoef,
    precision_score,
    recall_score,
    roc_auc_score,
)

# Positive class is "manipulated": precision/recall are reported for detecting
# a fake, which is the decision the system is actually asked to make.
POSITIVE_LABEL = 1


def binary_metrics(
    y_true: np.ndarray,
    y_score: np.ndarray,
    threshold: float = 0.5,
) -> dict[str, Any]:
    """Full metric suite for one detector.

    Args:
        y_true: 0 = real, 1 = manipulated.
        y_score: P(manipulated), in [0, 1].
        threshold: decision boundary applied to ``y_score``.

    Returns:
        Metrics plus the confusion matrix and the support behind them. Rank
        metrics (ROC-AUC, PR-AUC) are ``None`` when the test split contains a
        single class, where they are undefined rather than zero.
    """
    y_true = np.asarray(y_true).astype(int).ravel()
    y_score = np.asarray(y_score, dtype=np.float64).ravel()
    if y_true.size != y_score.size:
        raise ValueError(f"labels/scores length mismatch: {y_true.size} vs {y_score.size}")
    if y_true.size == 0:
        raise ValueError("no predictions to evaluate")

    finite = np.isfinite(y_score)
    if not finite.all():
        # A detector that could not score a video must not be silently counted
        # as having guessed "real".
        raise ValueError(
            f"{int((~finite).sum())} of {y_score.size} scores are NaN/inf; "
            "drop those rows or impute them before evaluating"
        )

    y_pred = (y_score >= threshold).astype(int)
    both_classes = len(np.unique(y_true)) > 1
    tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
    sensitivity = tp / (tp + fn) if (tp + fn) else 0.0
    specificity = tn / (tn + fp) if (tn + fp) else 0.0

    return {
        "n": int(y_true.size),
        "n_real": int((y_true == 0).sum()),
        "n_fake": int((y_true == 1).sum()),
        "threshold": float(threshold),
        "accuracy": float(accuracy_score(y_true, y_pred)),
        # Mean of per-class recall, computed directly: sklearn's helper warns
        # on a single-class split, which is a legitimate input here.
        "balanced_accuracy": float((sensitivity + specificity) / 2.0),
        "precision": float(precision_score(y_true, y_pred, zero_division=0)),
        "recall": float(recall_score(y_true, y_pred, zero_division=0)),
        "f1": float(f1_score(y_true, y_pred, zero_division=0)),
        # Recall on the negative class: how often genuine video is left alone.
        "specificity": float(specificity),
        "mcc": float(matthews_corrcoef(y_true, y_pred)) if both_classes else None,
        "roc_auc": float(roc_auc_score(y_true, y_score)) if both_classes else None,
        "pr_auc": float(average_precision_score(y_true, y_score)) if both_classes else None,
        "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
    }


def best_f1_threshold(y_true: np.ndarray, y_score: np.ndarray) -> tuple[float, float]:
    """(threshold, F1) maximising F1 over the observed scores.

    Reported alongside the 0.5 operating point because 0.5 is an assumption,
    not a tuned choice -- and the gap between the two says how much of a
    result is down to threshold placement.
    """
    y_true = np.asarray(y_true).astype(int).ravel()
    y_score = np.asarray(y_score, dtype=np.float64).ravel()
    candidates = np.unique(np.clip(y_score, 0.0, 1.0))
    best = (0.5, f1_score(y_true, (y_score >= 0.5).astype(int), zero_division=0))
    for t in candidates:
        score = f1_score(y_true, (y_score >= t).astype(int), zero_division=0)
        if score > best[1]:
            best = (float(t), float(score))
    return float(best[0]), float(best[1])


_COLUMNS: tuple[tuple[str, str], ...] = (
    ("accuracy", "Accuracy"),
    ("precision", "Precision"),
    ("recall", "Recall"),
    ("f1", "F1"),
    ("specificity", "Specificity"),
    ("balanced_accuracy", "Balanced acc."),
    ("roc_auc", "ROC-AUC"),
    ("pr_auc", "PR-AUC"),
    ("mcc", "MCC"),
)


def markdown_table(rows: dict[str, dict[str, Any]]) -> str:
    """A Markdown metric table, ready to paste into the README."""
    header = "| Model | " + " | ".join(label for _, label in _COLUMNS) + " | n |"
    rule = "| --- " * (len(_COLUMNS) + 2) + "|"
    lines = [header, rule]
    for name, m in rows.items():
        cells = []
        for key, _ in _COLUMNS:
            value = m.get(key)
            cells.append("n/a" if value is None else f"{value:.3f}")
        lines.append(f"| {name} | " + " | ".join(cells) + f" | {m['n']} |")
    return "\n".join(lines)


def confusion_block(name: str, m: dict[str, Any]) -> str:
    """Confusion matrix for one model, as a small Markdown table."""
    c = m["confusion_matrix"]
    return (
        f"**{name}** (threshold {m['threshold']:.2f}, "
        f"n={m['n']}: {m['n_real']} real / {m['n_fake']} fake)\n\n"
        "| | predicted real | predicted fake |\n"
        "| --- | --- | --- |\n"
        f"| **actual real** | {c['tn']} | {c['fp']} |\n"
        f"| **actual fake** | {c['fn']} | {c['tp']} |\n"
    )


def save_metrics(
    name: str,
    y_true: np.ndarray,
    y_score: np.ndarray,
    path: Any,
    threshold: float = 0.5,
) -> dict[str, Any]:
    """Compute the metric suite, write it to ``path`` as JSON, and print it.

    Called at the end of each training script so a run cannot finish without
    leaving its evaluation behind. A printed `classification_report` is lost
    the moment a Colab session ends; this is not.
    """
    import json
    from pathlib import Path

    metrics = binary_metrics(y_true, y_score, threshold)
    best_threshold, best = best_f1_threshold(y_true, y_score)
    metrics["best_f1_threshold"] = best_threshold
    metrics["best_f1"] = best

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({name: metrics}, indent=2), encoding="utf-8")

    print()
    print(markdown_table({name: metrics}))
    print()
    print(confusion_block(name, metrics))
    print(f"wrote {out}")
    return metrics
