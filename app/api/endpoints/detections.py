import base64
import logging
import uuid
from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, File, UploadFile, Form, Query, Response, status
from sqlalchemy.orm import Session
from ...database import get_db
from ...models import Device, DetectedPothole, PotholeInfo, RecommendationJob, RepairRecommendation
from ...schemas import BatchDetectionItem, DetectionIngestionResponse, DetectedPotholeResponse, DetectedPotholeUpdate, SurfaceReviewRequest
from ...services.auth import get_current_device, require_operator
from ...services.audit import record_audit
from ...services.s3 import s3_service
from ...services.ml_model import ml_service
# Kept as a compatibility patch point for callers/tests proving ingestion does
# not invoke the legacy synchronous assessment path.
from ...services.prediction_engine import run_repair_assessment
from ...domain import severity_for_depth
from ...services.ingestion import (
    ingest_detection,
    normalize_submission,
)

logger = logging.getLogger(__name__)

MAX_IMAGE_SIZE = 10 * 1024 * 1024  # 10MB
router = APIRouter()


def ingestion_response(
    pothole: DetectedPothole, *, duplicate: bool
) -> DetectionIngestionResponse:
    persisted = DetectedPotholeResponse.model_validate(pothole)
    return DetectionIngestionResponse.model_validate(
        {**persisted.model_dump(), "duplicate": duplicate}
    )


@router.post("", response_model=DetectionIngestionResponse, status_code=status.HTTP_201_CREATED)
async def submit_detection(
    response: Response,
    detected_at: str = Form(...),
    lat: str = Form(...),
    lng: str = Form(...),
    accuracy_m: str = Form(...),
    model_version: str = Form(...),
    area_cm2: str = Form(...),
    diameter_cm: str = Form(...),
    depth_cm: str = Form(...),
    segmentation_confidence: str = Form(...),
    image: UploadFile = File(...),
    client_event_id: Optional[str] = Form(None),
    scene_id: Optional[str] = Form(None),
    antenna_lat: Optional[str] = Form(None),
    antenna_lng: Optional[str] = Form(None),
    gps_fix_age_ms: Optional[str] = Form(None),
    gps_quality: Optional[str] = Form(None),
    satellite_count: Optional[str] = Form(None),
    hdop: Optional[str] = Form(None),
    heading_deg: Optional[str] = Form(None),
    pothole_offset_east_m: Optional[str] = Form(None),
    pothole_offset_north_m: Optional[str] = Form(None),
    coordinates_corrected: Optional[str] = Form(None),
    max_depth_cm: Optional[str] = Form(None),
    edge_severity_level: Optional[str] = Form(None),
    surface_type: Optional[str] = Form(None),
    surface_source: Optional[str] = Form(None),
    measurement_confidence: Optional[str] = Form(None),
    calibration_version: Optional[str] = Form(None),
    depth_model_version: Optional[str] = Form(None),
    measurement_method: Optional[str] = Form(None),
    evidence_sha256: Optional[str] = Form(None),
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db)
):
    """Persist one authenticated event and enqueue any eligible recommendation."""
    submission = normalize_submission(
        client_event_id=client_event_id,
        scene_id=scene_id,
        detected_at=detected_at,
        lat=lat,
        lng=lng,
        accuracy_m=accuracy_m,
        antenna_lat=antenna_lat,
        antenna_lng=antenna_lng,
        gps_fix_age_ms=gps_fix_age_ms,
        gps_quality=gps_quality,
        satellite_count=satellite_count,
        hdop=hdop,
        heading_deg=heading_deg,
        pothole_offset_east_m=pothole_offset_east_m,
        pothole_offset_north_m=pothole_offset_north_m,
        coordinates_corrected=coordinates_corrected,
        model_version=model_version,
        area_cm2=area_cm2,
        diameter_cm=diameter_cm,
        depth_cm=depth_cm,
        max_depth_cm=max_depth_cm,
        edge_severity_level=edge_severity_level,
        segmentation_confidence=segmentation_confidence,
        surface_type=surface_type,
        surface_source=surface_source,
        measurement_confidence=measurement_confidence,
        calibration_version=calibration_version,
        depth_model_version=depth_model_version,
        measurement_method=measurement_method,
        evidence_sha256=evidence_sha256,
    )

    device_id = device.device_id
    try:
        pothole, duplicate = await ingest_detection(
            db,
            device_id=device_id,
            submission=submission,
            image=image,
            storage=s3_service,
            max_size=MAX_IMAGE_SIZE,
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Detection ingestion failed for device='%s'", device_id)
        raise

    response.status_code = status.HTTP_200_OK if duplicate else status.HTTP_201_CREATED
    return ingestion_response(pothole, duplicate=duplicate)


@router.post("/batch", status_code=status.HTTP_201_CREATED)
def submit_batch_detections(
    batch_in: List[BatchDetectionItem],
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db)
):
    """
    Submit multiple detections (offline sync).
    Each item contains base64 encoded image instead of multipart upload file.
    """
    logger.info("Batch submission: %d items for device='%s'", len(batch_in), device.device_id)
    processed_count = 0
    for item in batch_in:
        pothole_id = str(uuid.uuid4())
        
        # Decode base64 image
        try:
            image_data = base64.b64decode(item.image_base64)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid base64 image string for item at index {processed_count}"
            )

        if len(image_data) > MAX_IMAGE_SIZE:
            raise HTTPException(
                status_code=400,
                detail=f"Decoded image at index {processed_count} exceeds {MAX_IMAGE_SIZE // (1024*1024)}MB limit"
            )

        # Upload image
        image_ref = f"detections/{pothole_id}.jpg"
        image_url = s3_service.upload_file(
            file_content=image_data,
            object_name=image_ref,
            content_type="image/jpeg"
        )

        # Create records
        pothole = DetectedPothole(
            id=pothole_id,
            device_id=device.device_id,
            detected_at=item.detected_at,
            lat=item.lat,
            lng=item.lng,
            accuracy_m=item.accuracy_m,
            image_ref=image_url,
            model_version=item.model_version,
            status="received",
            surface_type="unknown",
            ingestion_status="accepted",
            measurement_status="valid",
            recommendation_status="needs_surface_review",
        )
        db.add(pothole)
        
        severity = ml_service.get_severity_class(item.depth_cm)
        info = PotholeInfo(
            detected_pothole_id=pothole_id,
            area_cm2=item.area_cm2,
            diameter_cm=item.diameter_cm,
            depth_cm=item.depth_cm,
            severity_class=severity,
            severity_level=severity_for_depth(item.depth_cm).value,
            segmentation_confidence=item.segmentation_confidence
        )
        db.add(info)

        processed_count += 1
    db.commit()
    logger.info("Batch complete: %d/%d processed", processed_count, len(batch_in))
    return {"processed": processed_count}


