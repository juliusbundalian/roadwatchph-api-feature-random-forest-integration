import asyncio
import hashlib
import threading
import uuid
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.domain import MAX_AREA_CM2, MAX_DEPTH_CM, MAX_DIAMETER_CM, SeverityLevel
from app.models import DetectedPothole, Device, RecommendationJob
from app.api.endpoints.detections import ingestion_response
from app.services.s3 import S3Service
from app.services import ingestion as ingestion_service
from app.services.ingestion import (
    create_detection,
    find_existing,
    ingestion_fingerprint_for,
    ingest_detection,
    normalize_submission,
    object_name_for,
    read_evidence,
    validate_evidence_content_type,
    verify_sha256,
)


JPEG = b"\xff\xd8\xff\xe0roadwatch-test-evidence\xff\xd9"
OPERATOR_HEADERS = {"X-Operator-API-Key": "test-operator-key"}


class TrackingUpload:
    def __init__(self, content=JPEG, content_type="image/jpeg"):
        self.content = content
        self.content_type = content_type
        self.read_sizes = []

    async def read(self, size=-1):
        self.read_sizes.append(size)
        return self.content[:size] if size >= 0 else self.content


class YieldingUpload(TrackingUpload):
    async def read(self, size=-1):
        await asyncio.sleep(0)
        return await super().read(size)


class TrackingStorage:
    def __init__(self):
        self.uploads = []
        self.deletes = []

    def upload_file(self, *, file_content, object_name, content_type):
        self.uploads.append((file_content, object_name, content_type))
        return f"/static/{object_name}"

    def delete_file(self, object_name):
        self.deletes.append(object_name)


@pytest.fixture
def unit_db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)()
    session.add_all(
        [
            Device(device_id="device-a", label="A", api_key_hash="hash-a"),
            Device(device_id="device-b", label="B", api_key_hash="hash-b"),
        ]
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)


def full_event_fields(**overrides):
    values = {
        "client_event_id": str(uuid.uuid4()),
        "scene_id": str(uuid.uuid4()),
        "detected_at": "2026-08-28T08:15:30+08:00",
        "lat": "14.5995",
        "lng": "120.9842",
        "accuracy_m": "1.8",
        "antenna_lat": "14.5994",
        "antenna_lng": "120.9841",
        "gps_fix_age_ms": "240",
        "gps_quality": "rtk_fixed",
        "satellite_count": "18",
        "hdop": "0.7",
        "heading_deg": "92.5",
        "pothole_offset_east_m": "0.8",
        "pothole_offset_north_m": "-0.2",
        "coordinates_corrected": "true",
        "model_version": "roadwatch-seg-v2",
        "area_cm2": "450.5",
        "diameter_cm": "24.0",
        "depth_cm": "8.5",
        "max_depth_cm": "9.2",
        "edge_severity_level": "low",
        "segmentation_confidence": "0.92",
        "surface_type": "asphalt",
        "surface_source": "configured",
        "measurement_confidence": "0.87",
        "calibration_version": "cal-3",
        "depth_model_version": "depth-7",
        "measurement_method": "stereo_depth",
        "evidence_sha256": hashlib.sha256(JPEG).hexdigest(),
    }
    values.update(overrides)
    return values


def test_submission_is_frozen_and_normalizes_a_full_event():
    submission = normalize_submission(**full_event_fields())

    assert submission.detected_at.tzinfo is timezone.utc
    assert submission.detected_at.hour == 0
    assert submission.coordinates_corrected is True
    assert submission.depth_cm == 8.5
    with pytest.raises(FrozenInstanceError):
        submission.depth_cm = 2.0


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (
            {"detected_at": "2026-08-28T08:15:30+08:00"},
            {"detected_at": "2026-08-28T00:15:30Z"},
        ),
        ({"coordinates_corrected": "true"}, {"coordinates_corrected": "1"}),
        ({"area_cm2": "450.500"}, {"area_cm2": "4.505e2"}),
        (
            {"model_version": " roadwatch-seg-v2 ", "surface_type": "ASPHALT"},
            {"model_version": "roadwatch-seg-v2", "surface_type": "asphalt"},
        ),
    ],
)
def test_fingerprint_matches_for_equivalent_normalized_wire_values(left, right):
    identity = {
        "client_event_id": "4a85b670-90af-4b30-80dd-235994d5963c",
        "scene_id": "58c299e9-f8dc-4c98-a5b8-c62f579be4d7",
    }
    first = normalize_submission(**full_event_fields(**identity, **left))
    second = normalize_submission(**full_event_fields(**identity, **right))

    assert ingestion_fingerprint_for(first) == ingestion_fingerprint_for(second)


