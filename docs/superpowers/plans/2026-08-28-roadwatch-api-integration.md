# Feature Implementation Plan

## RoadWatch API Integration

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn `roadwatchph-api` into an idempotent pothole-event ingestion service with asynchronous, auditable DPWH-rule and bootstrap-Random-Forest repair recommendations.

**Architecture:** Preserve the existing multipart `/detections` contract while adding device event identity, scene grouping, GPS/measurement provenance, and independent lifecycle statuses. Detection ingestion commits before a database-backed worker creates immutable recommendation versions; costs remain unavailable until a validated catalog contains every required material and labor rate.

**Tech Stack:** Python 3.13, FastAPI, Pydantic 2, SQLAlchemy 2, Alembic, PostgreSQL/PostGIS, SQLite tests, scikit-learn, joblib, PyYAML, pytest, Docker Compose.

---

## File structure

### New files

- `app/domain.py` — canonical surface, severity, repair-method, and lifecycle vocabulary.
- `app/services/repair_rules.py` — DPWH eligibility filtering and preferred bootstrap label.
- `app/services/ingestion.py` — checksum validation, idempotent persistence, and job creation.
- `app/services/recommendation_jobs.py` — durable job leasing, retry, and completion.
- `app/services/materials_engine.py` — versioned preliminary quantity formulas and validated-cost gating.
- `app/worker.py` — separately runnable recommendation worker.
- `app/api/endpoints/recommendations.py` — recommendation history and operator retry API.
- `app/api/endpoints/outcomes.py` — actual repair and follow-up API.
- `app/api/endpoints/catalogs.py` — validated price-catalog API.
- `ml/repair_rules.yaml` — versioned rule and bootstrap-label source.
- `ml/train_bootstrap.py` — deterministic classifier training and artifact metadata.
- `migrations/versions/003_detection_events.py` — event identity, provenance, statuses, and jobs.
- `migrations/versions/004_recommendation_history.py` — recommendation versions and materials.
- `migrations/versions/005_price_catalogs.py` — validated material prices and labor rates.
- `migrations/versions/006_audit_events.py` — operator review audit trail.
- `migrations/versions/007_repair_outcomes.py` — validated repair outcomes for future training.
- `app/tests/test_domain.py`
- `app/tests/test_event_models.py`
- `app/tests/test_ingestion_events.py`
- `app/tests/test_repair_rules.py`
- `app/tests/test_bootstrap_model.py`
- `app/tests/test_recommendation_worker.py`
- `app/tests/test_materials_engine.py`
- `app/tests/test_operator_workflow.py`
- `app/tests/test_outcomes.py`

### Existing files to modify

- `app/models.py` — add event, job, recommendation, catalog, audit, and outcome models.
- `app/schemas.py` — additive device responses and new operator schemas.
- `app/api/endpoints/detections.py` — delegate ingestion; remove synchronous assessment.
- `app/api/endpoints/predictions.py` — compatibility view of the current recommendation.
- `app/api/endpoints/devices.py` — require operator authorization for device administration.
- `app/api/endpoints/materials.py` — mark existing prices as legacy compatibility data.
- `app/services/auth.py` — add constant-time operator-key validation.
- `app/services/ml_model.py` — load and validate classifier-only bootstrap artifact.
- `app/services/prediction_engine.py` — orchestrate rules, model, materials, and history without committing internally.
- `app/main.py` — mount new routers and use configured CORS origins.
- `app/seed.py` — stop treating demo unit costs as validated estimates.
- `app/tests/conftest.py` — isolated storage, operator key, and clean function-scoped database.
- `app/tests/test_api.py` — update synchronous-prediction assumptions.
- `roadwatch-api-contract.yaml` — document the device contract and new statuses.
- `.env.example` — operator key, worker, catalog, and CORS settings.
- `docker-compose.yml` — add the recommendation worker.
- `PRODUCTION.md` and `readme.md` — deployment and provenance guidance.

## Task 1: Canonical domain vocabulary and severity

**Files:**
- Create: `app/domain.py`
- Create: `app/tests/test_domain.py`
- Modify: `app/services/ml_model.py`

- [ ] **Step 1: Write the failing domain tests**

```python
from app.domain import RepairMethod, RoadSurface, SeverityLevel, legacy_severity, severity_for_depth


def test_severity_boundaries_are_canonical():
    assert severity_for_depth(2.99) is SeverityLevel.LOW
    assert severity_for_depth(3.0) is SeverityLevel.MEDIUM
    assert severity_for_depth(7.99) is SeverityLevel.MEDIUM
    assert severity_for_depth(8.0) is SeverityLevel.HIGH


def test_legacy_severity_mapping_remains_available():
    assert legacy_severity(SeverityLevel.LOW) == "minor"
    assert legacy_severity(SeverityLevel.MEDIUM) == "moderate"
    assert legacy_severity(SeverityLevel.HIGH) == "severe"


def test_surface_and_method_wire_values_are_stable():
    assert RoadSurface.UNKNOWN.value == "unknown"
    assert RepairMethod.PAVEMENT_REBLOCKING.value == "pavement_reblocking"
```