@router.get("", response_model=List[DetectedPotholeResponse])
def list_detections(
    device_id: Optional[str] = Query(None),
    severity: Optional[str] = Query(None, enum=["minor", "moderate", "severe"]),
    status: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db)
):
    """
    List detections, with support for filtering and pagination.
    """
    query = db.query(DetectedPothole).filter(DetectedPothole.deleted_at == None)
    
    if device_id:
        query = query.filter(DetectedPothole.device_id == device_id)
    if status:
        query = query.filter(DetectedPothole.status == status)
    if severity:
        query = query.join(PotholeInfo).filter(PotholeInfo.severity_class == severity)
        
    detections = query.order_by(DetectedPothole.detected_at.desc()).offset(offset).limit(limit).all()
    logger.info("Listed %d detection(s) [device_id=%s severity=%s status=%s]", len(detections), device_id, severity, status)
    return detections


@router.get("/{id}", response_model=DetectedPotholeResponse)
def get_detection(id: str, db: Session = Depends(get_db)):
    """
    Retrieve details of a single pothole detection including its info and prediction.
    """
    pothole = db.query(DetectedPothole).filter(
        DetectedPothole.id == id,
        DetectedPothole.deleted_at == None,
    ).first()
    if not pothole:
        logger.warning("Detection not found: id='%s'", id)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Pothole detection not found with ID: {id}"
        )
    logger.info("Detection fetched: id='%s' status='%s' device='%s'", id, pothole.status, pothole.device_id)
    return pothole


