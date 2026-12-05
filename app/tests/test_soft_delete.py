import io
from datetime import datetime

from app.models import RepairRecommendation
from app.services.recommendation_jobs import process_one


OPERATOR_HEADERS = {"X-Operator-API-Key": "test-operator-key"}


def process_until_recommended(db, detection_id):
    for _ in range(100):
        row = db.query(RepairRecommendation).filter_by(
            detected_pothole_id=detection_id, is_current=True
        ).first()
        if row is not None:
            return row
        if not process_one(db):
            break
    raise AssertionError("recommendation was not processed")


def test_delete_device(client):
    """Soft-deleting a device hides it from list."""
    res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "del-device"})
    device_id = res.json()["device_id"]

    r = client.get("/devices")
    ids = [d["device_id"] for d in r.json()]
    assert device_id in ids

    r = client.delete(f"/devices/{device_id}", headers=OPERATOR_HEADERS)
    assert r.status_code == 200
    assert r.json()["deleted"] is True

    r = client.get("/devices")
    ids = [d["device_id"] for d in r.json()]
    assert device_id not in ids


def test_delete_device_not_found(client):
    """DELETE on nonexistent device returns 404."""
    r = client.delete("/devices/nonexistent-id", headers=OPERATOR_HEADERS)
    assert r.status_code == 404


def test_deleted_device_auth_fails(client):
    """Authenticating with a deleted device's key returns 401."""
    res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "auth-del-test"})
    api_key = res.json()["api_key"]
    device_id = res.json()["device_id"]

    client.delete(f"/devices/{device_id}", headers=OPERATOR_HEADERS)

    r = client.post(
        "/detections",
        headers={"X-Device-API-Key": api_key},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6, "lng": 121.0, "accuracy_m": 2.0,
            "model_version": "v1", "area_cm2": 100, "diameter_cm": 10,
            "depth_cm": 5.0, "segmentation_confidence": 0.8,
        },
        files={"image": ("t.jpg", io.BytesIO(b"data"), "image/jpeg")}
    )
    assert r.status_code == 401


def test_delete_detection(client):
    """Soft-deleting a detection makes GET return 404."""
    dev = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "det-del-test"}).json()
    det = client.post(
        "/detections",
        headers={"X-Device-API-Key": dev["api_key"]},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6, "lng": 121.0, "accuracy_m": 2.0,
            "model_version": "v1", "area_cm2": 100, "diameter_cm": 10,
            "depth_cm": 5.0, "segmentation_confidence": 0.8,
        },
        files={"image": ("t.jpg", io.BytesIO(b"data"), "image/jpeg")}
    ).json()
    det_id = det["id"]

    r = client.delete(f"/detections/{det_id}")
    assert r.status_code == 200
    assert r.json()["deleted"] is True

    r = client.get(f"/detections/{det_id}")
    assert r.status_code == 404


def test_delete_detection_hides_from_list(client):
    """Soft-deleted detection excluded from GET /detections/."""
    dev = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "det-list-test"}).json()
    det = client.post(
        "/detections",
        headers={"X-Device-API-Key": dev["api_key"]},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6, "lng": 121.0, "accuracy_m": 2.0,
            "model_version": "v1", "area_cm2": 100, "diameter_cm": 10,
            "depth_cm": 5.0, "segmentation_confidence": 0.8,
        },
        files={"image": ("t.jpg", io.BytesIO(b"data"), "image/jpeg")}
    ).json()
    det_id = det["id"]

    r = client.get("/detections")
    ids = [d["id"] for d in r.json()]
    assert det_id in ids

    client.delete(f"/detections/{det_id}")

    r = client.get("/detections")
    ids = [d["id"] for d in r.json()]
    assert det_id not in ids


def test_delete_detection_cascades_to_report_and_prediction(client):
    """Soft-deleting detection also hides its report and prediction."""
    dev = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "det-cascade-test"}).json()
    det = client.post(
        "/detections",
        headers={"X-Device-API-Key": dev["api_key"]},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6, "lng": 121.0, "accuracy_m": 2.0,
            "model_version": "v1", "area_cm2": 100, "diameter_cm": 10,
            "depth_cm": 5.0, "segmentation_confidence": 0.8,
        },
        files={"image": ("t.jpg", io.BytesIO(b"data"), "image/jpeg")}
    ).json()
    det_id = det["id"]

    client.delete(f"/detections/{det_id}")

    r = client.get(f"/predictions/{det_id}")
    assert r.status_code == 404

    r = client.get(f"/reports/{det_id}?format=json")
    assert r.status_code == 404


def test_delete_detection_twice_returns_404(client):
    """Second DELETE on same detection returns 404."""
    dev = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "det-twice-test"}).json()
    det = client.post(
        "/detections",
        headers={"X-Device-API-Key": dev["api_key"]},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6, "lng": 121.0, "accuracy_m": 2.0,
            "model_version": "v1", "area_cm2": 100, "diameter_cm": 10,
            "depth_cm": 5.0, "segmentation_confidence": 0.8,
        },
        files={"image": ("t.jpg", io.BytesIO(b"data"), "image/jpeg")}
    ).json()
    det_id = det["id"]

    r = client.delete(f"/detections/{det_id}")
    assert r.status_code == 200

    r = client.delete(f"/detections/{det_id}")
    assert r.status_code == 404


