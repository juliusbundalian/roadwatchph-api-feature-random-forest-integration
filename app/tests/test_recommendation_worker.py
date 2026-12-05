from __future__ import annotations

import importlib.util
import io
import threading
from decimal import Decimal
from unittest.mock import MagicMock
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.domain import RepairMethod
from app.models import (
    DetectedPothole,
    Device,
    PotholeInfo,
    RecommendationJob,
    RepairRecommendation,
    PriceCatalog,
    MaterialPrice,
    MethodLaborRate,
)
from app.services import prediction_engine
from app.services.recommendation_jobs import _lease_one, _publish_claim, process_one
from app.api.endpoints.predictions import get_prediction
from app.api.endpoints.detections import get_detection, update_detection
from app.api.endpoints.recommendations import (
    get_recommendation_history,
    queue_retry,
)
from app.services.auth import require_operator
from app.schemas import DetectedPotholeUpdate, PotholeInfoUpdate, RepairRecommendationResponse
from app import worker
from fastapi import HTTPException


@pytest.fixture
def worker_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'worker.sqlite'}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(Device(device_id="worker-device", label="Worker", api_key_hash="unused"))
    session.commit()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


def add_ready_detection(db, *, surface="asphalt", depth=6.0, job=True):
    detection = DetectedPothole(
        device_id="worker-device",
        client_event_id=f"event-{surface}-{depth}-{datetime.now().timestamp()}",
        detected_at=datetime.now(timezone.utc),
        lat=14.6,
        lng=121.0,
        accuracy_m=2.0,
        image_ref="/static/evidence.jpg",
        model_version="edge-v1",
        surface_type=surface,
        surface_source="configured",
        ingestion_status="accepted",
        measurement_status="valid",
        recommendation_status="pending",
    )
    detection.info = PotholeInfo(
        area_cm2=500.0,
        diameter_cm=25.0,
        depth_cm=depth,
        max_depth_cm=depth,
        severity_class="moderate",
        severity_level="medium",
        segmentation_confidence=0.9,
    )
    db.add(detection)
    db.flush()
    if job:
        db.add(RecommendationJob(detected_pothole_id=detection.id))
    db.commit()
    return detection


def test_detection_read_is_unlocked_but_mutation_locks_before_update():
    pothole = MagicMock()
    pothole.status = "pending"
    pothole.device_id = "worker-device"

    read_db = MagicMock()
    read_query = read_db.query.return_value
    read_query.filter.return_value = read_query
    read_query.first.return_value = pothole
    assert get_detection("detection-id", read_db) is pothole
    read_query.with_for_update.assert_not_called()

    update_db = MagicMock()
    update_query = update_db.query.return_value
    update_query.filter.return_value = update_query
    update_query.with_for_update.return_value = update_query
    update_query.first.return_value = pothole
    assert update_detection("detection-id", DetectedPotholeUpdate(), update_db) is pothole
    update_query.with_for_update.assert_called_once_with()


def as_utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def model_scores(**overrides):
    values = {method.value: 0.0 for method in RepairMethod}
    values.update(overrides)
    return values


def test_history_models_have_versioned_nullable_cost_contract():
    columns = RepairRecommendation.__table__.columns
    assert {
        "id", "detected_pothole_id", "version", "status", "repair_method",
        "confidence", "alternative_scores", "explanations", "rule_version",
        "model_version", "training_source", "formula_version", "catalog_version",
        "labor_cost", "materials_cost", "total_cost", "cost_status",
        "failure_reason", "is_current", "created_at", "updated_at", "deleted_at",
    } <= set(columns.keys())
    assert columns.labor_cost.nullable
    assert columns.materials_cost.nullable
    assert columns.total_cost.nullable
    assert any(
        set(constraint.columns.keys()) == {"detected_pothole_id", "version"}
        for constraint in RepairRecommendation.__table__.constraints
        if hasattr(constraint, "columns")
    )


def test_job_has_explicit_claim_fencing_token():
    column = RecommendationJob.__table__.columns.claim_token
    assert column.nullable is True
    assert isinstance(column.type.python_type(), str)


