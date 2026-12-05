from datetime import datetime, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import Boolean, DateTime, Float, Integer, String, UniqueConstraint

from app import models
from app import schemas
from app.schemas import DetectedPotholeResponse


DETECTION_PROVENANCE_COLUMNS = {
    "client_event_id": (String, True),
    "scene_id": (String, True),
    "antenna_lat": (Float, True),
    "antenna_lng": (Float, True),
    "gps_fix_age_ms": (Integer, True),
    "gps_quality": (String, True),
    "satellite_count": (Integer, True),
    "hdop": (Float, True),
    "heading_deg": (Float, True),
    "pothole_offset_east_m": (Float, True),
    "pothole_offset_north_m": (Float, True),
    "coordinates_corrected": (Boolean, True),
    "surface_type": (String, True),
    "surface_source": (String, True),
    "evidence_sha256": (String, True),
}

DETECTION_STATUS_DEFAULTS = {
    "ingestion_status": "received",
    "measurement_status": "pending",
    "recommendation_status": "pending",
    "repair_status": "unrepaired",
}

MEASUREMENT_COLUMNS = {
    "severity_level": String,
    "edge_severity_level": String,
    "max_depth_cm": Float,
    "measurement_confidence": Float,
    "calibration_version": String,
    "depth_model_version": String,
    "measurement_method": String,
}


def test_detected_pothole_has_nullable_event_and_provenance_columns():
    table = models.DetectedPothole.__table__

    for name, (expected_type, expected_nullable) in DETECTION_PROVENANCE_COLUMNS.items():
        column = table.c[name]
        assert isinstance(column.type, expected_type), name
        assert column.nullable is expected_nullable, name


def test_detected_at_is_timezone_aware():
    assert models.DetectedPothole.__table__.c.detected_at.type.timezone is True


def test_detection_claim_has_token_and_timezone_aware_lease_timestamp():
    table = models.DetectedPothole.__table__
    assert isinstance(table.c.ingestion_claim_token.type, String)
    assert table.c.ingestion_claim_token.nullable is True
    assert table.c.ingestion_claimed_at.type.timezone is True
    assert table.c.ingestion_claimed_at.nullable is True


def test_detection_has_nullable_sha256_ingestion_fingerprint_column():
    column = models.DetectedPothole.__table__.c.ingestion_fingerprint

    assert isinstance(column.type, String)
    assert column.type.length == 64
    assert column.nullable is True


def test_detected_pothole_lifecycle_statuses_are_required_with_stable_defaults():
    table = models.DetectedPothole.__table__

    for name, expected_default in DETECTION_STATUS_DEFAULTS.items():
        column = table.c[name]
        assert isinstance(column.type, String), name
        assert column.nullable is False, name
        assert column.default is not None, name
        assert column.default.arg == expected_default, name


def test_detection_event_identity_is_unique_per_device():
    constraints = {
        constraint.name: tuple(column.name for column in constraint.columns)
        for constraint in models.DetectedPothole.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    }

    assert constraints["uq_detection_device_client_event"] == (
        "device_id",
        "client_event_id",
    )


def test_pothole_info_has_nullable_measurement_columns_for_legacy_rows():
    table = models.PotholeInfo.__table__

    for name, expected_type in MEASUREMENT_COLUMNS.items():
        column = table.c[name]
        assert isinstance(column.type, expected_type), name
        assert column.nullable is True, name


def test_recommendation_job_has_durable_job_columns_and_defaults():
    table = models.RecommendationJob.__table__

    assert isinstance(table.c.id.type, String)
    assert table.c.id.primary_key is True
    assert table.c.id.default is not None

    pothole_id = table.c.detected_pothole_id
    assert isinstance(pothole_id.type, String)
    assert pothole_id.nullable is False
    assert pothole_id.unique is True
    assert tuple(fk.target_fullname for fk in pothole_id.foreign_keys) == (
        "detected_potholes.id",
    )

    assert isinstance(table.c.state.type, String)
    assert table.c.state.nullable is False
    assert table.c.state.default.arg == "pending"

    assert isinstance(table.c.attempt_count.type, Integer)
    assert table.c.attempt_count.nullable is False
    assert table.c.attempt_count.default.arg == 0

    for name in (
        "next_attempt_at",
        "lease_expires_at",
        "created_at",
        "updated_at",
    ):
        column = table.c[name]
        assert isinstance(column.type, DateTime), name
        assert column.type.timezone is True, name

    assert table.c.next_attempt_at.nullable is False
    assert table.c.lease_expires_at.nullable is True
    assert isinstance(table.c.last_error.type, String)
    assert table.c.last_error.nullable is True

    for name in ("next_attempt_at", "created_at", "updated_at"):
        column = table.c[name]
        assert column.nullable is False, name
        assert column.default is not None, name
        assert column.default.arg(None).tzinfo is timezone.utc, name
        assert str(column.server_default.arg).lower() == "now()", name

    updated_at = table.c.updated_at
    assert updated_at.onupdate is not None
    assert str(updated_at.onupdate.arg).lower() == "now()"


