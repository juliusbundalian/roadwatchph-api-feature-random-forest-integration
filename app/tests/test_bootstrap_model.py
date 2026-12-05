import math
import os
import stat
from importlib.metadata import version

import joblib
import numpy as np
import pytest
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.pipeline import Pipeline

from app.services.ml_model import PotholeMLService
from ml.train_bootstrap import (
    FEATURE_NAMES,
    MODEL_VERSION,
    TRAINING_SOURCE,
    build_rows,
    train_artifact,
)


def test_bootstrap_rows_are_deterministic_and_rule_labeled():
    first = build_rows()
    second = build_rows()

    assert first.equals(second)
    assert len(first) == 160
    assert list(first.columns) == [*FEATURE_NAMES, "repair_method"]
    assert set(first["road_surface"]) == {"asphalt", "concrete"}
    assert set(first["depth_cm"]) == {1.5, 4.0, 6.5, 9.0, 12.0}
    assert set(first["area_cm2"]) == {100.0, 500.0, 1500.0, 3500.0}
    assert set(first["diameter_cm"]) == {12.0, 30.0, 55.0, 80.0}
    assert "labor_cost" not in first.columns

    concrete_high = first[
        (first["road_surface"] == "concrete") & (first["depth_cm"] == 9.0)
    ]
    # Severity is ordinal-encoded so the exact plan pipeline can pass all
    # non-surface columns through to the Random Forest as numeric features.
    assert set(concrete_high["severity_level"]) == {2}
    assert set(concrete_high["repair_method"]) == {"pavement_reblocking"}


def test_artifact_declares_bootstrap_provenance_and_exact_pipeline(tmp_path):
    output = tmp_path / "repair.joblib"
    metadata = train_artifact(output)
    artifact = joblib.load(output)

    assert artifact["metadata"] == metadata
    assert metadata["training_source"] == TRAINING_SOURCE == "dpwh_rules_bootstrap"
    assert metadata["feature_names"] == list(FEATURE_NAMES) == [
        "road_surface",
        "area_cm2",
        "diameter_cm",
        "depth_cm",
        "severity_level",
    ]
    assert metadata["model_version"] == MODEL_VERSION == "repair-method-bootstrap-v1"
    assert metadata["rule_version"] == "dpwh-bootstrap-rules-v1"
    assert metadata["row_count"] == 160
    assert metadata["source_rows_sha256"] == (
        "70a4f81cce4eb37ac7bd00aec6586b4c2697b9bf3481083057e6fd364a66d254"
    )
    assert metadata["library_versions"] == {
        package: version(package)
        for package in ("scikit-learn", "pandas", "numpy", "joblib")
    }

    pipeline = artifact["model"]
    assert isinstance(pipeline, Pipeline)
    assert isinstance(pipeline.named_steps["features"], ColumnTransformer)
    classifier = pipeline.named_steps["classifier"]
    assert isinstance(classifier, RandomForestClassifier)
    assert classifier.n_estimators == 200
    assert classifier.random_state == 42
    assert classifier.min_samples_leaf == 2
    assert classifier.n_jobs == 1
    assert not hasattr(classifier, "coef_")


