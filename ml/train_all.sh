#!/usr/bin/env bash
set -euo pipefail
DATA="${1:?Usage: ./ml/train_all.sh /path/to/FakeAVCeleb}"
LIMIT="${LIMIT:-600}"
python ml/train_visual.py --data "$DATA" --limit "$LIMIT"
python ml/train_audio.py --data "$DATA" --limit "$LIMIT"
python ml/build_fusion_features.py --data "$DATA" --limit "$LIMIT"
python ml/build_fusion.py --features backend/weights/fusion_features.npz
cp backend/weights/metadata.example.json backend/weights/metadata.json
# Score the split before the session can end. The training scripts save their
# test predictions next to the weights, and a Colab runtime takes them with it.
python ml/collect_metrics.py
printf '\nTraining complete. Set DEEPGUARD_PIPELINE=learned.\n'
printf 'Metrics in research/metrics.json -- commit that file.\n'
