import logging
from datetime import datetime
from sqlalchemy.orm import Session
from ..models import Report, DetectedPothole, RepairRecommendation
from .s3 import s3_service
from .report_gen import generate_dpwh_report_pdf

logger = logging.getLogger(__name__)

def get_or_generate_report(db: Session, detection_id: str) -> Report:
    """
    Get existing report or generate a new PDF report, upload to S3, and save to DB.
    """
    logger.info("Getting/generating report: detection_id='%s'", detection_id)

    # 1. Check if report already exists
    report = db.query(Report).filter(
        Report.detected_pothole_id == detection_id,
        Report.deleted_at == None
    ).first()
    if report:
        logger.info("Existing report found: id='%s' status='%s'", report.id, report.status)
        return report

    # 2. Get pothole detection
    pothole = db.query(DetectedPothole).filter(DetectedPothole.id == detection_id, DetectedPothole.deleted_at == None).first()
    if not pothole:
        logger.error("Detection not found: id='%s'", detection_id)
        raise ValueError(f"Detection not found with ID: {detection_id}")

    recommendation = db.query(RepairRecommendation).filter(
        RepairRecommendation.detected_pothole_id == detection_id,
        RepairRecommendation.is_current.is_(True),
        RepairRecommendation.deleted_at.is_(None),
    ).order_by(RepairRecommendation.version.desc()).first()
    if recommendation is None and pothole.prediction is None:
        raise ValueError("repair recommendation is not ready")

    # 4. Construct pothole data dictionary for PDF generator
    repair_materials = []
    if recommendation is not None:
        for material in recommendation.materials:
            repair_materials.append({
                "name": material.name,
                "quantity": material.quantity,
                "unit": material.unit,
                "unit_cost": material.unit_price,
                "subtotal": material.subtotal,
            })
        prediction_data = {
            "repair_method": recommendation.repair_method or "needs_review",
            "labor_cost": recommendation.labor_cost,
            "materials_cost": recommendation.materials_cost,
            "total_cost": recommendation.total_cost,
            "confidence": recommendation.confidence or 0.0,
            "model_version": recommendation.model_version or "unavailable",
            "repair_materials": repair_materials,
        }
    else:
        for rm in pothole.prediction.repair_materials:
            repair_materials.append({
                "name": rm.material.name,
                "quantity": rm.quantity,
                "unit": rm.material.unit,
                "unit_cost": rm.material.unit_cost,
                "subtotal": rm.subtotal,
            })
        prediction_data = {
            "repair_method": pothole.prediction.repair_method,
            "labor_cost": pothole.prediction.labor_cost,
            "materials_cost": pothole.prediction.materials_cost,
            "total_cost": pothole.prediction.total_cost,
            "confidence": pothole.prediction.confidence,
            "model_version": pothole.prediction.model_version,
            "repair_materials": repair_materials,
        }

    pothole_data = {
        "id": pothole.id,
        "device_id": pothole.device_id,
        "detected_at": pothole.detected_at,
        "lat": pothole.lat,
        "lng": pothole.lng,
        "accuracy_m": pothole.accuracy_m,
        "model_version": pothole.model_version,
        "status": pothole.status,
        "info": {
            "area_cm2": pothole.info.area_cm2,
            "diameter_cm": pothole.info.diameter_cm,
            "depth_cm": pothole.info.depth_cm,
            "severity_class": pothole.info.severity_class,
            "segmentation_confidence": pothole.info.segmentation_confidence
        },
        "prediction": prediction_data,
    }

    # 5. Generate PDF report
    logger.info("Generating PDF report...")
    pdf_bytes = generate_dpwh_report_pdf(pothole_data)
    logger.info("PDF generated: %d bytes", len(pdf_bytes))

    # 6. Upload PDF to S3/Local S3
    object_name = f"reports/DPWH_Report_{pothole.id}.pdf"
    pdf_url = s3_service.upload_file(
        file_content=pdf_bytes,
        object_name=object_name,
        content_type="application/pdf"
    )
    logger.info("PDF uploaded: %s", object_name)

    # 7. Check for soft-deleted report to reactivate, or create new
    soft_deleted = db.query(Report).filter(
        Report.detected_pothole_id == detection_id,
        Report.deleted_at != None
    ).first()
    if soft_deleted:
        soft_deleted.deleted_at = None
        soft_deleted.pdf_url = pdf_url
        soft_deleted.status = "draft"
        soft_deleted.generated_at = datetime.utcnow()
        report = soft_deleted
        logger.info("Report reactivated: id='%s'", report.id)
    else:
        report = Report(
            detected_pothole_id=pothole.id,
            pdf_url=pdf_url,
            status="draft",
            generated_at=datetime.utcnow()
        )
        db.add(report)

    pothole.status = "reported"

    db.commit()
    db.refresh(report)

    logger.info("Report saved: id='%s' pdf_url='%s' status='%s'", report.id, report.pdf_url, report.status)
    return report
