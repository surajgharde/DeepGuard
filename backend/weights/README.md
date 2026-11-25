Trained artifacts live here:

- `visual_head.joblib` — LogisticRegression over mean-pooled EfficientNet-B0
  embeddings (1280 features).
- `audio_head.joblib` — StandardScaler + MLPClassifier over the 148-dim vector
  from `app.ml.features.audio_feature_vector` (148 features).
- `fusion_head.joblib` — SimpleImputer(median) + StandardScaler +
  LogisticRegression over four columns, in this order:
  `visual`, `audio`, `lipsync`, `lipsync_available`.
- `metadata.json` — optional; copied from `metadata.example.json`.

Regenerate all of them with `ml/train_all.sh /path/to/FakeAVCeleb`.

## Compatibility

The checked-in `.joblib` files were pickled with **scikit-learn 1.6.1**, which
`backend/requirements.txt` pins. Newer scikit-learn cannot unpickle them: the
fusion model's `SimpleImputer` raises `AttributeError: '_fill_dtype'` the first
time a job reaches the fusion stage. If you upgrade scikit-learn, retrain the
heads rather than loading these files.

## Feature contract

`app.inference.learned` checks `fusion_head.joblib`'s `n_features_in_` against
the four columns it produces and refuses to run on a mismatch. An unmeasurable
branch is passed as `NaN` so the fitted median imputer fills it — never as
0.5, which would read as a real borderline measurement.