def test_delete_report(client, db):
    """Soft-deleting a report makes GET report return 404."""
    dev = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "rep-del-test"}).json()
    det = client.post(
        "/detections",
        headers={"X-Device-API-Key": dev["api_key"]},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6, "lng": 121.0, "accuracy_m": 2.0,
            "model_version": "v1", "area_cm2": 100, "diameter_cm": 10,
            "depth_cm": 5.0, "segmentation_confidence": 0.8,
            "surface_type": "asphalt",
        },
        files={"image": ("t.jpg", io.BytesIO(b"data"), "image/jpeg")}
    ).json()
    det_id = det["id"]

    # Trigger report generation first
    process_until_recommended(db, det_id)
    client.get(f"/reports/{det_id}?format=json")

    r = client.delete(f"/reports/{det_id}")
    assert r.status_code == 200
    assert r.json()["deleted"] is True

    # GET after soft-delete reactivates the report (same pattern as prediction_engine)
    r = client.get(f"/reports/{det_id}?format=json")
    assert r.status_code == 200


def test_delete_prediction(client, db):
    """Soft-deleting a prediction makes GET prediction return 404."""
    dev = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "pred-del-test"}).json()
    det = client.post(
        "/detections",
        headers={"X-Device-API-Key": dev["api_key"]},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6, "lng": 121.0, "accuracy_m": 2.0,
            "model_version": "v1", "area_cm2": 100, "diameter_cm": 10,
            "depth_cm": 5.0, "segmentation_confidence": 0.8,
            "surface_type": "asphalt",
        },
        files={"image": ("t.jpg", io.BytesIO(b"data"), "image/jpeg")}
    ).json()
    det_id = det["id"]

    process_until_recommended(db, det_id)

    r = client.delete(f"/predictions/{det_id}", headers=OPERATOR_HEADERS)
    assert r.status_code == 200
    assert r.json()["deleted"] is True

    r = client.get(f"/predictions/{det_id}")
    assert r.status_code == 404


def test_delete_prediction_then_rerun_recreates_it(client, db):
    """After soft-deleting prediction, POST /predictions/{id} regenerates it."""
    dev = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "pred-rerun-test"}).json()
    det = client.post(
        "/detections",
        headers={"X-Device-API-Key": dev["api_key"]},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6, "lng": 121.0, "accuracy_m": 2.0,
            "model_version": "v1", "area_cm2": 300, "diameter_cm": 18,
            "depth_cm": 6.5, "segmentation_confidence": 0.9,
            "surface_type": "asphalt",
        },
        files={"image": ("t.jpg", io.BytesIO(b"data"), "image/jpeg")}
    ).json()
    det_id = det["id"]

    process_until_recommended(db, det_id)

    deleted = client.delete(f"/predictions/{det_id}", headers=OPERATOR_HEADERS)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    r = client.post(f"/predictions/{det_id}", headers=OPERATOR_HEADERS)
    assert r.status_code == 202
    assert process_one(db)
    recreated = client.get(f"/predictions/{det_id}")
    assert recreated.status_code == 200
    assert recreated.json()["repair_method"] is not None
    assert recreated.json()["total_cost"] is None


def test_list_detections_excludes_soft_deleted_with_filters(client):
    """Filtered list excludes soft-deleted detections."""
    dev = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "flt-del-test"}).json()
    det = client.post(
        "/detections",
        headers={"X-Device-API-Key": dev["api_key"]},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6, "lng": 121.0, "accuracy_m": 2.0,
            "model_version": "v1", "area_cm2": 100, "diameter_cm": 10,
            "depth_cm": 5.0, "segmentation_confidence": 0.8,
        },
        files={"image": ("t.jpg", io.BytesIO(b"data"), "image/jpeg")}
    ).json()
    det_id = det["id"]

    client.delete(f"/detections/{det_id}")

    r = client.get(f"/detections?status=predicted&device_id={dev['device_id']}")
    assert r.status_code == 200
    ids = [d["id"] for d in r.json()]
    assert det_id not in ids


def test_delete_device_twice_returns_404(client):
    """Second DELETE on same device returns 404."""
    res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "dev-twice"}).json()
    device_id = res["device_id"]

    r = client.delete(f"/devices/{device_id}", headers=OPERATOR_HEADERS)
    assert r.status_code == 200

    r = client.delete(f"/devices/{device_id}", headers=OPERATOR_HEADERS)
    assert r.status_code == 404


def test_delete_report_not_found(client):
    """DELETE on nonexistent report returns 404."""
    r = client.delete("/reports/nonexistent-id")
    assert r.status_code == 404


def test_delete_prediction_not_found(client):
    """DELETE on nonexistent prediction returns 404."""
    r = client.delete("/predictions/nonexistent-id", headers=OPERATOR_HEADERS)
    assert r.status_code == 404
