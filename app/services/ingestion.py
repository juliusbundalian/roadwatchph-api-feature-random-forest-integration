import asyncio
import hashlib
import json
import logging
import math
import re
import secrets
import uuid
from dataclasses import dataclass, fields
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from ..domain import (
    MAX_AREA_CM2,
    MAX_DEPTH_CM,
    MAX_DIAMETER_CM,
    RoadSurface,
    SeverityLevel,
    SurfaceSource,
    legacy_severity,
    severity_for_depth,
)
from ..models import DetectedPothole, PotholeInfo, RecommendationJob


logger = logging.getLogger(__name__)

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
GPS_QUALITIES = {
    "valid",
    "no_fix",
    "gps",
    "dgps",
    "rtk_float",
    "rtk_fixed",
}
VERSIONED_MEASUREMENT_METHOD_RE = re.compile(
    r"^[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*-v[0-9]+(?:\.[0-9]+)*$"
)
MEASUREMENT_METHODS = {
    "stereo_depth",
    "monocular_depth",
    "calibrated_monocular",
    "lidar",
    "manual",
}
CONTENT_TYPE_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
DEFAULT_CLAIM_LEASE_SECONDS = 30.0
IMMUTABLE_REPLAY_CONFLICT = (
    "client_event_id is already associated with different immutable content"
)


@dataclass(frozen=True)
class DetectionSubmission:
    detected_at: datetime
    lat: float
    lng: float
    accuracy_m: float
    model_version: str
    area_cm2: float
    diameter_cm: float
    depth_cm: float
    segmentation_confidence: float
    client_event_id: Optional[str] = None
    scene_id: Optional[str] = None
    antenna_lat: Optional[float] = None
    antenna_lng: Optional[float] = None
    gps_fix_age_ms: Optional[int] = None
    gps_quality: Optional[str] = None
    satellite_count: Optional[int] = None
    hdop: Optional[float] = None
    heading_deg: Optional[float] = None
    pothole_offset_east_m: Optional[float] = None
    pothole_offset_north_m: Optional[float] = None
    coordinates_corrected: Optional[bool] = None
    max_depth_cm: Optional[float] = None
    edge_severity_level: Optional[str] = None
    surface_type: Optional[str] = None
    surface_source: Optional[str] = None
    measurement_confidence: Optional[float] = None
    calibration_version: Optional[str] = None
    depth_model_version: Optional[str] = None
    measurement_method: Optional[str] = None
    evidence_sha256: Optional[str] = None


IDEMPOTENT_EVENT_REQUIRED_FIELDS = (
    "scene_id",
    "evidence_sha256",
)


def _canonical_fingerprint_scalar(value) -> tuple[str, Optional[str]]:
    if value is None:
        return "none", None
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("fingerprinted datetimes must be timezone-aware")
        normalized = value.astimezone(timezone.utc)
        return "datetime", normalized.isoformat(timespec="microseconds")
    if isinstance(value, bool):
        return "boolean", "true" if value else "false"
    if isinstance(value, int):
        return "integer", str(value)
    if isinstance(value, float):
        return "number", "0" if value == 0 else format(value, ".17g")
    if isinstance(value, str):
        return "string", value
    raise TypeError(f"unsupported fingerprint scalar: {type(value).__name__}")


def ingestion_fingerprint_for(submission: DetectionSubmission) -> str:
    """Hash the complete normalized, immutable event command."""
    canonical = [
        [field.name, *_canonical_fingerprint_scalar(getattr(submission, field.name))]
        for field in fields(submission)
    ]
    serialized = json.dumps(
        canonical,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


def _bad_request(detail: str) -> None:
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _required(detail: str) -> None:
    raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)