@pytest.mark.parametrize(
    ("field", "changed_value"),
    [
        ("antenna_lat", None),
        ("coordinates_corrected", "false"),
        ("model_version", "roadwatch-seg-v3"),
        ("surface_type", "concrete"),
        ("evidence_sha256", "0" * 64),
    ],
)
def test_fingerprint_changes_for_none_boolean_string_enum_or_evidence(
    field, changed_value
):
    identity = {
        "client_event_id": "4a85b670-90af-4b30-80dd-235994d5963c",
        "scene_id": "58c299e9-f8dc-4c98-a5b8-c62f579be4d7",
    }
    original = normalize_submission(**full_event_fields(**identity))
    changed = normalize_submission(
        **full_event_fields(**identity, **{field: changed_value})
    )

    assert ingestion_fingerprint_for(original) != ingestion_fingerprint_for(changed)


@pytest.mark.parametrize(
    ("overrides", "detail"),
    [
        ({"client_event_id": "not-a-uuid"}, "client_event_id must be a valid UUID"),
        ({"scene_id": "not-a-uuid"}, "scene_id must be a valid UUID"),
        ({"detected_at": "2026-08-28T08:15:30"}, "detected_at must include a timezone"),
        ({"antenna_lat": "91"}, "antenna_lat must be between -90 and 90"),
        ({"gps_fix_age_ms": "-1"}, "gps_fix_age_ms must be >= 0"),
        ({"heading_deg": "360"}, "heading_deg must be between 0 and 360"),
        ({"depth_cm": "nan"}, "depth_cm must be finite"),
        ({"measurement_confidence": "1.1"}, "measurement_confidence must be between 0 and 1"),
        ({"surface_type": "gravel"}, "surface_type must be one of"),
        ({"edge_severity_level": "catastrophic"}, "edge_severity_level must be one of"),
        ({"evidence_sha256": "A" * 64}, "evidence_sha256 must be a lowercase 64-character SHA-256 hash"),
    ],
)
def test_full_event_validation_is_stable_and_happens_before_storage(overrides, detail):
    with pytest.raises(HTTPException) as exc:
        normalize_submission(**full_event_fields(**overrides))

    assert exc.value.status_code == 400
    assert detail in exc.value.detail


@pytest.mark.parametrize(
    ("field", "limit"),
    [("area_cm2", MAX_AREA_CM2), ("diameter_cm", MAX_DIAMETER_CM), ("depth_cm", MAX_DEPTH_CM)],
)
def test_measurement_boundaries_are_accepted_and_overflow_is_rejected(field, limit):
    accepted = normalize_submission(**full_event_fields(**{field: str(limit), "max_depth_cm": str(MAX_DEPTH_CM)}))
    assert getattr(accepted, field) == limit
    with pytest.raises(HTTPException) as exc:
        normalize_submission(**full_event_fields(**{field: str(limit + 1), "max_depth_cm": str(MAX_DEPTH_CM)}))
    assert exc.value.status_code == 400
    assert f"{field} must be at most" in exc.value.detail


def test_full_event_requires_paired_provenance_fields():
    with pytest.raises(HTTPException) as exc:
        normalize_submission(**full_event_fields(scene_id=None))

    assert exc.value.status_code == 422
    assert exc.value.detail == "scene_id is required when client_event_id is provided"


def test_idempotent_event_allows_honestly_missing_optional_gnss_provenance():
    fields = full_event_fields(
        satellite_count=None,
        hdop=None,
        heading_deg=None,
        pothole_offset_east_m=None,
        pothole_offset_north_m=None,
        max_depth_cm=None,
    )

    submission = normalize_submission(**fields)

    assert submission.client_event_id == fields["client_event_id"]
    assert submission.scene_id == fields["scene_id"]
    assert submission.satellite_count is None
    assert submission.heading_deg is None


@pytest.mark.parametrize(
    ("field", "detail"),
    [
        ("scene_id", "scene_id is required when client_event_id is provided"),
        ("evidence_sha256", "evidence_sha256 is required when client_event_id is provided"),
    ],
)
def test_idempotent_event_requires_scene_and_checksum(field, detail):
    with pytest.raises(HTTPException) as exc:
        normalize_submission(**full_event_fields(**{field: None}))

    assert exc.value.status_code == 422
    assert exc.value.detail == detail


def test_golden_contract_vocabulary_is_accepted():
    submission = normalize_submission(
        **full_event_fields(
            gps_quality="valid",
            measurement_method="road-plane-p95-v1",
        )
    )

    assert submission.gps_quality == "valid"
    assert submission.measurement_method == "road-plane-p95-v1"


def test_checksum_verification_uses_exact_evidence_bytes():
    verify_sha256(JPEG, hashlib.sha256(JPEG).hexdigest())

    with pytest.raises(HTTPException) as exc:
        verify_sha256(JPEG + b"changed", hashlib.sha256(JPEG).hexdigest())

    assert exc.value.status_code == 400
    assert exc.value.detail == "evidence checksum mismatch"


@pytest.mark.parametrize(
    ("content_type", "extension"),
    [("image/jpeg", ".jpg"), ("image/png", ".png"), ("image/webp", ".webp")],
)
def test_legacy_evidence_preserves_allowed_media_type_with_safe_extension(
    content_type, extension
):
    submission = normalize_submission(
        detected_at="2026-08-28T08:15:30",
        lat="14.6",
        lng="121.0",
        accuracy_m="2.0",
        model_version="legacy-v1",
        area_cm2="100",
        diameter_cm="12",
        depth_cm="4",
        segmentation_confidence="0.9",
    )

    assert validate_evidence_content_type(submission, content_type) == content_type
    assert object_name_for("device-a", submission, content_type).endswith(extension)


