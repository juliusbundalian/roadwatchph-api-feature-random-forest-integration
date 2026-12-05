import io
import base64
from datetime import datetime
from unittest.mock import Mock

import pytest

from app.domain import MAX_AREA_CM2
from app.models import RepairRecommendation
from app.services.recommendation_jobs import process_one
from app.services.prediction_engine import run_repair_assessment


OPERATOR_HEADERS = {"X-Operator-API-Key": "test-operator-key"}


def process_until_recommended(db, detection_id):
    for _ in range(100):
        current = db.query(RepairRecommendation).filter_by(
            detected_pothole_id=detection_id, is_current=True
        ).first()
        if current is not None:
            return current
        if not process_one(db):
            break
    raise AssertionError(f"recommendation was not processed for {detection_id}")

def test_read_root(client):
    response = client.get("/materials")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)

def test_list_materials(client):
    response = client.get("/materials")
    assert response.status_code == 200
    materials = response.json()
    assert len(materials) > 0
    names = [m["name"] for m in materials]
    assert "Cold Mix Asphalt" in names
    assert "Hot Mix Asphalt" in names

def test_register_device(client):
    response = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "test-vehicle"})
    assert response.status_code == 201
    data = response.json()
    assert "device_id" in data
    assert "api_key" in data
    assert data["label"] == "test-vehicle"

def test_auth_failure(client):
    # Try posting a detection with invalid API Key
    response = client.post(
        "/detections",
        headers={"X-Device-API-Key": "invalid_key"},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.5995,
            "lng": 120.9842,
            "accuracy_m": 3.5,
            "model_version": "yolov8-seg-v1.0",
            "area_cm2": 450.5,
            "diameter_cm": 24.0,
            "depth_cm": 8.5,
            "segmentation_confidence": 0.89
        },
        files={"image": ("test.jpg", io.BytesIO(b"dummy image data"), "image/jpeg")}
    )
    assert response.status_code == 401

def test_submit_detection_and_verify(client, db):
    # 1. Register device
    dev_res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "auth-test-vehicle"})
    api_key = dev_res.json()["api_key"]
    device_id = dev_res.json()["device_id"]
    
    # 2. Submit detection
    detection_payload = {
        "detected_at": datetime.utcnow().isoformat(),
        "lat": 14.5995,
        "lng": 120.9842,
        "accuracy_m": 3.5,
        "model_version": "yolov8-seg-v1.0",
        "area_cm2": 450.5,
        "diameter_cm": 24.0,
        "depth_cm": 8.5,
        "segmentation_confidence": 0.92,
        "surface_type": "asphalt",
    }
    
    response = client.post(
        "/detections",
        headers={"X-Device-API-Key": api_key},
        data=detection_payload,
        files={"image": ("pothole.jpg", io.BytesIO(b"fake image data"), "image/jpeg")}
    )
    
    assert response.status_code == 201
    det_data = response.json()
    assert det_data["device_id"] == device_id
    assert det_data["status"] == "received"
    assert det_data["ingestion_status"] == "accepted"
    assert det_data["duplicate"] is False
    assert det_data["prediction"] is None

    det_id = det_data["id"]

    # 3. Retrieve detection
    get_res = client.get(f"/detections/{det_id}")
    assert get_res.status_code == 200
    assert get_res.json()["info"]["depth_cm"] == 8.5

    # 4. Prediction runs separately from ingestion.
    assert client.post(f"/recommendations/{det_id}/retry").status_code == 401
    predict_res = client.post(
        f"/recommendations/{det_id}/retry", headers=OPERATOR_HEADERS
    )
    assert predict_res.status_code == 202
    process_until_recommended(db, det_id)
    history = client.get(f"/recommendations/{det_id}")
    assert history.status_code == 200
    assert history.json()[0]["is_current"] is True
    pred_res = client.get(f"/predictions/{det_id}")
    assert pred_res.status_code == 200
    assert pred_res.json()["repair_method"] == "hot_mix_patching"
    assert pred_res.json()["total_cost"] is None

    # 5. Generate and retrieve report (JSON)
    rep_res = client.get(f"/reports/{det_id}?format=json")
    assert rep_res.status_code == 200
    assert rep_res.json()["status"] == "draft"
    assert "pdf_url" in rep_res.json()

