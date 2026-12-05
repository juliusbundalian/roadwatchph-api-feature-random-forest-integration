"""Operator-managed actual repair outcomes and validation."""

from __future__ import annotations

import uuid
from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import DetectedPothole, RepairOutcome, utcnow
from app.schemas import (
    ActualMaterialLineCreate,
    OutcomeValidationRequest,
    RepairOutcomeCreate,
    RepairOutcomeResponse,
    RepairOutcomeUpdate,
)
from app.services.audit import audit_value, record_audit
from app.services.auth import require_operator


router = APIRouter()
MONEY_QUANTUM = Decimal("0.01")
MAX_MONEY = Decimal("999999999999.99")


def _public_not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Repair outcome not found")


def _normalize_materials(lines: list[ActualMaterialLineCreate]) -> list[dict]:
    normalized = []
    for line in lines:
        subtotal = (line.quantity * line.unit_price).quantize(
            MONEY_QUANTUM, rounding=ROUND_HALF_UP
        )
        if subtotal > MAX_MONEY:
            raise HTTPException(status_code=422, detail="Material subtotal exceeds capacity")
        normalized.append({
            "material_code": line.material_code,
            "name": line.name,
            "unit": line.unit,
            "quantity": f"{line.quantity:.4f}",
            "unit_price": f"{line.unit_price:.2f}",
            "subtotal": f"{subtotal:.2f}",
        })
    return normalized


def _calculate_total(material: Decimal | None, labor: Decimal | None) -> Decimal | None:
    if material is None or labor is None:
        return None
    total = material + labor
    if total > MAX_MONEY:
        raise HTTPException(status_code=422, detail="Actual total cost exceeds capacity")
    return total.quantize(MONEY_QUANTUM)


def _get_visible_outcome(db: Session, outcome_id: str) -> RepairOutcome:
    row = db.query(RepairOutcome).join(DetectedPothole).filter(
        RepairOutcome.id == outcome_id,
        RepairOutcome.deleted_at.is_(None),
        DetectedPothole.deleted_at.is_(None),
    ).first()
    if row is None:
        raise _public_not_found()
    return row


def _lock_detection_then_outcome(db: Session, outcome_id: str) -> RepairOutcome:
    # The initial lookup only discovers the immutable parent id. Mutations then
    # lock every aggregate in the same parent-before-child order.
    located = db.query(
        RepairOutcome.detected_pothole_id
    ).filter(
        RepairOutcome.id == outcome_id,
        RepairOutcome.deleted_at.is_(None),
    ).first()
    if located is None:
        raise _public_not_found()
    detection = db.query(DetectedPothole).filter(
        DetectedPothole.id == located[0],
        DetectedPothole.deleted_at.is_(None),
    ).with_for_update().first()
    if detection is None:
        raise _public_not_found()
    outcome = db.query(RepairOutcome).filter(
        RepairOutcome.id == outcome_id,
        RepairOutcome.detected_pothole_id == detection.id,
        RepairOutcome.deleted_at.is_(None),
    ).with_for_update().first()
    if outcome is None:
        raise _public_not_found()
    return outcome


def _commit(db: Session, *, conflict_detail: str = "Repair outcome mutation failed") -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=conflict_detail)