@pytest.mark.parametrize("content_type", ["image/png", "image/webp"])
def test_full_event_requires_jpeg_evidence(content_type):
    submission = normalize_submission(**full_event_fields())

    with pytest.raises(HTTPException) as exc:
        validate_evidence_content_type(submission, content_type)

    assert exc.value.status_code == 400
    assert exc.value.detail == "Evidence image must be JPEG"


def test_evidence_read_is_bounded_and_full_event_checks_jpeg_magic():
    submission = normalize_submission(**full_event_fields())
    oversized = TrackingUpload(content=b"x" * 12, content_type="image/jpeg")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(read_evidence(oversized, submission, max_size=10))

    assert oversized.read_sizes == [11]
    assert exc.value.detail == "Image exceeds 0MB limit"

    non_jpeg = TrackingUpload(content=b"not really jpeg", content_type="image/jpeg")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(read_evidence(non_jpeg, submission, max_size=100))
    assert exc.value.detail == "Evidence image content must be JPEG"


def test_create_detection_derives_severity_and_enqueues_known_surface(unit_db):
    db = unit_db
    submission = normalize_submission(
        **full_event_fields(edge_severity_level="low", depth_cm="8.5")
    )

    detection = create_detection(
        db,
        device_id="device-a",
        submission=submission,
        image_ref="/static/detections/device-a/event.jpg",
    )
    db.commit()

    assert detection.status == "received"
    assert detection.ingestion_status == "accepted"
    assert detection.measurement_status == "valid"
    assert detection.recommendation_status == "pending"
    assert detection.repair_status == "unrepaired"
    assert detection.info.severity_level == SeverityLevel.HIGH.value
    assert detection.info.severity_class == "severe"
    assert detection.info.edge_severity_level == "low"
    assert db.query(RecommendationJob).count() == 1
    detection_id = detection.id
    db.expunge_all()
    reloaded = db.query(DetectedPothole).filter_by(id=detection_id).one()
    assert reloaded.detected_at == datetime(2026, 8, 28, 0, 15, 30, tzinfo=timezone.utc)


def test_unknown_surface_is_ingested_without_recommendation_job(unit_db):
    db = unit_db
    submission = normalize_submission(**full_event_fields(surface_type="unknown"))

    detection = create_detection(
        db,
        device_id="device-a",
        submission=submission,
        image_ref="/static/detections/device-a/unknown.jpg",
    )
    db.commit()

    assert detection.recommendation_status == "needs_surface_review"
    assert db.query(RecommendationJob).count() == 0


def test_legacy_missing_surface_requires_review_without_a_job(unit_db):
    db = unit_db
    submission = normalize_submission(
        detected_at="2026-08-28T08:15:30",
        lat="14.6",
        lng="121.0",
        accuracy_m="2",
        model_version="legacy-v1",
        area_cm2="100",
        diameter_cm="12",
        depth_cm="4",
        segmentation_confidence="0.9",
    )

    detection = create_detection(
        db,
        device_id="device-a",
        submission=submission,
        image_ref="legacy.jpg",
    )
    db.commit()

    assert detection.surface_type == "unknown"
    assert detection.recommendation_status == "needs_surface_review"
    assert db.query(RecommendationJob).count() == 0


def test_event_identity_is_scoped_to_device_and_tombstone_is_idempotent(unit_db):
    db = unit_db
    event_id = str(uuid.uuid4())
    submission = normalize_submission(**full_event_fields(client_event_id=event_id))
    first = create_detection(
        db,
        device_id="device-a",
        submission=submission,
        image_ref="first.jpg",
    )
    db.commit()

    assert find_existing(db, "device-a", event_id).id == first.id
    assert find_existing(db, "device-b", event_id) is None

    first.deleted_at = datetime.now(timezone.utc)
    db.commit()
    assert find_existing(db, "device-a", event_id).id == first.id

    replay_image = TrackingUpload()
    replay_storage = TrackingStorage()
    replayed, duplicate = asyncio.run(
        ingest_detection(
            db,
            device_id="device-a",
            submission=submission,
            image=replay_image,
            storage=replay_storage,
            max_size=1024,
        )
    )
    assert duplicate is True
    assert replayed.id == first.id
    assert replay_image.read_sizes == []
    assert replay_storage.uploads == []


