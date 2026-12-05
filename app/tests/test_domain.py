import math

import pytest

from app.domain import (
    RepairMethod,
    RoadSurface,
    SeverityLevel,
    SurfaceSource,
    legacy_severity,
    severity_for_depth,
)


def test_severity_boundaries_are_canonical():
    assert severity_for_depth(2.99) is SeverityLevel.LOW
    assert severity_for_depth(3.0) is SeverityLevel.MEDIUM
    assert severity_for_depth(7.99) is SeverityLevel.MEDIUM
    assert severity_for_depth(8.0) is SeverityLevel.HIGH


def test_legacy_severity_mapping_remains_available():
    assert legacy_severity(SeverityLevel.LOW) == "minor"
    assert legacy_severity(SeverityLevel.MEDIUM) == "moderate"
    assert legacy_severity(SeverityLevel.HIGH) == "severe"


def test_canonical_wire_values_are_stable():
    assert RoadSurface.ASPHALT.value == "asphalt"
    assert RoadSurface.CONCRETE.value == "concrete"
    assert RoadSurface.UNKNOWN.value == "unknown"

    assert SurfaceSource.CONFIGURED.value == "configured"
    assert SurfaceSource.OPERATOR_REVIEW.value == "operator_review"
    assert SurfaceSource.VISION_MODEL.value == "vision_model"

    assert SeverityLevel.LOW.value == "low"
    assert SeverityLevel.MEDIUM.value == "medium"
    assert SeverityLevel.HIGH.value == "high"

    assert RepairMethod.HOT_MIX_PATCHING.value == "hot_mix_patching"
    assert RepairMethod.COLD_MIX_PATCHING.value == "cold_mix_patching"
    assert RepairMethod.PAVEMENT_REBLOCKING.value == "pavement_reblocking"
    assert RepairMethod.SCALING_REPAIR.value == "scaling_repair"


@pytest.mark.parametrize("depth_cm", [0.0, -0.01])
def test_severity_rejects_non_positive_depth(depth_cm):
    with pytest.raises(ValueError):
        severity_for_depth(depth_cm)


@pytest.mark.parametrize("depth_cm", [math.nan, math.inf, -math.inf])
def test_severity_rejects_non_finite_depth(depth_cm):
    with pytest.raises(ValueError):
        severity_for_depth(depth_cm)
