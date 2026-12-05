import math
from enum import Enum


# Generous physical/data-safety limits: 1,000 m² affected area, a 20 m
# diameter, and 5 m depth. Real road defects remain far below these bounds.
MAX_AREA_CM2 = 10_000_000.0
MAX_DIAMETER_CM = 2_000.0
MAX_DEPTH_CM = 500.0


def validate_pothole_measurements(
    area_cm2: float, diameter_cm: float, depth_cm: float
) -> None:
    for name, value, maximum in (
        ("area_cm2", area_cm2, MAX_AREA_CM2),
        ("diameter_cm", diameter_cm, MAX_DIAMETER_CM),
        ("depth_cm", depth_cm, MAX_DEPTH_CM),
    ):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{name} must be a positive finite number")
        if value <= 0:
            raise ValueError(f"{name} must be greater than zero")
        if value > maximum:
            raise ValueError(f"{name} must be at most {maximum:g}")


def validate_material_measurements(area_cm2: float, depth_cm: float) -> None:
    validate_pothole_measurements(area_cm2, 1.0, depth_cm)


class RoadSurface(str, Enum):
    ASPHALT = "asphalt"
    CONCRETE = "concrete"
    UNKNOWN = "unknown"


class SurfaceSource(str, Enum):
    CONFIGURED = "configured"
    OPERATOR_REVIEW = "operator_review"
    VISION_MODEL = "vision_model"


class SeverityLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class RepairMethod(str, Enum):
    HOT_MIX_PATCHING = "hot_mix_patching"
    COLD_MIX_PATCHING = "cold_mix_patching"
    PAVEMENT_REBLOCKING = "pavement_reblocking"
    SCALING_REPAIR = "scaling_repair"


def severity_for_depth(depth_cm: float) -> SeverityLevel:
    if not math.isfinite(depth_cm) or depth_cm <= 0:
        raise ValueError("depth_cm must be finite and greater than zero")
    if depth_cm < 3.0:
        return SeverityLevel.LOW
    if depth_cm < 8.0:
        return SeverityLevel.MEDIUM
    return SeverityLevel.HIGH


def legacy_severity(severity: SeverityLevel) -> str:
    return {
        SeverityLevel.LOW: "minor",
        SeverityLevel.MEDIUM: "moderate",
        SeverityLevel.HIGH: "severe",
    }[severity]