def test_legacy_null_fingerprint_returns_duplicate_without_digest_or_evidence_work(
    unit_db,
):
    db = unit_db
    payload = full_event_fields()
    legacy = create_detection(
        db,
        device_id="device-a",
        submission=normalize_submission(**payload),
        image_ref="legacy-event.jpg",
    )
    legacy.ingestion_fingerprint = None
    db.commit()
    replay_image = TrackingUpload()
    replay_storage = TrackingStorage()

    replayed, duplicate = asyncio.run(
        ingest_detection(
            db,
            device_id="device-a",
            submission=normalize_submission(**{**payload, "depth_cm": "8.6"}),
            image=replay_image,
            storage=replay_storage,
            max_size=1024,
        )
    )

    assert duplicate is True
    assert replayed.id == legacy.id
    assert replayed.ingestion_fingerprint is None
    assert replay_image.read_sizes == []
    assert replay_storage.uploads == []


def test_new_idempotent_event_stores_sha256_ingestion_fingerprint(unit_db):
    db = unit_db

    accepted, duplicate = asyncio.run(
        ingest_detection(
            db,
            device_id="device-a",
            submission=normalize_submission(**full_event_fields()),
            image=TrackingUpload(),
            storage=TrackingStorage(),
            max_size=1024,
        )
    )

    assert duplicate is False
    assert len(accepted.ingestion_fingerprint) == 64
    assert accepted.ingestion_fingerprint.isascii()
    assert all(
        character in "0123456789abcdef"
        for character in accepted.ingestion_fingerprint
    )


@pytest.mark.parametrize("changed", [False, True])
def test_integrity_error_claim_uses_stored_fingerprint_policy(
    unit_db, monkeypatch, changed
):
    db = unit_db
    payload = full_event_fields()
    existing = create_detection(
        db,
        device_id="device-a",
        submission=normalize_submission(**payload),
        image_ref="winner.jpg",
    )
    db.commit()
    incoming = normalize_submission(
        **({**payload, "depth_cm": "8.6"} if changed else payload)
    )
    real_find_existing = ingestion_service.find_existing
    find_calls = 0

    def lose_insert_race(*args, **kwargs):
        nonlocal find_calls
        find_calls += 1
        if find_calls == 1:
            return None
        return real_find_existing(*args, **kwargs)

    def raise_integrity_error():
        raise IntegrityError("INSERT", {}, RuntimeError("concurrent winner"))

    monkeypatch.setattr(ingestion_service, "find_existing", lose_insert_race)
    monkeypatch.setattr(db, "commit", raise_integrity_error)

    if changed:
        with pytest.raises(HTTPException) as exc:
            ingestion_service._claim_event(
                db,
                device_id="device-a",
                submission=incoming,
                object_name="detections/device-a/event.jpg",
                lease_seconds=30,
            )
        assert exc.value.status_code == 409
        assert exc.value.detail == (
            "client_event_id is already associated with different immutable content"
        )
    else:
        detection, claimed, claim_token, detection_id = ingestion_service._claim_event(
            db,
            device_id="device-a",
            submission=incoming,
            object_name="detections/device-a/event.jpg",
            lease_seconds=30,
        )
        assert detection.id == existing.id
        assert claimed is False
        assert claim_token is None
        assert detection_id == existing.id


def test_concurrent_event_ingestion_elects_one_uploader(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'concurrent.db'}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False)
    with sessions() as setup:
        setup.add(Device(device_id="device-race", label="race", api_key_hash="race"))
        setup.commit()

    event_id = str(uuid.uuid4())
    fields = full_event_fields(client_event_id=event_id)
    storage = TrackingStorage()
    barrier = threading.Barrier(2)
    results = []
    errors = []

    def submit():
        try:
            with sessions() as db:
                barrier.wait()
                results.append(
                    asyncio.run(
                        ingest_detection(
                            db,
                            device_id="device-race",
                            submission=normalize_submission(**fields),
                            image=TrackingUpload(),
                            storage=storage,
                            max_size=1024,
                        )
                    )
                )
        except Exception as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    threads = [threading.Thread(target=submit) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert errors == []
    assert all(not thread.is_alive() for thread in threads)
    assert sorted(duplicate for _, duplicate in results) == [False, True]
    assert results[0][0].id == results[1][0].id
    assert len(storage.uploads) == 1
    assert storage.deletes == []
    with sessions() as verification:
        assert verification.query(DetectedPothole).count() == 1
        assert verification.query(RecommendationJob).count() == 1


def test_two_concurrent_async_requests_share_one_claim_and_upload(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'async-concurrent.db'}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False)
    with sessions() as setup:
        setup.add(Device(device_id="device-async", label="async", api_key_hash="async"))
        setup.commit()
    fields = full_event_fields()
    storage = TrackingStorage()

    async def submit():
        with sessions() as db:
            return await ingest_detection(
                db,
                device_id="device-async",
                submission=normalize_submission(**fields),
                image=YieldingUpload(),
                storage=storage,
                max_size=1024,
            )

    async def submit_both():
        return await asyncio.gather(submit(), submit())

    first, second = asyncio.run(submit_both())

    assert sorted((first[1], second[1])) == [False, True]
    assert first[0].id == second[0].id
    assert len(storage.uploads) == 1


