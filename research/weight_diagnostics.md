# DeepGuard trained-weight diagnostics

Every number below was measured during the training run and read back out of
the `.joblib` artifacts. None of it is estimated.

These are **not** test-set metrics. Accuracy, precision, recall and F1 on a
held-out split come from `ml/evaluate.py`; the stored estimators do not keep
their predictions, so they cannot be recovered from the weights alone.

## Model inventory

| Model | Estimator | Input features | Training videos | Measured accuracy on held-back rows |
| --- | --- | --- | --- | --- |
| visual head | LogisticRegression | 1280 | not stored | not stored by this estimator |
| audio head | MLPClassifier | 148 | 320 | **0.9062** on 32 videos (early-stopping split) |
| fusion head | LogisticRegression (in a 4-feature pipeline) | 4 | 320 | not stored by this estimator |

## Audio head: measured validation accuracy

- Best validation accuracy: **0.9062** (90.62%)
- Validation split: 32 videos held back from the 320 training videos (~29 of 32 correct)
- Final-epoch validation accuracy: 0.9062
- Epochs run: 17 (training loss 0.7599 -> 0.1417)

Per-epoch validation accuracy:

```text
0.6562, 0.7812, 0.7812, 0.8438, 0.8750, 0.9062, 0.9062, 0.9062, 0.9062, 0.9062, 0.8750, 0.8750, 0.8750, 0.8750, 0.8750, 0.9062, 0.9062
```

Read this with two caveats. The same split decided when to stop training,
so it is a validation score rather than a clean test score and is biased
slightly optimistic. And at this size a single video moves accuracy by
3.1 points.

## Fusion head: what it learned from each branch

The pipeline standardises before the logistic regression, so the
coefficients are directly comparable: each is the change in log-odds of
`fake` per one training standard deviation of that input.

| Branch input | Train median | Train mean | Train std | Coefficient | Relative influence |
| --- | --- | --- | --- | --- | --- |
| visual | 0.5309 | 0.5187 | 0.3963 | +1.6010 | 41.1% |
| audio | 0.3872 | 0.4763 | 0.3863 | +1.8314 | 47.1% |
| lipsync | 0.3100 | 0.3065 | 0.1341 | +0.2308 | 5.9% |
| lipsync_available | 1.0000 | 0.9594 | 0.1974 | +0.2292 | 5.9% |

Intercept: +0.9806. Missing inputs are filled with the `median` of the training column.

Lip-sync was measurable in 95.9% of the training videos.

Branch influence ranks **audio > visual > lipsync**. This is a measured property of the
shipped model, and it matches the note in `WEIGHTS_SETUP.md` that fusion did
not beat the audio-only branch: the fusion model leans hardest on audio, and
the hand-set lip-sync heuristic contributes least.

## What is still missing

Precision, recall, F1, specificity, ROC-AUC, PR-AUC, MCC and the confusion
matrices require predictions on a labelled held-out split. Produce them with:

```bash
python ml/evaluate.py --data /path/to/FakeAVCeleb --limit 400
```

From then on `ml/train_visual.py`, `ml/train_audio.py` and `ml/build_fusion.py`
each write their own `metrics.json` next to the weights, so a training run can
no longer lose its evaluation.