@router.get("", response_model=list[RepairOutcomeResponse])
def list_outcomes(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    return db.query(RepairOutcome).join(DetectedPothole).filter(
        RepairOutcome.deleted_at.is_(None),
        DetectedPothole.deleted_at.is_(None),
    ).order_by(
        RepairOutcome.created_at.desc(), RepairOutcome.id
    ).offset(offset).limit(limit).all()


@router.get("/{outcome_id}", response_model=RepairOutcomeResponse)
def get_outcome(
    outcome_id: str,
    _operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    return _get_visible_outcome(db, outcome_id)


@router.post(
    "/{detection_id}",
    response_model=RepairOutcomeResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_outcome(
    detection_id: str,
    payload: RepairOutcomeCreate,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    detection = db.query(DetectedPothole).filter(
        DetectedPothole.id == detection_id,
        DetectedPothole.deleted_at.is_(None),
    ).with_for_update().first()
    if detection is None:
        raise HTTPException(status_code=404, detail="Detection not found")
    existing = db.query(RepairOutcome.id).filter_by(
        detected_pothole_id=detection.id
    ).first()
    if existing is not None:
        raise HTTPException(
            status_code=409, detail="Repair outcome already exists for detection"
        )

    values = payload.model_dump(exclude={"actual_materials"})
    values["actual_method"] = payload.actual_method.value
    values["actual_materials"] = _normalize_materials(payload.actual_materials)
    values["actual_total_cost"] = _calculate_total(
        payload.actual_material_cost, payload.actual_labor_cost
    )
    outcome = RepairOutcome(
        id=str(uuid.uuid4()),
        detected_pothole_id=detection.id,
        **values,
        validation_status="unreviewed",
        training_eligible=False,
    )
    db.add(outcome)
    for field, value in values.items():
        record_audit(
            db,
            resource_type="repair_outcome",
            resource_id=outcome.id,
            detection_id=detection.id,
            actor=operator,
            action="outcome_create",
            field=field,
            new_value=value,
        )
    _commit(db, conflict_detail="Repair outcome already exists for detection")
    db.refresh(outcome)
    return outcome


@router.patch("/{outcome_id}", response_model=RepairOutcomeResponse)
def update_outcome(
    outcome_id: str,
    payload: RepairOutcomeUpdate,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    outcome = _lock_detection_then_outcome(db, outcome_id)
    changes = payload.model_dump(exclude_unset=True, exclude={"reason", "actual_materials"})
    if "actual_method" in changes and changes["actual_method"] is not None:
        changes["actual_method"] = changes["actual_method"].value
    if "actual_materials" in payload.model_fields_set:
        changes["actual_materials"] = _normalize_materials(payload.actual_materials or [])

    material_cost = changes.get("actual_material_cost", outcome.actual_material_cost)
    labor_cost = changes.get("actual_labor_cost", outcome.actual_labor_cost)
    changes["actual_total_cost"] = _calculate_total(material_cost, labor_cost)

    effective = {
        field: value for field, value in changes.items()
        if audit_value(getattr(outcome, field)) != audit_value(value)
    }
    if not effective:
        raise HTTPException(status_code=409, detail="No outcome fields changed")

    for field, value in effective.items():
        previous = getattr(outcome, field)
        setattr(outcome, field, value)
        record_audit(
            db,
            resource_type="repair_outcome",
            resource_id=outcome.id,
            detection_id=outcome.detected_pothole_id,
            actor=operator,
            action="outcome_update",
            field=field,
            previous_value=previous,
            new_value=value,
            reason=payload.reason,
        )

    if outcome.validation_status == "validated":
        reset_values = {
            "validation_status": "unreviewed",
            "training_eligible": False,
            "validated_by": None,
            "validated_at": None,
        }
        for field, value in reset_values.items():
            previous = getattr(outcome, field)
            setattr(outcome, field, value)
            record_audit(
                db,
                resource_type="repair_outcome",
                resource_id=outcome.id,
                detection_id=outcome.detected_pothole_id,
                actor=operator,
                action="outcome_validation_reset",
                field=field,
                previous_value=previous,
                new_value=value,
                reason=payload.reason,
            )
    outcome.updated_at = utcnow()
    _commit(db)
    db.refresh(outcome)
    return outcome


@router.post("/{outcome_id}/validate", response_model=RepairOutcomeResponse)
def validate_outcome(
    outcome_id: str,
    payload: OutcomeValidationRequest,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    outcome = _lock_detection_then_outcome(db, outcome_id)
    # Validation is idempotent: a retry does not rewrite provenance or append a
    # second indistinguishable audit record.
    if outcome.validation_status == "validated" and outcome.training_eligible:
        db.commit()
        db.refresh(outcome)
        return outcome

    outcome.validation_status = "validated"
    outcome.training_eligible = True
    outcome.validated_by = operator
    outcome.validated_at = utcnow()
    outcome.updated_at = outcome.validated_at
    record_audit(
        db,
        resource_type="repair_outcome",
        resource_id=outcome.id,
        detection_id=outcome.detected_pothole_id,
        actor=operator,
        action="outcome_validate",
        field="training_eligible",
        previous_value=False,
        new_value=True,
        reason=payload.reason,
    )
    _commit(db)
    db.refresh(outcome)
    return outcome
