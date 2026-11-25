# DeepGuard free-resource training

This folder contains the reproducible training path for the research version of DeepGuard.
It does **not** invent accuracy numbers. Every reported metric must come from the saved test split.

## Dataset

Use the official FakeAVCeleb request/download process. FakeAVCeleb contains four audio/video combinations and is specifically designed for multimodal audio-video deepfake detection. See the official project page and repository in the main README.

Expected folders can be nested; the loader detects paths containing `RealVideo`, `FakeVideo`, `RealAudio`, or `FakeAudio`.

## Recommended free setup

Google Colab or Kaggle Notebook with GPU. The visual backbone is pretrained EfficientNet-B0 and only a logistic-regression head is trained, which keeps the experiment substantially cheaper than end-to-end training. Audio uses a compact MLP over fixed MFCC/log-mel/spectral features. Lip-sync uses the project's measured mouth-motion/speech-envelope alignment.

## Install

```bash
pip install -r backend/requirements.txt
```

## Train visual and audio heads

```bash
python ml/train_visual.py --data /content/FakeAVCeleb_v1.2 --limit 600
python ml/train_audio.py --data /content/FakeAVCeleb_v1.2 --limit 600
```

These commands create `backend/weights/visual_head.joblib` and `backend/weights/audio_head.joblib`.

## Fusion

Build the feature table, then fit the head. One row per video, four columns, in
the order the serving pipeline feeds them:

`X = [visual_score, audio_score, lipsync_score, lipsync_available]`, `y = overall_fake_label`

```bash
python ml/build_fusion_features.py --data /content/FakeAVCeleb_v1.2 --limit 600
python ml/build_fusion.py --features backend/weights/fusion_features.npz
```

An unmeasurable branch is written as `NaN`, and `build_fusion.py` fits a median
imputer over those columns. Do not write 0.5 instead: that teaches the model
that "not measured" means "borderline", and at serving time it biases every
clip without a soundtrack toward `fake`.

Do not mix frames from the same source video across train/test, and keep the
split identity-disjoint.

## Evaluation

```bash
python ml/evaluate.py --data /path/to/FakeAVCeleb --limit 400     # end to end
python ml/evaluate.py --features backend/weights/fusion_features.npz
python ml/evaluate.py --artifacts backend/weights                  # saved predictions
```

Writes `research/metrics.json` and `research/evaluation.md`. The report covers
accuracy, precision, recall, F1, specificity, balanced accuracy, ROC-AUC,
PR-AUC and MCC, plus a confusion matrix per model.

Each training script also writes its own `*_metrics.json` beside the weights
(`visual_metrics.json`, `audio_metrics.json`, `fusion_metrics.json`), so a run
cannot finish without leaving its evaluation behind. A printed
`classification_report` disappears with the Colab session; these do not.

## Inspecting the shipped weights

Without the dataset, you can still read the numbers scikit-learn stored inside
the trained artifacts — training-set size, the audio MLP's early-stopping
validation accuracy and learning curve, the fitted imputer medians, and the
fusion coefficients:

```bash
python ml/inspect_weights.py
```

Writes `research/weight_diagnostics.json` and `research/weight_diagnostics.md`.
This is not a substitute for `evaluate.py`: the estimators do not keep their
predictions, so precision, recall and F1 cannot be recovered from weights.

## Research experiments

`ml/evaluate.py` runs this whole matrix automatically:

1. visual only
2. audio only
3. lip-sync only
4. visual + audio
5. visual + lip-sync
6. audio + lip-sync
7. all three

Each combination is fitted with the same estimator and the same stratified split
as the shipped fusion head, so the rows differ only in which modalities the
model can see. Add a compression/quality robustness experiment if time permits.

## Metric rules

`ml/metrics.py` enforces these rather than relying on discipline:

- NaN predictions are refused, not counted as a "real" guess.
- ROC-AUC, PR-AUC and MCC report `n/a` on a single-class split instead of 0.
- Branch rows record how many videos were skipped as unmeasurable.
- Each branch also reports its best-F1 threshold, so the contribution of
  threshold placement is visible separately from the model.