def test_submit_batch_detections(client):
    # 1. Register device
    dev_res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "batch-vehicle"})
    api_key = dev_res.json()["api_key"]

    # 2. Build batch list
    fake_base64_image = base64.b64encode(b"fake image data").decode("utf-8")
    batch_payload = [
        {
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6012,
            "lng": 120.9850,
            "accuracy_m": 4.0,
            "model_version": "yolov8-seg-v1.0",
            "area_cm2": 250.0,
            "diameter_cm": 15.0,
            "depth_cm": 2.5,
            "segmentation_confidence": 0.85,
            "image_base64": fake_base64_image
        },
        {
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6025,
            "lng": 120.9862,
            "accuracy_m": 2.0,
            "model_version": "yolov8-seg-v1.0",
            "area_cm2": 950.0,
            "diameter_cm": 45.0,
            "depth_cm": 12.0,
            "segmentation_confidence": 0.95,
            "image_base64": fake_base64_image
        }
    ]

    response = client.post(
        "/detections/batch",
        headers={"X-Device-API-Key": api_key},
        json=batch_payload
    )
    
    assert response.status_code == 201
    assert response.json()["processed"] == 2


# --- Validation tests ---

def test_register_device_validation(client):
    # Empty label
    r = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": ""})
    assert r.status_code == 422

    # Label too long
    r = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "x" * 101})
    assert r.status_code == 422

    # Missing label
    r = client.post("/devices", headers=OPERATOR_HEADERS, json={})
    assert r.status_code == 422


def _post_detection(client, api_key, payload):
    """Helper: fresh BytesIO per call to avoid exhaustion."""
    files = {"image": ("t.jpg", io.BytesIO(b"data"), "image/jpeg")}
    return client.post(
        "/detections",
        headers={"X-Device-API-Key": api_key},
        data=payload,
        files=files,
    )


@pytest.mark.parametrize(
    ("content_type", "extension"),
    [("image/png", ".png"), ("image/webp", ".webp")],
)
def test_legacy_detection_preserves_allowed_image_format(
    client, monkeypatch, content_type, extension
):
    device = client.post(
        "/devices", headers=OPERATOR_HEADERS,
        json={"label": f"legacy-{extension[1:]}-device"}
    ).json()
    upload = Mock(return_value="/static/legacy-evidence")
    monkeypatch.setattr(
        "app.api.endpoints.detections.s3_service.upload_file", upload
    )

    response = client.post(
        "/detections",
        headers={"X-Device-API-Key": device["api_key"]},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6,
            "lng": 121.0,
            "accuracy_m": 2.0,
            "model_version": "legacy-v1",
            "area_cm2": 100,
            "diameter_cm": 10,
            "depth_cm": 5,
            "segmentation_confidence": 0.8,
        },
        files={"image": ("untrusted.exe", b"legacy evidence", content_type)},
    )

    assert response.status_code == 201
    call = upload.call_args.kwargs
    assert call["content_type"] == content_type
    assert call["object_name"].endswith(extension)

def test_submit_detection_form_validation(client):
    dev_res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "val-test"})
    api_key = dev_res.json()["api_key"]

    valid = {
        "detected_at": datetime.utcnow().isoformat(),
        "lat": 14.6,
        "lng": 121.0,
        "accuracy_m": 3.0,
        "model_version": "v1",
        "area_cm2": 100.0,
        "diameter_cm": 10.0,
        "depth_cm": 5.0,
        "segmentation_confidence": 0.8,
    }

    # lat > 90
    r = _post_detection(client, api_key, {**valid, "lat": 91})
    assert r.status_code == 400
    assert "lat" in r.json()["detail"]

    # lng < -180
    r = _post_detection(client, api_key, {**valid, "lng": -181})
    assert r.status_code == 400
    assert "lng" in r.json()["detail"]

    # depth <= 0
    r = _post_detection(client, api_key, {**valid, "depth_cm": 0})
    assert r.status_code == 400
    assert "depth_cm" in r.json()["detail"]

    # confidence > 1
    r = _post_detection(client, api_key, {**valid, "segmentation_confidence": 1.5})
    assert r.status_code == 400
    assert "confidence" in r.json()["detail"]

    # empty model_version (rejected by FastAPI form parser as missing)
    r = _post_detection(client, api_key, {**valid, "model_version": ""})
    assert r.status_code in (400, 422)

    # accuracy_m negative
    r = _post_detection(client, api_key, {**valid, "accuracy_m": -1})
    assert r.status_code == 400
    assert "accuracy_m" in r.json()["detail"]