def test_migration_follows_actual_003a_revision():
    path = Path("migrations/versions/004_recommendation_history.py")
    spec = importlib.util.spec_from_file_location("migration_004", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    assert module.down_revision == "003a_detection_timestamp_utc"


def test_migration_partial_current_index_has_sqlite_and_postgres_predicates():
    path = Path("migrations/versions/004_recommendation_history.py")
    spec = importlib.util.spec_from_file_location("migration_004_predicates", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)

    class RecordingOperations:
        indexes = []

        @staticmethod
        def f(name):
            return name

        def create_index(self, name, *args, **kwargs):
            self.indexes.append((name, kwargs))

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    operations = RecordingOperations()
    module.op = operations
    module.upgrade()
    _, kwargs = next(
        item for item in operations.indexes
        if item[0] == "uq_repair_recommendations_one_current"
    )
    assert str(kwargs["postgresql_where"]) == "is_current AND deleted_at IS NULL"
    assert str(kwargs["sqlite_where"]) == "is_current = 1 AND deleted_at IS NULL"


def test_migration_compiles_sqlite_partial_unique_index():
    path = Path("migrations/versions/004_recommendation_history.py")
    spec = importlib.util.spec_from_file_location("migration_004_sqlite", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    output = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="sqlite",
        opts={"as_sql": True, "output_buffer": output},
    )
    module.op = Operations(context)
    module.upgrade()
    sql = output.getvalue()
    assert "ALTER TABLE recommendation_jobs ADD COLUMN claim_token VARCHAR" in sql
    assert "CREATE UNIQUE INDEX uq_repair_recommendations_one_current" in sql
    assert "WHERE is_current = 1 AND deleted_at IS NULL" in sql


def test_worker_creates_immutable_current_history(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db)
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "rank_methods",
        lambda features: model_scores(
            hot_mix_patching=0.60,
            cold_mix_patching=0.30,
            scaling_repair=0.10,
        ),
    )
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "metadata",
        {"model_version": "repair-method-bootstrap-v1", "training_source": "dpwh_rules_bootstrap"},
    )

    assert process_one(worker_db) is True
    row = worker_db.query(RepairRecommendation).filter_by(
        detected_pothole_id=detection.id
    ).one()
    assert row.version == 1
    assert row.training_source == "dpwh_rules_bootstrap"
    assert row.status == "preliminary"
    assert row.repair_method == RepairMethod.HOT_MIX_PATCHING.value
    assert row.alternative_scores == {
        RepairMethod.COLD_MIX_PATCHING.value: pytest.approx(1 / 3),
        RepairMethod.HOT_MIX_PATCHING.value: pytest.approx(2 / 3),
    }
    assert row.confidence == pytest.approx(2 / 3)
    assert row.cost_status == "unavailable"
    assert row.labor_cost is row.materials_cost is row.total_cost is None
    assert row.is_current is True
    worker_db.refresh(detection)
    assert detection.recommendation_status == "preliminary"
    assert detection.recommendation_job.state == "completed"


def test_worker_always_persists_quantities_and_only_validated_costs(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db, depth=6.2)
    detection.info.area_cm2 = 3500.0
    catalog = PriceCatalog(
        version="ncr-2026-q3", currency="PHP", region="NCR", source="validated schedule",
        effective_date=datetime(2026, 7, 1).date(), is_validated=True, is_active=True,
    )
    catalog.material_prices = [
        MaterialPrice(material_code="hot_mix_asphalt_kg", unit="kg", unit_price=65.50),
        MaterialPrice(material_code="tack_coat_l", unit="liter", unit_price=120.00),
    ]
    catalog.labor_rates = [MethodLaborRate(
        repair_method=RepairMethod.HOT_MIX_PATCHING.value,
        cost_per_m2=800, minimum_charge=500, is_validated=True,
    )]
    worker_db.add(catalog)
    worker_db.commit()
    monkeypatch.setenv("PRICE_CATALOG_REGION", " ncr ")
    monkeypatch.setenv("PRICE_CATALOG_CURRENCY", " php ")
    monkeypatch.setattr(prediction_engine.ml_service, "rank_methods", lambda features: model_scores(hot_mix_patching=1.0))
    monkeypatch.setattr(prediction_engine.ml_service, "metadata", {"model_version": "model-v1", "training_source": "source"})

    assert process_one(worker_db)
    worker_db.expire_all()
    row = worker_db.query(RepairRecommendation).filter_by(detected_pothole_id=detection.id).one()
    assert row.formula_version == "preliminary-material-formulas-v1"
    assert row.catalog_version == "ncr-2026-q3"
    assert row.cost_status == "available"
    assert row.total_cost == Decimal("4112.75")
    assert row.materials_cost == Decimal("3612.75")
    assert row.labor_cost == Decimal("500.00")
    assert [(line.material_code, line.quantity) for line in row.materials] == [
        ("hot_mix_asphalt_kg", Decimal("54.9000")),
        ("tack_coat_l", Decimal("0.1400")),
    ]
    payload = RepairRecommendationResponse.model_validate(row).model_dump(mode="json")
    assert payload["total_cost"] == "4112.75"
    assert payload["materials"][0]["quantity"] == "54.9000"


