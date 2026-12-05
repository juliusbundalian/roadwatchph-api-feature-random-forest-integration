"""Legacy prediction compatibility views over recommendation history."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.endpoints.recommendations import queue_retry
from app.database import get_db
from app.models import DetectedPothole, RepairPrediction, RepairRecommendation
from app.schemas import RecommendationJobResponse, RepairPredictionResponse
from app.services.auth import require_operator


router = APIRouter()


def _current_recommendation(db: Session, detection_id: str):
    return (
        db.query(RepairRecommendation)
        .join(DetectedPothole, DetectedPothole.id == RepairRecommendation.detected_pothole_id)
        .filter(
            RepairRecommendation.detected_pothole_id == detection_id,
            RepairRecommendation.is_current.is_(True),
            RepairRecommendation.deleted_at.is_(None),
            DetectedPothole.deleted_at.is_(None),
        )
        .order_by(RepairRecommendation.version.desc())
        .first()
    )


def _legacy_view(recommendation: RepairRecommendation) -> RepairPredictionResponse:
    return RepairPredictionResponse(
        repair_method=recommendation.repair_method or "needs_review",
        labor_cost=recommendation.labor_cost,
        materials_cost=recommendation.materials_cost,
        total_cost=recommendation.total_cost,
        confidence=recommendation.confidence or 0.0,
        predicted_at=recommendation.created_at,
        model_version=recommendation.model_version or "unavailable",
        repair_materials=[],
    )


@router.get("/{detection_id}", response_model=RepairPredictionResponse)
def get_prediction(detection_id: str, db: Session = Depends(get_db)):
    recommendation = _current_recommendation(db, detection_id)
    if recommendation is not None:
        return _legacy_view(recommendation)

    # Preserve read compatibility for pre-migration prediction records.
    prediction = (
        db.query(RepairPrediction)
        .join(DetectedPothole, DetectedPothole.id == RepairPrediction.detected_pothole_id)
        .filter(
            RepairPrediction.detected_pothole_id == detection_id,
            RepairPrediction.deleted_at.is_(None),
            DetectedPothole.deleted_at.is_(None),
        )
        .first()
    )
    if prediction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Prediction not found for detection ID: {detection_id}",
        )
    return prediction


@router.post(
    "/{detection_id}",
    response_model=RecommendationJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def run_prediction(
    detection_id: str,
    _operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """Compatibility retry route; generation remains asynchronous."""
    return queue_retry(db, detection_id)


@router.delete("/{detection_id}", status_code=status.HTTP_200_OK)
def delete_prediction(
    detection_id: str,
    _operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    recommendation = _current_recommendation(db, detection_id)
    if recommendation is not None:
        recommendation.deleted_at = datetime.now(timezone.utc)
        recommendation.is_current = False
        db.commit()
        return {"deleted": True}
    prediction = db.query(RepairPrediction).filter(
        RepairPrediction.detected_pothole_id == detection_id,
        RepairPrediction.deleted_at.is_(None),
    ).first()
    if prediction is None:
        raise HTTPException(status_code=404, detail="Prediction not found")
    prediction.deleted_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    return {"deleted": True}