def _float(value, name: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        _bad_request(f"{name} must be a number")
    if not math.isfinite(result):
        _bad_request(f"{name} must be finite")
    return result


def _positive(value, name: str) -> float:
    result = _float(value, name)
    if result <= 0:
        _bad_request(f"{name} must be > 0")
    return result


def _positive_bounded(value, name: str, maximum: float) -> float:
    result = _positive(value, name)
    if result > maximum:
        _bad_request(f"{name} must be at most {maximum:g}")
    return result


def _non_negative(value, name: str) -> float:
    result = _float(value, name)
    if result < 0:
        _bad_request(f"{name} must be >= 0")
    return result


def _bounded(value, name: str, minimum: float, maximum: float) -> float:
    result = _float(value, name)
    if not minimum <= result <= maximum:
        _bad_request(f"{name} must be between {minimum:g} and {maximum:g}")
    return result


def _integer(value, name: str, minimum: int = 0) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        _bad_request(f"{name} must be an integer")
    if str(result) != str(value).strip():
        _bad_request(f"{name} must be an integer")
    if result < minimum:
        _bad_request(f"{name} must be >= {minimum}")
    return result


def _uuid(value, name: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        _bad_request(f"{name} must be a valid UUID")


def _non_empty(value, name: str) -> str:
    if value is None or not str(value).strip():
        _bad_request(f"{name} must not be empty")
    return str(value).strip()


def _choice(value, name: str, choices) -> str:
    result = str(value).strip().lower()
    if result not in choices:
        _bad_request(f"{name} must be one of: {', '.join(sorted(choices))}")
    return result


def _boolean(value, name: str) -> bool:
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in {"true", "1"}:
        return True
    if normalized in {"false", "0"}:
        return False
    _bad_request(f"{name} must be true or false")


def _datetime(value, *, require_timezone: bool) -> datetime:
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        _bad_request("Invalid datetime format for detected_at. Use ISO format.")
    if require_timezone and (result.tzinfo is None or result.utcoffset() is None):
        _bad_request("detected_at must include a timezone")
    if result.tzinfo is not None and result.utcoffset() is not None:
        return result.astimezone(timezone.utc)
    return result


def _measurement_method(value) -> str:
    result = str(value).strip().lower()
    if (
        result not in MEASUREMENT_METHODS
        and not VERSIONED_MEASUREMENT_METHOD_RE.fullmatch(result)
    ):
        _bad_request(
            "measurement_method must be a supported method or versioned method identifier"
        )
    return result


def _sha256(value) -> str:
    result = str(value).strip()
    if not SHA256_RE.fullmatch(result):
        _bad_request(
            "evidence_sha256 must be a lowercase 64-character SHA-256 hash"
        )
    return result


def normalize_submission(
    *,
    detected_at,
    lat,
    lng,
    accuracy_m,
    model_version,
    area_cm2,
    diameter_cm,
    depth_cm,
    segmentation_confidence,
    client_event_id=None,
    scene_id=None,
    antenna_lat=None,
    antenna_lng=None,
    gps_fix_age_ms=None,
    gps_quality=None,
    satellite_count=None,
    hdop=None,
    heading_deg=None,
    pothole_offset_east_m=None,
    pothole_offset_north_m=None,
    coordinates_corrected=None,
    max_depth_cm=None,
    edge_severity_level=None,
    surface_type=None,
    surface_source=None,
    measurement_confidence=None,
    calibration_version=None,
    depth_model_version=None,
    measurement_method=None,
    evidence_sha256=None,
) -> DetectionSubmission:
    """Normalize multipart strings into one immutable ingestion command."""
    full_event = client_event_id is not None and str(client_event_id).strip() != ""
    raw_event_fields = locals()
    if full_event:
        for field_name in IDEMPOTENT_EVENT_REQUIRED_FIELDS:
            value = raw_event_fields[field_name]
            if value is None or (isinstance(value, str) and not value.strip()):
                _required(
                    f"{field_name} is required when client_event_id is provided"
                )

    normalized_depth = _positive_bounded(depth_cm, "depth_cm", MAX_DEPTH_CM)
    normalized_max_depth = (
        _positive_bounded(max_depth_cm, "max_depth_cm", MAX_DEPTH_CM)
        if max_depth_cm is not None else None
    )
    if normalized_max_depth is not None and normalized_max_depth < normalized_depth:
        _bad_request("max_depth_cm must be greater than or equal to depth_cm")

    normalized_heading = (
        _float(heading_deg, "heading_deg") if heading_deg is not None else None
    )
    if normalized_heading is not None and not 0 <= normalized_heading < 360:
        _bad_request("heading_deg must be between 0 and 360 (exclusive)")

    confidence = _bounded(
        segmentation_confidence, "segmentation_confidence", 0, 1
    )
    measurement_confidence_value = (
        _bounded(measurement_confidence, "measurement_confidence", 0, 1)
        if measurement_confidence is not None
        else None
    )

    return DetectionSubmission(
        client_event_id=_uuid(client_event_id, "client_event_id") if full_event else None,
        scene_id=_uuid(scene_id, "scene_id") if scene_id is not None else None,
        detected_at=_datetime(detected_at, require_timezone=full_event),
        lat=_bounded(lat, "lat", -90, 90),
        lng=_bounded(lng, "lng", -180, 180),
        accuracy_m=_non_negative(accuracy_m, "accuracy_m"),
        antenna_lat=(
            _bounded(antenna_lat, "antenna_lat", -90, 90)
            if antenna_lat is not None
            else None
        ),
        antenna_lng=(
            _bounded(antenna_lng, "antenna_lng", -180, 180)
            if antenna_lng is not None
            else None
        ),
        gps_fix_age_ms=(
            _integer(gps_fix_age_ms, "gps_fix_age_ms")
            if gps_fix_age_ms is not None
            else None
        ),
        gps_quality=(
            _choice(gps_quality, "gps_quality", GPS_QUALITIES)
            if gps_quality is not None
            else None
        ),
        satellite_count=(
            _integer(satellite_count, "satellite_count")
            if satellite_count is not None
            else None
        ),
        hdop=_non_negative(hdop, "hdop") if hdop is not None else None,
        heading_deg=normalized_heading,
        pothole_offset_east_m=(
            _float(pothole_offset_east_m, "pothole_offset_east_m")
            if pothole_offset_east_m is not None
            else None
        ),
        pothole_offset_north_m=(
            _float(pothole_offset_north_m, "pothole_offset_north_m")
            if pothole_offset_north_m is not None
            else None
        ),
        coordinates_corrected=(
            _boolean(coordinates_corrected, "coordinates_corrected")
            if coordinates_corrected is not None
            else None
        ),
        model_version=_non_empty(model_version, "model_version"),
        area_cm2=_positive_bounded(area_cm2, "area_cm2", MAX_AREA_CM2),
        diameter_cm=_positive_bounded(diameter_cm, "diameter_cm", MAX_DIAMETER_CM),
        depth_cm=normalized_depth,
        max_depth_cm=normalized_max_depth,
        edge_severity_level=(
            _choice(edge_severity_level, "edge_severity_level", SeverityLevel._value2member_map_)
            if edge_severity_level is not None
            else None
        ),
        segmentation_confidence=confidence,
        surface_type=(
            _choice(surface_type, "surface_type", RoadSurface._value2member_map_)
            if surface_type is not None
            else None
        ),
        surface_source=(
            _choice(surface_source, "surface_source", SurfaceSource._value2member_map_)
            if surface_source is not None
            else None
        ),
        measurement_confidence=measurement_confidence_value,
        calibration_version=(
            _non_empty(calibration_version, "calibration_version")
            if calibration_version is not None
            else None
        ),
        depth_model_version=(
            _non_empty(depth_model_version, "depth_model_version")
            if depth_model_version is not None
            else None
        ),
        measurement_method=(
            _measurement_method(measurement_method)
            if measurement_method is not None
            else None
        ),
        evidence_sha256=(
            _sha256(evidence_sha256) if evidence_sha256 is not None else None
        ),
    )


def find_existing(
    db: Session, device_id: str, client_event_id: Optional[str]
) -> Optional[DetectedPothole]:
    if not client_event_id:
        return None
    return (
        db.query(DetectedPothole)
        .filter(
            DetectedPothole.device_id == device_id,
            DetectedPothole.client_event_id == client_event_id,
        )
        .first()
    )


def _require_matching_immutable_content(
    existing: DetectedPothole,
    submission: DetectionSubmission,
) -> None:
    stored = existing.ingestion_fingerprint
    if stored is None:
        return
    incoming = ingestion_fingerprint_for(submission)
    if not secrets.compare_digest(stored, incoming):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=IMMUTABLE_REPLAY_CONFLICT,
        )


def verify_sha256(evidence: bytes, expected_sha256: Optional[str]) -> None:
    if expected_sha256 is None:
        return
    expected = _sha256(expected_sha256)
    actual = hashlib.sha256(evidence).hexdigest()
    if not secrets.compare_digest(actual, expected):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="evidence checksum mismatch",
        )