def test_upload_failure_does_not_expose_internal_error(client, monkeypatch):
    device = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "upload-error-device"}).json()

    def fail_upload(**kwargs):
        raise RuntimeError("secret storage topology")

    monkeypatch.setattr(
        "app.api.endpoints.detections.s3_service.upload_file", fail_upload
    )
    response = _post_detection(
        client,
        device["api_key"],
        {
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6,
            "lng": 121.0,
            "accuracy_m": 3.0,
            "model_version": "v1",
            "area_cm2": 100.0,
            "diameter_cm": 10.0,
            "depth_cm": 5.0,
            "segmentation_confidence": 0.8,
        },
    )

    assert response.status_code == 500
    assert response.json() == {"detail": "Failed to upload evidence image"}


@pytest.mark.parametrize("depth_cm", ["nan", "inf", "-inf"])
def test_submit_detection_rejects_non_finite_depth_before_upload(
    client, monkeypatch, depth_cm
):
    dev_res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": f"non-finite-depth-{depth_cm}"})
    api_key = dev_res.json()["api_key"]
    upload_file = Mock()
    monkeypatch.setattr(
        "app.api.endpoints.detections.s3_service.upload_file", upload_file
    )

    response = _post_detection(
        client,
        api_key,
        {
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6,
            "lng": 121.0,
            "accuracy_m": 3.0,
            "model_version": "v1",
            "area_cm2": 100.0,
            "diameter_cm": 10.0,
            "depth_cm": depth_cm,
            "segmentation_confidence": 0.8,
        },
    )

    assert response.status_code == 400
    assert "depth_cm" in response.json()["detail"]
    upload_file.assert_not_called()


def test_submit_detection_rejects_overbound_measurement_before_upload(client, monkeypatch):
    dev_res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "overbound-area"})
    upload_file = Mock()
    monkeypatch.setattr("app.api.endpoints.detections.s3_service.upload_file", upload_file)
    response = _post_detection(
        client,
        dev_res.json()["api_key"],
        {
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6,
            "lng": 121.0,
            "accuracy_m": 3.0,
            "model_version": "v1",
            "area_cm2": MAX_AREA_CM2 + 1,
            "diameter_cm": 10.0,
            "depth_cm": 5.0,
            "segmentation_confidence": 0.8,
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"] == f"area_cm2 must be at most {MAX_AREA_CM2:g}"
    upload_file.assert_not_called()


def test_batch_detection_pydantic_validation(client):
    dev_res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "batch-val"})
    api_key = dev_res.json()["api_key"]
    headers = {"X-Device-API-Key": api_key}

    # lat out of range
    r = client.post("/detections/batch", headers=headers, json=[{
        "detected_at": datetime.utcnow().isoformat(),
        "lat": 100, "lng": 120, "accuracy_m": 1, "model_version": "v1",
        "area_cm2": 10, "diameter_cm": 5, "depth_cm": 2,
        "segmentation_confidence": 0.5, "image_base64": "abc"
    }])
    assert r.status_code == 422

    # physically implausible measurements are rejected before persistence
    r = client.post("/detections/batch", headers=headers, json=[{
        "detected_at": datetime.utcnow().isoformat(),
        "lat": 14, "lng": 120, "accuracy_m": 1, "model_version": "v1",
        "area_cm2": 10000001, "diameter_cm": 5, "depth_cm": 2,
        "segmentation_confidence": 0.5, "image_base64": "abc"
    }])
    assert r.status_code == 422

    # area_cm2 <= 0
    r = client.post("/detections/batch", headers=headers, json=[{
        "detected_at": datetime.utcnow().isoformat(),
        "lat": 14, "lng": 120, "accuracy_m": 1, "model_version": "v1",
        "area_cm2": 0, "diameter_cm": 5, "depth_cm": 2,
        "segmentation_confidence": 0.5, "image_base64": "abc"
    }])
    assert r.status_code == 422

    # empty image_base64
    r = client.post("/detections/batch", headers=headers, json=[{
        "detected_at": datetime.utcnow().isoformat(),
        "lat": 14, "lng": 120, "accuracy_m": 1, "model_version": "v1",
        "area_cm2": 10, "diameter_cm": 5, "depth_cm": 2,
        "segmentation_confidence": 0.5, "image_base64": ""
    }])
    assert r.status_code == 422