def test_worker_persists_unpriced_materials_without_catalog(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db, depth=6.2)
    detection.info.area_cm2 = 3500.0
    worker_db.commit()
    monkeypatch.setattr(prediction_engine.ml_service, "rank_methods", lambda features: model_scores(hot_mix_patching=1.0))
    monkeypatch.setattr(prediction_engine.ml_service, "metadata", {"model_version": "model-v1", "training_source": "source"})
    assert process_one(worker_db)
    row = worker_db.query(RepairRecommendation).filter_by(detected_pothole_id=detection.id).one()
    assert row.cost_status == "unavailable"
    assert row.catalog_version is None
    assert row.labor_cost is row.materials_cost is row.total_cost is None
    assert row.formula_version == "preliminary-material-formulas-v1"
    assert all(line.unit_price is None and line.subtotal is None for line in row.materials)


def test_worker_persists_zero_quantities_without_inventing_minimums(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db, depth=0.01)
    detection.info.area_cm2 = 1.0
    worker_db.commit()
    monkeypatch.setattr(prediction_engine.ml_service, "rank_methods", lambda features: model_scores(cold_mix_patching=1.0))
    monkeypatch.setattr(prediction_engine.ml_service, "metadata", {"model_version": "model-v1", "training_source": "source"})
    assert process_one(worker_db)
    row = worker_db.query(RepairRecommendation).filter_by(detected_pothole_id=detection.id).one()
    assert [line.quantity for line in row.materials] == [0.0, 0.0]


def test_worker_never_guesses_pricing_scope(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db, depth=6.2)
    detection.info.area_cm2 = 3500.0
    for catalog_id, version, region, currency, effective in [
        ("ncr", "ncr-v1", "NCR", "PHP", datetime(2026, 7, 1).date()),
        ("us", "us-v1", "US-CA", "USD", datetime(2026, 8, 1).date()),
    ]:
        entry = PriceCatalog(
            id=catalog_id, version=version, currency=currency, region=region,
            source="validated", effective_date=effective, is_validated=True, is_active=True,
        )
        entry.material_prices = [
            MaterialPrice(material_code="hot_mix_asphalt_kg", unit="kg", unit_price=65.50),
            MaterialPrice(material_code="tack_coat_l", unit="liter", unit_price=120.00),
        ]
        entry.labor_rates = [MethodLaborRate(
            repair_method=RepairMethod.HOT_MIX_PATCHING.value,
            cost_per_m2=800, minimum_charge=500, is_validated=True,
        )]
        worker_db.add(entry)
    worker_db.commit()
    monkeypatch.setattr(prediction_engine.ml_service, "rank_methods", lambda features: model_scores(hot_mix_patching=1.0))
    monkeypatch.setattr(prediction_engine.ml_service, "metadata", {"model_version": "model-v1", "training_source": "source"})
    monkeypatch.setenv("PRICE_CATALOG_REGION", "NCR")
    monkeypatch.setenv("PRICE_CATALOG_CURRENCY", "PHP")
    assert process_one(worker_db)
    row = worker_db.query(RepairRecommendation).filter_by(detected_pothole_id=detection.id).one()
    assert row.cost_status == "available"
    assert row.catalog_version == "ncr-v1"


