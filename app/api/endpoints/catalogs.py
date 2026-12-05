"""Operator-managed, versioned regional price catalogs."""

from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.domain import RepairMethod
from app.models import MaterialPrice, MethodLaborRate, PriceCatalog, utcnow
from app.schemas import (
    CatalogCreate,
    CatalogResponse,
    CatalogUpdate,
    LaborRateResponse,
    LaborRateUpsert,
    MaterialPriceResponse,
    MaterialPriceUpsert,
    PriceCatalogSummaryResponse,
)
from app.services.audit import record_audit
from app.services.auth import require_operator


router = APIRouter()
MATERIAL_CODE = re.compile(r"^[a-z][a-z0-9_]{0,99}$")
IMMUTABLE_CATALOG_DETAIL = "Published catalogs are immutable; create a new version"


def _catalog_query(db: Session):
    return db.query(PriceCatalog).options(
        selectinload(PriceCatalog.material_prices),
        selectinload(PriceCatalog.labor_rates),
    ).filter(PriceCatalog.deleted_at.is_(None))


def _get_catalog(db: Session, catalog_id: str, *, lock: bool = False) -> PriceCatalog:
    query = db.query(PriceCatalog).filter(
        PriceCatalog.id == catalog_id, PriceCatalog.deleted_at.is_(None)
    ) if lock else _catalog_query(db).filter(PriceCatalog.id == catalog_id)
    if lock:
        query = query.with_for_update()
    catalog = query.first()
    if catalog is None:
        raise HTTPException(status_code=404, detail="Catalog not found")
    return catalog


def _commit(db: Session, public_detail: str = "Catalog mutation failed") -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=public_detail)


def _require_draft(catalog: PriceCatalog) -> None:
    if catalog.activated_at is not None or catalog.is_active:
        raise HTTPException(status_code=409, detail=IMMUTABLE_CATALOG_DETAIL)