def validate_evidence_content_type(
    submission: DetectionSubmission, content_type: Optional[str]
) -> str:
    if submission.client_event_id:
        if content_type != "image/jpeg":
            _bad_request("Evidence image must be JPEG")
        return "image/jpeg"
    if content_type not in CONTENT_TYPE_EXTENSIONS:
        allowed = ", ".join(CONTENT_TYPE_EXTENSIONS)
        _bad_request(f"Unsupported image type '{content_type}'. Allowed: {allowed}")
    return content_type


def object_name_for(
    device_id: str,
    submission: DetectionSubmission,
    content_type: str = "image/jpeg",
) -> str:
    if submission.client_event_id:
        return f"detections/{device_id}/{submission.client_event_id}.jpg"
    extension = CONTENT_TYPE_EXTENSIONS[content_type]
    return f"detections/{uuid.uuid4()}{extension}"


async def read_evidence(
    image,
    submission: DetectionSubmission,
    *,
    max_size: int,
) -> tuple[bytes, str]:
    content_type = validate_evidence_content_type(submission, image.content_type)
    content = await image.read(max_size + 1)
    if not content:
        _bad_request("Evidence image must not be empty")
    if len(content) > max_size:
        _bad_request(f"Image exceeds {max_size // (1024 * 1024)}MB limit")
    if submission.client_event_id and not content.startswith(b"\xff\xd8\xff"):
        _bad_request("Evidence image content must be JPEG")
    verify_sha256(content, submission.evidence_sha256)
    return content, content_type