@pytest.mark.parametrize(
    ("region", "currency"),
    [(None, None), ("NCR", None), ("UNKNOWN", "PHP"), ("NCR", "USD")],
)
def test_missing_or_mismatched_pricing_scope_is_unavailable(worker_db, monkeypatch, region, currency):
    detection = add_ready_detection(worker_db, depth=6.2)
    catalog = PriceCatalog(
        version="ncr-v1", currency="PHP", region="NCR", source="validated",
        effective_date=datetime(2026, 7, 1).date(), is_validated=True, is_active=True,
    )
    worker_db.add(catalog)
    worker_db.commit()
    monkeypatch.delenv("PRICE_CATALOG_REGION", raising=False)
    monkeypatch.delenv("PRICE_CATALOG_CURRENCY", raising=False)
    if region is not None:
        monkeypatch.setenv("PRICE_CATALOG_REGION", region)
    if currency is not None:
        monkeypatch.setenv("PRICE_CATALOG_CURRENCY", currency)
    monkeypatch.setattr(prediction_engine.ml_service, "rank_methods", lambda features: model_scores(hot_mix_patching=1.0))
    monkeypatch.setattr(prediction_engine.ml_service, "metadata", {"model_version": "model-v1", "training_source": "source"})
    assert process_one(worker_db)
    row = worker_db.query(RepairRecommendation).filter_by(detected_pothole_id=detection.id).one()
    assert row.cost_status == "unavailable"
    assert row.catalog_version is None


def test_future_catalog_is_not_used(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db, depth=6.2)
    worker_db.add(PriceCatalog(
        version="future", currency="PHP", region="NCR", source="future",
        effective_date=datetime(2099, 1, 1).date(), is_validated=True, is_active=True,
    ))
    worker_db.commit()
    monkeypatch.setenv("PRICE_CATALOG_REGION", "NCR")
    monkeypatch.setenv("PRICE_CATALOG_CURRENCY", "PHP")
    monkeypatch.setattr(prediction_engine.ml_service, "rank_methods", lambda features: model_scores(hot_mix_patching=1.0))
    monkeypatch.setattr(prediction_engine.ml_service, "metadata", {"model_version": "model-v1", "training_source": "source"})
    assert process_one(worker_db)
    row = worker_db.query(RepairRecommendation).filter_by(detected_pothole_id=detection.id).one()
    assert row.cost_status == "unavailable"


def test_legacy_pathological_measurement_is_terminal_review_not_retry(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db, depth=6.0)
    detection.info.area_cm2 = 1e100
    worker_db.commit()
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "rank_methods",
        lambda features: pytest.fail("model must not run for invalid measurements"),
    )
    assert process_one(worker_db)
    row = worker_db.query(RepairRecommendation).filter_by(detected_pothole_id=detection.id).one()
    assert row.status == "needs_review"
    assert row.repair_method is None
    assert "area_cm2 must be at most" in row.failure_reason
    worker_db.refresh(detection.recommendation_job)
    assert detection.recommendation_job.state == "completed"


def test_oversized_cost_snapshot_completes_unpriced_without_retry(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db, depth=500.0)
    detection.info.area_cm2 = 10_000_000.0
    detection.info.diameter_cm = 2_000.0
    catalog = PriceCatalog(
        version="oversized-v1", currency="PHP", region="NCR", source="validated",
        effective_date=datetime(2026, 7, 1).date(), is_validated=True, is_active=True,
    )
    catalog.material_prices = [
        MaterialPrice(material_code="hot_mix_asphalt_kg", unit="kg", unit_price=Decimal("100000.00")),
        MaterialPrice(material_code="tack_coat_l", unit="liter", unit_price=Decimal("120.00")),
    ]
    catalog.labor_rates = [MethodLaborRate(
        repair_method=RepairMethod.HOT_MIX_PATCHING.value,
        cost_per_m2=Decimal("800"), minimum_charge=Decimal("500"), is_validated=True,
    )]
    worker_db.add(catalog)
    worker_db.commit()
    monkeypatch.setenv("PRICE_CATALOG_REGION", "NCR")
    monkeypatch.setenv("PRICE_CATALOG_CURRENCY", "PHP")
    monkeypatch.setattr(prediction_engine.ml_service, "rank_methods", lambda features: model_scores(hot_mix_patching=1.0))
    monkeypatch.setattr(prediction_engine.ml_service, "metadata", {"model_version": "model-v1", "training_source": "source"})
    assert process_one(worker_db)
    worker_db.expire_all()
    row = worker_db.query(RepairRecommendation).filter_by(detected_pothole_id=detection.id).one()
    assert row.cost_status == "unavailable"
    assert row.catalog_version is None
    assert row.materials_cost is row.labor_cost is row.total_cost is None
    assert row.materials
    assert all(line.unit_price is None and line.subtotal is None for line in row.materials)
    assert RepairRecommendationResponse.model_validate(row)
    assert worker_db.get(RecommendationJob, detection.recommendation_job.id).state == "completed"


