from __future__ import annotations
import numpy as np

try:
    import librosa
except ImportError:  # pragma: no cover
    librosa = None


def audio_feature_vector(samples: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
    """Compact, deterministic speech feature vector for the audio head."""
    if librosa is None:
        raise RuntimeError("librosa is required for learned audio features")
    y = samples.astype(np.float32)
    if y.size > sample_rate * 30:
        y = y[: sample_rate * 30]
    if y.size < sample_rate // 2:
        y = np.pad(y, (0, sample_rate // 2 - y.size))
    mfcc = librosa.feature.mfcc(y=y, sr=sample_rate, n_mfcc=20, n_fft=512, hop_length=160)
    delta = librosa.feature.delta(mfcc)
    mel = librosa.feature.melspectrogram(y=y, sr=sample_rate, n_mels=32, n_fft=512, hop_length=160)
    logmel = librosa.power_to_db(mel + 1e-8)
    rms = librosa.feature.rms(y=y, frame_length=512, hop_length=160)
    zcr = librosa.feature.zero_crossing_rate(y, frame_length=512, hop_length=160)
    parts = [mfcc.mean(1), mfcc.std(1), delta.mean(1), delta.std(1), logmel.mean(1), logmel.std(1), rms.mean(1), rms.std(1), zcr.mean(1), zcr.std(1)]
    return np.nan_to_num(np.concatenate(parts).astype(np.float32), nan=0.0, posinf=0.0, neginf=0.0)


def load_visual_backbone(device: str = "cpu"):
    """EfficientNet-B0 with the classifier removed, plus its own transforms.

    One definition shared by inference (`app.inference.learned`) and training
    (`ml/train_visual.py`, `ml/build_fusion_features.py`) so the two cannot
    drift apart.
    """
    import torch.nn as nn
    from torchvision.models import EfficientNet_B0_Weights, efficientnet_b0

    weights = EfficientNet_B0_Weights.DEFAULT
    model = efficientnet_b0(weights=weights)
    model.classifier = nn.Identity()
    model.eval().to(device)
    return model, weights.transforms()


def visual_embedding(scan, model, transform, device: str = "cpu", max_faces: int = 12):
    """Mean-pooled EfficientNet-B0 embedding over the face crops in ``scan``.

    Returns a (1, 1280) array, or ``None`` when no face crop could be taken.

    Mean-pooling the *embeddings* and classifying once -- rather than
    classifying each frame and averaging the probabilities -- is what the
    visual head was fitted on. The two are not interchangeable: the logistic
    saturates, so averaging probabilities compresses the score toward 0.5.

    ``scan`` comes from :func:`app.inference.signals.scan.scan_video`, so
    training sees the same downscaling, cascades and face boxes as inference.
    """
    import cv2
    import torch
    from PIL import Image

    frames = [f for f in scan.frames if f.has_face][:max_faces]
    batch = []
    for frame in frames:
        x, y, w, h = frame.face_box
        crop = frame.bgr[max(0, y) : y + h, max(0, x) : x + w]
        if crop.size == 0:
            continue
        rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        batch.append(transform(Image.fromarray(rgb)))
    if not batch:
        return None
    with torch.inference_mode():
        stacked = torch.stack(batch).to(device)
        return model(stacked).detach().cpu().numpy().mean(axis=0, keepdims=True)