def create_detection(
    db: Session,
    *,
    device_id: str,
    submission: DetectionSubmission,
    image_ref: str,
    enqueue_recommendation: bool = True,
) -> DetectedPothole:
    severity = severity_for_depth(submission.depth_cm)
    recommendation_status = (
        "pending"
        if submission.surface_type
        in {RoadSurface.ASPHALT.value, RoadSurface.CONCRETE.value}
        else "needs_surface_review"
    )
    detection = DetectedPothole(
        id=str(uuid.uuid4()),
        device_id=device_id,
        client_event_id=submission.client_event_id,
        ingestion_fingerprint=(
            ingestion_fingerprint_for(submission)
            if submission.client_event_id
            else None
        ),
        scene_id=submission.scene_id,
        detected_at=submission.detected_at,
        lat=submission.lat,
        lng=submission.lng,
        accuracy_m=submission.accuracy_m,
        antenna_lat=submission.antenna_lat,
        antenna_lng=submission.antenna_lng,
        gps_fix_age_ms=submission.gps_fix_age_ms,
        gps_quality=submission.gps_quality,
        satellite_count=submission.satellite_count,
        hdop=submission.hdop,
        heading_deg=submission.heading_deg,
        pothole_offset_east_m=submission.pothole_offset_east_m,
        pothole_offset_north_m=submission.pothole_offset_north_m,
        coordinates_corrected=submission.coordinates_corrected,
        surface_type=submission.surface_type or RoadSurface.UNKNOWN.value,
        surface_source=submission.surface_source,
        image_ref=image_ref,
        evidence_sha256=submission.evidence_sha256,
        model_version=submission.model_version,
        status="received",
        ingestion_status="accepted",
        measurement_status="valid",
        recommendation_status=recommendation_status,
        repair_status="unrepaired",
    )
    detection.info = PotholeInfo(
        area_cm2=submission.area_cm2,
        diameter_cm=submission.diameter_cm,
        depth_cm=submission.depth_cm,
        severity_class=legacy_severity(severity),
        severity_level=severity.value,
        edge_severity_level=submission.edge_severity_level,
        max_depth_cm=submission.max_depth_cm,
        segmentation_confidence=submission.segmentation_confidence,
        measurement_confidence=submission.measurement_confidence,
        calibration_version=submission.calibration_version,
        depth_model_version=submission.depth_model_version,
        measurement_method=submission.measurement_method,
    )
    if enqueue_recommendation and submission.surface_type in {
        RoadSurface.ASPHALT.value,
        RoadSurface.CONCRETE.value,
    }:
        detection.recommendation_job = RecommendationJob()
    db.add(detection)
    return detection


def _discard_claim(
    db: Session,
    detection_id: str,
    claim_token: str,
    *,
    storage=None,
    object_name: Optional[str] = None,
) -> bool:
    db.rollback()
    detection = (
        db.query(DetectedPothole)
        .filter(
            DetectedPothole.id == detection_id,
            DetectedPothole.ingestion_status == "claiming",
            DetectedPothole.ingestion_claim_token == claim_token,
        )
        .with_for_update()
        .first()
    )
    if detection is None:
        db.rollback()
        return False
    if storage is not None and object_name is not None:
        try:
            storage.delete_file(object_name)
        except Exception:
            logger.exception("Failed to compensate evidence object '%s'", object_name)
    if detection.recommendation_job is not None:
        db.delete(detection.recommendation_job)
    if detection.info is not None:
        db.delete(detection.info)
    db.delete(detection)
    db.commit()
    return True


