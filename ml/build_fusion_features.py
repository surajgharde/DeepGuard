"""Build the fusion training table: one row of branch scores per video.

Columns are written in exactly the order `app.inference.learned` feeds them at
serving time:

    0  visual   P(manipulated) from the visual head,  NaN if no face
    1  audio    P(manipulated) from the audio head,   NaN if no soundtrack
    2  lipsync  heuristic desync score,               NaN if not assessable
    3  lipsync_available  1.0 / 0.0

NaN is deliberate: `build_fusion.py` fits a median imputer on these columns, so
an unmeasurable branch is filled with the training median instead of a
fabricated 0.5. Writing 0.5 here would teach the model that "unmeasured" means
"borderline", which it does not.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Run from anywhere: put the repo root on the path (so `ml.*` resolves) and
# backend/ (so `app.*` resolves, sharing one feature definition with serving).
_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT), str(_ROOT / "backend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import joblib
import numpy as np
import torch

from app.inference.signals.audio import analyse_audio
from app.inference.signals.lipsync import analyse_lipsync
from app.inference.signals.scan import scan_video
from app.ml.features import audio_feature_vector, load_visual_backbone, visual_embedding
from ml.dataset import scan_dataset

FEATURE_NAMES = ["visual", "audio", "lipsync", "lipsync_available"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--weights", default="backend/weights")
    ap.add_argument("--out", default="backend/weights/fusion_features.npz")
    ap.add_argument("--limit", type=int, default=600)
    args = ap.parse_args()

    w = Path(args.weights)
    visual_head = joblib.load(w / "visual_head.joblib")
    audio_head = joblib.load(w / "audio_head.joblib")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, transform = load_visual_backbone(device)

    X: list[list[float]] = []
    y: list[int] = []
    samples = scan_dataset(args.data, args.limit)
    for i, s in enumerate(samples, 1):
        try:
            scan = scan_video(s.path, window_count=3, window_length=24)

            emb = visual_embedding(scan, model, transform, device)
            visual = float("nan") if emb is None else float(visual_head.predict_proba(emb)[0, 1])

            audio = analyse_audio(s.path)
            # The raw decode, not the peak-normalised copy: the audio head's
            # MFCC/log-mel/RMS inputs move with amplitude, and serving feeds
            # it the raw waveform too.
            waveform = audio.samples_raw if audio.samples_raw is not None else audio.samples
            if audio.available and waveform is not None:
                vec = audio_feature_vector(waveform, audio.sample_rate).reshape(1, -1)
                a = float(audio_head.predict_proba(vec)[0, 1])
            else:
                a = float("nan")

            ls = analyse_lipsync(scan, audio)
            lip = float(ls.score) if ls.available else float("nan")

            if not any(np.isfinite(v) for v in (visual, a, lip)):
                print("skip", s.path.name, "no branch measurable")
                continue

            X.append([visual, a, lip, float(ls.available)])
            y.append(s.overall)
            if i % 25 == 0:
                print(f"fusion {i}/{len(samples)}")
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the run
            print("skip", s.path.name, exc)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez(out, X=np.asarray(X, dtype=np.float64), y=np.asarray(y, dtype=np.int64))
    out.with_suffix(".json").write_text(
        json.dumps({"features": FEATURE_NAMES, "n": len(y), "seed": 42}, indent=2),
        encoding="utf-8",
    )
    print("saved", out, "samples", len(y))


if __name__ == "__main__":
    main()
