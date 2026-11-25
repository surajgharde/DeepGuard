# DeepGuard trained-weight setup

The source ZIP does not include the trained pilot weights. Copy these files from your Google Drive folder `DeepGuardData/DeepGuardResearchResults` into `backend/weights/` in this project:

- `visual_head.joblib`
- `audio_head.joblib`
- `fusion_head.joblib`

The learned backend does not require `metadata.json`. `fusion_head.joblib` must be the four-feature fusion pipeline trained with columns in this exact order: visual fake probability, audio fake probability, lip-sync score (NaN when unavailable), lip-sync availability (1 or 0). Do not substitute `fusion_visual_audio_only.joblib` for this model; it has a different input shape.

## Select the learned pipeline

Set this in `backend/.env` (create the file if needed):

```dotenv
DEEPGUARD_PIPELINE=learned
```

Restart the backend after copying the weights. Check the health/pipeline endpoint or backend logs to verify the learned pipeline reports `loaded: true`. If weights are absent, the learned pipeline should not be treated as active; the app will report a clear missing-weight error when an analysis is attempted.

## Important research note

The weights were trained/evaluated on a 400-video FakeAVCeleb pilot subset (320 train / 80 test, identity-disjoint). Report the observed results as pilot results only. The lip-sync feature is a hand-set heuristic, and the current fusion model did not outperform the audio-only branch on this test set.
