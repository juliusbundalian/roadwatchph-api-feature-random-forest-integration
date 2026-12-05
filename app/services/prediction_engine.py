import logging
import math
import os
from dataclasses import dataclass
from datetime import datetime
from numbers import Real
from sqlalchemy import func
from sqlalchemy.orm import Session
from ..domain import (
    RepairMethod,
    RoadSurface,
    legacy_severity,
    severity_for_depth,
    validate_pothole_measurements,
)
from ..models import (
    PotholeInfo,
    RepairPrediction,
    RepairMaterial,
    Material,
    DetectedPothole,
    RepairRecommendation,
    RecommendationMaterial,
    PriceCatalog,
    utcnow,
)
from .ml_model import ml_service
from .materials_engine import estimate_materials, price_estimate
from .repair_rules import NeedsSurfaceReview, evaluate_rules

logger = logging.getLogger(__name__)

REVIEW_CONFIDENCE_THRESHOLD = 0.60
INVALID_PROBABILITIES_ERROR = "validated repair model returned invalid probabilities"


@dataclass(frozen=True)
class RecommendationInput:
    detection_id: str
    road_surface: str
    area_cm2: float
    diameter_cm: float
    depth_cm: float


@dataclass(frozen=True)
class RecommendationDecision:
    severity_level: str | None
    severity_class: str | None
    status: str
    repair_method: str | None
    confidence: float | None
    alternative_scores: dict[str, float]
    explanations: list[str]
    rule_version: str | None
    model_version: str | None
    training_source: str | None
    failure_reason: str | None


def _model_provenance() -> tuple[str | None, str | None]:
    metadata = ml_service.metadata or {}
    model_version = metadata.get("model_version")
    training_source = metadata.get("training_source")
    return (
        str(model_version) if model_version is not None else None,
        str(training_source) if training_source is not None else None,
    )


def _next_recommendation_version(db: Session, detection_id: str) -> int:
    latest = db.query(func.max(RepairRecommendation.version)).filter(
        RepairRecommendation.detected_pothole_id == detection_id
    ).scalar()
    return int(latest or 0) + 1


def _replace_current(
    db: Session, detection: DetectedPothole, **values
) -> RepairRecommendation:
    db.query(RepairRecommendation).filter(
        RepairRecommendation.detected_pothole_id == detection.id,
        RepairRecommendation.is_current.is_(True),
    ).update({RepairRecommendation.is_current: False}, synchronize_session="fetch")
    recommendation = RepairRecommendation(
        detected_pothole_id=detection.id,
        version=_next_recommendation_version(db, detection.id),
        is_current=True,
        cost_status="unavailable",
        labor_cost=None,
        materials_cost=None,
        total_cost=None,
        formula_version=None,
        catalog_version=None,
        **values,
    )
    db.add(recommendation)
    detection.recommendation_status = recommendation.status
    db.flush()
    return recommendation


def recommendation_input(detection: DetectedPothole) -> RecommendationInput:
    if detection.deleted_at is not None:
        raise ValueError("detection is deleted")
    if detection.info is None:
        raise ValueError("pothole measurement is unavailable")
    return RecommendationInput(
        detection_id=detection.id,
        road_surface=detection.surface_type or RoadSurface.UNKNOWN.value,
        area_cm2=detection.info.area_cm2,
        diameter_cm=detection.info.diameter_cm,
        depth_cm=detection.info.depth_cm,
    )


def _validated_probabilities(raw_scores) -> dict[str, float]:
    expected = {method.value for method in RepairMethod}
    if not isinstance(raw_scores, dict) or set(raw_scores) != expected:
        raise RuntimeError(INVALID_PROBABILITIES_ERROR)
    validated = {}
    for method, value in raw_scores.items():
        if isinstance(value, bool) or not isinstance(value, Real):
            raise RuntimeError(INVALID_PROBABILITIES_ERROR)
        score = float(value)
        if not math.isfinite(score) or score < 0:
            raise RuntimeError(INVALID_PROBABILITIES_ERROR)
        validated[method] = score
    total = sum(validated.values())
    if not math.isfinite(total) or total <= 0:
        raise RuntimeError(INVALID_PROBABILITIES_ERROR)
    return validated