# --- Edge case tests ---

def test_get_detection_not_found(client):
    r = client.get("/detections/nonexistent-id")
    assert r.status_code == 404


def test_get_prediction_not_found(client):
    r = client.get("/predictions/nonexistent-id")
    assert r.status_code == 404


def test_get_report_pdf_redirect(client, db):
    # Register + submit detection to get a report
    dev_res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "report-test"})
    api_key = dev_res.json()["api_key"]

    det_res = client.post(
        "/detections",
        headers={"X-Device-API-Key": api_key},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6, "lng": 121.0, "accuracy_m": 2.0,
            "model_version": "v1", "area_cm2": 300, "diameter_cm": 18,
            "depth_cm": 6.5, "segmentation_confidence": 0.9,
            "surface_type": "asphalt",
        },
        files={"image": ("p.jpg", io.BytesIO(b"data"), "image/jpeg")}
    )
    det_id = det_res.json()["id"]
    process_until_recommended(db, det_id)

    # PDF format should redirect
    r = client.get(f"/reports/{det_id}?format=pdf", follow_redirects=False)
    assert r.status_code == 307


def test_rerun_prediction(client, db):
    dev_res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "rerun-test"})
    api_key = dev_res.json()["api_key"]

    det_res = client.post(
        "/detections",
        headers={"X-Device-API-Key": api_key},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6, "lng": 121.0, "accuracy_m": 2.0,
            "model_version": "v1", "area_cm2": 300, "diameter_cm": 18,
            "depth_cm": 6.5, "segmentation_confidence": 0.9,
            "surface_type": "asphalt",
        },
        files={"image": ("p.jpg", io.BytesIO(b"data"), "image/jpeg")}
    )
    det_id = det_res.json()["id"]
    assert det_res.json()["prediction"] is None

    # Explicit prediction remains available outside ingestion.
    process_until_recommended(db, det_id)
    original_prediction = client.get(f"/predictions/{det_id}").json()
    assert original_prediction["total_cost"] is None

    rerun = client.post(f"/predictions/{det_id}", headers=OPERATOR_HEADERS)
    assert rerun.status_code == 202
    assert process_one(db)
    rerun_prediction = client.get(f"/predictions/{det_id}").json()
    assert rerun_prediction["repair_method"] == original_prediction["repair_method"]


# --- Filtering / pagination tests ---

def test_list_detections_filter_by_severity(client):
    # Two existing seed detections have different severities
    r = client.get("/detections?severity=minor")
    assert r.status_code == 200
    for d in r.json():
        assert d["info"]["severity_class"] == "minor"

    r = client.get("/detections?severity=severe")
    assert r.status_code == 200
    for d in r.json():
        assert d["info"]["severity_class"] == "severe"

    # Invalid severity returns empty list (Query(enum=...) is OpenAPI-only)
    r = client.get("/detections?severity=invalid")
    assert r.status_code == 200
    assert r.json() == []


def test_list_detections_pagination(client):
    r = client.get("/detections?limit=1&offset=0")
    assert r.status_code == 200
    assert len(r.json()) <= 1

    # limit > 100 should be rejected
    r = client.get("/detections?limit=200")
    assert r.status_code == 422


def test_update_device(client):
    """PATCH /devices/{id} updates the device label."""
    res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "old-name"}).json()
    device_id = res["device_id"]

    r = client.patch(f"/devices/{device_id}", headers=OPERATOR_HEADERS, json={"label": "new-name"})
    assert r.status_code == 200
    assert r.json()["label"] == "new-name"

    # Not found
    r = client.patch("/devices/nonexistent", headers=OPERATOR_HEADERS, json={"label": "nope"})
    assert r.status_code == 404