- [ ] **Step 2: Run the tests and verify the missing module failure**

Run: `python -m pytest app/tests/test_domain.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'app.domain'`.

- [ ] **Step 3: Add the domain module and route legacy severity through it**

```python
# app/domain.py
from enum import Enum
import math


class RoadSurface(str, Enum):
    ASPHALT = "asphalt"
    CONCRETE = "concrete"
    UNKNOWN = "unknown"


class SurfaceSource(str, Enum):
    CONFIGURED = "configured"
    OPERATOR_REVIEW = "operator_review"
    VISION_MODEL = "vision_model"


class SeverityLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class RepairMethod(str, Enum):
    HOT_MIX_PATCHING = "hot_mix_patching"
    COLD_MIX_PATCHING = "cold_mix_patching"
    PAVEMENT_REBLOCKING = "pavement_reblocking"
    SCALING_REPAIR = "scaling_repair"


def severity_for_depth(depth_cm: float) -> SeverityLevel:
    if not math.isfinite(depth_cm) or depth_cm <= 0:
        raise ValueError("depth_cm must be a positive finite number")
    if depth_cm < 3.0:
        return SeverityLevel.LOW
    if depth_cm < 8.0:
        return SeverityLevel.MEDIUM
    return SeverityLevel.HIGH


def legacy_severity(level: SeverityLevel) -> str:
    return {
        SeverityLevel.LOW: "minor",
        SeverityLevel.MEDIUM: "moderate",
        SeverityLevel.HIGH: "severe",
    }[level]
```

Change `PotholeMLService.get_severity_class()` to return `legacy_severity(severity_for_depth(depth_cm))`. Do not change prediction behavior in this task.

- [ ] **Step 4: Run focused and existing API tests**

Run: `python -m pytest app/tests/test_domain.py app/tests/test_api.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/domain.py app/services/ml_model.py app/tests/test_domain.py
git commit -m "refactor: define canonical repair domain vocabulary"
```

## Task 2: Event identity, provenance, statuses, and durable jobs

**Files:**
- Create: `migrations/versions/003_detection_events.py`
- Create: `app/tests/test_event_models.py`
- Modify: `app/models.py`
- Modify: `app/schemas.py`

- [ ] **Step 1: Write failing metadata tests**

```python
from app.models import DetectedPothole, PotholeInfo, RecommendationJob


def test_detection_event_columns_exist():
    columns = DetectedPothole.__table__.columns
    for name in (
        "client_event_id", "scene_id", "antenna_lat", "antenna_lng",
        "gps_fix_age_ms", "gps_quality", "satellite_count", "hdop", "heading_deg",
        "pothole_offset_east_m", "pothole_offset_north_m", "coordinates_corrected", "surface_type",
        "surface_source", "evidence_sha256", "ingestion_status",
        "measurement_status", "recommendation_status", "repair_status",
    ):
        assert name in columns


def test_measurement_provenance_and_job_columns_exist():
    assert "severity_level" in PotholeInfo.__table__.columns
    assert "edge_severity_level" in PotholeInfo.__table__.columns
    assert "max_depth_cm" in PotholeInfo.__table__.columns
    assert "calibration_version" in PotholeInfo.__table__.columns
    assert "attempt_count" in RecommendationJob.__table__.columns
    assert "lease_expires_at" in RecommendationJob.__table__.columns
```

- [ ] **Step 2: Run the tests and verify the missing model failure**

Run: `python -m pytest app/tests/test_event_models.py -v`

Expected: FAIL because the new fields and `RecommendationJob` do not exist.

- [ ] **Step 3: Add model fields and the migration**

Add nullable event fields for legacy rows, non-null lifecycle defaults, and this job model:

```python
class RecommendationJob(Base):
    __tablename__ = "recommendation_jobs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    detected_pothole_id = Column(
        String, ForeignKey("detected_potholes.id"), nullable=False, unique=True
    )
    state = Column(String, nullable=False, default="pending")
    attempt_count = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    lease_expires_at = Column(DateTime, nullable=True)
    last_error = Column(String, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)
```

Use `Boolean`, `Integer`, `UniqueConstraint`, and the existing SQLAlchemy naming convention. Add `UniqueConstraint("device_id", "client_event_id", name="uq_detection_device_client_event")` to `DetectedPothole.__table_args__`.

Migration `003_detection_events.py` must add every field listed by the test, add measurement fields `severity_level`, `edge_severity_level`, `max_depth_cm`, `measurement_confidence`, `calibration_version`, `depth_model_version`, and `measurement_method`, create the unique constraint, and create `recommendation_jobs`. Its `downgrade()` must drop the job table, unique constraint, measurement fields, and detection fields in reverse order.

