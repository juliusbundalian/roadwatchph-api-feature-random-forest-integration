from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

from app.models import AuditEvent, DetectedPothole, Device, RepairOutcome, utcnow


OPERATOR_HEADERS = {"X-Operator-API-Key": "test-operator-key"}


def add_detection(db, suffix: str, *, deleted: bool = False) -> DetectedPothole:
    device = Device(
        device_id=f"outcome-device-{suffix}",
        label="Outcome device",
        api_key_hash=f"unused-{suffix}",
    )
    detection = DetectedPothole(
        id=f"outcome-detection-{suffix}",
        device=device,
        detected_at=datetime.now(timezone.utc),
        lat=14.6,
        lng=121.0,
        accuracy_m=2.0,
        image_ref="/static/evidence.jpg",
        model_version="edge-v1",
        deleted_at=utcnow() if deleted else None,
    )
    db.add(detection)
    db.commit()
    return detection


def outcome_payload(**overrides):
    payload = {
        "actual_method": "hot_mix_patching",
        "actual_materials": [{
            "material_code": "hot_mix_asphalt_kg",
            "name": " Hot mix asphalt ",
            "unit": "kg",
            "quantity": "10.2500",
            "unit_price": "65.50",
        }],
        "actual_material_cost": "760.25",
        "actual_labor_cost": "500.10",
        "completion_status": "completed",
        "follow_up_condition": " intact ",
        "rework_required": False,
    }
    payload.update(overrides)
    return payload


def create_outcome(client, db, suffix: str, **overrides):
    detection = add_detection(db, suffix)
    response = client.post(
        f"/outcomes/{detection.id}",
        headers=OPERATOR_HEADERS,
        json=outcome_payload(**overrides),
    )
    assert response.status_code == 201, response.text
    return detection, response.json()


def test_create_outcome_computes_exact_total_and_starts_unreviewed(client, db):
    detection, payload = create_outcome(client, db, "create")
    assert payload["detected_pothole_id"] == detection.id
    assert payload["actual_total_cost"] == "1260.35"
    assert payload["actual_method"] == "hot_mix_patching"
    assert payload["actual_materials"] == [{
        "material_code": "hot_mix_asphalt_kg",
        "name": "Hot mix asphalt",
        "unit": "kg",
        "quantity": "10.2500",
        "unit_price": "65.50",
        "subtotal": "671.38",
    }]
    assert payload["validation_status"] == "unreviewed"
    assert payload["training_eligible"] is False
    assert payload["validated_by"] is None
    assert payload["validated_at"] is None


def test_total_is_null_unless_both_cost_components_are_supplied(client, db):
    _, only_material = create_outcome(
        client, db, "one-cost", actual_labor_cost=None,
    )
    assert only_material["actual_material_cost"] == "760.25"
    assert only_material["actual_labor_cost"] is None
    assert only_material["actual_total_cost"] is None


def test_create_rejects_client_total_invalid_numbers_and_unsupported_values(client, db):
    detection = add_detection(db, "invalid")
    invalid_payloads = [
        outcome_payload(actual_total_cost="0.01"),
        outcome_payload(actual_material_cost="NaN"),
        outcome_payload(actual_labor_cost="Infinity"),
        outcome_payload(actual_material_cost="-0.01"),
        outcome_payload(actual_material_cost="999999999999.99", actual_labor_cost="0.01"),
        outcome_payload(actual_method="throw_and_roll"),
        outcome_payload(completion_status="tomorrow"),
        outcome_payload(actual_materials=[{
            "material_code": "Bad code", "name": "Asphalt", "unit": "kg",
            "quantity": "1.0000", "unit_price": "1.00",
        }]),
        outcome_payload(actual_materials=[{
            "material_code": "asphalt", "name": " ", "unit": "kg",
            "quantity": "1.0000", "unit_price": "1.00",
        }]),
        outcome_payload(actual_materials=[{
            "material_code": "asphalt", "name": "Asphalt", "unit": "bag",
            "quantity": "1.0000", "unit_price": "1.00",
        }]),
        outcome_payload(actual_materials=[{
            "material_code": "asphalt", "name": "Asphalt", "unit": "kg",
            "quantity": "NaN", "unit_price": "1.00",
        }]),
        outcome_payload(actual_materials=[{
            "material_code": "asphalt", "name": "Asphalt", "unit": "kg",
            "quantity": "1.0000", "unit_price": "Infinity",
        }]),
    ]
    for payload in invalid_payloads:
        response = client.post(
            f"/outcomes/{detection.id}", headers=OPERATOR_HEADERS, json=payload,
        )
        assert response.status_code == 422, (payload, response.text)
    assert db.query(RepairOutcome).filter_by(detected_pothole_id=detection.id).count() == 0


