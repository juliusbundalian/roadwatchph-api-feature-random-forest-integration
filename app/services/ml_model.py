"""Validated bootstrap classifier loading and inference."""

from __future__ import annotations

import logging
import math
import os
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import joblib
import pandas as pd
from sklearn.pipeline import Pipeline

from app.domain import (
    RoadSurface,
    SeverityLevel,
    legacy_severity,
    severity_for_depth,
)
from ml.train_bootstrap import (
    FEATURE_NAMES,
    SEVERITY_ORDINAL,
    validate_artifact,
)


logger = logging.getLogger(__name__)
UNAVAILABLE_ERROR = "validated repair model is unavailable"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL_PATH = (
    PROJECT_ROOT / "ml" / "models" / "repair_method_bootstrap_v1.joblib"
)


def _configured_model_path() -> Path:
    explicit = os.getenv("REPAIR_MODEL_PATH")
    if explicit:
        return Path(explicit).expanduser()
    model_dir = os.getenv("MODEL_DIR")
    if model_dir:
        return Path(model_dir).expanduser() / "repair_method_bootstrap_v1.joblib"
    return DEFAULT_MODEL_PATH


class PotholeMLService:
    def __init__(self, model_path: Path | str | None = None):
        self.model_path = Path(model_path) if model_path is not None else _configured_model_path()
        self.clf: Pipeline | None = None
        self.metadata: dict[str, object] | None = None
        try:
            self.load_model()
        except RuntimeError:
            logger.warning("No validated repair classifier available at %s", self.model_path)

    def load_model(self) -> None:
        """Load a trusted artifact or raise the stable error.

        ``joblib`` artifacts are pickle-based and can execute code while loading.
        ``model_path`` must therefore come only from deployment-controlled config,
        never request data or an upload. The path is checked before deserialization;
        the artifact contract is validated immediately afterward.
        """
        artifact_fd: int | None = None
        try:
            nofollow = getattr(os, "O_NOFOLLOW", None)
            if nofollow is None:
                raise RuntimeError("O_NOFOLLOW is required for safe artifact loading")
            flags = (
                os.O_RDONLY
                | os.O_NONBLOCK
                | nofollow
                | getattr(os, "O_CLOEXEC", 0)
            )
            artifact_fd = os.open(self.model_path, flags)
            file_status = os.fstat(artifact_fd)
            if (
                not stat.S_ISREG(file_status.st_mode)
                or file_status.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            ):
                raise ValueError("artifact path is not a trusted regular file")
            with os.fdopen(artifact_fd, "rb") as artifact_file:
                artifact_fd = None
                artifact = joblib.load(artifact_file)
            if not validate_artifact(artifact):
                raise ValueError("incompatible repair classifier artifact")
            metadata = artifact["metadata"]
        except Exception as exc:
            self.clf = None
            self.metadata = None
            logger.error("Repair classifier validation failed: %s", exc)
            raise RuntimeError(UNAVAILABLE_ERROR) from exc
        finally:
            if artifact_fd is not None:
                os.close(artifact_fd)

        self.clf = artifact["model"]
        self.metadata = dict(metadata)
        logger.info(
            "Loaded repair classifier %s trained from %s",
            metadata["model_version"], metadata["training_source"],
        )

    def get_severity_class(self, depth_cm: float) -> str:
        return legacy_severity(severity_for_depth(depth_cm))

    @staticmethod
    def _validated_features(features: Mapping[str, Any]) -> dict[str, object]:
        if not isinstance(features, Mapping) or set(features) != set(FEATURE_NAMES):
            raise ValueError(f"features must contain exactly: {', '.join(FEATURE_NAMES)}")
        try:
            surface = RoadSurface(features["road_surface"])
            severity = SeverityLevel(features["severity_level"])
        except (TypeError, ValueError) as exc:
            raise ValueError("road_surface and severity_level must be recognized values") from exc
        if surface is RoadSurface.UNKNOWN:
            raise ValueError("road_surface must be asphalt or concrete")

        numeric: dict[str, float] = {}
        for name in ("area_cm2", "diameter_cm", "depth_cm"):
            value = features[name]
            if isinstance(value, bool):
                raise ValueError(f"{name} must be a positive finite number")
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{name} must be a positive finite number") from exc
            if not math.isfinite(number) or number <= 0:
                raise ValueError(f"{name} must be a positive finite number")
            numeric[name] = number
        if severity_for_depth(numeric["depth_cm"]) is not severity:
            raise ValueError("severity_level does not match depth_cm")

        return {
            "road_surface": surface.value,
            "area_cm2": numeric["area_cm2"],
            "diameter_cm": numeric["diameter_cm"],
            "depth_cm": numeric["depth_cm"],
            "severity_level": SEVERITY_ORDINAL[severity],
        }

    def rank_methods(self, features: Mapping[str, Any]) -> dict[str, float]:
        """Return deterministic class probabilities for validated features."""
        if self.clf is None:
            raise RuntimeError(UNAVAILABLE_ERROR)
        row = self._validated_features(features)
        frame = pd.DataFrame([row], columns=list(FEATURE_NAMES))
        probabilities = self.clf.predict_proba(frame)[0]
        classifier = self.clf.named_steps["classifier"]
        scores = {
            str(label): float(probability)
            for label, probability in zip(classifier.classes_, probabilities, strict=True)
        }
        return dict(sorted(scores.items()))

    def predict(self, depth_cm: float, diameter_cm: float, area_cm2: float):
        """Retain the legacy prediction API until Task 6 replaces its callers."""
        if depth_cm < 3.0:
            method, base_labor = "scaling", 500.0
        elif depth_cm < 7.0:
            method, base_labor = "cold_mix", 1200.0
        elif depth_cm < 11.0:
            method, base_labor = "hot_mix", 2500.0
        else:
            method, base_labor = "blocking", 4000.0
        cost = base_labor + (depth_cm * 50) + (area_cm2 * 0.1)
        return method, round(cost, 2), 0.95


ml_service = PotholeMLService()
