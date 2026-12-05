from __future__ import annotations

import importlib.util
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import (
    AuditEvent,
    DetectedPothole,
    Device,
    PotholeInfo,
    PriceCatalog,
    RecommendationJob,
    RepairRecommendation,
)
from app.services import prediction_engine
from app.services.recommendation_jobs import process_one
from app.api.endpoints.catalogs import activate_catalog


OPERATOR_HEADERS = {"X-Operator-API-Key": "test-operator-key"}


def add_unknown_detection(db, *, suffix: str) -> DetectedPothole:
    device_id = f"review-device-{suffix}"
    db.add(Device(device_id=device_id, label="Review device", api_key_hash=f"unused-{suffix}"))
    detection = DetectedPothole(
        id=f"review-detection-{suffix}",
        device_id=device_id,
        client_event_id=f"review-event-{suffix}",
        detected_at=datetime.now(timezone.utc),
        lat=14.6,
        lng=121.0,
        accuracy_m=2.0,
        image_ref="/static/evidence.jpg",
        model_version="edge-v1",
        surface_type="unknown",
        surface_source="vision_model",
        ingestion_status="accepted",
        measurement_status="valid",
        recommendation_status="needs_surface_review",
    )
    detection.info = PotholeInfo(
        area_cm2=500.0,
        diameter_cm=25.0,
        depth_cm=5.0,
        severity_class="moderate",
        severity_level="medium",
        segmentation_confidence=0.9,
    )
    db.add(detection)
    db.commit()
    return detection


@pytest.mark.parametrize("headers", [{}, {"X-Operator-API-Key": "wrong"}])
def test_operator_key_is_required_for_surface_review(client, db, headers):
    detection = add_unknown_detection(db, suffix=f"auth-{len(db.query(DetectedPothole).all())}")
    response = client.patch(
        f"/detections/{detection.id}/review",
        headers=headers,
        json={"surface_type": "asphalt", "reason": "verified from evidence"},
    )
    assert response.status_code == 401
    assert response.json() == {"detail": "invalid or missing operator credential"}


def test_unconfigured_operator_key_is_stable_401(client, monkeypatch):
    monkeypatch.delenv("OPERATOR_API_KEY", raising=False)
    response = client.post(
        "/devices", headers=OPERATOR_HEADERS, json={"label": "not-created"}
    )
    assert response.status_code == 401
    assert response.json() == {"detail": "invalid or missing operator credential"}


@pytest.mark.parametrize("configured", [
    "replace-with-a-long-random-secret",
    "short",
    "   ",
    "x" * 513,
])
def test_unsafe_operator_configuration_fails_closed(client, monkeypatch, configured):
    monkeypatch.setenv("OPERATOR_API_KEY", configured)
    response = client.post(
        "/devices", headers={"X-Operator-API-Key": configured}, json={"label": "blocked"}
    )
    assert response.status_code == 401
    assert response.json() == {"detail": "invalid or missing operator credential"}


def test_overlong_presented_operator_key_fails_closed(client):
    response = client.post(
        "/devices", headers={"X-Operator-API-Key": "x" * 513}, json={"label": "blocked"}
    )
    assert response.status_code == 401
    assert response.json() == {"detail": "invalid or missing operator credential"}


def test_device_mutations_require_operator_but_reads_remain_compatible(client, db):
    created = client.post("/devices", json={"label": "blocked"})
    assert created.status_code == 401
    created = client.post("/devices", headers=OPERATOR_HEADERS, json={"label": "managed"})
    assert created.status_code == 201
    device_id = created.json()["device_id"]
    assert client.get("/devices").status_code == 200
    assert client.patch(f"/devices/{device_id}", json={"label": "blocked"}).status_code == 401
    assert client.patch(
        f"/devices/{device_id}", headers=OPERATOR_HEADERS, json={"label": "updated"}
    ).status_code == 200
    assert client.delete(f"/devices/{device_id}").status_code == 401
    assert client.delete(f"/devices/{device_id}", headers=OPERATOR_HEADERS).status_code == 200
    actions = {
        row.action for row in db.query(AuditEvent).filter_by(
            resource_type="device", resource_id=device_id
        )
    }
    assert actions == {"device_create", "device_update", "device_delete"}