def _claim_is_stale(detection: DetectedPothole, now: datetime, lease_seconds: float) -> bool:
    claimed_at = detection.ingestion_claimed_at
    if claimed_at is None:
        return True
    return claimed_at <= now - timedelta(seconds=lease_seconds)


def _fresh_event_state(db: Session, device_id: str, client_event_id: str):
    bind = db.get_bind()

    def query_state(session: Session):
        row = (
            session.query(
                DetectedPothole.id,
                DetectedPothole.ingestion_status,
                DetectedPothole.ingestion_claim_token,
            )
            .filter(
                DetectedPothole.device_id == device_id,
                DetectedPothole.client_event_id == client_event_id,
            )
            .first()
        )
        return tuple(row) if row is not None else None

    # A second Session is not independent when SQLite uses StaticPool, or when
    # the request Session is bound directly to a Connection (as in transactional
    # test fixtures). Closing it can roll back the request's transaction. After
    # the caller has rolled back, use that same Session for these configurations.
    if bind.dialect.name == "sqlite" or isinstance(bind, Connection):
        db.expire_all()
        return query_state(db)

    FreshSession = sessionmaker(bind=bind, autoflush=False)
    with FreshSession() as fresh:
        return query_state(fresh)


def _claim_event(
    db: Session,
    *,
    device_id: str,
    submission: DetectionSubmission,
    object_name: str,
    lease_seconds: float,
) -> tuple[Optional[DetectedPothole], bool, Optional[str], str]:
    claim_token = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    existing = find_existing(db, device_id, submission.client_event_id)
    if existing is not None:
        existing_id = existing.id
        _require_matching_immutable_content(existing, submission)
        if existing.ingestion_status != "claiming":
            return existing, False, None, existing_id
        if not _claim_is_stale(existing, now, lease_seconds):
            return existing, False, None, existing_id
        cutoff = now - timedelta(seconds=lease_seconds)
        updated = (
            db.query(DetectedPothole)
            .filter(
                DetectedPothole.id == existing.id,
                DetectedPothole.ingestion_status == "claiming",
                DetectedPothole.ingestion_claim_token
                == existing.ingestion_claim_token,
                (
                    (DetectedPothole.ingestion_claimed_at <= cutoff)
                    | (DetectedPothole.ingestion_claimed_at.is_(None))
                ),
            )
            .update(
                {
                    DetectedPothole.ingestion_claim_token: claim_token,
                    DetectedPothole.ingestion_claimed_at: now,
                },
                synchronize_session=False,
            )
        )
        db.commit()
        if updated:
            return existing, True, claim_token, existing_id
        db.expire_all()
        current = find_existing(db, device_id, submission.client_event_id)
        if current is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="event claim disappeared during acquisition",
            )
        return current, False, None, current.id
    detection = create_detection(
        db,
        device_id=device_id,
        submission=submission,
        image_ref=f"pending://{object_name}",
        enqueue_recommendation=False,
    )
    detection.ingestion_status = "claiming"
    detection.ingestion_claim_token = claim_token
    detection.ingestion_claimed_at = now
    detection_id = detection.id
    try:
        db.commit()
        return detection, True, claim_token, detection_id
    except IntegrityError:
        db.rollback()
        existing = find_existing(db, device_id, submission.client_event_id)
        if existing is None:
            raise
        _require_matching_immutable_content(existing, submission)
        return existing, False, None, existing.id
    except Exception:
        db.rollback()
        state = _fresh_event_state(db, device_id, submission.client_event_id)
        if state is not None and state[2] == claim_token:
            return None, True, claim_token, state[0]
        raise


