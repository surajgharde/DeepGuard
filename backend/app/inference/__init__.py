"""Pipeline selection. The rest of the app depends only on `get_pipeline()`."""

from __future__ import annotations

import logging
from functools import lru_cache

from app.config import settings
from app.inference.base import (
    STAGES,
    InferencePipeline,
    ModalityResult,
    ProgressCallback,
    ResultDict,
)
from app.inference.mock import MockPipeline

__all__ = [
    "STAGES",
    "InferencePipeline",
    "ModalityResult",
    "ProgressCallback",
    "ResultDict",
    "get_pipeline",
]

logger = logging.getLogger(__name__)


@lru_cache
def get_pipeline() -> InferencePipeline:
    """Build (once) the pipeline named by DEEPGUARD_PIPELINE.

    ``heuristic`` (the default) measures the uploaded file. ``mock`` returns
    randomly generated scores and is only useful for exercising the UI --
    it never looks at the video.
    """
    choice = settings.pipeline.lower()
    if choice in {"learned", "real"}:
        from app.inference.learned import LearnedPipeline

        pipeline = LearnedPipeline()
        if pipeline.is_loaded:
            logger.info("inference pipeline: learned (weights from %s)", pipeline.weights_dir)
            return pipeline
        # Without weights every job would raise at analyse time and the user
        # would see a stack trace per upload. Serve the heuristic baseline
        # instead and say loudly, once, why.
        logger.error(
            "DEEPGUARD_PIPELINE=%s but the trained heads are missing from %s (%s). "
            "Falling back to the heuristic baseline -- results will NOT come from the "
            "trained models. Restore visual_head.joblib, audio_head.joblib and "
            "fusion_head.joblib, then restart.",
            choice,
            pipeline.weights_dir,
            ", ".join(pipeline.meta.get("weights_missing", [])) or "unknown",
        )
    elif choice == "mock":
        logger.warning("inference pipeline: mock -- scores are random and ignore the video")
        return MockPipeline()
    elif choice != "heuristic":
        logger.warning("unknown DEEPGUARD_PIPELINE=%r; falling back to heuristic", choice)

    from app.inference.heuristic import HeuristicPipeline  # lazy: pulls in OpenCV

    if choice == "heuristic":
        logger.warning(
            "inference pipeline: heuristic -- hand-set forensic thresholds, not the "
            "trained models. Set DEEPGUARD_PIPELINE=learned in backend/.env to use "
            "the trained heads in backend/weights/."
        )
    return HeuristicPipeline()