Extend `DetectedPotholeResponse` with optional provenance fields plus `duplicate: bool = False`; extend `PotholeInfoResponse` with optional measurement provenance and `severity_level`.

- [ ] **Step 4: Verify models, migrations, and regression tests**

Run: `python -m pytest app/tests/test_event_models.py app/tests/test_api.py -v`

Run: `alembic upgrade head && alembic downgrade 002_soft_delete && alembic upgrade head`

Expected: all tests PASS and both migration directions complete without error against the development database.

- [ ] **Step 5: Commit**

```bash
git add app/models.py app/schemas.py app/tests/test_event_models.py migrations/versions/003_detection_events.py
git commit -m "feat: add idempotent detection event schema"
```

## Task 3: Idempotent ingestion that never runs prediction inline

**Files:**
- Create: `app/services/ingestion.py`
- Create: `app/tests/test_ingestion_events.py`
- Modify: `app/api/endpoints/detections.py`
- Modify: `app/tests/test_api.py`

- [ ] **Step 1: Write failing endpoint tests**

```python
import hashlib
import io


def event_form(event_id: str) -> dict[str, str]:
    image = b"annotated-pothole"
    return {
        "client_event_id": event_id,
        "scene_id": "11111111-1111-4111-8111-111111111111",
        "detected_at": "2026-08-28T09:45:12+08:00",
        "lat": "14.112845", "lng": "122.955210", "accuracy_m": "1.8",
        "antenna_lat": "14.112800", "antenna_lng": "122.955190",
        "gps_fix_age_ms": "420", "gps_quality": "valid", "satellite_count": "12",
        "hdop": "0.8", "heading_deg": "42.0",
        "pothole_offset_east_m": "2.1", "pothole_offset_north_m": "4.8",
        "coordinates_corrected": "true",
        "model_version": "seg-hailo-v1", "area_cm2": "3500",
        "diameter_cm": "66.8", "depth_cm": "6.2", "max_depth_cm": "7.1",
        "edge_severity_level": "medium",
        "segmentation_confidence": "0.91", "surface_type": "asphalt",
        "surface_source": "configured", "measurement_confidence": "0.87",
        "calibration_version": "imx296-mount-v1", "depth_model_version": "depth-v1",
        "measurement_method": "road-plane-p95-v1",
        "evidence_sha256": hashlib.sha256(image).hexdigest(),
    }


def test_duplicate_client_event_returns_original_detection(client):
    device = client.post("/devices", json={"label": "idempotent-device"}).json()
    headers = {"X-Device-API-Key": device["api_key"]}
    form = event_form("22222222-2222-4222-8222-222222222222")
    files = {"image": ("event.jpg", io.BytesIO(b"annotated-pothole"), "image/jpeg")}
    first = client.post("/detections", headers=headers, data=form, files=files)
    files = {"image": ("event.jpg", io.BytesIO(b"annotated-pothole"), "image/jpeg")}
    second = client.post("/detections", headers=headers, data=form, files=files)
    assert first.status_code == 201
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert second.json()["duplicate"] is True
    assert first.json()["recommendation_status"] == "pending"
    assert first.json()["prediction"] is None


def test_checksum_mismatch_is_rejected(client):
    device = client.post("/devices", json={"label": "checksum-device"}).json()
    form = event_form("33333333-3333-4333-8333-333333333333")
    form["evidence_sha256"] = "0" * 64
    response = client.post(
        "/detections", headers={"X-Device-API-Key": device["api_key"]},
        data=form, files={"image": ("event.jpg", io.BytesIO(b"annotated-pothole"), "image/jpeg")},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "evidence checksum mismatch"
```

- [ ] **Step 2: Run tests and verify old synchronous behavior fails**

Run: `python -m pytest app/tests/test_ingestion_events.py -v`

Expected: FAIL because the form fields, duplicate handling, and asynchronous status do not exist.

- [ ] **Step 3: Implement the ingestion service and thin endpoint**

Create a frozen `DetectionSubmission` dataclass with all fields from `event_form()`. Constrain UUIDs, coordinate ranges, HDOP/fix age/satellite ranges, booleans, enums, finite positive measurements, confidence, and a 64-character lowercase SHA-256. Implement:

```python
def find_existing(db: Session, device_id: str, client_event_id: str) -> DetectedPothole | None:
    return db.query(DetectedPothole).filter(
        DetectedPothole.device_id == device_id,
        DetectedPothole.client_event_id == client_event_id,
        DetectedPothole.deleted_at.is_(None),
    ).first()


def verify_sha256(content: bytes, expected: str) -> None:
    actual = hashlib.sha256(content).hexdigest()
    if not secrets.compare_digest(actual, expected.lower()):
        raise ValueError("evidence checksum mismatch")
```

