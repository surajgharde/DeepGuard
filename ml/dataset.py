from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import random

VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv"}

@dataclass(frozen=True)
class Sample:
    path: Path
    overall: int
    visual: int
    audio: int


def infer_labels(path: Path) -> tuple[int, int, int]:
    s = str(path).lower().replace("_", "-")
    visual_fake = int("fakevideo" in s or "fake-video" in s)
    audio_fake = int("fakeaudio" in s or "fake-audio" in s)
    return int(visual_fake or audio_fake), visual_fake, audio_fake


def scan_dataset(root: str | Path, limit: int | None = None, seed: int = 42) -> list[Sample]:
    root = Path(root)
    paths = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
    samples = [Sample(p, *infer_labels(p)) for p in paths if ("fakevideo" in str(p).lower() or "realvideo" in str(p).lower())]
    random.Random(seed).shuffle(samples)
    return samples[:limit] if limit else samples
