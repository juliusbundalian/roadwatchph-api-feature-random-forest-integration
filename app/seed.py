import logging
from datetime import datetime
from sqlalchemy.orm import Session
from .database import SessionLocal
from .models import Device, DetectedPothole, PotholeInfo, RepairPrediction, Material, RepairMaterial, Report
from .services.auth import hash_api_key

logger = logging.getLogger(__name__)

def seed_materials(db: Session):
    default_materials = [
        {"name": "Cold Mix Asphalt", "unit_cost": 850.0, "unit": "bag"},
        {"name": "Hot Mix Asphalt", "unit_cost": 1200.0, "unit": "bag"},
        {"name": "Tack Coat Emulsion", "unit_cost": 350.0, "unit": "liter"},
        {"name": "Fine Aggregates (Sand)", "unit_cost": 450.0, "unit": "cu_m"},
        {"name": "Coarse Aggregates (Gravel)", "unit_cost": 950.0, "unit": "cu_m"},
        {"name": "Bituminous Prime Coat", "unit_cost": 400.0, "unit": "liter"},
        {"name": "Portland Cement", "unit_cost": 240.0, "unit": "bag"},
    ]
    
    for item in default_materials:
        existing = db.query(Material).filter(Material.name == item["name"]).first()
        if not existing:
            mat = Material(name=item["name"], unit_cost=item["unit_cost"], unit=item["unit"])
            db.add(mat)
            logger.debug("Material inserted: '%s' (₱%.2f/%s)", item["name"], item["unit_cost"], item["unit"])
        else:
            logger.debug("Material skipped (exists): '%s'", item["name"])
    db.commit()
    logger.info("Seeded %d materials", len(default_materials))


def seed_devices(db: Session):
    demo_devices = [
        {
            "device_id": "vehicle-route-01",
            "label": "Dashcam Unit 01 (Daet Route)",
            "api_key_hash": hash_api_key("rw_key_demo123"),
            "registered_at": datetime.fromisoformat("2026-01-15T08:00:00")
        },
        {
            "device_id": "vehicle-route-02",
            "label": "Dashcam Unit 02 (Talistay Route)",
            "api_key_hash": hash_api_key("rw_key_demo456"),
            "registered_at": datetime.fromisoformat("2026-02-01T09:30:00")
        }
    ]

    for dev in demo_devices:
        existing = db.query(Device).filter(Device.device_id == dev["device_id"]).first()
        if not existing:
            device = Device(
                device_id=dev["device_id"],
                label=dev["label"],
                api_key_hash=dev["api_key_hash"],
                registered_at=dev["registered_at"]
            )
            db.add(device)
            logger.debug("Device inserted: '%s' label='%s'", dev["device_id"], dev["label"])
        else:
            logger.debug("Device skipped (exists): '%s'", dev["device_id"])
    db.commit()
    logger.info("Seeded %d devices", len(demo_devices))