`create_detection()` must derive authoritative canonical and legacy severity from `depth_cm`, preserve `edge_severity_level` only as diagnostic provenance, and store all submission fields. Set `ingestion_status="accepted"`, `measurement_status="valid"`, and `repair_status="unrepaired"`. Set `recommendation_status="needs_surface_review"` for unknown surface; otherwise set `pending` and add one `RecommendationJob`. Use deterministic image path `detections/{device_id}/{client_event_id}.jpg`.

In `submit_detection()`, look up duplicates before reading/uploading the image. Validate new form fields, compute the checksum, call `create_detection()`, and `db.commit()` without calling `run_repair_assessment()`. Set `response.status_code = 200` for duplicates. Convert checksum `ValueError` into the exact `400` response asserted above.

Update old tests to expect `status == "received"`, `recommendation_status == "pending"`, and no inline prediction.

- [ ] **Step 4: Run ingestion and regression tests**

Run: `python -m pytest app/tests/test_ingestion_events.py app/tests/test_api.py -v`

Expected: PASS; logs show no prediction call during `POST /detections`.

- [ ] **Step 5: Commit**

```bash
git add app/services/ingestion.py app/api/endpoints/detections.py app/tests/test_ingestion_events.py app/tests/test_api.py
git commit -m "feat: ingest retry-safe device events asynchronously"
```

## Task 4: DPWH eligibility rules

**Files:**
- Create: `ml/repair_rules.yaml`
- Create: `app/services/repair_rules.py`
- Create: `app/tests/test_repair_rules.py`

- [ ] **Step 1: Write failing rule tests**

```python
import pytest
from app.domain import RepairMethod, RoadSurface, SeverityLevel
from app.services.repair_rules import NeedsSurfaceReview, evaluate_rules


def test_asphalt_medium_prefers_hot_mix_but_allows_cold_mix():
    result = evaluate_rules(RoadSurface.ASPHALT, SeverityLevel.MEDIUM)
    assert result.preferred is RepairMethod.HOT_MIX_PATCHING
    assert result.eligible == (RepairMethod.HOT_MIX_PATCHING, RepairMethod.COLD_MIX_PATCHING)


def test_concrete_methods_follow_severity():
    assert evaluate_rules(RoadSurface.CONCRETE, SeverityLevel.LOW).preferred is RepairMethod.SCALING_REPAIR
    assert evaluate_rules(RoadSurface.CONCRETE, SeverityLevel.MEDIUM).preferred is RepairMethod.HOT_MIX_PATCHING
    assert evaluate_rules(RoadSurface.CONCRETE, SeverityLevel.HIGH).preferred is RepairMethod.PAVEMENT_REBLOCKING


def test_unknown_surface_requires_review():
    with pytest.raises(NeedsSurfaceReview):
        evaluate_rules(RoadSurface.UNKNOWN, SeverityLevel.MEDIUM)
```

- [ ] **Step 2: Run tests and verify the missing service failure**

Run: `python -m pytest app/tests/test_repair_rules.py -v`

Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Add the versioned YAML and evaluator**

```yaml
version: dpwh-bootstrap-rules-v1
rules:
  asphalt:
    low: {eligible: [cold_mix_patching, hot_mix_patching], preferred: cold_mix_patching}
    medium: {eligible: [hot_mix_patching, cold_mix_patching], preferred: hot_mix_patching}
    high: {eligible: [hot_mix_patching, cold_mix_patching], preferred: hot_mix_patching}
  concrete:
    low: {eligible: [scaling_repair], preferred: scaling_repair}
    medium: {eligible: [hot_mix_patching, pavement_reblocking], preferred: hot_mix_patching}
    high: {eligible: [pavement_reblocking], preferred: pavement_reblocking}
```

Implement `RuleDecision(version, eligible, preferred, explanations)` as a frozen dataclass. Load and validate every surface/severity combination and method at startup. `evaluate_rules()` returns deterministic enum tuples and raises `NeedsSurfaceReview("road surface must be reviewed")` for unknown surface.

- [ ] **Step 4: Run tests**

Run: `python -m pytest app/tests/test_repair_rules.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ml/repair_rules.yaml app/services/repair_rules.py app/tests/test_repair_rules.py
git commit -m "feat: add versioned DPWH repair eligibility rules"
```

## Task 5: Reproducible classifier-only bootstrap model

**Files:**
- Create: `ml/train_bootstrap.py`
- Create: `app/tests/test_bootstrap_model.py`
- Modify: `app/services/ml_model.py`

- [ ] **Step 1: Write failing reproducibility and provenance tests**

