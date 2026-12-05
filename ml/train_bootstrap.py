"""Build the reproducible DPWH-rule bootstrap repair classifier."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from importlib.metadata import version
from pathlib import Path
from typing import Sequence

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

from app.domain import RepairMethod, RoadSurface, SeverityLevel, severity_for_depth
from app.services.repair_rules import evaluate_rules


FEATURE_NAMES = (
    "road_surface", "area_cm2", "diameter_cm", "depth_cm", "severity_level"
)
MODEL_VERSION = "repair-method-bootstrap-v1"
TRAINING_SOURCE = "dpwh_rules_bootstrap"
SURFACES = (RoadSurface.ASPHALT, RoadSurface.CONCRETE)
DEPTHS_CM = (1.5, 4.0, 6.5, 9.0, 12.0)
AREAS_CM2 = (100.0, 500.0, 1500.0, 3500.0)
DIAMETERS_CM = (12.0, 30.0, 55.0, 80.0)
SEVERITY_ORDINAL = {
    SeverityLevel.LOW: 0,
    SeverityLevel.MEDIUM: 1,
    SeverityLevel.HIGH: 2,
}
EXPECTED_OUTPUT_FEATURES = (
    "surface__road_surface_asphalt",
    "surface__road_surface_concrete",
    "remainder__area_cm2",
    "remainder__diameter_cm",
    "remainder__depth_cm",
    "remainder__severity_level",
)
VERSIONED_PACKAGES = ("scikit-learn", "pandas", "numpy", "joblib")


def build_rows() -> pd.DataFrame:
    """Return the complete, stable bootstrap matrix in canonical row order."""
    rows: list[dict[str, object]] = []
    for surface in SURFACES:
        for depth_cm in DEPTHS_CM:
            severity = severity_for_depth(depth_cm)
            preferred = evaluate_rules(surface, severity).preferred.value
            for area_cm2 in AREAS_CM2:
                for diameter_cm in DIAMETERS_CM:
                    rows.append({
                        "road_surface": surface.value,
                        "area_cm2": area_cm2,
                        "diameter_cm": diameter_cm,
                        "depth_cm": depth_cm,
                        "severity_level": SEVERITY_ORDINAL[severity],
                        "repair_method": preferred,
                    })
    return pd.DataFrame(rows, columns=[*FEATURE_NAMES, "repair_method"])


def source_rows_sha256(rows: pd.DataFrame | None = None) -> str:
    """Hash a version-independent JSON representation of the source rows."""
    source = build_rows() if rows is None else rows
    payload = json.dumps(
        source.to_dict(orient="records"),
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def library_versions() -> dict[str, str]:
    """Return the exact runtime versions required to load this artifact."""
    return {package: version(package) for package in VERSIONED_PACKAGES}


def expected_metadata(rows: pd.DataFrame | None = None) -> dict[str, object]:
    source = build_rows() if rows is None else rows
    return {
        "training_source": TRAINING_SOURCE,
        "feature_names": list(FEATURE_NAMES),
        "model_version": MODEL_VERSION,
        "rule_version": evaluate_rules(
            RoadSurface.ASPHALT, SeverityLevel.LOW
        ).version,
        "row_count": len(source),
        "source_rows_sha256": source_rows_sha256(source),
        "library_versions": library_versions(),
    }


def _valid_fitted_pipeline(model: object) -> bool:
    """Validate both configured and fitted public scikit-learn state."""
    if not isinstance(model, Pipeline) or list(model.named_steps) != [
        "features", "classifier"
    ]:
        return False
    preprocessor = model.named_steps["features"]
    classifier = model.named_steps["classifier"]
    if not isinstance(preprocessor, ColumnTransformer):
        return False
    if not isinstance(classifier, RandomForestClassifier):
        return False

    configured = preprocessor.transformers
    if preprocessor.remainder != "passthrough" or len(configured) != 1:
        return False
    name, configured_encoder, columns = configured[0]
    if (
        name != "surface"
        or not isinstance(configured_encoder, OneHotEncoder)
        or configured_encoder.handle_unknown != "ignore"
        or list(columns) != ["road_surface"]
    ):
        return False

    fitted = getattr(preprocessor, "transformers_", ())
    if len(fitted) != 2:
        return False
    fitted_name, fitted_encoder, fitted_columns = fitted[0]
    remainder_name, _, remainder_columns = fitted[1]
    if (
        fitted_name != "surface"
        or not isinstance(fitted_encoder, OneHotEncoder)
        or fitted_encoder.handle_unknown != "ignore"
        or list(fitted_columns) != ["road_surface"]
        or remainder_name != "remainder"
        or list(remainder_columns) != list(FEATURE_NAMES[1:])
    ):
        return False
    if preprocessor.named_transformers_.get("surface") is not fitted_encoder:
        return False
    if [category.tolist() for category in getattr(fitted_encoder, "categories_", ())] != [
        [RoadSurface.ASPHALT.value, RoadSurface.CONCRETE.value]
    ]:
        return False
    if (
        list(getattr(fitted_encoder, "feature_names_in_", ())) != ["road_surface"]
        or getattr(fitted_encoder, "n_features_in_", None) != 1
    ):
        return False

    if (
        list(getattr(model, "feature_names_in_", ())) != list(FEATURE_NAMES)
        or getattr(model, "n_features_in_", None) != len(FEATURE_NAMES)
        or list(getattr(preprocessor, "feature_names_in_", ())) != list(FEATURE_NAMES)
        or getattr(preprocessor, "n_features_in_", None) != len(FEATURE_NAMES)
        or list(preprocessor.get_feature_names_out()) != list(EXPECTED_OUTPUT_FEATURES)
    ):
        return False
    if preprocessor.output_indices_ != {
        "surface": slice(0, 2),
        "remainder": slice(2, 6),
    }:
        return False

    if (
        classifier.n_estimators != 200
        or classifier.random_state != 42
        or classifier.min_samples_leaf != 2
        or classifier.n_jobs != 1
        or getattr(classifier, "n_features_in_", None) != len(EXPECTED_OUTPUT_FEATURES)
        or len(getattr(classifier, "estimators_", ())) != 200
        or any(
            getattr(tree, "n_features_in_", None) != len(EXPECTED_OUTPUT_FEATURES)
            for tree in classifier.estimators_
        )
    ):
        return False
    expected_classes = sorted(method.value for method in RepairMethod)
    if sorted(str(value) for value in getattr(classifier, "classes_", ())) != expected_classes:
        return False

    sample = build_rows().loc[:0, list(FEATURE_NAMES)]
    probabilities = model.predict_proba(sample)
    return (
        probabilities.shape == (1, len(expected_classes))
        and bool(np.isfinite(probabilities).all())
        and bool(np.isclose(probabilities.sum(axis=1), 1.0).all())
    )


def validate_artifact(artifact: object) -> bool:
    """Return whether an already-deserialized artifact matches this deployment."""
    try:
        return (
            isinstance(artifact, dict)
            and set(artifact) == {"model", "metadata"}
            and artifact["metadata"] == expected_metadata()
            and _valid_fitted_pipeline(artifact["model"])
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def train_artifact(output: Path | str) -> dict[str, object]:
    """Train and persist the classifier, returning its provenance metadata."""
    rows = build_rows()
    preprocessor = ColumnTransformer(
        [("surface", OneHotEncoder(handle_unknown="ignore"), ["road_surface"])],
        remainder="passthrough",
    )
    pipeline = Pipeline([
        ("features", preprocessor),
        ("classifier", RandomForestClassifier(
            n_estimators=200, random_state=42, min_samples_leaf=2, n_jobs=1
        )),
    ])
    pipeline.fit(rows.loc[:, list(FEATURE_NAMES)], rows["repair_method"])

    metadata = expected_metadata(rows)
    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.", suffix=".tmp", dir=output_path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        os.fchmod(descriptor, 0o644)
        os.close(descriptor)
        descriptor = -1
        joblib.dump({"model": pipeline, "metadata": metadata}, temporary_path)
        with temporary_path.open("rb") as staged_file:
            os.fsync(staged_file.fileno())
        staged_artifact = joblib.load(temporary_path)
        if not validate_artifact(staged_artifact):
            raise RuntimeError("generated repair artifact failed validation")
        os.replace(temporary_path, output_path)
        directory_fd = os.open(output_path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        temporary_path.unlink(missing_ok=True)
    return metadata


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    metadata = train_artifact(args.output)
    print(f"model_version: {metadata['model_version']}")
    print(f"rule_version: {metadata['rule_version']}")
    print(f"training_source: {metadata['training_source']}")
    print(f"row_count: {metadata['row_count']}")
    print(f"source_rows_sha256: {metadata['source_rows_sha256']}")
    print(f"output: {args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