def test_connection_bound_sqlite_session_preserves_claim_and_device():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    connection = engine.connect()
    Base.metadata.create_all(bind=connection)
    session = sessionmaker(bind=connection, autoflush=False)()
    session.add(
        Device(device_id="device-shared", label="shared", api_key_hash="shared")
    )
    session.commit()
    submission = normalize_submission(**full_event_fields())

    accepted, duplicate = asyncio.run(
        ingest_detection(
            session,
            device_id="device-shared",
            submission=submission,
            image=TrackingUpload(),
            storage=TrackingStorage(),
            max_size=1024,
        )
    )

    assert duplicate is False
    assert accepted.ingestion_status == "accepted"
    assert session.query(Device).filter_by(device_id="device-shared").one()
    assert session.query(DetectedPothole).filter_by(id=accepted.id).one()
    session.close()
    connection.close()


def test_db_finalize_failure_compensates_only_owned_object(unit_db, monkeypatch):
    db = unit_db
    submission = normalize_submission(**full_event_fields())
    storage = TrackingStorage()
    original_commit = db.commit
    commit_count = 0

    def fail_finalize_once():
        nonlocal commit_count
        commit_count += 1
        if commit_count == 2:
            raise RuntimeError("database unavailable")
        return original_commit()

    monkeypatch.setattr(db, "commit", fail_finalize_once)

    with pytest.raises(RuntimeError, match="database unavailable"):
        asyncio.run(
            ingest_detection(
                db,
                device_id="device-a",
                submission=submission,
                image=TrackingUpload(),
                storage=storage,
                max_size=1024,
            )
        )

    assert len(storage.uploads) == 1
    assert storage.deletes == [storage.uploads[0][1]]
    assert db.query(DetectedPothole).count() == 0


def test_post_commit_refresh_failure_never_compensates_accepted_event(
    unit_db, monkeypatch
):
    db = unit_db
    submission = normalize_submission(**full_event_fields())
    storage = TrackingStorage()

    def fail_refresh(*args, **kwargs):
        raise RuntimeError("refresh failed after commit")

    monkeypatch.setattr(db, "refresh", fail_refresh)
    with pytest.raises(RuntimeError, match="refresh failed after commit"):
        asyncio.run(
            ingest_detection(
                db,
                device_id="device-a",
                submission=submission,
                image=TrackingUpload(),
                storage=storage,
                max_size=1024,
            )
        )

    db.expire_all()
    accepted = db.query(DetectedPothole).one()
    assert accepted.ingestion_status == "accepted"
    assert storage.deletes == []


def test_finalization_uses_captured_primary_key_not_expired_claim_object(
    unit_db, monkeypatch
):
    db = unit_db
    submission = normalize_submission(**full_event_fields())
    storage = TrackingStorage()
    original_claim = ingestion_service._claim_event
    original_rollback = db.rollback
    claim_holder = []

    class ClaimThatExpiresOnRollback:
        def __init__(self):
            self.expired = False

        @property
        def id(self):
            raise RuntimeError("claim object was dereferenced instead of captured ID")

    def expiring_claim(*args, **kwargs):
        detection, claimed, token, detection_id = original_claim(*args, **kwargs)
        claim = ClaimThatExpiresOnRollback()
        claim_holder.append(claim)
        return claim, claimed, token, detection_id

    def expire_claim_on_rollback():
        result = original_rollback()
        for claim in claim_holder:
            claim.expired = True
        return result

    monkeypatch.setattr(ingestion_service, "_claim_event", expiring_claim)
    monkeypatch.setattr(db, "rollback", expire_claim_on_rollback)

    accepted, duplicate = asyncio.run(
        ingest_detection(
            db,
            device_id="device-a",
            submission=submission,
            image=TrackingUpload(),
            storage=storage,
            max_size=1024,
        )
    )

    assert duplicate is False
    assert accepted.ingestion_status == "accepted"
    assert db.query(DetectedPothole).count() == 1


def test_ambiguous_commit_resolves_accepted_event_without_compensation(
    unit_db, monkeypatch
):
    db = unit_db
    submission = normalize_submission(**full_event_fields())
    storage = TrackingStorage()
    original_commit = db.commit
    commit_count = 0

    def commit_then_raise_once():
        nonlocal commit_count
        commit_count += 1
        original_commit()
        if commit_count == 2:
            raise RuntimeError("connection dropped after commit")

    monkeypatch.setattr(db, "commit", commit_then_raise_once)
    accepted, duplicate = asyncio.run(
        ingest_detection(
            db,
            device_id="device-a",
            submission=submission,
            image=TrackingUpload(),
            storage=storage,
            max_size=1024,
        )
    )

    assert duplicate is False
    assert accepted.ingestion_status == "accepted"
    assert storage.deletes == []
    assert db.query(DetectedPothole).count() == 1