def test_second_generation_supersedes_without_mutating_history(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db, surface="concrete", depth=9.0)
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "rank_methods",
        lambda features: model_scores(
            pavement_reblocking=0.8, scaling_repair=0.2
        ),
    )
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "metadata",
        {"model_version": "model-v1", "training_source": "dpwh_rules_bootstrap"},
    )
    assert process_one(worker_db)
    first = worker_db.query(RepairRecommendation).filter_by(detected_pothole_id=detection.id).one()
    first_id = first.id
    detection.recommendation_job.state = "pending"
    detection.recommendation_job.next_attempt_at = datetime.now(timezone.utc)
    worker_db.commit()
    assert process_one(worker_db)

    rows = worker_db.query(RepairRecommendation).filter_by(detected_pothole_id=detection.id).order_by(RepairRecommendation.version).all()
    assert [(row.version, row.is_current) for row in rows] == [(1, False), (2, True)]
    assert rows[0].id == first_id


def test_worker_failure_retains_detection_and_retries(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db)

    def fail(db, claimed_detection, decision):
        db.add(RepairRecommendation(
            detected_pothole_id=claimed_detection.id,
            version=1,
            status="preliminary",
            repair_method=RepairMethod.COLD_MIX_PATCHING.value,
            confidence=1.0,
            alternative_scores={RepairMethod.COLD_MIX_PATCHING.value: 1.0},
            explanations=["partial work must roll back"],
            cost_status="unavailable",
            is_current=True,
        ))
        raise RuntimeError("boom\nwith control\x00data")

    monkeypatch.setattr(prediction_engine, "publish_recommendation", fail)
    before = datetime.now(timezone.utc)
    assert process_one(worker_db) is True
    assert worker_db.get(DetectedPothole, detection.id) is not None
    job = worker_db.query(RecommendationJob).filter_by(detected_pothole_id=detection.id).one()
    assert job.state == "retry"
    assert job.attempt_count == 1
    assert job.last_error == "boom with control data"
    assert 29 <= (as_utc(job.next_attempt_at) - before).total_seconds() <= 32
    assert worker_db.query(RepairRecommendation).count() == 0


def test_failure_backoff_is_capped_and_error_is_bounded(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db)
    job = detection.recommendation_job
    job.attempt_count = 20
    worker_db.commit()
    monkeypatch.setattr(
        prediction_engine,
        "compute_recommendation",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("x" * 700)),
    )
    before = datetime.now(timezone.utc)
    assert process_one(worker_db)
    worker_db.refresh(job)
    assert len(job.last_error) == 500
    assert 3599 <= (as_utc(job.next_attempt_at) - before).total_seconds() <= 3602


def test_worker_never_calls_legacy_cost_prediction(worker_db, monkeypatch):
    add_ready_detection(worker_db)
    monkeypatch.setattr(prediction_engine.ml_service, "predict", lambda *a, **k: pytest.fail("legacy predict called"))
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "rank_methods",
        lambda features: model_scores(cold_mix_patching=1.0),
    )
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "metadata",
        {"model_version": "model-v1", "training_source": "dpwh_rules_bootstrap"},
    )
    assert process_one(worker_db)


