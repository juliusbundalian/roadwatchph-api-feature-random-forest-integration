"""Recommendation history and explicit operator retry endpoints."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.models import (
    DetectedPothole,
    RecommendationJob,
    RepairRecommendation,
    utcnow,
)
from app.schemas import RecommendationJobResponse, RepairRecommendationResponse
from app.services.auth import require_operator


router = APIRouter()


@router.get("/{detection_id}", response_model=list[RepairRecommendationResponse])
def get_recommendation_history(
    detection_id: str, db: Session = Depends(get_db)
):
    detection = db.query(DetectedPothole.id).filter(
        DetectedPothole.id == detection_id,
        DetectedPothole.deleted_at.is_(None),
    ).first()
    if detection is None:
        raise HTTPException(status_code=404, detail="Detection not found")
    return (
        db.query(RepairRecommendation)
        .options(selectinload(RepairRecommendation.materials))
        .filter(
            RepairRecommendation.detected_pothole_id == detection_id,
            RepairRecommendation.deleted_at.is_(None),
        )
        .order_by(
            RepairRecommendation.is_current.desc(),
            RepairRecommendation.version.desc(),
        )
        .all()
    )


def queue_retry(db: Session, detection_id: str) -> RecommendationJob:
    detection = db.query(DetectedPothole).filter(
        DetectedPothole.id == detection_id,
        DetectedPothole.deleted_at.is_(None),
    ).with_for_update().first()
    if detection is None:
        raise HTTPException(status_code=404, detail="Detection not found")
    job = db.query(RecommendationJob).filter_by(
        detected_pothole_id=detection_id
    ).with_for_update().first()
    now = utcnow()
    if job is None:
        job = RecommendationJob(detected_pothole_id=detection_id)
        db.add(job)
    job.state = "pending"
    job.claim_token = None
    job.next_attempt_at = now
    job.lease_expires_at = None
    job.last_error = None
    job.updated_at = now
    detection.recommendation_status = "pending"
    db.commit()
    db.refresh(job)
    return job


@router.post(
    "/{detection_id}/retry",
    response_model=RecommendationJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_recommendation(
    detection_id: str,
    _operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    return queue_retry(db, detection_id)