def compute_recommendation(source: RecommendationInput) -> RecommendationDecision:
    """Compute a recommendation without writing or holding database locks."""
    model_version, training_source = _model_provenance()
    try:
        validate_pothole_measurements(
            source.area_cm2, source.diameter_cm, source.depth_cm
        )
    except ValueError as exc:
        return RecommendationDecision(
            severity_level=None,
            severity_class=None,
            status="needs_review",
            repair_method=None,
            confidence=None,
            alternative_scores={},
            explanations=[str(exc)],
            rule_version=None,
            model_version=model_version,
            training_source=training_source,
            failure_reason=str(exc),
        )
    severity = severity_for_depth(source.depth_cm)
    surface = RoadSurface(source.road_surface)

    try:
        decision = evaluate_rules(surface, severity)
    except NeedsSurfaceReview as exc:
        return RecommendationDecision(
            severity_level=severity.value,
            severity_class=legacy_severity(severity),
            status="needs_review",
            repair_method=None,
            confidence=None,
            alternative_scores={},
            explanations=[str(exc)],
            rule_version=None,
            model_version=model_version,
            training_source=training_source,
            failure_reason=str(exc),
        )

    raw_scores = _validated_probabilities(ml_service.rank_methods({
        "road_surface": surface.value,
        "area_cm2": source.area_cm2,
        "diameter_cm": source.diameter_cm,
        "depth_cm": source.depth_cm,
        "severity_level": severity.value,
    }))
    eligible_values = {method.value for method in decision.eligible}
    eligible_scores = {
        method: float(score)
        for method, score in raw_scores.items()
        if method in eligible_values and float(score) >= 0
    }
    eligible_total = sum(eligible_scores.values())
    if eligible_total <= 0:
        return RecommendationDecision(
            severity_level=severity.value,
            severity_class=legacy_severity(severity),
            status="needs_review",
            repair_method=None,
            confidence=None,
            alternative_scores={},
            explanations=[*decision.explanations, "The model assigned no probability to an eligible method."],
            rule_version=decision.version,
            model_version=model_version,
            training_source=training_source,
            failure_reason="model assigned no eligible repair-method probability",
        )

    normalized = {
        method: score / eligible_total
        for method, score in eligible_scores.items()
    }
    if any(not math.isfinite(score) for score in normalized.values()):
        raise RuntimeError(INVALID_PROBABILITIES_ERROR)
    normalized = dict(sorted(normalized.items()))
    selected_method, confidence = sorted(
        normalized.items(), key=lambda item: (-item[1], item[0])
    )[0]
    recommendation_status = (
        "preliminary"
        if confidence >= REVIEW_CONFIDENCE_THRESHOLD
        else "needs_review"
    )
    return RecommendationDecision(
        severity_level=severity.value,
        severity_class=legacy_severity(severity),
        status=recommendation_status,
        repair_method=selected_method,
        confidence=confidence,
        alternative_scores=normalized,
        explanations=list(decision.explanations),
        rule_version=decision.version,
        model_version=model_version,
        training_source=training_source,
        failure_reason=(
            None
            if recommendation_status == "preliminary"
            else "model confidence is below 0.60"
        ),
    )


def publish_recommendation(
    db: Session,
    detection: DetectedPothole,
    decision: RecommendationDecision,
) -> RepairRecommendation:
    if detection.info is None:
        raise ValueError("pothole measurement is unavailable")
    if decision.severity_level is not None:
        detection.info.severity_level = decision.severity_level
    if decision.severity_class is not None:
        detection.info.severity_class = decision.severity_class
    recommendation = _replace_current(
        db,
        detection,
        status=decision.status,
        repair_method=decision.repair_method,
        confidence=decision.confidence,
        alternative_scores=decision.alternative_scores,
        explanations=decision.explanations,
        rule_version=decision.rule_version,
        model_version=decision.model_version,
        training_source=decision.training_source,
        failure_reason=decision.failure_reason,
    )
    if decision.repair_method is None:
        return recommendation

    materials = estimate_materials(
        RepairMethod(decision.repair_method),
        detection.info.area_cm2,
        detection.info.depth_cm,
    )
    region = os.getenv("PRICE_CATALOG_REGION", "").strip().upper()
    currency = os.getenv("PRICE_CATALOG_CURRENCY", "").strip().upper()
    catalog = None
    if region and currency:
        catalog = (
            db.query(PriceCatalog)
            .filter(
                PriceCatalog.region == region,
                PriceCatalog.currency == currency,
                PriceCatalog.is_active.is_(True),
                PriceCatalog.is_validated.is_(True),
                PriceCatalog.deleted_at.is_(None),
                PriceCatalog.effective_date <= utcnow().date(),
            )
            .order_by(PriceCatalog.effective_date.desc(), PriceCatalog.version.desc())
            .first()
        )
    labor_profile = None
    if catalog is not None:
        labor_profile = next(
            (
                rate for rate in catalog.labor_rates
                if rate.deleted_at is None
                and rate.repair_method == decision.repair_method
                and rate.is_validated
            ),
            None,
        )
    priced = price_estimate(materials, catalog, labor_profile)
    recommendation.formula_version = materials.formula_version
    recommendation.catalog_version = priced.catalog_version
    recommendation.cost_status = priced.status
    recommendation.materials_cost = priced.materials_cost
    recommendation.labor_cost = priced.labor_cost
    recommendation.total_cost = priced.total_cost
    recommendation.materials = [
        RecommendationMaterial(
            material_code=line.material_code,
            name=line.name,
            unit=line.unit,
            quantity=line.quantity,
            unit_price=line.unit_price,
            subtotal=line.subtotal,
        )
        for line in priced.lines
    ]
    db.flush()
    return recommendation


