"""Small helpers for writing append-only operator audit events."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum

from sqlalchemy.orm import Session

from app.models import AuditEvent


def audit_value(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def record_audit(
    db: Session,
    *,
    resource_type: str,
    resource_id: str,
    actor: str,
    action: str,
    field: str,
    previous_value=None,
    new_value=None,
    reason: str | None = None,
    detection_id: str | None = None,
) -> None:
    db.add(AuditEvent(
        detection_id=detection_id,
        resource_type=resource_type,
        resource_id=resource_id,
        actor=actor,
        action=action,
        field=field,
        previous_value=audit_value(previous_value),
        new_value=audit_value(new_value),
        reason=reason,
    ))
