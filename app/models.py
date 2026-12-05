import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Index,
    JSON,
    Numeric,
    String,
    Table,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import relationship
from sqlalchemy.types import TypeDecorator
from .database import Base


def utcnow():
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Persist instants in UTC and restore tzinfo on SQLite as well as Postgres."""

    impl = DateTime
    cache_ok = True
    timezone = True

    def load_dialect_impl(self, dialect):
        return dialect.type_descriptor(DateTime(timezone=True))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            value = value.replace(tzinfo=timezone.utc)
        value = value.astimezone(timezone.utc)
        if dialect.name == "sqlite":
            return value.replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

class SoftDeleteMixin:
    deleted_at = Column(DateTime, nullable=True, default=None)

class Device(Base, SoftDeleteMixin):
    __tablename__ = "devices"

    device_id = Column(String, primary_key=True, index=True)
    label = Column(String, nullable=False)
    api_key_hash = Column(String, nullable=False, unique=True)
    registered_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    detections = relationship("DetectedPothole", back_populates="device")


class DetectedPothole(Base, SoftDeleteMixin):
    __tablename__ = "detected_potholes"
    __table_args__ = (
        UniqueConstraint(
            "device_id",
            "client_event_id",
            name="uq_detection_device_client_event",
        ),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    device_id = Column(String, ForeignKey("devices.device_id"), nullable=False)
    client_event_id = Column(String, nullable=True)
    ingestion_fingerprint = Column(String(64), nullable=True)
    ingestion_claim_token = Column(String, nullable=True)
    ingestion_claimed_at = Column(UTCDateTime(), nullable=True)
    scene_id = Column(String, nullable=True)
    detected_at = Column(UTCDateTime(), nullable=False)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    accuracy_m = Column(Float, nullable=False)
    antenna_lat = Column(Float, nullable=True)
    antenna_lng = Column(Float, nullable=True)
    gps_fix_age_ms = Column(Integer, nullable=True)
    gps_quality = Column(String, nullable=True)
    satellite_count = Column(Integer, nullable=True)
    hdop = Column(Float, nullable=True)
    heading_deg = Column(Float, nullable=True)
    pothole_offset_east_m = Column(Float, nullable=True)
    pothole_offset_north_m = Column(Float, nullable=True)
    coordinates_corrected = Column(Boolean, nullable=True)
    surface_type = Column(String, nullable=True)
    surface_source = Column(String, nullable=True)
    image_ref = Column(String, nullable=False)
    evidence_sha256 = Column(String, nullable=True)
    model_version = Column(String, nullable=False)
    status = Column(String, default="received")  # received / predicted / reported
    ingestion_status = Column(
        String, nullable=False, default="received", server_default="received"
    )
    measurement_status = Column(
        String, nullable=False, default="pending", server_default="pending"
    )
    recommendation_status = Column(
        String, nullable=False, default="pending", server_default="pending"
    )
    repair_status = Column(
        String, nullable=False, default="unrepaired", server_default="unrepaired"
    )

    # Relationships
    device = relationship("Device", back_populates="detections")
    info = relationship("PotholeInfo", uselist=False, back_populates="pothole")
    prediction = relationship("RepairPrediction", uselist=False, back_populates="pothole")
    report = relationship("Report", uselist=False, back_populates="pothole")
    recommendation_job = relationship(
        "RecommendationJob",
        uselist=False,
        back_populates="pothole",
        cascade="all, delete-orphan",
        single_parent=True,
    )
    recommendations = relationship(
        "RepairRecommendation",
        back_populates="pothole",
        cascade="all, delete-orphan",
        order_by="RepairRecommendation.version",
    )
    repair_outcome = relationship(
        "RepairOutcome",
        uselist=False,
        back_populates="pothole",
        cascade="all, delete-orphan",
        single_parent=True,
    )


class PotholeInfo(Base):
    __tablename__ = "pothole_info"

    detected_pothole_id = Column(String, ForeignKey("detected_potholes.id"), primary_key=True)
    area_cm2 = Column(Float, nullable=False)
    diameter_cm = Column(Float, nullable=False)
    depth_cm = Column(Float, nullable=False)
    severity_class = Column(String, nullable=False)  # minor / moderate / severe
    segmentation_confidence = Column(Float, nullable=False)
    severity_level = Column(String, nullable=True)
    edge_severity_level = Column(String, nullable=True)
    max_depth_cm = Column(Float, nullable=True)
    measurement_confidence = Column(Float, nullable=True)
    calibration_version = Column(String, nullable=True)
    depth_model_version = Column(String, nullable=True)
    measurement_method = Column(String, nullable=True)

    # Relationships
    pothole = relationship("DetectedPothole", back_populates="info")


class RecommendationJob(Base):
    __tablename__ = "recommendation_jobs"
    __table_args__ = (
        Index(
            "ix_recommendation_jobs_due",
            "state",
            "next_attempt_at",
            "lease_expires_at",
        ),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    detected_pothole_id = Column(
        String,
        ForeignKey("detected_potholes.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    state = Column(String, nullable=False, default="pending", server_default="pending")
    attempt_count = Column(Integer, nullable=False, default=0, server_default="0")
    claim_token = Column(String, nullable=True)
    next_attempt_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
    )
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(String, nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        server_default=func.now(),
        onupdate=func.now(),
    )

    pothole = relationship("DetectedPothole", back_populates="recommendation_job")


class RepairRecommendation(Base):
    """Append-only recommendation decision; only ``is_current`` is superseded."""

    __tablename__ = "repair_recommendations"
    __table_args__ = (
        UniqueConstraint(
            "detected_pothole_id",
            "version",
            name="uq_repair_recommendations_detection_version",
        ),
        CheckConstraint(
            "status IN ('preliminary', 'needs_review')",
            name="recommendation_status",
        ),
        CheckConstraint(
            "cost_status IN ('unavailable', 'available')",
            name="recommendation_cost_status",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="recommendation_confidence",
        ),
        Index(
            "ix_repair_recommendations_detection_current",
            "detected_pothole_id",
            "is_current",
            "created_at",
        ),
        Index(
            "uq_repair_recommendations_one_current",
            "detected_pothole_id",
            unique=True,
            postgresql_where=text("is_current AND deleted_at IS NULL"),
            sqlite_where=text("is_current = 1 AND deleted_at IS NULL"),
        ),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    detected_pothole_id = Column(
        String,
        ForeignKey("detected_potholes.id", ondelete="CASCADE"),
        nullable=False,
    )
    version = Column(Integer, nullable=False)
    status = Column(String, nullable=False)
    repair_method = Column(String, nullable=True)
    confidence = Column(Float, nullable=True)
    alternative_scores = Column(JSON, nullable=False, default=dict)
    explanations = Column(JSON, nullable=False, default=list)
    rule_version = Column(String, nullable=True)
    model_version = Column(String, nullable=True)
    training_source = Column(String, nullable=True)
    formula_version = Column(String, nullable=True)
    catalog_version = Column(String, nullable=True)
    labor_cost = Column(Numeric(14, 2), nullable=True)
    materials_cost = Column(Numeric(14, 2), nullable=True)
    total_cost = Column(Numeric(14, 2), nullable=True)
    cost_status = Column(String, nullable=False, default="unavailable")
    failure_reason = Column(String, nullable=True)
    is_current = Column(Boolean, nullable=False, default=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)
    deleted_at = Column(UTCDateTime(), nullable=True, default=None)

    pothole = relationship("DetectedPothole", back_populates="recommendations")
    materials = relationship(
        "RecommendationMaterial",
        back_populates="recommendation",
        cascade="all, delete-orphan",
        order_by="RecommendationMaterial.material_code",
    )


class RecommendationMaterial(Base):
    __tablename__ = "recommendation_materials"
    __table_args__ = (
        UniqueConstraint(
            "recommendation_id",
            "material_code",
            name="uq_recommendation_materials_recommendation_code",
        ),
        CheckConstraint("quantity >= 0", name="recommendation_material_quantity"),
        CheckConstraint(
            "unit_price IS NULL OR unit_price > 0",
            name="recommendation_material_unit_price",
        ),
        CheckConstraint(
            "subtotal IS NULL OR subtotal >= 0",
            name="recommendation_material_subtotal",
        ),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    recommendation_id = Column(
        String,
        ForeignKey("repair_recommendations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    material_code = Column(String, nullable=False)
    name = Column(String, nullable=False)
    unit = Column(String, nullable=False)
    quantity = Column(Numeric(18, 4), nullable=False)
    unit_price = Column(Numeric(14, 2), nullable=True)
    subtotal = Column(Numeric(14, 2), nullable=True)

    recommendation = relationship("RepairRecommendation", back_populates="materials")


class PriceCatalog(Base):
    """Versioned, operator-validated source of regional repair rates."""

    __tablename__ = "price_catalogs"
    __table_args__ = (
        CheckConstraint("currency <> ''", name="price_catalog_currency_nonempty"),
        CheckConstraint("region <> ''", name="price_catalog_region_nonempty"),
        CheckConstraint("source <> ''", name="price_catalog_source_nonempty"),
        Index("ix_price_catalogs_active_effective", "is_active", "is_validated", "effective_date"),
        Index(
            "uq_price_catalogs_one_active_scope",
            "region",
            "currency",
            unique=True,
            postgresql_where=text("is_active AND deleted_at IS NULL"),
            sqlite_where=text("is_active = 1 AND deleted_at IS NULL"),
        ),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    version = Column(String, nullable=False, unique=True)
    currency = Column(String, nullable=False)
    region = Column(String, nullable=False)
    source = Column(String, nullable=False)
    effective_date = Column(Date, nullable=False)
    is_validated = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    is_active = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    activated_at = Column(UTCDateTime(), nullable=True, default=None)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)
    deleted_at = Column(UTCDateTime(), nullable=True, default=None)

    material_prices = relationship(
        "MaterialPrice",
        primaryjoin="and_(PriceCatalog.id == MaterialPrice.catalog_id, MaterialPrice.deleted_at.is_(None))",
        back_populates="catalog",
        cascade="all, delete-orphan",
    )
    labor_rates = relationship(
        "MethodLaborRate",
        primaryjoin="and_(PriceCatalog.id == MethodLaborRate.catalog_id, MethodLaborRate.deleted_at.is_(None))",
        back_populates="catalog",
        cascade="all, delete-orphan",
    )


class MaterialPrice(Base):
    __tablename__ = "material_prices"
    __table_args__ = (
        UniqueConstraint("catalog_id", "material_code", name="uq_material_prices_catalog_code"),
        CheckConstraint("unit_price > 0", name="material_price_positive"),
        CheckConstraint("material_code <> ''", name="material_price_code_nonempty"),
        CheckConstraint("unit IN ('kg', 'liter', 'm3')", name="material_price_unit"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    catalog_id = Column(String, ForeignKey("price_catalogs.id", ondelete="CASCADE"), nullable=False, index=True)
    material_code = Column(String, nullable=False)
    unit = Column(String, nullable=False)
    unit_price = Column(Numeric(14, 2), nullable=False)
    deleted_at = Column(UTCDateTime(), nullable=True, default=None)

    catalog = relationship("PriceCatalog", back_populates="material_prices")


class MethodLaborRate(Base):
    __tablename__ = "method_labor_rates"
    __table_args__ = (
        UniqueConstraint("catalog_id", "repair_method", name="uq_method_labor_rates_catalog_method"),
        CheckConstraint("cost_per_m2 > 0", name="method_labor_rate_positive"),
        CheckConstraint("minimum_charge > 0", name="method_labor_minimum_positive"),
        CheckConstraint(
            "repair_method IN ('pavement_reblocking', 'scaling_repair', 'hot_mix_patching', 'cold_mix_patching')",
            name="method_labor_repair_method",
        ),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    catalog_id = Column(String, ForeignKey("price_catalogs.id", ondelete="CASCADE"), nullable=False, index=True)
    repair_method = Column(String, nullable=False)
    cost_per_m2 = Column(Numeric(14, 2), nullable=False)
    minimum_charge = Column(Numeric(14, 2), nullable=False)
    is_validated = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    deleted_at = Column(UTCDateTime(), nullable=True, default=None)

    catalog = relationship("PriceCatalog", back_populates="labor_rates")


class AuditEvent(Base):
    """Append-only record of privileged state changes."""

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint("actor <> ''", name="audit_event_actor_nonempty"),
        CheckConstraint("action <> ''", name="audit_event_action_nonempty"),
        CheckConstraint("field <> ''", name="audit_event_field_nonempty"),
        CheckConstraint("resource_type <> ''", name="audit_event_resource_type_nonempty"),
        CheckConstraint("resource_id <> ''", name="audit_event_resource_id_nonempty"),
        Index("ix_audit_events_detection_created", "detection_id", "created_at"),
        Index("ix_audit_events_resource_created", "resource_type", "resource_id", "created_at"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    detection_id = Column(
        String,
        ForeignKey("detected_potholes.id", ondelete="SET NULL"),
        nullable=True,
    )
    resource_type = Column(String, nullable=False)
    resource_id = Column(String, nullable=False)
    actor = Column(String, nullable=False)
    action = Column(String, nullable=False)
    field = Column(String, nullable=False)
    previous_value = Column(JSON, nullable=True)
    new_value = Column(JSON, nullable=True)
    reason = Column(String, nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)


class RepairOutcome(Base):
    """Operator-recorded repair facts; validation controls training eligibility."""

    __tablename__ = "repair_outcomes"
    __table_args__ = (
        CheckConstraint(
            "actual_method IN ('pavement_reblocking', 'scaling_repair', "
            "'hot_mix_patching', 'cold_mix_patching')",
            name="repair_outcome_actual_method",
        ),
        CheckConstraint(
            "completion_status IN ('completed', 'partial', 'failed')",
            name="repair_outcome_completion_status",
        ),
        CheckConstraint(
            "validation_status IN ('unreviewed', 'validated')",
            name="repair_outcome_validation_status",
        ),
        CheckConstraint(
            "actual_material_cost IS NULL OR actual_material_cost >= 0",
            name="repair_outcome_material_cost",
        ),
        CheckConstraint(
            "actual_labor_cost IS NULL OR actual_labor_cost >= 0",
            name="repair_outcome_labor_cost",
        ),
        CheckConstraint(
            "actual_total_cost IS NULL OR actual_total_cost >= 0",
            name="repair_outcome_total_cost",
        ),
        CheckConstraint(
            "((actual_material_cost IS NOT NULL AND actual_labor_cost IS NOT NULL "
            "AND actual_total_cost = actual_material_cost + actual_labor_cost) OR "
            "((actual_material_cost IS NULL OR actual_labor_cost IS NULL) "
            "AND actual_total_cost IS NULL))",
            name="repair_outcome_total_consistency",
        ),
        CheckConstraint("follow_up_condition <> ''", name="repair_outcome_follow_up_nonempty"),
        CheckConstraint(
            "((validation_status = 'validated' AND training_eligible = true "
            "AND validated_by IS NOT NULL AND validated_at IS NOT NULL) OR "
            "(validation_status = 'unreviewed' AND training_eligible = false "
            "AND validated_by IS NULL AND validated_at IS NULL))",
            name="repair_outcome_validation_consistency",
        ),
        Index(
            "ix_repair_outcomes_training",
            "training_eligible",
            "validation_status",
            "updated_at",
        ),
        Index("ix_repair_outcomes_created", "created_at", "id"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    detected_pothole_id = Column(
        String,
        ForeignKey("detected_potholes.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    actual_method = Column(String, nullable=False)
    actual_materials = Column(JSON, nullable=False, default=list)
    actual_material_cost = Column(Numeric(14, 2), nullable=True)
    actual_labor_cost = Column(Numeric(14, 2), nullable=True)
    actual_total_cost = Column(Numeric(14, 2), nullable=True)
    completion_status = Column(String, nullable=False, default="completed")
    follow_up_condition = Column(String, nullable=False)
    rework_required = Column(Boolean, nullable=False, default=False)
    validation_status = Column(String, nullable=False, default="unreviewed")
    training_eligible = Column(Boolean, nullable=False, default=False)
    validated_by = Column(String, nullable=True)
    validated_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)
    deleted_at = Column(UTCDateTime(), nullable=True, default=None)

    pothole = relationship("DetectedPothole", back_populates="repair_outcome")


class RepairPrediction(Base, SoftDeleteMixin):
    __tablename__ = "repair_predictions"

    detected_pothole_id = Column(String, ForeignKey("detected_potholes.id"), primary_key=True)
    repair_method = Column(String, nullable=False)  # blocking / scaling / hot_mix / cold_mix
    labor_cost = Column(Float, nullable=False)
    materials_cost = Column(Float, nullable=False)
    total_cost = Column(Float, nullable=False)
    confidence = Column(Float, nullable=False)
    predicted_at = Column(DateTime, default=datetime.utcnow)
    model_version = Column(String, nullable=False)

    # Relationships
    pothole = relationship("DetectedPothole", back_populates="prediction")
    repair_materials = relationship("RepairMaterial", back_populates="prediction", cascade="all, delete-orphan")


class Material(Base):
    __tablename__ = "materials"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name = Column(String, nullable=False, unique=True)
    unit_cost = Column(Float, nullable=False)
    unit = Column(String, nullable=False)  # kg, bag, liter, etc.


class RepairMaterial(Base):
    __tablename__ = "repair_materials"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    prediction_id = Column(String, ForeignKey("repair_predictions.detected_pothole_id"), nullable=False)
    material_id = Column(String, ForeignKey("materials.id"), nullable=False)
    quantity = Column(Float, nullable=False)
    subtotal = Column(Float, nullable=False)

    # Relationships
    prediction = relationship("RepairPrediction", back_populates="repair_materials")
    material = relationship("Material")


class Report(Base, SoftDeleteMixin):
    __tablename__ = "reports"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    detected_pothole_id = Column(String, ForeignKey("detected_potholes.id"), unique=True, nullable=False)
    pdf_url = Column(String, nullable=False)
    status = Column(String, default="draft")  # draft / submitted / acknowledged
    generated_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    pothole = relationship("DetectedPothole", back_populates="report")