def test_outcome_endpoints_require_operator_credentials(client, db):
    detection = add_detection(db, "auth")
    for method, path, payload in (
        ("post", f"/outcomes/{detection.id}", outcome_payload()),
        ("get", "/outcomes", None),
        ("get", "/outcomes/missing", None),
        ("patch", "/outcomes/missing", {"reason": "signed correction", "rework_required": True}),
        ("post", "/outcomes/missing/validate", {"reason": "signed record"}),
    ):
        response = getattr(client, method)(path, json=payload) if payload else getattr(client, method)(path)
        assert response.status_code == 401


def test_one_outcome_per_detection_and_missing_or_deleted_detection_rejected(client, db):
    detection, _ = create_outcome(client, db, "duplicate")
    duplicate = client.post(
        f"/outcomes/{detection.id}", headers=OPERATOR_HEADERS, json=outcome_payload(),
    )
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "Repair outcome already exists for detection"}
    assert client.post(
        "/outcomes/not-found", headers=OPERATOR_HEADERS, json=outcome_payload(),
    ).status_code == 404
    deleted = add_detection(db, "deleted-detection", deleted=True)
    assert client.post(
        f"/outcomes/{deleted.id}", headers=OPERATOR_HEADERS, json=outcome_payload(),
    ).status_code == 404


def test_get_and_bounded_deterministic_list_hide_soft_deleted_rows(client, db):
    _, first = create_outcome(client, db, "list-first")
    _, second = create_outcome(client, db, "list-second")
    assert client.get(f"/outcomes/{first['id']}", headers=OPERATOR_HEADERS).json()["id"] == first["id"]
    expected = [
        row.id for row in db.query(RepairOutcome).join(DetectedPothole).filter(
            RepairOutcome.deleted_at.is_(None), DetectedPothole.deleted_at.is_(None),
        ).order_by(RepairOutcome.created_at.desc(), RepairOutcome.id).limit(2)
    ]
    rows = client.get("/outcomes?limit=2", headers=OPERATOR_HEADERS).json()
    assert [row["id"] for row in rows] == expected
    assert client.get("/outcomes?limit=101", headers=OPERATOR_HEADERS).status_code == 422
    assert client.get("/outcomes?offset=-1", headers=OPERATOR_HEADERS).status_code == 422

    db.query(RepairOutcome).filter_by(id=second["id"]).update({"deleted_at": utcnow()})
    db.commit()
    assert client.get(f"/outcomes/{second['id']}", headers=OPERATOR_HEADERS).status_code == 404


def test_validation_is_idempotent_and_writes_one_immutable_audit(client, db):
    detection, created = create_outcome(client, db, "validate")
    response = client.post(
        f"/outcomes/{created['id']}/validate", headers=OPERATOR_HEADERS,
        json={"reason": " matched signed work record "},
    )
    assert response.status_code == 200, response.text
    validated = response.json()
    assert validated["validation_status"] == "validated"
    assert validated["training_eligible"] is True
    assert validated["validated_by"] == "operator"
    assert validated["validated_at"] is not None

    repeated = client.post(
        f"/outcomes/{created['id']}/validate", headers=OPERATOR_HEADERS,
        json={"reason": "another reason"},
    )
    assert repeated.status_code == 200
    assert repeated.json()["validated_at"] == validated["validated_at"]
    audits = db.query(AuditEvent).filter_by(
        resource_type="repair_outcome", resource_id=created["id"], action="outcome_validate",
    ).all()
    assert len(audits) == 1
    assert audits[0].detection_id == detection.id
    assert audits[0].reason == "matched signed work record"
    assert audits[0].previous_value is False
    assert audits[0].new_value is True


@pytest.mark.parametrize("reason", ["", "   ", "x" * 501])
def test_validation_requires_nonblank_bounded_reason(client, db, reason):
    _, created = create_outcome(client, db, f"bad-validation-{len(reason)}")
    response = client.post(
        f"/outcomes/{created['id']}/validate", headers=OPERATOR_HEADERS,
        json={"reason": reason},
    )
    assert response.status_code == 422