def generate_recommendation(
    db: Session, detection: DetectedPothole
) -> RepairRecommendation:
    """Compatibility orchestration that writes but never commits internally."""
    source = recommendation_input(detection)
    return publish_recommendation(db, detection, compute_recommendation(source))

def run_repair_assessment(db: Session, pothole_id: str) -> RepairPrediction:
    """
    Execute ML prediction and material calculations for a detected pothole.
    Returns and stores the RepairPrediction object.
    """
    logger.info("Running repair assessment: pothole_id='%s'", pothole_id)

    # 1. Fetch pothole info
    info = db.query(PotholeInfo).filter(PotholeInfo.detected_pothole_id == pothole_id).first()
    if not info:
        logger.error("Pothole info not found: id='%s'", pothole_id)
        raise ValueError(f"Pothole info not found for ID: {pothole_id}")

    logger.info(
        "Pothole info: depth=%.1fcm diameter=%.1fcm area=%.1fcm2 severity='%s'",
        info.depth_cm, info.diameter_cm, info.area_cm2, info.severity_class,
    )

    # 2. Find existing prediction (any status), clear soft-delete if present
    existing_pred = db.query(RepairPrediction).filter(
        RepairPrediction.detected_pothole_id == pothole_id
    ).first()
    if existing_pred:
        logger.info("Replacing existing prediction: pothole_id='%s'", pothole_id)
        existing_pred.deleted_at = None

    # 3. Predict repair method and labor cost using Random Forest / fallback
    repair_method, labor_cost, confidence = ml_service.predict(
        depth_cm=info.depth_cm,
        diameter_cm=info.diameter_cm,
        area_cm2=info.area_cm2
    )
    logger.info("ML predict: method='%s' labor=%.2f confidence=%.2f", repair_method, labor_cost, confidence)

    # 4. Fetch available materials from database to get unit costs
    materials = {m.name.lower().replace(" ", "_"): m for m in db.query(Material).all()}
    
    # Fallback to creating mock materials in memory if DB not seeded (should not happen normally)
    def get_material_or_fallback(key, default_name, default_cost, default_unit):
        if key in materials:
            return materials[key]
        # create and return a temp material (unsaved) just in case
        return Material(name=default_name, unit_cost=default_cost, unit=default_unit)

    mat_cold_mix = get_material_or_fallback("cold_mix_asphalt", "Cold Mix Asphalt", 850.0, "bag")
    mat_hot_mix = get_material_or_fallback("hot_mix_asphalt", "Hot Mix Asphalt", 1200.0, "bag")
    mat_tack_coat = get_material_or_fallback("tack_coat_emulsion", "Tack Coat Emulsion", 350.0, "liter")
    mat_gravel = get_material_or_fallback("coarse_aggregates_(gravel)", "Coarse Aggregates (Gravel)", 950.0, "cu_m")
    mat_sand = get_material_or_fallback("fine_aggregates_(sand)", "Fine Aggregates (Sand)", 450.0, "cu_m")

    # 5. Calculate material quantities depending on repair method
    recommended_materials = []
    
    volume_cm3 = info.area_cm2 * info.depth_cm
    
    if repair_method == "scaling":
        # Needs tack coat and sand
        tack_qty = max(0.5, info.area_cm2 * 0.0001)  # 1L per 10,000 cm2 (1 m2)
        sand_qty = max(0.01, volume_cm3 * 0.000001)  # volume in cubic meters
        
        recommended_materials.append((mat_tack_coat, tack_qty))
        recommended_materials.append((mat_sand, sand_qty))
        
    elif repair_method == "cold_mix":
        # Needs cold mix asphalt and tack coat
        # Density of cold mix is ~2.2 g/cm3. Bag is 40kg (40,000g).
        asphalt_bags = max(1.0, (volume_cm3 * 2.2) / 40000.0)
        tack_qty = max(1.0, info.area_cm2 * 0.00015)
        
        recommended_materials.append((mat_cold_mix, asphalt_bags))
        recommended_materials.append((mat_tack_coat, tack_qty))
        
    elif repair_method == "hot_mix":
        # Needs hot mix asphalt and tack coat
        # Density is ~2.3 g/cm3. Bag is 50kg.
        asphalt_bags = max(1.0, (volume_cm3 * 2.3) / 50000.0)
        tack_qty = max(1.0, info.area_cm2 * 0.0002)
        
        recommended_materials.append((mat_hot_mix, asphalt_bags))
        recommended_materials.append((mat_tack_coat, tack_qty))
        
    else:  # blocking
        # Needs gravel for base, hot mix asphalt, and tack coat
        gravel_vol = max(0.02, volume_cm3 * 0.000001 * 0.5) # 50% gravel base
        asphalt_bags = max(1.0, (volume_cm3 * 2.3 * 0.5) / 50000.0)
        tack_qty = max(1.0, info.area_cm2 * 0.0002)
        
        recommended_materials.append((mat_gravel, gravel_vol))
        recommended_materials.append((mat_hot_mix, asphalt_bags))
        recommended_materials.append((mat_tack_coat, tack_qty))

    # 6. Create or update Prediction and Material line items
    materials_cost = 0.0
    
    if existing_pred:
        prediction = existing_pred
        prediction.repair_method = repair_method
        prediction.labor_cost = labor_cost
        prediction.materials_cost = 0.0
        prediction.total_cost = 0.0
        prediction.confidence = confidence
        prediction.predicted_at = datetime.utcnow()
        prediction.model_version = "rf-v1.0"
        prediction.deleted_at = None
        for old_rm in prediction.repair_materials:
            db.delete(old_rm)
    else:
        prediction = RepairPrediction(
            detected_pothole_id=pothole_id,
            repair_method=repair_method,
            labor_cost=labor_cost,
            materials_cost=0.0,
            total_cost=0.0,
            confidence=confidence,
            predicted_at=datetime.utcnow(),
            model_version="rf-v1.0"
        )
        db.add(prediction)

    db.flush()

    for mat, qty in recommended_materials:
        if not mat.id:
            db.add(mat)
            db.flush()
            db.refresh(mat)

        subtotal = round(qty * mat.unit_cost, 2)
        materials_cost += subtotal

        rep_mat = RepairMaterial(
            prediction_id=prediction.detected_pothole_id,
            material_id=mat.id,
            quantity=round(qty, 3),
            subtotal=subtotal
        )
        db.add(rep_mat)

    logger.debug("Repair materials calculated: method='%s' count=%d", repair_method, len(recommended_materials))

    # 7. Update prediction totals
    prediction.materials_cost = round(materials_cost, 2)
    prediction.total_cost = round(labor_cost + materials_cost, 2)
    logger.info(
        "Prediction totals: method='%s' labor=%.2f materials=%.2f total=%.2f confidence=%.2f",
        repair_method, labor_cost, materials_cost, prediction.total_cost, confidence,
    )
    
    # 8. Update detected pothole status
    pothole = db.query(DetectedPothole).filter(DetectedPothole.id == pothole_id, DetectedPothole.deleted_at == None).first()
    if pothole and pothole.status == "received":
        pothole.status = "predicted"
        logger.info("Status updated: '%s' -> 'predicted'", pothole_id)

    db.commit()
    db.refresh(prediction)
    logger.info("Prediction saved: pothole_id='%s' method='%s'", pothole_id, repair_method)
    return prediction