def test_confidence_below_threshold_requires_review(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db)
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "rank_methods",
        lambda features: model_scores(
            hot_mix_patching=0.55,
            cold_mix_patching=0.45,
        ),
    )
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "metadata",
        {"model_version": "model-v1", "training_source": "dpwh_rules_bootstrap"},
    )
    assert process_one(worker_db)
    row = worker_db.query(RepairRecommendation).filter_by(
        detected_pothole_id=detection.id
    ).one()
    assert row.status == "needs_review"
    assert row.confidence == pytest.approx(0.55)
    assert row.failure_reason == "model confidence is below 0.60"


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_model_probability_retries_without_history(
    worker_db, monkeypatch, invalid
):
    detection = add_ready_detection(worker_db)
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "rank_methods",
        lambda features: model_scores(
            hot_mix_patching=invalid,
            cold_mix_patching=1.0,
        ),
    )
    assert process_one(worker_db)
    worker_db.expire_all()
    job = worker_db.query(RecommendationJob).filter_by(
        detected_pothole_id=detection.id
    ).one()
    assert job.state == "retry"
    assert job.last_error == "validated repair model returned invalid probabilities"
    assert worker_db.query(RepairRecommendation).filter_by(
        detected_pothole_id=detection.id
    ).count() == 0


def test_unknown_surface_creates_safe_review_history(worker_db):
    detection = add_ready_detection(worker_db, surface="unknown")
    assert process_one(worker_db)
    row = worker_db.query(RepairRecommendation).filter_by(detected_pothole_id=detection.id).one()
    assert row.status == "needs_review"
    assert row.repair_method is None
    assert row.confidence is None
    assert row.failure_reason == "road surface must be reviewed"
    assert row.cost_status == "unavailable"


def test_active_lease_is_not_processed_twice(worker_db):
    detection = add_ready_detection(worker_db)
    job = detection.recommendation_job
    job.state = "processing"
    job.lease_expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    worker_db.commit()
    assert process_one(worker_db) is False
    worker_db.refresh(job)
    assert job.attempt_count == 0


def test_stale_claim_cannot_publish_after_lease_takeover(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db)
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "rank_methods",
        lambda features: model_scores(cold_mix_patching=1.0),
    )
    claim_a = _lease_one(worker_db)
    assert claim_a is not None
    job = worker_db.get(RecommendationJob, claim_a.job_id)
    job.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    worker_db.commit()
    claim_b = _lease_one(worker_db)
    assert claim_b is not None
    assert claim_b.claim_token != claim_a.claim_token

    recommendation_input = prediction_engine.recommendation_input(detection)
    decision = prediction_engine.compute_recommendation(recommendation_input)
    assert _publish_claim(worker_db, claim_a, decision) is False
    assert worker_db.query(RepairRecommendation).count() == 0
    worker_db.expire_all()
    active = worker_db.get(RecommendationJob, claim_b.job_id)
    assert active.state == "processing"
    assert active.claim_token == claim_b.claim_token

    assert _publish_claim(worker_db, claim_b, decision) is True
    worker_db.expire_all()
    assert worker_db.query(RepairRecommendation).count() == 1
    completed = worker_db.get(RecommendationJob, claim_b.job_id)
    assert completed.state == "completed"
    assert completed.claim_token is None


def test_concurrent_worker_cannot_claim_an_active_job(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db)
    entered = threading.Event()
    release = threading.Event()
    original = prediction_engine.compute_recommendation

    def pause_then_generate(source):
        entered.set()
        assert release.wait(5)
        return original(source)

    monkeypatch.setattr(prediction_engine, "compute_recommendation", pause_then_generate)
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "rank_methods",
        lambda features: model_scores(cold_mix_patching=1.0),
    )
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "metadata",
        {"model_version": "model-v1", "training_source": "dpwh_rules_bootstrap"},
    )
    Session = sessionmaker(bind=worker_db.get_bind(), expire_on_commit=False)
    first_result = []

    def first_worker():
        session = Session()
        try:
            first_result.append(process_one(session))
        finally:
            session.close()

    thread = threading.Thread(target=first_worker)
    thread.start()
    assert entered.wait(5)
    second = Session()
    try:
        assert process_one(second) is False
    finally:
        second.close()
        release.set()
    thread.join(5)
    assert not thread.is_alive()
    assert first_result == [True]
    worker_db.expire_all()
    assert worker_db.query(RepairRecommendation).filter_by(
        detected_pothole_id=detection.id
    ).count() == 1