def test_edit_audits_each_changed_field_and_atomically_resets_validation(client, db):
    detection, created = create_outcome(client, db, "edit")
    client.post(
        f"/outcomes/{created['id']}/validate", headers=OPERATOR_HEADERS,
        json={"reason": "signed record"},
    )
    response = client.patch(
        f"/outcomes/{created['id']}", headers=OPERATOR_HEADERS,
        json={
            "reason": " corrected invoice ",
            "actual_material_cost": "800.25",
            "rework_required": True,
        },
    )
    assert response.status_code == 200, response.text
    edited = response.json()
    assert edited["actual_total_cost"] == "1300.35"
    assert edited["validation_status"] == "unreviewed"
    assert edited["training_eligible"] is False
    assert edited["validated_by"] is None
    assert edited["validated_at"] is None

    audits = db.query(AuditEvent).filter_by(
        resource_type="repair_outcome", resource_id=created["id"], action="outcome_update",
    ).order_by(AuditEvent.field).all()
    assert [row.field for row in audits] == [
        "actual_material_cost", "actual_total_cost", "rework_required",
    ]
    assert all(row.reason == "corrected invoice" and row.detection_id == detection.id for row in audits)
    resets = db.query(AuditEvent).filter_by(
        resource_type="repair_outcome", resource_id=created["id"], action="outcome_validation_reset",
    ).all()
    assert {row.field for row in resets} == {
        "validation_status", "training_eligible", "validated_by", "validated_at",
    }
    training_reset = next(row for row in resets if row.field == "training_eligible")
    assert training_reset.previous_value is True and training_reset.new_value is False


def test_edit_with_no_effective_changes_is_rejected_without_audit(client, db):
    _, created = create_outcome(client, db, "silent")
    response = client.patch(
        f"/outcomes/{created['id']}", headers=OPERATOR_HEADERS,
        json={"reason": "no actual correction", "rework_required": False},
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "No outcome fields changed"}
    assert db.query(AuditEvent).filter_by(
        resource_type="repair_outcome", resource_id=created["id"], action="outcome_update",
    ).count() == 0


@pytest.mark.parametrize(
    "field", [
        "actual_method", "actual_materials", "completion_status",
        "follow_up_condition", "rework_required",
    ],
)
def test_edit_rejects_null_for_nonnullable_facts(client, db, field):
    _, created = create_outcome(client, db, f"null-{field}")
    response = client.patch(
        f"/outcomes/{created['id']}", headers=OPERATOR_HEADERS,
        json={"reason": "bad correction", field: None},
    )
    assert response.status_code == 422


def test_missing_or_soft_deleted_outcomes_are_rejected(client, db):
    assert client.get("/outcomes/missing", headers=OPERATOR_HEADERS).status_code == 404
    assert client.patch(
        "/outcomes/missing", headers=OPERATOR_HEADERS,
        json={"reason": "correction", "rework_required": True},
    ).status_code == 404
    assert client.post(
        "/outcomes/missing/validate", headers=OPERATOR_HEADERS,
        json={"reason": "signed record"},
    ).status_code == 404

    _, created = create_outcome(client, db, "deleted-outcome")
    row = db.get(RepairOutcome, created["id"])
    row.deleted_at = utcnow()
    db.commit()
    assert client.get(f"/outcomes/{row.id}", headers=OPERATOR_HEADERS).status_code == 404
    assert client.post(
        f"/outcomes/{row.id}/validate", headers=OPERATOR_HEADERS,
        json={"reason": "signed record"},
    ).status_code == 404


def test_outcome_migration_follows_006_and_round_trips_sqlite(tmp_path):
    path = Path("migrations/versions/007_repair_outcomes.py")
    spec = importlib.util.spec_from_file_location("migration_007", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    assert module.down_revision == "006_audit_events"

    engine = create_engine(f"sqlite:///{tmp_path / 'outcomes.sqlite'}")
    metadata = sa.MetaData()
    sa.Table("detected_potholes", metadata, sa.Column("id", sa.String(), primary_key=True))
    metadata.create_all(engine)
    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        module.op = Operations(context)
        module.upgrade()
        assert "repair_outcomes" in inspect(connection).get_table_names()
        columns = {column["name"]: column for column in inspect(connection).get_columns("repair_outcomes")}
        cost_type = columns["actual_material_cost"]["type"]
        assert cost_type.precision == 14 and cost_type.scale == 2
        assert "duration" not in columns
        unique_columns = {
            tuple(item["column_names"])
            for item in inspect(connection).get_unique_constraints("repair_outcomes")
        }
        assert ("detected_pothole_id",) in unique_columns
        indexes = {item["name"] for item in inspect(connection).get_indexes("repair_outcomes")}
        assert {"ix_repair_outcomes_training", "ix_repair_outcomes_created"} <= indexes
        module.downgrade()
        assert "repair_outcomes" not in inspect(connection).get_table_names()
    engine.dispose()
