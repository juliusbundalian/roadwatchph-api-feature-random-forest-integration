"""Token-fenced durable execution for asynchronous recommendation jobs."""

from __future__ import annotations

import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session, selectinload

from app.models import DetectedPothole, RecommendationJob, utcnow
from app.services import prediction_engine


LEASE_SECONDS = 300
POLL_SECONDS = 2
MAX_ERROR_LENGTH = 500
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class JobClaim:
    job_id: str
    detection_id: str
    claim_token: str
    attempt_count: int


def _eligible(now):
    return and_(
        RecommendationJob.next_attempt_at <= now,
        or_(
            RecommendationJob.state.in_(("pending", "retry")),
            and_(
                RecommendationJob.state == "processing",
                RecommendationJob.lease_expires_at <= now,
            ),
        ),
    )


def _lease_one(db: Session) -> JobClaim | None:
    """Elect one owner in a short transaction and release every row lock."""
    now = utcnow()
    candidate = (
        db.query(RecommendationJob)
        .filter(_eligible(now))
        .order_by(
            RecommendationJob.next_attempt_at,
            RecommendationJob.created_at,
            RecommendationJob.id,
        )
        .with_for_update(skip_locked=True)
        .first()
    )
    if candidate is None:
        db.rollback()
        return None

    token = str(uuid.uuid4())
    claimed_attempt = candidate.attempt_count + 1
    job_id = candidate.id
    detection_id = candidate.detected_pothole_id
    updated = (
        db.query(RecommendationJob)
        .filter(RecommendationJob.id == job_id, _eligible(now))
        .update(
            {
                RecommendationJob.state: "processing",
                RecommendationJob.attempt_count: claimed_attempt,
                RecommendationJob.claim_token: token,
                RecommendationJob.lease_expires_at: now + timedelta(seconds=LEASE_SECONDS),
                RecommendationJob.last_error: None,
                RecommendationJob.updated_at: now,
            },
            synchronize_session=False,
        )
    )
    if updated != 1:
        db.rollback()
        return None
    db.commit()
    return JobClaim(job_id, detection_id, token, claimed_attempt)


def _safe_error(exc: Exception) -> str:
    raw = str(exc) or type(exc).__name__
    visible = "".join(
        " " if unicodedata.category(character).startswith("C") else character
        for character in raw
    )
    return re.sub(r"\s+", " ", visible).strip()[:MAX_ERROR_LENGTH]


def _snapshot_input(db: Session, claim: JobClaim):
    detection = (
        db.query(DetectedPothole)
        .options(selectinload(DetectedPothole.info))
        .filter(DetectedPothole.id == claim.detection_id)
        .one()
    )
    source = prediction_engine.recommendation_input(detection)
    # End the read transaction without rolling back a shared connection.  The
    # worker now holds only primitive values while the model runs.
    db.commit()
    return source


def _lock_detection_then_job(db: Session, claim: JobClaim):
    """Canonical lock order for every worker transaction touching both rows."""
    detection = (
        db.query(DetectedPothole)
        .filter(DetectedPothole.id == claim.detection_id)
        .with_for_update()
        .one_or_none()
    )
    if detection is None:
        db.rollback()
        return None, None
    job = (
        db.query(RecommendationJob)
        .filter(RecommendationJob.id == claim.job_id)
        # Bulk claim/fence updates intentionally bypass the identity map.  A
        # long-lived worker session must reload the database-owned fence.
        .populate_existing()
        .with_for_update()
        .one_or_none()
    )
    return detection, job


def _owns(job: RecommendationJob | None, claim: JobClaim) -> bool:
    return bool(
        job is not None
        and job.state == "processing"
        and job.claim_token == claim.claim_token
        and job.attempt_count == claim.attempt_count
    )


def _publish_claim(
    db: Session,
    claim: JobClaim,
    decision: prediction_engine.RecommendationDecision,
) -> bool:
    """Publish and complete atomically, or discard work after a lost fence."""
    db.rollback()
    detection, job = _lock_detection_then_job(db, claim)
    if not _owns(job, claim):
        logger.info(
            "Discarding stale recommendation result: job_id='%s' claim_token='%s' active_token='%s' state='%s' attempt=%s active_attempt=%s",
            claim.job_id,
            claim.claim_token,
            getattr(job, "claim_token", None),
            getattr(job, "state", None),
            claim.attempt_count,
            getattr(job, "attempt_count", None),
        )
        db.rollback()
        return False
    prediction_engine.publish_recommendation(db, detection, decision)
    completed = (
        db.query(RecommendationJob)
        .filter(
            RecommendationJob.id == claim.job_id,
            RecommendationJob.state == "processing",
            RecommendationJob.claim_token == claim.claim_token,
            RecommendationJob.attempt_count == claim.attempt_count,
        )
        .update(
            {
                RecommendationJob.state: "completed",
                RecommendationJob.claim_token: None,
                RecommendationJob.lease_expires_at: None,
                RecommendationJob.last_error: None,
                RecommendationJob.updated_at: utcnow(),
            },
            synchronize_session=False,
        )
    )
    if completed != 1:
        db.rollback()
        return False
    db.commit()
    return True


def _retry_claim(db: Session, claim: JobClaim, exc: Exception) -> bool:
    """Record failure only while this worker still owns the token fence."""
    db.rollback()
    _, job = _lock_detection_then_job(db, claim)
    if not _owns(job, claim):
        db.rollback()
        return False
    delay = min(3600, 30 * 2 ** min(claim.attempt_count - 1, 7))
    retried = (
        db.query(RecommendationJob)
        .filter(
            RecommendationJob.id == claim.job_id,
            RecommendationJob.state == "processing",
            RecommendationJob.claim_token == claim.claim_token,
            RecommendationJob.attempt_count == claim.attempt_count,
        )
        .update(
            {
                RecommendationJob.state: "retry",
                RecommendationJob.claim_token: None,
                RecommendationJob.next_attempt_at: utcnow() + timedelta(seconds=delay),
                RecommendationJob.lease_expires_at: None,
                RecommendationJob.last_error: _safe_error(exc),
                RecommendationJob.updated_at: utcnow(),
            },
            synchronize_session=False,
        )
    )
    if retried != 1:
        db.rollback()
        return False
    db.commit()
    return True


def process_one(db: Session) -> bool:
    """Claim and process one job; stale results are safely discarded.

    Retry attempts remain unlimited with one-hour capped exponential backoff.
    """
    claim = _lease_one(db)
    if claim is None:
        return False
    try:
        source = _snapshot_input(db, claim)
        decision = prediction_engine.compute_recommendation(source)
        _publish_claim(db, claim, decision)
    except Exception as exc:
        logger.warning(
            "Recommendation job failed: job_id='%s' error='%s'",
            claim.job_id,
            _safe_error(exc),
        )
        _retry_claim(db, claim, exc)
    return True