def seed_sample_detections(db: Session):
    existing_count = db.query(DetectedPothole).filter(DetectedPothole.deleted_at == None).count()
    if existing_count > 0:
        logger.info("Detections already seeded (%d), skipping", existing_count)
        return

    hot_mix_mat = db.query(Material).filter(Material.name == "Hot Mix Asphalt").first()
    tack_coat_mat = db.query(Material).filter(Material.name == "Tack Coat Emulsion").first()
    cold_mix_mat = db.query(Material).filter(Material.name == "Cold Mix Asphalt").first()

    samples = [
        {
            "id": "det-2026-001",
            "device_id": "vehicle-route-01",
            "detected_at": datetime.fromisoformat("2026-07-20T14:30:00"),
            "lat": 14.5995,
            "lng": 120.9842,
            "accuracy_m": 2.5,
            "image_ref": "samples/pothole_01.jpg",
            "model_version": "yolov8-seg-v1.0",
            "status": "reported",
            "info": {
                "area_cm2": 450.5,
                "diameter_cm": 24.0,
                "depth_cm": 8.5,
                "severity_class": "moderate",
                "segmentation_confidence": 0.89
            },
            "prediction": {
                "repair_method": "hot_mix",
                "labor_cost": 2500.0,
                "materials_cost": 1550.0,
                "total_cost": 4050.0,
                "confidence": 0.91,
                "predicted_at": datetime.fromisoformat("2026-07-20T14:31:00"),
                "model_version": "rf-v1.0",
                "materials": [
                    {"material": hot_mix_mat, "quantity": 1.0, "subtotal": 1200.0},
                    {"material": tack_coat_mat, "quantity": 1.0, "subtotal": 350.0}
                ]
            },
            "report": {
                "pdf_url": "/static/reports/report_det-2026-001.pdf",
                "status": "submitted",
                "generated_at": datetime.fromisoformat("2026-07-20T14:32:00")
            }
        },
        {
            "id": "det-2026-002",
            "device_id": "vehicle-route-01",
            "detected_at": datetime.fromisoformat("2026-07-21T09:15:00"),
            "lat": 14.5800,
            "lng": 121.0000,
            "accuracy_m": 1.8,
            "image_ref": "samples/pothole_02.jpg",
            "model_version": "yolov8-seg-v1.0",
            "status": "predicted",
            "info": {
                "area_cm2": 120.0,
                "diameter_cm": 12.0,
                "depth_cm": 2.5,
                "severity_class": "minor",
                "segmentation_confidence": 0.94
            },
            "prediction": {
                "repair_method": "scaling",
                "labor_cost": 625.0,
                "materials_cost": 850.0,
                "total_cost": 1475.0,
                "confidence": 0.95,
                "predicted_at": datetime.fromisoformat("2026-07-21T09:16:00"),
                "model_version": "rf-v1.0",
                "materials": [
                    {"material": cold_mix_mat, "quantity": 1.0, "subtotal": 850.0}
                ]
            },
            "report": {
                "pdf_url": "/static/reports/report_det-2026-002.pdf",
                "status": "draft",
                "generated_at": datetime.fromisoformat("2026-07-21T09:16:30")
            }
        },
        {
            "id": "det-2026-003",
            "device_id": "vehicle-route-02",
            "detected_at": datetime.fromisoformat("2026-07-21T10:00:00"),
            "lat": 14.6100,
            "lng": 120.9700,
            "accuracy_m": 3.1,
            "image_ref": "samples/pothole_03.jpg",
            "model_version": "yolov8-seg-v1.0",
            "status": "predicted",
            "info": {
                "area_cm2": 1250.0,
                "diameter_cm": 45.0,
                "depth_cm": 12.5,
                "severity_class": "severe",
                "segmentation_confidence": 0.87
            },
            "prediction": {
                "repair_method": "blocking",
                "labor_cost": 4625.0,
                "materials_cost": 3100.0,
                "total_cost": 7725.0,
                "confidence": 0.88,
                "predicted_at": datetime.fromisoformat("2026-07-21T10:01:00"),
                "model_version": "rf-v1.0",
                "materials": [
                    {"material": hot_mix_mat, "quantity": 2.0, "subtotal": 2400.0},
                    {"material": tack_coat_mat, "quantity": 2.0, "subtotal": 700.0}
                ]
            },
            "report": {
                "pdf_url": "/static/reports/report_det-2026-003.pdf",
                "status": "draft",
                "generated_at": datetime.fromisoformat("2026-07-21T10:01:30")
            }
        }
    ]

    for item in samples:
        det = DetectedPothole(
            id=item["id"],
            device_id=item["device_id"],
            detected_at=item["detected_at"],
            lat=item["lat"],
            lng=item["lng"],
            accuracy_m=item["accuracy_m"],
            image_ref=item["image_ref"],
            model_version=item["model_version"],
            status=item["status"]
        )
        db.add(det)

        info = PotholeInfo(
            detected_pothole_id=item["id"],
            **item["info"]
        )
        db.add(info)

        pred_data = item["prediction"].copy()
        materials_list = pred_data.pop("materials", [])
        pred = RepairPrediction(
            detected_pothole_id=item["id"],
            **pred_data
        )
        db.add(pred)

        for mat_item in materials_list:
            if mat_item["material"]:
                rm = RepairMaterial(
                    prediction_id=item["id"],
                    material_id=mat_item["material"].id,
                    quantity=mat_item["quantity"],
                    subtotal=mat_item["subtotal"]
                )
                db.add(rm)

        rep = Report(
            detected_pothole_id=item["id"],
            **item["report"]
        )
        db.add(rep)

        logger.debug("Seeded detection: id='%s' device='%s' status='%s'",
                     item["id"], item["device_id"], item["status"])

    db.commit()
    logger.info("Seeded %d sample detections", len(samples))


def run_seed():
    db = SessionLocal()
    try:
        logger.info("Seeding materials...")
        seed_materials(db)
        logger.info("Seeding demo devices...")
        seed_devices(db)
        logger.info("Seeding sample detections...")
        seed_sample_detections(db)
        logger.info("Seeding completed successfully!")
    finally:
        db.close()


if __name__ == "__main__":
    run_seed()