```python
from joblib import load
from ml.train_bootstrap import build_rows, train_artifact


def test_bootstrap_rows_are_deterministic():
    assert build_rows().equals(build_rows())
    assert set(build_rows()["road_surface"]) == {"asphalt", "concrete"}
    assert "labor_cost" not in build_rows().columns


def test_artifact_declares_bootstrap_provenance(tmp_path):
    output = tmp_path / "repair.joblib"
    train_artifact(output)
    artifact = load(output)
    assert artifact["metadata"]["training_source"] == "dpwh_rules_bootstrap"
    assert artifact["metadata"]["feature_names"] == [
        "road_surface", "area_cm2", "diameter_cm", "depth_cm", "severity_level"
    ]
    assert artifact["metadata"]["model_version"] == "repair-method-bootstrap-v1"
```

- [ ] **Step 2: Run tests and verify the trainer is missing**

Run: `python -m pytest app/tests/test_bootstrap_model.py -v`

Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement deterministic training and classifier loading**

`build_rows()` enumerates surfaces, depths `(1.5, 4.0, 6.5, 9.0, 12.0)`, areas `(100.0, 500.0, 1500.0, 3500.0)`, and diameters `(12.0, 30.0, 55.0, 80.0)`. Label with `evaluate_rules(surface, severity_for_depth(depth)).preferred.value`.

Train this pipeline:

```python
preprocessor = ColumnTransformer(
    [("surface", OneHotEncoder(handle_unknown="ignore"), ["road_surface"])],
    remainder="passthrough",
)
pipeline = Pipeline([
    ("features", preprocessor),
    ("classifier", RandomForestClassifier(
        n_estimators=200, random_state=42, min_samples_leaf=2, n_jobs=1
    )),
])
```

Persist `{"model": pipeline, "metadata": metadata}` with rule version, feature names, model version, training source, row count, and source-row SHA-256. Remove labor-regressor loading. Add `rank_methods(features) -> dict[str, float]`, validate metadata, and raise `RuntimeError("validated repair model is unavailable")` when no valid artifact exists.

- [ ] **Step 4: Run tests and build the deployable artifact**

Run: `python -m pytest app/tests/test_bootstrap_model.py -v`

Run: `python -m ml.train_bootstrap --output ml/models/repair_method_bootstrap_v1.joblib`

Expected: tests PASS and the command prints model version, rule version, row count, and output path.

- [ ] **Step 5: Commit source and tests, not the generated binary**

```bash
git add ml/train_bootstrap.py app/services/ml_model.py app/tests/test_bootstrap_model.py
git commit -m "feat: train reproducible bootstrap repair classifier"
```

## Task 6: Immutable recommendation history and durable worker

**Files:**
- Create: `migrations/versions/004_recommendation_history.py`
- Create: `app/services/recommendation_jobs.py`
- Create: `app/worker.py`
- Create: `app/api/endpoints/recommendations.py`
- Create: `app/tests/test_recommendation_worker.py`
- Modify: `app/models.py`
- Modify: `app/schemas.py`
- Modify: `app/services/prediction_engine.py`
- Modify: `app/api/endpoints/predictions.py`
- Modify: `app/main.py`

- [ ] **Step 1: Write failing worker and history tests**

```python
from app.models import RepairRecommendation, RecommendationJob
from app.services.recommendation_jobs import process_one


def test_worker_creates_history(db, ready_detection):
    assert process_one(db) is True
    rows = db.query(RepairRecommendation).filter_by(detected_pothole_id=ready_detection.id).all()
    assert len(rows) == 1
    assert rows[0].training_source == "dpwh_rules_bootstrap"
    assert rows[0].status in {"preliminary", "needs_review"}


def test_worker_failure_retains_detection_and_retries(db, ready_detection, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr("app.services.prediction_engine.generate_recommendation", fail)
    assert process_one(db) is True
    assert db.get(type(ready_detection), ready_detection.id) is not None
    job = db.query(RecommendationJob).filter_by(detected_pothole_id=ready_detection.id).one()
    assert job.state == "retry"
    assert job.attempt_count == 1
    assert job.last_error == "boom"
```

- [ ] **Step 2: Run tests and verify missing history/worker failures**

Run: `python -m pytest app/tests/test_recommendation_worker.py -v`

Expected: FAIL because `RepairRecommendation` and `process_one()` do not exist.

- [ ] **Step 3: Add history tables and worker orchestration**

Migration `004_recommendation_history.py` creates `repair_recommendations` with ID, detection FK, status, nullable method/confidence, JSON alternative scores/explanations, rule/model/training/formula/catalog versions, nullable costs, cost status, nullable failure reason, current flag, timestamps, and soft delete. It also creates `recommendation_materials` with recommendation FK, code, name, unit, quantity, nullable unit price, and nullable subtotal.