async def _wait_or_take_over_claim(
    db: Session,
    *,
    device_id: str,
    submission: DetectionSubmission,
    object_name: str,
    lease_seconds: float,
    timeout_seconds: float = 10.0,
) -> tuple[Optional[DetectedPothole], bool, Optional[str], str]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_seconds
    while loop.time() < deadline:
        db.expire_all()
        detection, claimed, claim_token, detection_id = _claim_event(
            db,
            device_id=device_id,
            submission=submission,
            object_name=object_name,
            lease_seconds=lease_seconds,
        )
        if claimed or detection.ingestion_status != "claiming":
            return detection, claimed, claim_token, detection_id
        await asyncio.sleep(0.01)
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="event ingestion is still in progress",
    )


async def ingest_detection(
    db: Session,
    *,
    device_id: str,
    submission: DetectionSubmission,
    image,
    storage,
    max_size: int,
    claim_lease_seconds: float = DEFAULT_CLAIM_LEASE_SECONDS,
) -> tuple[DetectedPothole, bool]:
    """Claim, validate, store, and persist one event without an upload race."""
    object_name = object_name_for(
        device_id,
        submission,
        image.content_type if image.content_type in CONTENT_TYPE_EXTENSIONS else "image/jpeg",
    )
    claimed = False
    claim_token = None
    detection_id = None
    if submission.client_event_id:
        detection, claimed, claim_token, detection_id = _claim_event(
            db,
            device_id=device_id,
            submission=submission,
            object_name=object_name,
            lease_seconds=claim_lease_seconds,
        )
        if not claimed:
            if detection.ingestion_status != "claiming":
                return detection, True
            detection, claimed, claim_token, detection_id = (
                await _wait_or_take_over_claim(
                    db,
                    device_id=device_id,
                    submission=submission,
                    object_name=object_name,
                    lease_seconds=claim_lease_seconds,
                )
            )
            if not claimed:
                return detection, True

    try:
        image_content, content_type = await read_evidence(
            image, submission, max_size=max_size
        )
    except Exception:
        if claimed:
            _discard_claim(db, detection_id, claim_token)
        raise

    if not submission.client_event_id:
        object_name = object_name_for(device_id, submission, content_type)

    try:
        image_url = storage.upload_file(
            file_content=image_content,
            object_name=object_name,
            content_type=content_type,
        )
    except Exception:
        logger.exception(
            "Evidence upload failed for device='%s' event='%s'",
            device_id,
            submission.client_event_id,
        )
        if claimed:
            _discard_claim(
                db,
                detection_id,
                claim_token,
                storage=storage,
                object_name=object_name,
            )
        else:
            try:
                storage.delete_file(object_name)
            except Exception:
                logger.exception("Failed to clean incomplete evidence object '%s'", object_name)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to upload evidence image",
        )

    if not submission.client_event_id:
        detection = create_detection(
            db,
            device_id=device_id,
            submission=submission,
            image_ref=image_url,
        )
        detection_id = detection.id
    else:
        detection = (
            db.query(DetectedPothole)
            .filter(
                DetectedPothole.id == detection_id,
                DetectedPothole.ingestion_status == "claiming",
                DetectedPothole.ingestion_claim_token == claim_token,
            )
            .with_for_update()
            .populate_existing()
            .first()
        )
        if detection is None:
            db.expire_all()
            current = find_existing(db, device_id, submission.client_event_id)
            if current is not None and current.ingestion_status != "claiming":
                return current, True
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="event claim changed during evidence upload",
            )
        detection.image_ref = image_url
        detection.ingestion_status = "accepted"
        detection.ingestion_claim_token = None
        detection.ingestion_claimed_at = None
        if submission.surface_type in {
            RoadSurface.ASPHALT.value,
            RoadSurface.CONCRETE.value,
        }:
            detection.recommendation_job = RecommendationJob()

    try:
        db.commit()
    except Exception:
        db.rollback()
        if submission.client_event_id:
            state = _fresh_event_state(db, device_id, submission.client_event_id)
            if state is not None and state[1] == "accepted":
                db.expire_all()
                accepted = find_existing(db, device_id, submission.client_event_id)
                if accepted is not None:
                    return accepted, False
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="accepted event is no longer available",
                )
            if state is not None and state[2] == claim_token:
                _discard_claim(
                    db,
                    detection_id,
                    claim_token,
                    storage=storage,
                    object_name=object_name,
                )
        else:
            try:
                storage.delete_file(object_name)
            except Exception:
                logger.exception("Failed to compensate evidence object '%s'", object_name)
        raise

    try:
        db.refresh(detection)
    except Exception:
        logger.exception("Detection committed but refresh failed for '%s'", detection_id)
        raise
    return detection, False