def test_stale_claim_is_taken_over_and_completed(unit_db):
    db = unit_db
    submission = normalize_submission(**full_event_fields())
    stale = create_detection(
        db,
        device_id="device-a",
        submission=submission,
        image_ref="pending://stale",
        enqueue_recommendation=False,
    )
    stale.ingestion_status = "claiming"
    stale.ingestion_claim_token = "dead-process"
    stale.ingestion_claimed_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    db.commit()
    storage = TrackingStorage()

    accepted, duplicate = asyncio.run(
        ingest_detection(
            db,
            device_id="device-a",
            submission=submission,
            image=TrackingUpload(),
            storage=storage,
            max_size=1024,
            claim_lease_seconds=1,
        )
    )

    assert duplicate is False
    assert accepted.id == stale.id
    assert accepted.ingestion_status == "accepted"
    assert accepted.ingestion_claim_token is None
    assert accepted.ingestion_claimed_at is None
    assert len(storage.uploads) == 1


def test_active_claim_waiting_uses_asyncio_sleep(unit_db, monkeypatch):
    db = unit_db
    submission = normalize_submission(**full_event_fields())
    active = create_detection(
        db,
        device_id="device-a",
        submission=submission,
        image_ref="pending://active",
        enqueue_recommendation=False,
    )
    active.ingestion_status = "claiming"
    active.ingestion_claim_token = "active-process"
    active.ingestion_claimed_at = datetime.now(timezone.utc)
    db.commit()
    sleeps = []

    async def track_sleep(delay):
        sleeps.append(delay)
        active.ingestion_status = "accepted"
        active.ingestion_claim_token = None
        active.ingestion_claimed_at = None
        db.commit()

    monkeypatch.setattr("app.services.ingestion.asyncio.sleep", track_sleep)
    replayed, duplicate = asyncio.run(
        ingest_detection(
            db,
            device_id="device-a",
            submission=submission,
            image=TrackingUpload(),
            storage=TrackingStorage(),
            max_size=1024,
        )
    )

    assert duplicate is True
    assert replayed.id == active.id
    assert sleeps


def test_local_storage_compensation_deletes_only_safe_generated_key(tmp_path):
    storage = S3Service()
    storage.s3_client = None
    storage.use_local_fs = True
    storage.local_storage_dir = str(tmp_path)
    object_name = "detections/device/event.jpg"

    storage.upload_file(JPEG, object_name, "image/jpeg")
    stored = tmp_path / object_name
    assert stored.read_bytes() == JPEG

    storage.delete_file(object_name)
    assert not stored.exists()
    with pytest.raises(ValueError, match="escapes storage root"):
        storage.delete_file("../outside.jpg")


def test_create_detection_does_not_create_prediction(unit_db):
    db = unit_db
    submission = normalize_submission(**full_event_fields())
    create_detection(
        db,
        device_id="device-a",
        submission=submission,
        image_ref="event.jpg",
    )
    db.commit()

    detection = db.query(DetectedPothole).one()
    assert detection.prediction is None


@pytest.mark.parametrize("duplicate", [False, True])
def test_ingestion_response_adds_duplicate_before_final_validation(unit_db, duplicate):
    db = unit_db
    submission = normalize_submission(**full_event_fields())
    detection = create_detection(
        db,
        device_id="device-a",
        submission=submission,
        image_ref="event.jpg",
    )
    db.commit()

    response = ingestion_response(detection, duplicate=duplicate)

    assert response.id == detection.id
    assert response.duplicate is duplicate


def _register(client, label):
    response = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": label})
    assert response.status_code == 201
    return response.json()


def _post_full_event(client, api_key, payload, evidence=JPEG):
    return client.post(
        "/detections",
        headers={"X-Device-API-Key": api_key},
        data=payload,
        files={"image": ("event.jpg", evidence, "image/jpeg")},
    )


def _review_detection_surface(client, detection_id):
    return client.patch(
        f"/detections/{detection_id}/review",
        headers=OPERATOR_HEADERS,
        json={"surface_type": "asphalt", "reason": "verified from evidence"},
    )


def _update_detection_fields(client, detection_id):
    return client.patch(
        f"/detections/{detection_id}",
        json={
            "lat": 14.7,
            "lng": 121.1,
            "accuracy_m": 2.3,
            "model_version": "operator-model-v2",
            "info": {
                "area_cm2": 451.5,
                "diameter_cm": 24.5,
                "depth_cm": 8.7,
                "segmentation_confidence": 0.89,
            },
        },
    )