Before inserting a recommendation, set prior rows for the detection to `is_current=False`. `generate_recommendation()` derives severity, evaluates rules, filters model probabilities to eligible methods, normalizes the remaining scores, and selects the highest. Set `needs_review` below confidence `0.60`; otherwise set `preliminary`. Store `cost_status="unavailable"` until Task 7.

`process_one(db)` leases the oldest due job, increments attempts, calls the engine, marks the job completed, and commits. On exceptions, roll back recommendation work, reload the job, set retry, store at most 500 error characters, and schedule `min(3600, 30 * 2 ** (attempt_count - 1))` seconds later.

`python -m app.worker --once` processes once; normal mode polls every two seconds. Add recommendation history GET and retry POST endpoints. Map the newest current recommendation through legacy prediction endpoints.

- [ ] **Step 4: Run worker, endpoint, and migration tests**

Run: `python -m pytest app/tests/test_recommendation_worker.py app/tests/test_api.py -v`

Run: `alembic upgrade head`

Expected: PASS and accepted detections survive worker failure.

- [ ] **Step 5: Commit**

```bash
git add migrations/versions/004_recommendation_history.py app/models.py app/schemas.py app/services/recommendation_jobs.py app/services/prediction_engine.py app/worker.py app/api/endpoints/recommendations.py app/api/endpoints/predictions.py app/main.py app/tests/test_recommendation_worker.py app/tests/test_api.py
git commit -m "feat: process immutable repair recommendations asynchronously"
```

## Task 7: Preliminary material quantities and validated cost catalogs

**Files:**
- Create: `app/services/materials_engine.py`
- Create: `app/tests/test_materials_engine.py`
- Create: `migrations/versions/005_price_catalogs.py`
- Modify: `app/models.py`
- Modify: `app/schemas.py`
- Modify: `app/services/prediction_engine.py`

- [ ] **Step 1: Write failing quantity and cost-gating tests**

```python
from app.domain import RepairMethod
from app.services.materials_engine import estimate_materials, price_estimate


def test_hot_mix_quantities_are_versioned_and_deterministic():
    result = estimate_materials(RepairMethod.HOT_MIX_PATCHING, 3500.0, 6.2)
    assert result.formula_version == "preliminary-material-formulas-v1"
    assert [(line.material_code, line.quantity) for line in result.lines] == [
        ("hot_mix_asphalt_kg", 54.90), ("tack_coat_l", 0.14)
    ]


def test_cost_is_unavailable_without_every_validated_rate():
    materials = estimate_materials(RepairMethod.HOT_MIX_PATCHING, 3500.0, 6.2)
    result = price_estimate(materials, catalog=None, labor_profile=None)
    assert result.status == "unavailable"
    assert result.total_cost is None
```

- [ ] **Step 2: Run tests and verify the service is missing**

Run: `python -m pytest app/tests/test_materials_engine.py -v`

Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement formulas and catalog gating**

```python
FORMULA_VERSION = "preliminary-material-formulas-v1"


def estimate_materials(method: RepairMethod, area_cm2: float, depth_cm: float) -> MaterialEstimate:
    area_m2 = area_cm2 / 10_000.0
    volume_m3 = area_cm2 * depth_cm / 1_000_000.0
    if method is RepairMethod.HOT_MIX_PATCHING:
        lines = [("hot_mix_asphalt_kg", "Hot Mix Asphalt", "kg", volume_m3 * 2300.0 * 1.10),
                 ("tack_coat_l", "Tack Coat", "liter", area_m2 * 0.40)]
    elif method is RepairMethod.COLD_MIX_PATCHING:
        lines = [("cold_mix_asphalt_kg", "Cold Mix Asphalt", "kg", volume_m3 * 2200.0 * 1.10),
                 ("tack_coat_l", "Tack Coat", "liter", area_m2 * 0.40)]
    elif method is RepairMethod.SCALING_REPAIR:
        lines = [("repair_mortar_m3", "Repair Mortar", "m3", volume_m3 * 1.10)]
    elif method is RepairMethod.PAVEMENT_REBLOCKING:
        lines = [("portland_cement_concrete_m3", "Portland Cement Concrete", "m3", volume_m3 * 1.10)]
    else:
        raise ValueError(f"unsupported repair method: {method}")
    return MaterialEstimate.from_unrounded(FORMULA_VERSION, lines)
```

Use decimal half-up rounding. Migration `005_price_catalogs.py` creates `price_catalogs`, `material_prices`, and `method_labor_rates`. Catalogs contain version, currency, region, source, effective date, validation status, and active flag. Material prices are unique by catalog/code. Labor rates are unique by catalog/method and contain `cost_per_m2` and `minimum_charge`, never duration.

Return available cost only when the catalog is active and validated, every material has a positive matching-unit price, and the method has a validated labor rate. Calculate labor as `max(minimum_charge, area_m2 * cost_per_m2)`. Otherwise keep all costs null.

- [ ] **Step 4: Run quantity, worker, and migration tests**