def test_failed_dump_preserves_existing_artifact_and_cleans_temp_files(
    tmp_path, monkeypatch
):
    output = tmp_path / "repair.joblib"
    output.write_bytes(b"known-good")

    def fail_dump(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("ml.train_bootstrap.joblib.dump", fail_dump)

    with pytest.raises(OSError, match="disk full"):
        train_artifact(output)

    assert output.read_bytes() == b"known-good"
    assert list(tmp_path.glob(f".{output.name}.*.tmp")) == []


def test_failed_staged_validation_preserves_existing_artifact_and_cleans_temp_files(
    tmp_path, monkeypatch
):
    output = tmp_path / "repair.joblib"
    output.write_bytes(b"known-good")
    monkeypatch.setattr("ml.train_bootstrap.validate_artifact", lambda artifact: False)

    with pytest.raises(RuntimeError, match="generated repair artifact failed validation"):
        train_artifact(output)

    assert output.read_bytes() == b"known-good"
    assert list(tmp_path.glob(f".{output.name}.*.tmp")) == []


def test_training_is_reproducible(tmp_path):
    first_path = tmp_path / "first.joblib"
    second_path = tmp_path / "second.joblib"
    first_metadata = train_artifact(first_path)
    second_metadata = train_artifact(second_path)

    assert first_metadata == second_metadata
    first = joblib.load(first_path)["model"]
    second = joblib.load(second_path)["model"]
    features = build_rows().loc[:, list(FEATURE_NAMES)]
    assert (first.predict_proba(features) == second.predict_proba(features)).all()


def test_published_artifact_has_explicit_safe_mode_and_loads(tmp_path):
    output = tmp_path / "repair.joblib"
    train_artifact(output)

    assert stat.S_IMODE(output.stat().st_mode) == 0o644
    assert PotholeMLService(model_path=output).clf is not None


def test_service_loads_valid_artifact_and_ranks_classes_deterministically(tmp_path):
    output = tmp_path / "repair.joblib"
    train_artifact(output)
    service = PotholeMLService(model_path=output)

    scores = service.rank_methods(
        {
            "road_surface": "concrete",
            "area_cm2": 1500.0,
            "diameter_cm": 55.0,
            "depth_cm": 9.0,
            "severity_level": "high",
        }
    )

    assert list(scores) == sorted(scores)
    assert math.isclose(sum(scores.values()), 1.0)
    assert set(scores).issubset(
        {
            "cold_mix_patching",
            "hot_mix_patching",
            "pavement_reblocking",
            "scaling_repair",
        }
    )
    assert all(0.0 <= probability <= 1.0 for probability in scores.values())


@pytest.mark.parametrize(
    "features",
    [
        {},
        {
            "road_surface": "unknown",
            "area_cm2": 100.0,
            "diameter_cm": 12.0,
            "depth_cm": 1.5,
            "severity_level": "low",
        },
        {
            "road_surface": "asphalt",
            "area_cm2": float("nan"),
            "diameter_cm": 12.0,
            "depth_cm": 1.5,
            "severity_level": "low",
        },
        {
            "road_surface": "asphalt",
            "area_cm2": 100.0,
            "diameter_cm": 12.0,
            "depth_cm": -1.0,
            "severity_level": "low",
        },
        {
            "road_surface": "asphalt",
            "area_cm2": 100.0,
            "diameter_cm": 12.0,
            "depth_cm": 9.0,
            "severity_level": "low",
        },
    ],
)
def test_rank_methods_rejects_unsafe_features(tmp_path, features):
    output = tmp_path / "repair.joblib"
    train_artifact(output)
    service = PotholeMLService(model_path=output)

    with pytest.raises(ValueError):
        service.rank_methods(features)


def _tamper_fitted_categories(artifact):
    encoder = artifact["model"].named_steps["features"].named_transformers_["surface"]
    encoder.categories_[0] = np.array(["asphalt", "gravel"], dtype=object)


def _tamper_fitted_transformer(artifact):
    preprocessor = artifact["model"].named_steps["features"]
    preprocessor.transformers_[0] = ("surface", "drop", ["road_surface"])


def _tamper_classifier_feature_count(artifact):
    artifact["model"].named_steps["classifier"].n_features_in_ = 99


@pytest.mark.parametrize(
    "mutate",
    [
        lambda artifact: artifact["metadata"].update(model_version="wrong"),
        lambda artifact: artifact["metadata"].update(feature_names=["depth_cm"]),
        lambda artifact: artifact["metadata"].update(rule_version="wrong"),
        lambda artifact: artifact["metadata"].update(source_rows_sha256="0" * 64),
        lambda artifact: artifact["metadata"]["library_versions"].update(
            {"scikit-learn": "0.0"}
        ),
        lambda artifact: setattr(artifact["model"].named_steps["features"], "remainder", "drop"),
        _tamper_fitted_categories,
        _tamper_fitted_transformer,
        _tamper_classifier_feature_count,
        lambda artifact: artifact.update(model=object()),
    ],
)
def test_service_rejects_incompatible_artifacts(tmp_path, mutate):
    output = tmp_path / "repair.joblib"
    train_artifact(output)
    artifact = joblib.load(output)
    mutate(artifact)
    joblib.dump(artifact, output)

    service = PotholeMLService(model_path=output)

    with pytest.raises(RuntimeError, match="^validated repair model is unavailable$"):
        service.rank_methods(
            {
                "road_surface": "asphalt",
                "area_cm2": 100.0,
                "diameter_cm": 12.0,
                "depth_cm": 1.5,
                "severity_level": "low",
            }
        )


def test_service_without_artifact_raises_exact_unavailable_error(tmp_path):
    service = PotholeMLService(model_path=tmp_path / "missing.joblib")

    with pytest.raises(RuntimeError, match="^validated repair model is unavailable$"):
        service.rank_methods(
            {
                "road_surface": "asphalt",
                "area_cm2": 100.0,
                "diameter_cm": 12.0,
                "depth_cm": 1.5,
                "severity_level": "low",
            }
        )


def test_service_rejects_symlink_before_joblib_deserialization(tmp_path, monkeypatch):
    target = tmp_path / "target.joblib"
    target.write_bytes(b"not a trusted artifact")
    link = tmp_path / "repair.joblib"
    link.symlink_to(target)
    called = False

    def unsafe_load(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("joblib.load must not be called")

    monkeypatch.setattr("app.services.ml_model.joblib.load", unsafe_load)
    service = PotholeMLService(model_path=link)

    with pytest.raises(RuntimeError, match="^validated repair model is unavailable$"):
        service.rank_methods(
            {
                "road_surface": "asphalt",
                "area_cm2": 100.0,
                "diameter_cm": 12.0,
                "depth_cm": 1.5,
                "severity_level": "low",
            }
        )
    assert called is False


def test_service_rejects_group_writable_artifact_before_deserialization(
    tmp_path, monkeypatch
):
    output = tmp_path / "repair.joblib"
    output.write_bytes(b"not a trusted artifact")
    output.chmod(0o660)
    called = False

    def unsafe_load(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("joblib.load must not be called")

    monkeypatch.setattr("app.services.ml_model.joblib.load", unsafe_load)
    service = PotholeMLService(model_path=output)

    with pytest.raises(RuntimeError, match="^validated repair model is unavailable$"):
        service.rank_methods(
            {
                "road_surface": "asphalt",
                "area_cm2": 100.0,
                "diameter_cm": 12.0,
                "depth_cm": 1.5,
                "severity_level": "low",
            }
        )
    assert called is False


def test_service_rejects_fifo_promptly_before_deserialization(tmp_path, monkeypatch):
    fifo = tmp_path / "repair.joblib"
    os.mkfifo(fifo)
    original_open = os.open
    called = False
    observed_flags = 0

    def require_nonblocking_open(path, flags, *args, **kwargs):
        nonlocal observed_flags
        observed_flags = flags
        assert flags & os.O_NONBLOCK
        return original_open(path, flags, *args, **kwargs)

    def unsafe_load(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("joblib.load must not be called")

    monkeypatch.setattr("app.services.ml_model.os.open", require_nonblocking_open)
    monkeypatch.setattr("app.services.ml_model.joblib.load", unsafe_load)
    service = PotholeMLService(model_path=fifo)

    with pytest.raises(RuntimeError, match="^validated repair model is unavailable$"):
        service.rank_methods(
            {
                "road_surface": "asphalt",
                "area_cm2": 100.0,
                "diameter_cm": 12.0,
                "depth_cm": 1.5,
                "severity_level": "low",
            }
        )
    assert observed_flags & os.O_NONBLOCK
    assert called is False


def test_service_fails_closed_when_nofollow_is_unavailable(tmp_path, monkeypatch):
    output = tmp_path / "repair.joblib"
    output.write_bytes(b"must not be deserialized")
    output.chmod(0o644)
    called = False

    def unsafe_load(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("joblib.load must not be called")

    monkeypatch.delattr("app.services.ml_model.os.O_NOFOLLOW")
    monkeypatch.setattr("app.services.ml_model.joblib.load", unsafe_load)
    service = PotholeMLService(model_path=output)

    with pytest.raises(RuntimeError, match="^validated repair model is unavailable$"):
        service.rank_methods(
            {
                "road_surface": "asphalt",
                "area_cm2": 100.0,
                "diameter_cm": 12.0,
                "depth_cm": 1.5,
                "severity_level": "low",
            }
        )
    assert called is False