def test_surface_review_is_audited_and_requeues_owned_job(client, db):
    detection = add_unknown_detection(db, suffix="audited")
    job = RecommendationJob(
        detected_pothole_id=detection.id,
        state="processing",
        claim_token="stale-worker-token",
        lease_expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    db.add(job)
    db.commit()

    response = client.patch(
        f"/detections/{detection.id}/review",
        headers=OPERATOR_HEADERS,
        json={"surface_type": "asphalt", "reason": " verified from evidence "},
    )
    assert response.status_code == 200
    assert response.json()["surface_type"] == "asphalt"
    assert response.json()["surface_source"] == "operator_review"
    assert response.json()["recommendation_status"] == "pending"
    db.expire_all()
    job = db.query(RecommendationJob).filter_by(detected_pothole_id=detection.id).one()
    assert job.state == "pending"
    assert job.claim_token is None
    assert job.lease_expires_at is None
    assert job.last_error is None
    audits = db.query(AuditEvent).filter_by(
        detection_id=detection.id, action="surface_review"
    ).order_by(AuditEvent.field).all()
    assert [(row.field, row.previous_value, row.new_value) for row in audits] == [
        ("recommendation_status", "needs_surface_review", "pending"),
        ("surface_source", "vision_model", "operator_review"),
        ("surface_type", "unknown", "asphalt"),
    ]
    assert all(row.actor == "operator" and row.action == "surface_review" for row in audits)
    assert all(row.reason == "verified from evidence" for row in audits)
    requested = db.query(AuditEvent).filter_by(
        detection_id=detection.id, action="surface_review_requested"
    ).one()
    assert requested.reason == "verified from evidence"
    assert "claim_token" not in str(requested.previous_value)
    assert "claim_token" not in str(requested.new_value)


def test_repeated_review_invalidates_current_recommendation_and_survives_worker_failure(
    client, db, monkeypatch
):
    detection = add_unknown_detection(db, suffix="stale-recommendation")
    detection.surface_type = "asphalt"
    detection.surface_source = "operator_review"
    detection.recommendation_status = "preliminary"
    detection.recommendation_job = RecommendationJob(state="processing", claim_token="old-claim")
    recommendation = RepairRecommendation(
        detected_pothole_id=detection.id,
        version=1,
        status="preliminary",
        repair_method="hot_mix_patching",
        confidence=0.8,
        alternative_scores={"hot_mix_patching": 0.8},
        explanations=["old result"],
        cost_status="unavailable",
        is_current=True,
    )
    db.add(recommendation)
    db.commit()

    response = client.patch(
        f"/detections/{detection.id}/review",
        headers=OPERATOR_HEADERS,
        json={"surface_type": "asphalt", "reason": "second evidence review"},
    )
    assert response.status_code == 200
    assert response.json()["recommendation_status"] == "pending"
    db.expire_all()
    assert db.get(RepairRecommendation, recommendation.id).is_current is False
    history = client.get(f"/recommendations/{detection.id}")
    assert history.status_code == 200
    assert history.json()[0]["is_current"] is False
    requested = db.query(AuditEvent).filter_by(
        detection_id=detection.id, action="surface_review_requested"
    ).one()
    assert requested.previous_value["job_state"] == "processing"
    assert requested.new_value["job_state"] == "pending"
    invalidated = db.query(AuditEvent).filter_by(
        detection_id=detection.id, action="recommendation_invalidate"
    ).one()
    assert invalidated.previous_value == {"version": 1, "is_current": True}
    assert invalidated.new_value == {"version": 1, "is_current": False}

    job_id = detection.recommendation_job.id
    db.query(RecommendationJob).filter(
        RecommendationJob.id != job_id
    ).update({RecommendationJob.state: "completed"}, synchronize_session=False)
    db.commit()
    monkeypatch.setattr(
        prediction_engine,
        "compute_recommendation",
        lambda source: (_ for _ in ()).throw(RuntimeError("temporary worker failure")),
    )
    assert process_one(db) is True
    db.expire_all()
    assert db.get(RepairRecommendation, recommendation.id).is_current is False
    assert db.get(RecommendationJob, job_id).state == "retry"


@pytest.mark.parametrize("payload", [
    {"surface_type": "unknown", "reason": "checked"},
    {"surface_type": "gravel", "reason": "checked"},
    {"surface_type": "asphalt", "reason": "   "},
    {"surface_type": "asphalt", "reason": "x" * 501},
])
def test_surface_review_validates_surface_and_reason(client, db, payload):
    detection = add_unknown_detection(db, suffix=f"invalid-{len(db.query(DetectedPothole).all())}")
    response = client.patch(f"/detections/{detection.id}/review", headers=OPERATOR_HEADERS, json=payload)
    assert response.status_code == 422
    db.expire_all()
    assert db.get(DetectedPothole, detection.id).surface_type == "unknown"
    assert db.query(AuditEvent).filter_by(detection_id=detection.id).count() == 0


def catalog_payload(version="ncr-2026-q3", **overrides):
    payload = {
        "version": version,
        "currency": " php ",
        "region": " ncr ",
        "source": " DPWH schedule ",
        "effective_date": "2026-07-01",
        "is_validated": False,
    }
    payload.update(overrides)
    return payload


def test_catalog_crud_rates_activation_and_audit(client, db):
    assert client.post("/catalogs", json=catalog_payload()).status_code == 401
    created = client.post("/catalogs", headers=OPERATOR_HEADERS, json=catalog_payload())
    assert created.status_code == 201, created.text
    catalog = created.json()
    catalog_id = catalog["id"]
    assert catalog["currency"] == "PHP"
    assert catalog["region"] == "NCR"
    assert catalog["source"] == "DPWH schedule"
    assert client.get("/catalogs").status_code == 200
    assert client.get(f"/catalogs/{catalog_id}").status_code == 200

    material = client.put(
        f"/catalogs/{catalog_id}/materials/hot_mix_asphalt_kg",
        headers=OPERATOR_HEADERS,
        json={"unit": "kg", "unit_price": "65.50"},
    )
    assert material.status_code == 200, material.text
    assert material.json()["unit_price"] == "65.50"
    labor = client.put(
        f"/catalogs/{catalog_id}/labor-rates/hot_mix_patching",
        headers=OPERATOR_HEADERS,
        json={"cost_per_m2": "800.00", "minimum_charge": "500.00", "is_validated": True},
    )
    assert labor.status_code == 200, labor.text
    assert client.post(f"/catalogs/{catalog_id}/activate", headers=OPERATOR_HEADERS).status_code == 409

    updated = client.patch(
        f"/catalogs/{catalog_id}", headers=OPERATOR_HEADERS, json={"is_validated": True}
    )
    assert updated.status_code == 200, updated.text
    activated = client.post(f"/catalogs/{catalog_id}/activate", headers=OPERATOR_HEADERS)
    assert activated.status_code == 200, activated.text
    assert activated.json()["is_active"] is True
    assert activated.json()["activated_at"] is not None
    audits = db.query(AuditEvent).filter_by(resource_type="price_catalog", resource_id=catalog_id).all()
    assert {row.action for row in audits} >= {
        "catalog_create", "material_price_upsert", "labor_rate_upsert",
        "catalog_update", "catalog_activate",
    }


def test_activation_deactivates_existing_catalog_in_normalized_scope(client, db):
    first = client.post(
        "/catalogs", headers=OPERATOR_HEADERS,
        json=catalog_payload("scope-v1", is_validated=True),
    ).json()
    assert client.post(f"/catalogs/{first['id']}/activate", headers=OPERATOR_HEADERS).status_code == 200
    second = client.post(
        "/catalogs", headers=OPERATOR_HEADERS,
        json=catalog_payload("scope-v2", region="Ncr", currency="php", is_validated=True),
    ).json()
    response = client.post(f"/catalogs/{second['id']}/activate", headers=OPERATOR_HEADERS)
    assert response.status_code == 200, response.text
    db.expire_all()
    assert db.get(PriceCatalog, first["id"]).is_active is False
    assert db.get(PriceCatalog, second["id"]).is_active is True


def test_published_catalogs_are_permanently_immutable_but_can_be_reactivated(client, db):
    first = client.post(
        "/catalogs", headers=OPERATOR_HEADERS,
        json=catalog_payload("immutable-v1", region="REGION-IMM", is_validated=True),
    ).json()
    client.put(
        f"/catalogs/{first['id']}/materials/tack_coat_l", headers=OPERATOR_HEADERS,
        json={"unit": "liter", "unit_price": "120.00"},
    )
    first_active = client.post(
        f"/catalogs/{first['id']}/activate", headers=OPERATOR_HEADERS
    ).json()
    first_activated_at = first_active["activated_at"]
    second = client.post(
        "/catalogs", headers=OPERATOR_HEADERS,
        json=catalog_payload("immutable-v2", region="region-imm", is_validated=True),
    ).json()
    client.post(f"/catalogs/{second['id']}/activate", headers=OPERATOR_HEADERS)

    for response in (
        client.patch(
            f"/catalogs/{first['id']}", headers=OPERATOR_HEADERS,
            json={"source": "changed"},
        ),
        client.put(
            f"/catalogs/{first['id']}/materials/tack_coat_l", headers=OPERATOR_HEADERS,
            json={"unit": "liter", "unit_price": "999.00"},
        ),
        client.delete(
            f"/catalogs/{first['id']}/materials/tack_coat_l", headers=OPERATOR_HEADERS
        ),
        client.put(
            f"/catalogs/{second['id']}/labor-rates/hot_mix_patching",
            headers=OPERATOR_HEADERS,
            json={"cost_per_m2": "1.00", "minimum_charge": "1.00"},
        ),
    ):
        assert response.status_code == 409
        assert response.json() == {
            "detail": "Published catalogs are immutable; create a new version"
        }

    reactivated = client.post(
        f"/catalogs/{first['id']}/activate", headers=OPERATOR_HEADERS
    )
    assert reactivated.status_code == 200
    assert reactivated.json()["activated_at"] == first_activated_at
    db.expire_all()
    assert db.get(PriceCatalog, first["id"]).is_active is True
    assert db.get(PriceCatalog, second["id"]).is_active is False


def test_activation_refreshes_stale_identity_before_deciding_publication(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'stale-activation.sqlite'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    setup = Session()
    first = PriceCatalog(
        id="stale-first", version="stale-v1", currency="PHP", region="STALE",
        source="test", effective_date=date(2026, 1, 1), is_validated=True,
        is_active=False,
    )
    second = PriceCatalog(
        id="stale-second", version="stale-v2", currency="PHP", region="STALE",
        source="test", effective_date=date(2026, 2, 1), is_validated=True,
        is_active=False,
    )
    setup.add_all([first, second])
    setup.commit()
    setup.close()

    stale_session = Session()
    publisher_session = Session()
    stale = stale_session.get(PriceCatalog, first.id)
    assert stale.activated_at is None
    # End the read transaction while deliberately retaining stale attributes in
    # this identity map, as a request that waited behind another activator can.
    stale_session.commit()

    activate_catalog(first.id, operator="operator", db=publisher_session)
    original_activated_at = publisher_session.get(PriceCatalog, first.id).activated_at
    assert original_activated_at is not None
    activate_catalog(second.id, operator="operator", db=publisher_session)
    assert publisher_session.get(PriceCatalog, first.id).is_active is False

    reactivated = activate_catalog(first.id, operator="operator", db=stale_session)
    assert reactivated.activated_at == original_activated_at
    stale_session.expire_all()
    assert stale_session.get(PriceCatalog, first.id).activated_at == original_activated_at
    publication_audits = stale_session.query(AuditEvent).filter_by(
        resource_type="price_catalog",
        resource_id=first.id,
        action="catalog_publish",
    ).all()
    assert len(publication_audits) == 1
    assert stale_session.query(AuditEvent).filter_by(
        resource_type="price_catalog",
        resource_id=first.id,
        action="catalog_reactivate",
    ).count() == 1
    stale_session.close()
    publisher_session.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_catalog_collection_is_bounded_summary_with_deterministic_pagination(client, db):
    for index in range(55):
        response = client.post(
            "/catalogs", headers=OPERATOR_HEADERS,
            json=catalog_payload(f"page-{index:02d}", region=f"PAGE-{index:02d}"),
        )
        assert response.status_code == 201
    default_page = client.get("/catalogs")
    assert default_page.status_code == 200
    assert len(default_page.json()) == 50
    assert all(
        "material_prices" not in row and "labor_rates" not in row
        for row in default_page.json()
    )
    assert client.get("/catalogs?limit=101").status_code == 422
    assert client.get("/catalogs?offset=-1").status_code == 422

    expected = [
        row.id for row in db.query(PriceCatalog).filter(
            PriceCatalog.deleted_at.is_(None)
        ).order_by(PriceCatalog.created_at.desc(), PriceCatalog.id).offset(3).limit(5)
    ]
    first_page = client.get("/catalogs?limit=5&offset=3").json()
    second_page = client.get("/catalogs?limit=5&offset=3").json()
    assert [row["id"] for row in first_page] == expected
    assert second_page == first_page


@pytest.mark.parametrize("path,payload", [
    ("/catalogs", catalog_payload("bad-empty", region=" ")),
    ("/catalogs", catalog_payload("bad-currency", currency="PHILIPPINE PESO")),
])
def test_catalog_inputs_are_validated(client, path, payload):
    assert client.post(path, headers=OPERATOR_HEADERS, json=payload).status_code == 422


def test_catalog_rate_inputs_are_validated(client):
    catalog = client.post(
        "/catalogs", headers=OPERATOR_HEADERS, json=catalog_payload("invalid-rates")
    ).json()
    catalog_id = catalog["id"]
    assert client.put(
        f"/catalogs/{catalog_id}/materials/code", headers=OPERATOR_HEADERS,
        json={"unit": "bag", "unit_price": "1.00"},
    ).status_code == 422


def test_catalog_rate_deletes_are_protected_audited_and_hidden(client, db):
    catalog = client.post(
        "/catalogs", headers=OPERATOR_HEADERS, json=catalog_payload("delete-rates")
    ).json()
    catalog_id = catalog["id"]
    client.put(
        f"/catalogs/{catalog_id}/materials/tack_coat_l", headers=OPERATOR_HEADERS,
        json={"unit": "liter", "unit_price": "120.00"},
    )
    client.put(
        f"/catalogs/{catalog_id}/labor-rates/cold_mix_patching", headers=OPERATOR_HEADERS,
        json={"cost_per_m2": "700.00", "minimum_charge": "400.00"},
    )
    assert client.delete(f"/catalogs/{catalog_id}/materials/tack_coat_l").status_code == 401
    assert client.delete(f"/catalogs/{catalog_id}/labor-rates/cold_mix_patching").status_code == 401
    assert client.delete(
        f"/catalogs/{catalog_id}/materials/tack_coat_l", headers=OPERATOR_HEADERS
    ).status_code == 200
    assert client.delete(
        f"/catalogs/{catalog_id}/labor-rates/cold_mix_patching", headers=OPERATOR_HEADERS
    ).status_code == 200
    payload = client.get(f"/catalogs/{catalog_id}").json()
    assert payload["material_prices"] == []
    assert payload["labor_rates"] == []
    actions = {
        row.action for row in db.query(AuditEvent).filter_by(
            resource_type="price_catalog", resource_id=catalog_id
        )
    }
    assert {"material_price_delete", "labor_rate_delete"} <= actions
    assert client.put(
        f"/catalogs/{catalog_id}/labor-rates/not-a-method", headers=OPERATOR_HEADERS,
        json={"cost_per_m2": "1.00", "minimum_charge": "1.00", "is_validated": True},
    ).status_code == 422


def test_catalog_soft_deleted_rows_are_not_returned(client, db):
    row = PriceCatalog(
        version="deleted-v1", currency="PHP", region="CAR", source="old",
        effective_date=date(2025, 1, 1), deleted_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.commit()
    assert client.get(f"/catalogs/{row.id}").status_code == 404
    assert row.id not in {item["id"] for item in client.get("/catalogs").json()}


def test_audit_migration_follows_005_and_round_trips_sqlite(tmp_path):
    path = Path("migrations/versions/006_audit_events.py")
    spec = importlib.util.spec_from_file_location("migration_006", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    assert module.down_revision == "005_price_catalogs"

    engine = create_engine(f"sqlite:///{tmp_path / 'audit.sqlite'}")
    metadata = sa.MetaData()
    sa.Table(
        "detected_potholes", metadata,
        sa.Column("id", sa.String(), primary_key=True),
    )
    sa.Table(
        "price_catalogs", metadata,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
    )
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(sa.text(
            "INSERT INTO price_catalogs (id, is_active) VALUES ('active-before-006', true)"
        ))
        context = MigrationContext.configure(connection)
        module.op = Operations(context)
        module.upgrade()
        assert "audit_events" in inspect(connection).get_table_names()
        assert "activated_at" in {
            column["name"] for column in inspect(connection).get_columns("price_catalogs")
        }
        assert connection.execute(sa.text(
            "SELECT activated_at FROM price_catalogs WHERE id = 'active-before-006'"
        )).scalar_one() is not None
        indexes = {item["name"] for item in inspect(connection).get_indexes("audit_events")}
        assert {"ix_audit_events_detection_created", "ix_audit_events_resource_created"} <= indexes
        module.downgrade()
        assert "audit_events" not in inspect(connection).get_table_names()
        assert "activated_at" not in {
            column["name"] for column in inspect(connection).get_columns("price_catalogs")
        }
    engine.dispose()


def test_operator_secret_is_not_logged(client, caplog):
    secret = "should-never-appear-in-logs"
    with caplog.at_level("DEBUG"):
        response = client.post(
            "/devices", headers={"X-Operator-API-Key": secret}, json={"label": "blocked"}
        )
    assert response.status_code == 401
    assert secret not in caplog.text