Run: `python -m pytest app/tests/test_materials_engine.py app/tests/test_recommendation_worker.py -v`

Run: `alembic upgrade head`

Expected: PASS; empty or partial catalogs produce nullable costs.

- [ ] **Step 5: Commit**

```bash
git add app/services/materials_engine.py app/tests/test_materials_engine.py migrations/versions/005_price_catalogs.py app/models.py app/schemas.py app/services/prediction_engine.py
git commit -m "feat: add versioned material formulas and cost gating"
```

## Task 8: Operator authorization, surface review, catalogs, and audit

**Files:**
- Create: `app/api/endpoints/catalogs.py`
- Create: `app/tests/test_operator_workflow.py`
- Modify: `app/services/auth.py`
- Modify: `app/api/endpoints/detections.py`
- Modify: `app/api/endpoints/devices.py`
- Modify: `app/models.py`
- Modify: `app/schemas.py`
- Modify: `app/main.py`
- Modify: `.env.example`
- Create: `migrations/versions/006_audit_events.py`

- [ ] **Step 1: Write failing authorization and review tests**

```python
def test_operator_key_is_required_for_surface_review(client, pending_unknown_detection):
    response = client.patch(
        f"/detections/{pending_unknown_detection.id}/review",
        json={"surface_type": "asphalt", "reason": "verified from evidence"},
    )
    assert response.status_code == 401


def test_surface_review_is_audited_and_queues_recommendation(client, pending_unknown_detection):
    response = client.patch(
        f"/detections/{pending_unknown_detection.id}/review",
        headers={"X-Operator-API-Key": "test-operator-key"},
        json={"surface_type": "asphalt", "reason": "verified from evidence"},
    )
    assert response.status_code == 200
    assert response.json()["surface_source"] == "operator_review"
    assert response.json()["recommendation_status"] == "pending"
```

- [ ] **Step 2: Run tests and verify the review endpoint is missing**

Run: `python -m pytest app/tests/test_operator_workflow.py -v`

Expected: FAIL with `404 Not Found`.

- [ ] **Step 3: Implement operator auth, audit, and catalog endpoints**

```python
operator_header = APIKeyHeader(name="X-Operator-API-Key", auto_error=False)


def require_operator(api_key: str | None = Security(operator_header)) -> str:
    expected = os.getenv("OPERATOR_API_KEY", "")
    if not api_key or not expected or not secrets.compare_digest(api_key, expected):
        raise HTTPException(status_code=401, detail="invalid or missing operator credential")
    return "operator"
```

Migration `006_audit_events.py` creates `audit_events` with detection ID, actor, action, field, previous/new values, reason, and timestamp. Implement `SurfaceReviewRequest` with surface restricted to asphalt/concrete and a non-empty reason. In one transaction, update surface/provenance, create an audit row, upsert the pending job, and set recommendation status pending.

Protect device create/update/delete and catalog mutations with operator auth; keep detection ingestion on device auth. Catalog activation atomically deactivates other catalogs in the same region/currency and rejects unvalidated catalogs. Add `OPERATOR_API_KEY=replace-with-a-long-random-secret` to `.env.example`.

- [ ] **Step 4: Run operator and regression tests**

Run: `OPERATOR_API_KEY=test-operator-key python -m pytest app/tests/test_operator_workflow.py app/tests/test_api.py -v`

Expected: PASS; unauthenticated mutations return `401`.

- [ ] **Step 5: Commit**

```bash
git add app/services/auth.py app/api/endpoints/detections.py app/api/endpoints/devices.py app/api/endpoints/catalogs.py app/models.py app/schemas.py app/main.py app/tests/test_operator_workflow.py .env.example migrations/versions/006_audit_events.py
git commit -m "feat: add audited operator workflows"
```

## Task 9: Validated repair outcomes and training eligibility

**Files:**
- Create: `app/api/endpoints/outcomes.py`
- Create: `app/tests/test_outcomes.py`
- Create: `migrations/versions/007_repair_outcomes.py`
- Modify: `app/models.py`
- Modify: `app/schemas.py`
- Modify: `app/main.py`

- [ ] **Step 1: Write failing outcome tests**

```python
def test_outcome_is_not_training_eligible_by_default(client, recommended_detection):
    payload = {
        "actual_method": "hot_mix_patching", "actual_material_cost": 760.0,
        "actual_labor_cost": 500.0, "follow_up_condition": "intact",
        "rework_required": False,
    }
    response = client.post(
        f"/outcomes/{recommended_detection.id}",
        headers={"X-Operator-API-Key": "test-operator-key"}, json=payload,
    )
    assert response.status_code == 201
    assert response.json()["actual_total_cost"] == 1260.0
    assert response.json()["training_eligible"] is False


def test_validating_outcome_makes_it_training_eligible(client, outcome):
    response = client.post(
        f"/outcomes/{outcome.id}/validate",
        headers={"X-Operator-API-Key": "test-operator-key"},
        json={"reason": "matched signed work record"},
    )
    assert response.status_code == 200
    assert response.json()["validation_status"] == "validated"
    assert response.json()["training_eligible"] is True
```