@router.patch("/{id}/review", response_model=DetectedPotholeResponse)
def review_detection_surface(
    id: str,
    review: SurfaceReviewRequest,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """Record an operator-confirmed road surface and invalidate stale work."""
    try:
        pothole = db.query(DetectedPothole).filter(
            DetectedPothole.id == id,
            DetectedPothole.deleted_at.is_(None),
        ).with_for_update().first()
        if pothole is None:
            raise HTTPException(status_code=404, detail="Pothole detection not found")

        job = db.query(RecommendationJob).filter(
            RecommendationJob.detected_pothole_id == id
        ).with_for_update().first()
        if job is None:
            job = RecommendationJob(detected_pothole_id=id)
            db.add(job)

        previous_job_state = job.state
        previous_snapshot = {
            "surface_type": pothole.surface_type,
            "surface_source": pothole.surface_source,
            "recommendation_status": pothole.recommendation_status,
            "job_state": previous_job_state,
        }
        changes = (
            ("surface_type", pothole.surface_type, review.surface_type),
            ("surface_source", pothole.surface_source, "operator_review"),
            ("recommendation_status", pothole.recommendation_status, "pending"),
        )
        pothole.surface_type = review.surface_type
        pothole.surface_source = "operator_review"
        pothole.recommendation_status = "pending"
        now = datetime.now(timezone.utc)
        job.state = "pending"
        job.claim_token = None
        job.next_attempt_at = now
        job.lease_expires_at = None
        job.last_error = None
        job.updated_at = now
        record_audit(
            db,
            detection_id=id,
            resource_type="detection",
            resource_id=id,
            actor=operator,
            action="surface_review_requested",
            field="review_request",
            previous_value=previous_snapshot,
            new_value={
                "surface_type": review.surface_type,
                "surface_source": "operator_review",
                "recommendation_status": "pending",
                "job_state": "pending",
            },
            reason=review.reason,
        )
        for field, previous, new in changes:
            if previous != new:
                record_audit(
                    db,
                    detection_id=id,
                    resource_type="detection",
                    resource_id=id,
                    actor=operator,
                    action="surface_review",
                    field=field,
                    previous_value=previous,
                    new_value=new,
                    reason=review.reason,
                )
        current_recommendations = db.query(RepairRecommendation).filter(
            RepairRecommendation.detected_pothole_id == id,
            RepairRecommendation.is_current.is_(True),
            RepairRecommendation.deleted_at.is_(None),
        ).order_by(RepairRecommendation.version).with_for_update().all()
        for recommendation in current_recommendations:
            recommendation.is_current = False
            recommendation.updated_at = now
            record_audit(
                db,
                detection_id=id,
                resource_type="detection",
                resource_id=id,
                actor=operator,
                action="recommendation_invalidate",
                field=f"recommendations.v{recommendation.version}.is_current",
                previous_value={"version": recommendation.version, "is_current": True},
                new_value={"version": recommendation.version, "is_current": False},
                reason=review.reason,
            )
        db.commit()
        db.refresh(pothole)
        return pothole
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.exception("Surface review failed: detection_id='%s'", id)
        raise HTTPException(status_code=500, detail="Surface review failed")

@router.patch("/{id}", response_model=DetectedPotholeResponse)
def update_detection(id: str, update_in: DetectedPotholeUpdate, db: Session = Depends(get_db)):
    """Update detection fields and optionally re-run prediction if dimensions changed."""
    pothole = db.query(DetectedPothole).filter(
        DetectedPothole.id == id,
        DetectedPothole.deleted_at == None,
    ).with_for_update().first()
    if not pothole:
        logger.warning("Detection not found for update: id='%s'", id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pothole detection not found")

    if update_in.lat is not None:
        pothole.lat = update_in.lat
    if update_in.lng is not None:
        pothole.lng = update_in.lng
    if update_in.accuracy_m is not None:
        pothole.accuracy_m = update_in.accuracy_m
    if update_in.model_version is not None:
        pothole.model_version = update_in.model_version
    if update_in.status is not None:
        pothole.status = update_in.status

    should_rerun = False
    if update_in.info:
        info = pothole.info
        if info:
            if update_in.info.area_cm2 is not None:
                info.area_cm2 = update_in.info.area_cm2
                should_rerun = True
            if update_in.info.diameter_cm is not None:
                info.diameter_cm = update_in.info.diameter_cm
                should_rerun = True
            if update_in.info.depth_cm is not None:
                info.depth_cm = update_in.info.depth_cm
                info.severity_class = ml_service.get_severity_class(update_in.info.depth_cm)
                should_rerun = True
            if update_in.info.segmentation_confidence is not None:
                info.segmentation_confidence = update_in.info.segmentation_confidence

    if should_rerun:
        info.severity_level = severity_for_depth(info.depth_cm).value
        if pothole.surface_type in {"asphalt", "concrete"}:
            job = pothole.recommendation_job
            if job is None:
                job = RecommendationJob()
                pothole.recommendation_job = job
            job.state = "pending"
            job.claim_token = None
            job.next_attempt_at = datetime.now(timezone.utc)
            job.lease_expires_at = None
            job.last_error = None
            pothole.recommendation_status = "pending"
        else:
            pothole.recommendation_status = "needs_surface_review"

    db.commit()
    db.refresh(pothole)

    logger.info("Detection updated: id='%s'", id)
    return pothole

@router.delete("/{id}", status_code=status.HTTP_200_OK)
def delete_detection(id: str, db: Session = Depends(get_db)):
    """Soft-delete a pothole detection. Cascades to its report and prediction."""
    pothole = db.query(DetectedPothole).filter(
        DetectedPothole.id == id,
        DetectedPothole.deleted_at == None,
    ).with_for_update().first()
    if not pothole:
        logger.warning("Detection not found for delete: id='%s'", id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pothole detection not found")
    now = datetime.utcnow()
    pothole.deleted_at = now
    if pothole.report:
        pothole.report.deleted_at = now
    if pothole.prediction:
        pothole.prediction.deleted_at = now
    if pothole.recommendation_job:
        pothole.recommendation_job.state = "cancelled"
        pothole.recommendation_job.claim_token = None
        pothole.recommendation_job.lease_expires_at = None
    for recommendation in pothole.recommendations:
        recommendation.deleted_at = datetime.now(timezone.utc)
        recommendation.is_current = False
    db.commit()
    logger.info("Detection soft-deleted: id='%s'", id)
    return {"deleted": True}