@router.get("", response_model=list[PriceCatalogSummaryResponse])
def list_catalogs(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    # The collection deliberately avoids eager-loading rate rows. Full nested
    # details are available from GET /catalogs/{id}.
    return db.query(PriceCatalog).filter(
        PriceCatalog.deleted_at.is_(None)
    ).order_by(
        PriceCatalog.created_at.desc(), PriceCatalog.id
    ).offset(offset).limit(limit).all()


@router.get("/{catalog_id}", response_model=CatalogResponse)
def get_catalog(catalog_id: str, db: Session = Depends(get_db)):
    return _get_catalog(db, catalog_id)


@router.post("", response_model=CatalogResponse, status_code=status.HTTP_201_CREATED)
def create_catalog(
    payload: CatalogCreate,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    catalog = PriceCatalog(
        id=str(uuid.uuid4()),
        **payload.model_dump(),
        is_active=False,
    )
    db.add(catalog)
    for field, value in payload.model_dump().items():
        record_audit(
            db, resource_type="price_catalog", resource_id=catalog.id,
            actor=operator, action="catalog_create", field=field, new_value=value,
        )
    _commit(db, "Catalog version already exists")
    return _get_catalog(db, catalog.id)


@router.patch("/{catalog_id}", response_model=CatalogResponse)
def update_catalog(
    catalog_id: str,
    payload: CatalogUpdate,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    catalog = _get_catalog(db, catalog_id, lock=True)
    _require_draft(catalog)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("is_validated") is False and catalog.is_active:
        changes["is_active"] = False
    for field, value in changes.items():
        previous = getattr(catalog, field)
        if previous == value:
            continue
        setattr(catalog, field, value)
        record_audit(
            db, resource_type="price_catalog", resource_id=catalog.id,
            actor=operator, action="catalog_update", field=field,
            previous_value=previous, new_value=value,
        )
    _commit(db)
    return _get_catalog(db, catalog.id)


@router.put("/{catalog_id}/materials/{material_code}", response_model=MaterialPriceResponse)
def upsert_material_price(
    catalog_id: str,
    material_code: str,
    payload: MaterialPriceUpsert,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    if not MATERIAL_CODE.fullmatch(material_code):
        raise HTTPException(status_code=422, detail="Invalid material code")
    catalog = _get_catalog(db, catalog_id, lock=True)
    _require_draft(catalog)
    row = db.query(MaterialPrice).filter_by(
        catalog_id=catalog.id, material_code=material_code
    ).with_for_update().first()
    previous = None
    if row is None:
        row = MaterialPrice(catalog_id=catalog.id, material_code=material_code)
        db.add(row)
    else:
        previous = {"unit": row.unit, "unit_price": str(row.unit_price), "deleted": row.deleted_at is not None}
    row.unit = payload.unit
    row.unit_price = payload.unit_price
    row.deleted_at = None
    record_audit(
        db, resource_type="price_catalog", resource_id=catalog.id, actor=operator,
        action="material_price_upsert", field=f"material_prices.{material_code}",
        previous_value=previous,
        new_value={"unit": payload.unit, "unit_price": str(payload.unit_price)},
    )
    _commit(db, "Material price already exists")
    db.refresh(row)
    return row


@router.delete("/{catalog_id}/materials/{material_code}", status_code=200)
def delete_material_price(
    catalog_id: str,
    material_code: str,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    catalog = _get_catalog(db, catalog_id, lock=True)
    _require_draft(catalog)
    row = db.query(MaterialPrice).filter_by(
        catalog_id=catalog.id, material_code=material_code, deleted_at=None
    ).with_for_update().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Material price not found")
    previous = {"unit": row.unit, "unit_price": str(row.unit_price)}
    row.deleted_at = utcnow()
    record_audit(
        db, resource_type="price_catalog", resource_id=catalog.id, actor=operator,
        action="material_price_delete", field=f"material_prices.{material_code}",
        previous_value=previous,
    )
    _commit(db)
    return {"deleted": True}


@router.put("/{catalog_id}/labor-rates/{repair_method}", response_model=LaborRateResponse)
def upsert_labor_rate(
    catalog_id: str,
    repair_method: RepairMethod,
    payload: LaborRateUpsert,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    catalog = _get_catalog(db, catalog_id, lock=True)
    _require_draft(catalog)
    method = repair_method.value
    row = db.query(MethodLaborRate).filter_by(
        catalog_id=catalog.id, repair_method=method
    ).with_for_update().first()
    previous = None
    if row is None:
        row = MethodLaborRate(catalog_id=catalog.id, repair_method=method)
        db.add(row)
    else:
        previous = {
            "cost_per_m2": str(row.cost_per_m2),
            "minimum_charge": str(row.minimum_charge),
            "is_validated": row.is_validated,
            "deleted": row.deleted_at is not None,
        }
    row.cost_per_m2 = payload.cost_per_m2
    row.minimum_charge = payload.minimum_charge
    row.is_validated = payload.is_validated
    row.deleted_at = None
    record_audit(
        db, resource_type="price_catalog", resource_id=catalog.id, actor=operator,
        action="labor_rate_upsert", field=f"labor_rates.{method}",
        previous_value=previous,
        new_value={
            "cost_per_m2": str(payload.cost_per_m2),
            "minimum_charge": str(payload.minimum_charge),
            "is_validated": payload.is_validated,
        },
    )
    _commit(db, "Labor rate already exists")
    db.refresh(row)
    return row


@router.delete("/{catalog_id}/labor-rates/{repair_method}", status_code=200)
def delete_labor_rate(
    catalog_id: str,
    repair_method: RepairMethod,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    catalog = _get_catalog(db, catalog_id, lock=True)
    _require_draft(catalog)
    method = repair_method.value
    row = db.query(MethodLaborRate).filter_by(
        catalog_id=catalog.id, repair_method=method, deleted_at=None
    ).with_for_update().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Labor rate not found")
    previous = {
        "cost_per_m2": str(row.cost_per_m2),
        "minimum_charge": str(row.minimum_charge),
        "is_validated": row.is_validated,
    }
    row.deleted_at = utcnow()
    record_audit(
        db, resource_type="price_catalog", resource_id=catalog.id, actor=operator,
        action="labor_rate_delete", field=f"labor_rates.{method}", previous_value=previous,
    )
    _commit(db)
    return {"deleted": True}


@router.post("/{catalog_id}/activate", response_model=CatalogResponse)
def activate_catalog(
    catalog_id: str,
    operator: str = Depends(require_operator),
    db: Session = Depends(get_db),
):
    snapshot = _get_catalog(db, catalog_id)
    scope = db.query(PriceCatalog).filter(
        PriceCatalog.region == snapshot.region,
        PriceCatalog.currency == snapshot.currency,
        PriceCatalog.deleted_at.is_(None),
    ).order_by(PriceCatalog.id).populate_existing().with_for_update().all()
    target = next((row for row in scope if row.id == catalog_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Catalog not found")
    if not target.is_validated:
        raise HTTPException(status_code=409, detail="Catalog must be validated before activation")
    for row in scope:
        if row.id != target.id and row.is_active:
            row.is_active = False
            record_audit(
                db, resource_type="price_catalog", resource_id=row.id, actor=operator,
                action="catalog_deactivate", field="is_active",
                previous_value=True, new_value=False,
            )
    # Flush the deactivations before setting the target so partial unique active
    # scope indexes are never transiently violated.
    db.flush()
    first_publication = target.activated_at is None
    if first_publication:
        target.activated_at = utcnow()
        record_audit(
            db, resource_type="price_catalog", resource_id=target.id, actor=operator,
            action="catalog_publish", field="activated_at",
            new_value=target.activated_at,
        )
    if not target.is_active:
        target.is_active = True
        record_audit(
            db, resource_type="price_catalog", resource_id=target.id, actor=operator,
            action="catalog_activate" if first_publication else "catalog_reactivate",
            field="is_active", previous_value=False, new_value=True,
        )
    _commit(db, "Catalog activation conflicted with another activation")
    return _get_catalog(db, target.id)