- [ ] **Step 2: Run tests and verify the endpoint is missing**

Run: `OPERATOR_API_KEY=test-operator-key python -m pytest app/tests/test_outcomes.py -v`

Expected: FAIL with `404 Not Found`.

- [ ] **Step 3: Implement outcome persistence and validation**

Migration `007_repair_outcomes.py` creates `repair_outcomes` with unique detection FK, actual method, JSON material lines, nullable material/labor/total cost, completion status, follow-up condition, rework flag, validation status, training-eligible flag, validator/time, and timestamps.

Require non-negative costs and compute total only when both components are supplied. Creation is unreviewed and non-training-eligible. Validation sets both fields and writes an audit event. Editing any outcome writes field-level audit rows and resets it to unreviewed.

- [ ] **Step 4: Run outcome, operator, and migration tests**

Run: `OPERATOR_API_KEY=test-operator-key python -m pytest app/tests/test_outcomes.py app/tests/test_operator_workflow.py -v`

Run: `alembic upgrade head`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/api/endpoints/outcomes.py app/tests/test_outcomes.py app/models.py app/schemas.py app/main.py migrations/versions/007_repair_outcomes.py
git commit -m "feat: capture validated repair outcomes"
```

## Task 10: Contract, deployment, and end-to-end verification

**Files:**
- Modify: `roadwatch-api-contract.yaml`
- Modify: `docker-compose.yml`
- Modify: `Dockerfile`
- Modify: `.env.example`
- Modify: `app/main.py`
- Modify: `app/seed.py`
- Modify: `app/api/endpoints/materials.py`
- Modify: `PRODUCTION.md`
- Modify: `readme.md`
- Modify: `app/tests/conftest.py`
- Modify: `app/tests/test_api.py`

- [ ] **Step 1: Add a failing golden-event regression test**

```python
def test_golden_event_survives_ingestion_and_worker(client, db, registered_device):
    response = post_golden_event(client, registered_device.api_key)
    assert response.status_code == 201
    detection_id = response.json()["id"]
    assert response.json()["recommendation_status"] == "pending"
    assert run_worker_once(db) is True
    fetched = client.get(f"/detections/{detection_id}")
    assert fetched.json()["info"]["severity_level"] == "medium"
    history = client.get(f"/recommendations/{detection_id}")
    assert history.status_code == 200
    assert history.json()[0]["training_source"] == "dpwh_rules_bootstrap"
    assert history.json()[0]["cost_status"] == "unavailable"
```

- [ ] **Step 2: Run the full suite before final integration edits**

Run: `OPERATOR_API_KEY=test-operator-key python -m pytest app/tests -v --tb=short`

Expected: the golden test FAILS until helper, router, and contract wiring is complete; earlier focused tests PASS.

- [ ] **Step 3: Finish contract and deployment wiring**

Document every multipart field, canonical/legacy severity, duplicate `200`, accepted `201`, validation `400`, auth `401`, throttling `429`, retryable `5xx`, separate statuses, and nullable costs in `roadwatch-api-contract.yaml`.

Add this Compose service:

```yaml
  worker:
    build: .
    command: python -m app.worker
    env_file:
      - .env
    depends_on:
      db:
        condition: service_healthy
```

Build the classifier artifact in `Dockerfile`:

```dockerfile
RUN python -m ml.train_bootstrap --output ml/models/repair_method_bootstrap_v1.joblib
```

Read CORS origins from comma-separated `CORS_ORIGINS`; never combine wildcard origins with credentials. Return stable public errors instead of raw S3/database/model exceptions. Label seeded material prices `legacy_demo` and ensure the new cost engine never reads `Material.unit_cost`.

Document migrations, worker operation, credentials, model provenance, catalog activation, outcome validation, and rollback commands in `PRODUCTION.md` and `readme.md`.

- [ ] **Step 4: Run all verification gates**

Run: `OPERATOR_API_KEY=test-operator-key python -m pytest app/tests -v --tb=short`

Run: `alembic upgrade head`

Run: `python -m app.worker --once`

Run: `docker compose config`

Expected: tests PASS, migrations are current, one-shot worker exits successfully, and Compose validates.

- [ ] **Step 5: Commit**

```bash
git add roadwatch-api-contract.yaml docker-compose.yml Dockerfile .env.example app/main.py app/seed.py app/api/endpoints/materials.py app/tests/conftest.py app/tests/test_api.py PRODUCTION.md readme.md
git commit -m "docs: finalize RoadWatch event and recommendation workflow"
```