def test_post_full_event_is_async_and_exact_replay_is_retry_safe(
    client, db, monkeypatch
):
    device = _register(client, "event-idempotency-device")
    payload = full_event_fields(
        gps_quality="valid", measurement_method="road-plane-p95-v1"
    )
    uploaded = []
    reads = []

    def upload_file(*, file_content, object_name, content_type):
        uploaded.append((file_content, object_name, content_type))
        return f"/static/{object_name}"

    from starlette.datastructures import UploadFile

    original_read = UploadFile.read

    async def tracked_read(self, size=-1):
        reads.append(self.filename)
        return await original_read(self, size)

    prediction_mock = Mock()
    monkeypatch.setattr(
        "app.api.endpoints.detections.run_repair_assessment", prediction_mock
    )
    monkeypatch.setattr(
        "app.api.endpoints.detections.s3_service.upload_file", upload_file
    )
    monkeypatch.setattr(UploadFile, "read", tracked_read)
    first = _post_full_event(client, device["api_key"], payload)
    replay = _post_full_event(client, device["api_key"], payload)

    assert first.status_code == 201
    accepted = first.json()
    assert accepted["duplicate"] is False
    assert "ingestion_fingerprint" not in accepted
    assert accepted["status"] == "received"
    assert accepted["ingestion_status"] == "accepted"
    assert accepted["recommendation_status"] == "pending"
    assert accepted["prediction"] is None
    returned_at = datetime.fromisoformat(accepted["detected_at"])
    assert returned_at.tzinfo is not None
    assert returned_at.utcoffset().total_seconds() == 0

    assert replay.status_code == 200
    assert replay.json()["duplicate"] is True
    assert replay.json()["id"] == accepted["id"]
    assert len(reads) == 1
    assert len(uploaded) == 1
    assert uploaded[0][1] == (
        f"detections/{device['device_id']}/{payload['client_event_id']}.jpg"
    )
    assert prediction_mock.call_count == 0
    assert db.query(Device).filter(Device.device_id == device["device_id"]).one()
    assert (
        db.query(DetectedPothole)
        .filter(
            DetectedPothole.device_id == device["device_id"],
            DetectedPothole.client_event_id == payload["client_event_id"],
        )
        .count()
        == 1
    )
    assert (
        db.query(RecommendationJob)
        .filter(RecommendationJob.detected_pothole_id == accepted["id"])
        .count()
        == 1
    )


def test_exact_replay_remains_duplicate_after_surface_review_changes_live_surface(
    client, db, monkeypatch
):
    device = _register(client, "event-replay-after-surface-review")
    payload = full_event_fields(
        surface_type="unknown",
        surface_source="vision_model",
    )
    monkeypatch.setattr(
        "app.api.endpoints.detections.s3_service.upload_file",
        lambda **kwargs: f"/static/{kwargs['object_name']}",
    )

    first = _post_full_event(client, device["api_key"], payload)
    assert first.status_code == 201
    original_id = first.json()["id"]
    reviewed = _review_detection_surface(client, original_id)
    db.expire_all()
    live = db.get(DetectedPothole, original_id)
    replay = _post_full_event(client, device["api_key"], payload)

    assert reviewed.status_code == 200
    assert live.surface_type == "asphalt"
    assert live.surface_source == "operator_review"
    assert replay.status_code == 200
    assert replay.json()["duplicate"] is True
    assert replay.json()["id"] == original_id


def test_exact_replay_remains_duplicate_after_general_update_changes_live_fields(
    client, db, monkeypatch
):
    device = _register(client, "event-replay-after-general-update")
    payload = full_event_fields()
    monkeypatch.setattr(
        "app.api.endpoints.detections.s3_service.upload_file",
        lambda **kwargs: f"/static/{kwargs['object_name']}",
    )

    first = _post_full_event(client, device["api_key"], payload)
    assert first.status_code == 201
    original_id = first.json()["id"]
    updated = _update_detection_fields(client, original_id)
    db.expire_all()
    live = db.get(DetectedPothole, original_id)
    replay = _post_full_event(client, device["api_key"], payload)

    assert updated.status_code == 200
    assert live.lat == 14.7
    assert live.lng == 121.1
    assert live.accuracy_m == 2.3
    assert live.model_version == "operator-model-v2"
    assert live.info.area_cm2 == 451.5
    assert live.info.diameter_cm == 24.5
    assert live.info.depth_cm == 8.7
    assert live.info.segmentation_confidence == 0.89
    assert replay.status_code == 200
    assert replay.json()["duplicate"] is True
    assert replay.json()["id"] == original_id


def test_operator_mutations_do_not_overwrite_stored_ingestion_fingerprint(
    client, db, monkeypatch
):
    device = _register(client, "event-fingerprint-after-operator-mutations")
    payload = full_event_fields(
        surface_type="unknown",
        surface_source="vision_model",
    )
    monkeypatch.setattr(
        "app.api.endpoints.detections.s3_service.upload_file",
        lambda **kwargs: f"/static/{kwargs['object_name']}",
    )

    first = _post_full_event(client, device["api_key"], payload)
    assert first.status_code == 201
    detection_id = first.json()["id"]
    original_fingerprint = db.get(DetectedPothole, detection_id).ingestion_fingerprint
    reviewed = _review_detection_surface(client, detection_id)
    updated = _update_detection_fields(client, detection_id)

    assert reviewed.status_code == 200
    assert updated.status_code == 200
    db.expire_all()
    assert db.get(DetectedPothole, detection_id).ingestion_fingerprint == original_fingerprint


