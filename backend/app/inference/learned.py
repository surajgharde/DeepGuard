"""Lightweight learned multimodal pipeline for DeepGuard.

Design goals:
- no paid API or hosted inference service;
- EfficientNet-B0 transfer-learning features for faces;
- MFCC/log-mel style audio statistics + a small sklearn MLP;
- existing landmark-free mouth/speech synchronization score;
- logistic-regression fusion trained on held-out videos.

The pipeline is intentionally lightweight so the project can be trained on a
small, documented subset of FakeAVCeleb using a free Colab/Kaggle GPU.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import torch

from app.inference.base import InferencePipeline, ProgressCallback, ResultDict, Verdict
from app.inference.signals.audio import analyse_audio
from app.inference.signals.lipsync import analyse_lipsync
from app.inference.signals.scan import scan_video, VideoUnreadableError
from app.services.overlay import (
    pick_poster_frame,
    render_artefact_frames,
    render_thumbnail,
    select_overlay_frames,
)


def _measured(visual_score: float, audio_score: float, lipsync) -> str:
    """Comma-separated names of the branches that produced a real number."""
    names = [
        name
        for name, ok in (
            ("visual", np.isfinite(visual_score)),
            ("audio", np.isfinite(audio_score)),
            ("lip-sync", bool(lipsync.available)),
        )
        if ok
    ]
    return ", ".join(names)


def _modality(score: float, label: str, explanation: str, unavailable: str) -> dict[str, object]:
    """Per-branch payload, tolerating an unmeasurable (NaN) score.

    The API schema requires a score in [0, 1], so an unmeasured branch is shown
    as the neutral 0.5 -- but it reaches the fusion model as NaN, and the label
    says plainly that nothing was measured.
    """
    if not np.isfinite(score):
        return {"score": 0.5, "label": "Not assessable", "explanation": unavailable}
    return {"score": round(float(score), 4), "label": label, "explanation": explanation}


_OVERLAY_FRAMES = 6


class LearnedPipeline(InferencePipeline):
    name = "learned"
    version = "learned-1.0.0"

    def __init__(self, weights_dir: Path | None = None, device: str = "auto") -> None:
        self.weights_dir = weights_dir or Path(__file__).resolve().parents[2] / "weights"
        if device == "auto":
            self.device = "cuda" if torch.cuda.is_available() else "cpu"
        else:
            self.device = device
        self.visual_model = None
        self.visual_head = None
        self.audio_head = None
        self.fusion = None
        self.meta: dict[str, Any] = {}
        self._load()

    def _load(self) -> None:
        # metadata.json is optional. The research training run saves the
        # four-input fusion estimator as fusion_head.joblib.
        meta_path = self.weights_dir / "metadata.json"
        visual_path = self.weights_dir / "visual_head.joblib"
        audio_path = self.weights_dir / "audio_head.joblib"
        fusion_path = self.weights_dir / "fusion_head.joblib"
        required = (visual_path, audio_path, fusion_path)
        if not all(path.exists() for path in required):
            missing = [path.name for path in required if not path.exists()]
            self.meta = {"weights_missing": missing}
            return
        if meta_path.exists():
            self.meta = json.loads(meta_path.read_text(encoding="utf-8"))
        from app.ml.features import load_visual_backbone

        self.visual_model = load_visual_backbone(self.device)
        self.visual_head = joblib.load(visual_path)
        self.audio_head = joblib.load(audio_path)
        self.fusion = joblib.load(fusion_path)

    @property
    def is_loaded(self) -> bool:
        return all(x is not None for x in (self.visual_model, self.visual_head, self.audio_head, self.fusion))

    def describe(self) -> dict[str, object]:
        info = super().describe()
        info["note"] = "Learned multimodal pipeline; requires locally trained free-resource weights"
        info["device"] = self.device
        info["weights_dir"] = str(self.weights_dir)
        return info

    def analyze(self, video_path: Path, progress_callback: ProgressCallback, output_dir: Path) -> ResultDict:
        if not self.is_loaded:
            raise RuntimeError(
                f"Learned weights are missing from {self.weights_dir}. Copy visual_head.joblib, "
                "audio_head.joblib, and fusion_head.joblib into backend/weights/. "
                "Then restart the backend, or use DEEPGUARD_PIPELINE=heuristic for the baseline."
            )
        started = time.perf_counter()
        progress_callback("extracting_frames", 0.0, "Extracting frames")
        try:
            scan = scan_video(video_path, window_count=3, window_length=24,
                              on_progress=lambda f: progress_callback("extracting_frames", 2 + 18*f, "Extracting frames"))
        except VideoUnreadableError as exc:
            raise RuntimeError(str(exc)) from exc
        poster = pick_poster_frame(scan.frames)
        thumb = render_thumbnail(output_dir, poster) if poster is not None else None
        progress_callback("extracting_frames", 20.0, "Extracting frames")

        progress_callback("visual_analysis", 20.0, "Visual analysis")
        visual_score, _ = self._visual_score(scan)
        progress_callback("visual_analysis", 36.0, "Visual analysis")

        # The result page has an evidence strip; without these it renders the
        # "no frames were produced" empty state on every learned-pipeline job.
        # These are measured artefact maps, the same ones the heuristic
        # pipeline draws -- they show where the classical signals fire, and are
        # not a saliency map of the EfficientNet head.
        artefact_names = render_artefact_frames(
            output_dir, select_overlay_frames(scan.frames, _OVERLAY_FRAMES), scan.fps
        )
        progress_callback("visual_analysis", 45.0, "Visual analysis")

        progress_callback("audio_analysis", 45.0, "Audio analysis")
        audio = analyse_audio(video_path)
        audio_score = self._audio_score(audio)
        progress_callback("audio_analysis", 65.0, "Audio analysis")

        progress_callback("lipsync_analysis", 65.0, "Lip-sync analysis")
        lipsync = analyse_lipsync(scan, audio)
        progress_callback("lipsync_analysis", 85.0, "Lip-sync analysis")

        # The trained pilot fusion estimator expects four columns in this order:
        # visual fake probability, audio fake probability, lip-sync score,
        # lip-sync availability (1/0).
        #
        # A branch that could not be measured is passed as NaN so the
        # estimator's training-fitted median imputer fills it. Substituting a
        # literal 0.5 instead -- which is what the per-branch display fallback
        # is -- is not neutral: 0.5 sits well above the fitted audio median
        # (0.39) and the audio coefficient is the largest in the model, so a
        # clip with no soundtrack was being pushed toward "fake" by a number
        # nothing had measured. With all three branches unmeasurable the old
        # path reported 80% fake on no evidence at all.
        lip_feature = float(lipsync.score) if lipsync.available else float("nan")
        features = np.array([[
            visual_score,
            audio_score,
            lip_feature,
            float(lipsync.available),
        ]], dtype=np.float64)
        if not np.any(np.isfinite(features[0, :3])):
            raise RuntimeError(
                "No modality could be measured on this file: no face was found in the "
                "sampled frames and the soundtrack could not be decoded. There is "
                "nothing for the fusion model to combine."
            )
        expected_features = getattr(self.fusion, "n_features_in_", None)
        if expected_features is not None and expected_features != features.shape[1]:
            raise RuntimeError(
                f"Fusion model expects {expected_features} features, but inference produced "
                f"{features.shape[1]}. Ensure fusion_head.joblib is the four-feature pilot model."
            )
        fake_probability = float(self.fusion.predict_proba(features)[0, 1])
        verdict: Verdict = "fake" if fake_probability >= 0.5 else "real"
        confidence = max(fake_probability, 1 - fake_probability)
        progress_callback("fusion", 100.0, "Fusion")

        return {
            "verdict": verdict,
            "confidence": round(confidence, 4),
            "modalities": {
                "visual": _modality(
                    visual_score,
                    "Learned visual score",
                    "EfficientNet-B0 transfer-learning classifier over mean-pooled face crops.",
                    "No face was located in the sampled frames, so the visual head was not "
                    "run. This branch did not contribute to the verdict.",
                ),
                "audio": _modality(
                    audio_score,
                    "Learned audio score",
                    "Small MLP over fixed audio spectral/prosodic features.",
                    "The soundtrack could not be decoded, so the audio head was not run. "
                    "This branch did not contribute to the verdict.",
                ),
                "lipsync": {
                    "score": round(float(lipsync.score), 4),
                    "label": lipsync.label,
                    "explanation": lipsync.explanation,
                },
            },
            "gradcam_frames": artefact_names,
            "thumbnail": thumb,
            "frames_analyzed": scan.frames_analyzed,
            "duration_seconds": scan.duration_s,
            "model_version": self.version,
            "processing_time_ms": int((time.perf_counter() - started) * 1000),
            "notes": (
                "Learned multimodal pipeline. Visual and audio branches use locally stored trained heads; "
                "lip-sync uses a hand-set mouth-motion/speech-envelope heuristic. The final decision "
                "uses the locally trained four-input logistic-regression fusion model. "
                f"Branches measured on this file: {_measured(visual_score, audio_score, lipsync) or 'none'}. "
                "Branches that could not be measured were imputed by the fusion model rather than "
                "defaulted to 0.5. The evidence frames show measured classical artefact maps, not a "
                "saliency map of the visual head. This is a pilot model; its evaluation on 80 "
                "held-out videos is not "
                "a guarantee of general performance."
            ),
        }

    @torch.inference_mode()
    def _visual_score(self, scan) -> tuple[float, list[np.ndarray]]:
        """P(manipulated) for the visual branch, or NaN if no face was found.

        The head is a logistic regression fitted on *mean-pooled* EfficientNet
        embeddings -- one vector per video (ml/train_visual.py), which is also
        how the fusion training features were built. Classifying each frame and
        averaging the probabilities instead is a different estimator: the
        logistic is saturating, so per-frame probabilities compress toward the
        middle and the fused score drifts. Pool the embeddings, then classify
        once, exactly as in training.
        """
        from app.ml.features import visual_embedding

        model, transform = self.visual_model
        emb = visual_embedding(scan, model, transform, self.device)
        if emb is None:
            return float("nan"), []
        return float(self.visual_head.predict_proba(emb)[0, 1]), []

    def _audio_score(self, audio) -> float:
        """P(manipulated) for the audio branch, or NaN if there was no track.

        Feeds the *raw* decode rather than the peak-normalised copy: the head
        was fitted on raw ffmpeg output (ml/train_audio.py) and its MFCC,
        log-mel and RMS inputs all move with amplitude, so normalising here
        would hand it a distribution it never saw.
        """
        waveform = audio.samples_raw if audio.samples_raw is not None else audio.samples
        if not audio.available or waveform is None:
            return float("nan")
        from app.ml.features import audio_feature_vector
        vec = audio_feature_vector(waveform, audio.sample_rate).reshape(1, -1)
        return float(self.audio_head.predict_proba(vec)[0, 1])