def test_recommendation_job_has_named_due_job_index():
    indexes = {
        index.name: tuple(column.name for column in index.columns)
        for index in models.RecommendationJob.__table__.indexes
    }

    assert indexes["ix_recommendation_jobs_due"] == (
        "state",
        "next_attempt_at",
        "lease_expires_at",
    )


def test_recommendation_job_relationship_is_one_to_one_and_delete_orphan():
    relationship = models.DetectedPothole.recommendation_job.property

    assert relationship.uselist is False
    assert relationship.back_populates == "pothole"
    assert relationship.cascade.delete is True
    assert relationship.cascade.delete_orphan is True


def _legacy_detection_payload():
    return {
        "id": "detection-1",
        "device_id": "device-1",
        "detected_at": datetime(2026, 8, 28, 12, 0, 0),
        "lat": 14.6,
        "lng": 121.0,
        "accuracy_m": 2.0,
        "image_ref": "evidence/detection-1.jpg",
        "model_version": "v1",
        "status": "received",
        "ingestion_status": "received",
        "measurement_status": "pending",
        "recommendation_status": "pending",
        "repair_status": "unrepaired",
        "info": {
            "area_cm2": 100.0,
            "diameter_cm": 12.0,
            "depth_cm": 4.0,
            "segmentation_confidence": 0.9,
            "severity_class": "moderate",
        },
    }


def test_legacy_detection_response_remains_valid_with_backfilled_statuses():
    response = DetectedPotholeResponse.model_validate(_legacy_detection_payload())

    assert not hasattr(response, "duplicate")
    assert response.client_event_id is None
    assert response.ingestion_status == "received"
    assert response.info is not None
    assert response.info.severity_level is None
    assert response.info.measurement_method is None


@pytest.mark.parametrize("field", DETECTION_STATUS_DEFAULTS)
def test_detection_response_requires_lifecycle_statuses(field):
    payload = _legacy_detection_payload()
    payload.pop(field)

    with pytest.raises(ValidationError):
        DetectedPotholeResponse.model_validate(payload)


def test_detection_response_does_not_own_request_contextual_duplicate_flag():
    payload = _legacy_detection_payload()
    payload["duplicate"] = True

    response = DetectedPotholeResponse.model_validate(payload)

    assert not hasattr(response, "duplicate")


def test_ingestion_response_requires_duplicate_flag():
    with pytest.raises(ValidationError):
        schemas.DetectionIngestionResponse.model_validate(_legacy_detection_payload())


@pytest.mark.parametrize("duplicate", [False, True])
def test_ingestion_response_accepts_explicit_duplicate_flag(duplicate):
    payload = _legacy_detection_payload()
    payload["duplicate"] = duplicate

    response = schemas.DetectionIngestionResponse.model_validate(payload)

    assert response.duplicate is duplicate


def test_enriched_detection_response_exposes_event_and_measurement_provenance():
    response = DetectedPotholeResponse.model_validate(
        {
            "id": "detection-2",
            "device_id": "device-1",
            "detected_at": datetime(2026, 8, 28, 12, 0, 0),
            "lat": 14.6,
            "lng": 121.0,
            "accuracy_m": 2.0,
            "image_ref": "evidence/detection-2.jpg",
            "model_version": "v2",
            "status": "received",
            "client_event_id": "event-123",
            "scene_id": "scene-456",
            "antenna_lat": 14.6001,
            "antenna_lng": 121.0001,
            "gps_fix_age_ms": 350,
            "gps_quality": "rtk_fixed",
            "satellite_count": 18,
            "hdop": 0.7,
            "heading_deg": 92.5,
            "pothole_offset_east_m": 1.4,
            "pothole_offset_north_m": -0.3,
            "coordinates_corrected": True,
            "surface_type": "asphalt",
            "surface_source": "configured",
            "evidence_sha256": "a" * 64,
            "ingestion_status": "received",
            "measurement_status": "completed",
            "recommendation_status": "pending",
            "repair_status": "unrepaired",
            "info": {
                "area_cm2": 100.0,
                "diameter_cm": 12.0,
                "depth_cm": 4.0,
                "segmentation_confidence": 0.9,
                "severity_class": "moderate",
                "severity_level": "medium",
                "edge_severity_level": "low",
                "max_depth_cm": 4.8,
                "measurement_confidence": 0.82,
                "calibration_version": "cal-3",
                "depth_model_version": "depth-7",
                "measurement_method": "stereo_depth",
            },
        }
    )

    assert response.client_event_id == "event-123"
    assert response.coordinates_corrected is True
    assert not hasattr(response, "duplicate")
    assert response.info is not None
    assert response.info.severity_level == "medium"
    assert response.info.edge_severity_level == "low"
    assert response.info.max_depth_cm == 4.8
    assert response.info.measurement_confidence == 0.82
    assert response.info.calibration_version == "cal-3"
    assert response.info.depth_model_version == "depth-7"
    assert response.info.measurement_method == "stereo_depth"