def test_changed_replay_still_conflicts_after_operator_changes_to_live_fields(
    client, monkeypatch
):
    device = _register(client, "event-changed-replay-after-operator-mutations")
    payload = full_event_fields(
        surface_type="unknown",
        surface_source="vision_model",
    )
    monkeypatch.setattr(
        "app.api.endpoints.detections.s3_service.upload_file",
        lambda **kwargs: f"/static/{kwargs['object_name']}",
    )

    first = _post_full_event(client, device["api_key"], payload)
    assert first.status_code == 201
    reviewed = _review_detection_surface(client, first.json()["id"])
    updated = _update_detection_fields(client, first.json()["id"])
    replay = _post_full_event(
        client,
        device["api_key"],
        {**payload, "depth_cm": "8.6"},
    )

    assert reviewed.status_code == 200
    assert updated.status_code == 200
    assert replay.status_code == 409
    assert replay.json() == {
        "detail": "client_event_id is already associated with different immutable content"
    }


@pytest.mark.parametrize(
    ("field", "changed_value"),
    [
        ("scene_id", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
        ("detected_at", "2026-08-28T08:15:31+08:00"),
        ("lat", "14.5996"),
        ("lng", "120.9843"),
        ("accuracy_m", "1.9"),
        ("antenna_lat", "14.5993"),
        ("antenna_lng", "120.9840"),
        ("gps_fix_age_ms", "241"),
        ("gps_quality", "gps"),
        ("satellite_count", "17"),
        ("hdop", "0.8"),
        ("heading_deg", "92.6"),
        ("pothole_offset_east_m", "0.9"),
        ("pothole_offset_north_m", "-0.3"),
        ("coordinates_corrected", "false"),
        ("model_version", "roadwatch-seg-v3"),
        ("area_cm2", "450.6"),
        ("diameter_cm", "24.1"),
        ("depth_cm", "8.6"),
        ("max_depth_cm", "9.3"),
        ("edge_severity_level", "medium"),
        ("segmentation_confidence", "0.91"),
        ("surface_type", "concrete"),
        ("surface_source", "vision_model"),
        ("measurement_confidence", "0.86"),
        ("calibration_version", "cal-4"),
        ("depth_model_version", "depth-8"),
        ("measurement_method", "monocular_depth"),
        ("evidence_sha256", "0" * 64),
    ],
)
def test_completed_event_rejects_changed_immutable_request_content(
    unit_db, field, changed_value
):
    db = unit_db
    payload = full_event_fields()
    accepted = create_detection(
        db,
        device_id="device-a",
        submission=normalize_submission(**payload),
        image_ref="accepted.jpg",
    )
    db.commit()
    replay_image = TrackingUpload()
    replay_storage = TrackingStorage()

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            ingest_detection(
                db,
                device_id="device-a",
                submission=normalize_submission(
                    **{**payload, field: changed_value}
                ),
                image=replay_image,
                storage=replay_storage,
                max_size=1024,
            )
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == (
        "client_event_id is already associated with different immutable content"
    )
    assert db.query(DetectedPothole).filter_by(id=accepted.id).count() == 1
    assert replay_image.read_sizes == []
    assert replay_storage.uploads == []


def test_same_client_event_id_is_independent_for_another_device(
    client, monkeypatch
):
    first_device = _register(client, "event-scope-a")
    second_device = _register(client, "event-scope-b")
    payload = full_event_fields()
    monkeypatch.setattr(
        "app.api.endpoints.detections.s3_service.upload_file",
        lambda **kwargs: f"/static/{kwargs['object_name']}",
    )

    first = _post_full_event(client, first_device["api_key"], payload)
    second = _post_full_event(client, second_device["api_key"], payload)

    assert first.status_code == second.status_code == 201
    assert first.json()["duplicate"] is second.json()["duplicate"] is False
    assert first.json()["id"] != second.json()["id"]


def test_checksum_mismatch_is_rejected_before_upload_and_insert(
    client, db, monkeypatch
):
    device = _register(client, "event-checksum-device")
    payload = full_event_fields(evidence_sha256="0" * 64)
    upload = Mock()
    monkeypatch.setattr(
        "app.api.endpoints.detections.s3_service.upload_file", upload
    )

    response = _post_full_event(client, device["api_key"], payload)

    assert response.status_code == 400
    assert response.json() == {"detail": "evidence checksum mismatch"}
    upload.assert_not_called()
    assert (
        db.query(DetectedPothole)
        .filter(
            DetectedPothole.device_id == device["device_id"],
            DetectedPothole.client_event_id == payload["client_event_id"],
        )
        .count()
        == 0
    )


def test_unknown_surface_is_accepted_for_review_without_a_job(
    client, db, monkeypatch
):
    device = _register(client, "event-unknown-surface")
    payload = full_event_fields(surface_type="unknown")
    monkeypatch.setattr(
        "app.api.endpoints.detections.s3_service.upload_file",
        lambda **kwargs: f"/static/{kwargs['object_name']}",
    )

    response = _post_full_event(client, device["api_key"], payload)

    assert response.status_code == 201
    body = response.json()
    assert body["recommendation_status"] == "needs_surface_review"
    assert body["info"]["severity_level"] == "high"
    assert body["info"]["edge_severity_level"] == "low"
    assert (
        db.query(RecommendationJob)
        .filter(RecommendationJob.detected_pothole_id == body["id"])
        .count()
        == 0
    )
