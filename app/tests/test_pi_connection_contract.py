import base64
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import types
from uuid import UUID

import pytest

from app.models import DetectedPothole


OPERATOR_HEADERS = {"X-Operator-API-Key": "test-operator-key"}
FIXTURE = Path(__file__).resolve().parents[2] / "contracts" / "pi-connection-v1.json"


def _load_pi_contract_module(pi_root: Path):
    package_name = "_roadwatch_pi_contract_bridge"
    runtime_path = pi_root / "pothole_runtime"
    package = types.ModuleType(package_name)
    package.__path__ = [str(runtime_path)]
    sys.modules[package_name] = package
    module_name = f"{package_name}.api_contract"
    spec = importlib.util.spec_from_file_location(
        module_name, runtime_path / "api_contract.py"
    )
    if spec is None or spec.loader is None:
        raise ImportError("could not load Pi API contract builder")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def test_external_pi_fixture_matches_api_fixture_byte_for_byte():
    pi_root = os.environ.get("ROADWATCH_PI_REPO")
    if not pi_root:
        pytest.skip("ROADWATCH_PI_REPO is set by the cross-repository gate")
    external = Path(pi_root) / "contracts" / "pi-connection-v1.json"
    assert external.read_bytes() == FIXTURE.read_bytes()


def test_pi_fixture_is_created_once_and_replayed_idempotently(client, db):
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evidence = base64.b64decode(fixture["evidence_base64"], validate=True)
    device = client.post(
        "/devices", headers=OPERATOR_HEADERS, json={"label": "pi-contract-v1"}
    ).json()
    headers = {"X-Device-API-Key": device["api_key"]}

    first = client.post(
        "/detections", headers=headers, data=fixture["form"],
        files={"image": ("connection.jpg", io.BytesIO(evidence), "image/jpeg")},
    )
    second = client.post(
        "/detections", headers=headers, data=fixture["form"],
        files={"image": ("connection.jpg", io.BytesIO(evidence), "image/jpeg")},
    )

    assert first.status_code == 201
    assert first.json()["duplicate"] is False
    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert UUID(first.json()["id"])
    assert second.json()["id"] == first.json()["id"]
    assert db.query(DetectedPothole).filter_by(
        device_id=device["device_id"],
        client_event_id=fixture["form"]["client_event_id"],
    ).count() == 1


def test_pi_fixture_replay_rejects_changed_immutable_content(client, db):
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evidence = base64.b64decode(fixture["evidence_base64"], validate=True)
    device = client.post(
        "/devices", headers=OPERATOR_HEADERS, json={"label": "pi-contract-v1-changed"}
    ).json()
    headers = {"X-Device-API-Key": device["api_key"]}

    first = client.post(
        "/detections", headers=headers, data=fixture["form"],
        files={"image": ("connection.jpg", io.BytesIO(evidence), "image/jpeg")},
    )
    changed_form = {**fixture["form"], "depth_cm": "4.6"}
    replay = client.post(
        "/detections", headers=headers, data=changed_form,
        files={"image": ("connection.jpg", io.BytesIO(evidence), "image/jpeg")},
    )

    assert first.status_code == 201
    assert replay.status_code == 409
    assert replay.json() == {
        "detail": "client_event_id is already associated with different immutable content"
    }
    assert db.query(DetectedPothole).filter_by(
        device_id=device["device_id"],
        client_event_id=fixture["form"]["client_event_id"],
    ).count() == 1


def test_external_pi_multipart_builder_posts_the_golden_event(client, db, tmp_path):
    pi_root_value = os.environ.get("ROADWATCH_PI_REPO")
    if not pi_root_value:
        pytest.skip("ROADWATCH_PI_REPO is set by the cross-repository gate")
    pi_root = Path(pi_root_value).resolve()
    api_contract = _load_pi_contract_module(pi_root)
    event_ledger = sys.modules[f"{api_contract.__package__}.event_ledger"]
    assert Path(api_contract.__file__).resolve().is_relative_to(pi_root)

    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evidence = base64.b64decode(fixture["evidence_base64"], validate=True)
    evidence_path = tmp_path / "connection.jpg"
    evidence_path.write_bytes(evidence)
    payload = {
        name: value
        for name, value in fixture["form"].items()
        if name != "evidence_sha256"
    }
    event = event_ledger.PendingEvent(
        client_event_id=payload["client_event_id"],
        scene_id=payload["scene_id"],
        state="ready",
        payload=payload,
        evidence_path=evidence_path,
        evidence_sha256=fixture["form"]["evidence_sha256"],
        retry_count=0,
    )
    built_form = api_contract.multipart_form(event)
    assert built_form == fixture["form"]

    device = client.post(
        "/devices", headers=OPERATOR_HEADERS, json={"label": "pi-builder-contract-v1"}
    ).json()
    headers = {"X-Device-API-Key": device["api_key"]}
    first = client.post(
        "/detections", headers=headers, data=built_form,
        files={"image": ("connection.jpg", io.BytesIO(evidence), "image/jpeg")},
    )
    replay = client.post(
        "/detections", headers=headers, data=built_form,
        files={"image": ("connection.jpg", io.BytesIO(evidence), "image/jpeg")},
    )

    assert first.status_code == 201
    assert first.json()["duplicate"] is False
    assert replay.status_code == 200
    assert replay.json()["duplicate"] is True
    assert replay.json()["id"] == first.json()["id"]
    detection = db.query(DetectedPothole).filter_by(
        device_id=device["device_id"],
        client_event_id=built_form["client_event_id"],
    ).one()
    assert detection.evidence_sha256 == built_form["evidence_sha256"]