def test_explicit_retry_invalidates_inflight_worker_before_publish(
    worker_db, monkeypatch
):
    detection = add_ready_detection(worker_db)
    entered = threading.Event()
    release = threading.Event()
    original = prediction_engine.compute_recommendation

    def pause(source):
        entered.set()
        assert release.wait(5)
        return original(source)

    monkeypatch.setattr(prediction_engine, "compute_recommendation", pause)
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "rank_methods",
        lambda features: model_scores(cold_mix_patching=1.0),
    )
    Session = sessionmaker(bind=worker_db.get_bind(), expire_on_commit=False)
    results = []

    def first_worker():
        session = Session()
        try:
            results.append(process_one(session))
        finally:
            session.close()

    thread = threading.Thread(target=first_worker)
    thread.start()
    assert entered.wait(5)
    queue_retry(worker_db, detection.id)
    release.set()
    thread.join(5)
    assert not thread.is_alive()
    assert results == [True]
    worker_db.expire_all()
    assert worker_db.query(RepairRecommendation).count() == 0
    job = worker_db.query(RecommendationJob).filter_by(
        detected_pothole_id=detection.id
    ).one()
    assert job.state == "pending"
    assert job.claim_token is None

    monkeypatch.setattr(prediction_engine, "compute_recommendation", original)
    assert process_one(worker_db)
    worker_db.expire_all()
    assert worker_db.query(RepairRecommendation).count() == 1
    assert worker_db.get(RecommendationJob, job.id).state == "completed"


def test_measurement_correction_invalidates_worker_claim(worker_db):
    detection = add_ready_detection(worker_db)
    claim = _lease_one(worker_db)
    assert claim is not None
    response = update_detection(
        detection.id,
        DetectedPotholeUpdate(info=PotholeInfoUpdate(depth_cm=9.0)),
        worker_db,
    )
    assert response.info.depth_cm == 9.0
    worker_db.expire_all()
    job = worker_db.get(RecommendationJob, claim.job_id)
    assert job.state == "pending"
    assert job.claim_token is None
    assert job.lease_expires_at is None


def test_history_is_current_first_then_newest(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db)
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "rank_methods",
        lambda features: model_scores(cold_mix_patching=1.0),
    )
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "metadata",
        {"model_version": "model-v1", "training_source": "dpwh_rules_bootstrap"},
    )
    assert process_one(worker_db)
    queue_retry(worker_db, detection.id)
    assert process_one(worker_db)
    history = get_recommendation_history(detection.id, worker_db)
    assert [(row.version, row.is_current) for row in history] == [(2, True), (1, False)]


def test_retry_requeues_completed_job_without_resetting_attempts(worker_db):
    detection = add_ready_detection(worker_db)
    job = detection.recommendation_job
    job.state = "completed"
    job.attempt_count = 3
    worker_db.commit()
    queued = queue_retry(worker_db, detection.id)
    assert queued.state == "pending"
    assert queued.attempt_count == 3
    assert queued.last_error is None
    assert queued.lease_expires_at is None
    worker_db.refresh(detection)
    assert detection.recommendation_status == "pending"


def test_retry_requires_configured_constant_time_operator_key(monkeypatch):
    monkeypatch.setenv("OPERATOR_API_KEY", "test-operator-key")
    assert require_operator("test-operator-key") == "operator"
    with pytest.raises(HTTPException) as missing:
        require_operator(None)
    with pytest.raises(HTTPException) as wrong:
        require_operator("wrong")
    assert missing.value.status_code == wrong.value.status_code == 401


def test_legacy_get_maps_current_recommendation_without_formula_costs(worker_db, monkeypatch):
    detection = add_ready_detection(worker_db)
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "rank_methods",
        lambda features: model_scores(cold_mix_patching=1.0),
    )
    monkeypatch.setattr(
        prediction_engine.ml_service,
        "metadata",
        {"model_version": "model-v1", "training_source": "dpwh_rules_bootstrap"},
    )
    assert process_one(worker_db)
    response = get_prediction(detection.id, worker_db)
    assert response.repair_method == RepairMethod.COLD_MIX_PATCHING.value
    assert response.total_cost is None
    assert response.model_version == "model-v1"


def test_worker_cli_once_processes_exactly_one_iteration(monkeypatch):
    calls = []
    monkeypatch.setattr(worker, "run_once", lambda: calls.append(True) or True)
    assert worker.main(["--once"]) == 0
    assert calls == [True]