def test_update_device_noop(client):
    """PATCH with no fields returns current device unchanged."""
    res = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "noop-test"}).json()
    r = client.patch(f"/devices/{res['device_id']}", headers=OPERATOR_HEADERS, json={})
    assert r.status_code == 200
    assert r.json()["label"] == "noop-test"


def test_update_detection(client):
    """PATCH /detections/{id} updates fields and re-runs prediction."""
    dev = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "patch-det"}).json()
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

    r = client.patch(f"/detections/{det_id}", json={"accuracy_m": 5.0, "status": "reported"})
    assert r.status_code == 200
    assert r.json()["accuracy_m"] == 5.0
    assert r.json()["status"] == "reported"

    # Not found
    r = client.patch("/detections/nonexistent", json={})
    assert r.status_code == 404


def test_update_detection_dimensions_requeues_prediction(client, db):
    """PATCH with dimension changes requeues asynchronous recommendation."""
    dev = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "patch-dim"}).json()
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

    r = client.patch(f"/detections/{det_id}", json={"info": {"depth_cm": 15.0, "area_cm2": 500}})
    assert r.status_code == 200
    assert r.json()["info"]["depth_cm"] == 15.0
    assert r.json()["info"]["area_cm2"] == 500
    assert r.json()["recommendation_status"] == "pending"
    process_until_recommended(db, det_id)
    prediction = client.get(f"/predictions/{det_id}")
    assert prediction.status_code == 200
    assert prediction.json()["total_cost"] is None

    overbound = client.patch(
        f"/detections/{det_id}",
        json={"info": {"depth_cm": 501}},
    )
    assert overbound.status_code == 422


def test_create_material(client):
    """POST /materials adds a new material."""
    r = client.post("/materials", json={"name": "Test Material", "unit_cost": 100.0, "unit": "kg"})
    assert r.status_code == 201
    data = r.json()
    assert data["name"] == "Test Material"
    assert data["unit_cost"] == 100.0

    # Duplicate name
    r = client.post("/materials", json={"name": "Test Material", "unit_cost": 200.0, "unit": "kg"})
    assert r.status_code == 409


def test_update_material(client):
    """PATCH /materials/{id} updates fields."""
    r = client.post("/materials", json={"name": "Updatable Mat", "unit_cost": 50.0, "unit": "liter"})
    mat_id = r.json()["id"]

    r = client.patch(f"/materials/{mat_id}", json={"unit_cost": 75.0})
    assert r.status_code == 200
    assert r.json()["unit_cost"] == 75.0
    assert r.json()["name"] == "Updatable Mat"

    # Not found
    r = client.patch("/materials/nonexistent", json={"unit_cost": 10.0})
    assert r.status_code == 404


def test_delete_material(client):
    """DELETE /materials/{id} removes unused material."""
    r = client.post("/materials", json={"name": "Deletable Mat", "unit_cost": 30.0, "unit": "bag"})
    mat_id = r.json()["id"]

    r = client.delete(f"/materials/{mat_id}")
    assert r.status_code == 200

    # Not found on second delete
    r = client.delete(f"/materials/{mat_id}")
    assert r.status_code == 404


def test_delete_material_in_use_returns_409(client, db):
    """DELETE on material referenced by a prediction returns 409."""
    device = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "legacy-material-ref"}).json()
    detection = client.post(
        "/detections",
        headers={"X-Device-API-Key": device["api_key"]},
        data={
            "detected_at": datetime.utcnow().isoformat(),
            "lat": 14.6, "lng": 121.0, "accuracy_m": 2.0,
            "model_version": "legacy-v1", "area_cm2": 300,
            "diameter_cm": 18, "depth_cm": 8.5,
            "segmentation_confidence": 0.9,
        },
        files={"image": ("legacy.jpg", io.BytesIO(b"data"), "image/jpeg")},
    ).json()
    run_repair_assessment(db, detection["id"])
    r = client.get("/materials")
    hot_mix = [m for m in r.json() if m["name"] == "Hot Mix Asphalt"][0]

    r = client.delete(f"/materials/{hot_mix['id']}")
    assert r.status_code == 409
