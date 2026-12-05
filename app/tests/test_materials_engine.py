from datetime import date
from decimal import Decimal
import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.domain import RepairMethod
from app.database import Base
from app.models import MaterialPrice, MethodLaborRate, PriceCatalog
from app.services.materials_engine import MAX_SNAPSHOT_MONEY, estimate_materials, price_estimate


def catalog(*, active=True, validated=True):
    return PriceCatalog(
        id="catalog-a",
        version="ncr-2026-q3",
        currency="PHP",
        region="NCR",
        source="validated procurement schedule",
        effective_date=date(2026, 7, 1),
        is_validated=validated,
        is_active=active,
    )


def test_hot_mix_quantities_are_versioned_and_deterministic():
    result = estimate_materials(RepairMethod.HOT_MIX_PATCHING, 3500.0, 6.2)
    assert result.formula_version == "preliminary-material-formulas-v1"
    assert [(line.material_code, line.quantity) for line in result.lines] == [
        ("hot_mix_asphalt_kg", Decimal("54.90")),
        ("tack_coat_l", Decimal("0.14")),
    ]
    assert [line.unit for line in result.lines] == ["kg", "liter"]


def test_tiny_positive_measurements_round_exactly_without_inventing_minimums():
    result = estimate_materials(RepairMethod.HOT_MIX_PATCHING, 1.0, 0.01)
    assert [line.quantity for line in result.lines] == [Decimal("0.00"), Decimal("0.00")]

    valid = catalog()
    valid.material_prices = [
        MaterialPrice(material_code="hot_mix_asphalt_kg", unit="kg", unit_price=Decimal("65.50")),
        MaterialPrice(material_code="tack_coat_l", unit="liter", unit_price=Decimal("120.00")),
    ]
    labor = MethodLaborRate(
        catalog_id=valid.id,
        repair_method=RepairMethod.HOT_MIX_PATCHING.value,
        cost_per_m2=Decimal("800"), minimum_charge=Decimal("500"), is_validated=True,
    )
    priced = price_estimate(result, valid, labor)
    assert priced.status == "available"
    assert priced.materials_cost == Decimal("0.00")
    assert [line.subtotal for line in priced.lines] == [Decimal("0.00"), Decimal("0.00")]


@pytest.mark.parametrize(
    ("method", "expected"),
    [
        (RepairMethod.COLD_MIX_PATCHING, [("cold_mix_asphalt_kg", "52.51"), ("tack_coat_l", "0.14")]),
        (RepairMethod.SCALING_REPAIR, [("repair_mortar_m3", "0.0239")]),
        (RepairMethod.PAVEMENT_REBLOCKING, [("portland_cement_concrete_m3", "0.0239")]),
    ],
)
def test_remaining_plan_formulas(method, expected):
    result = estimate_materials(method, 3500.0, 6.2)
    assert [(line.material_code, str(line.quantity)) for line in result.lines] == expected


@pytest.mark.parametrize("area,depth", [(0, 1), (-1, 1), (1, 0), (1, -1), (float("nan"), 1), (1, float("inf"))])
def test_measurements_must_be_positive_and_finite(area, depth):
    with pytest.raises(ValueError):
        estimate_materials(RepairMethod.HOT_MIX_PATCHING, area, depth)


def test_extreme_measurement_has_stable_validation_error():
    with pytest.raises(ValueError, match="area_cm2 must be at most"):
        estimate_materials(RepairMethod.HOT_MIX_PATCHING, 1e100, 1.0)


def test_cost_is_unavailable_without_every_validated_rate():
    materials = estimate_materials(RepairMethod.HOT_MIX_PATCHING, 3500.0, 6.2)
    result = price_estimate(materials, catalog=None, labor_profile=None)
    assert result.status == "unavailable"
    assert result.materials_cost is result.labor_cost is result.total_cost is None
    assert all(line.unit_price is None and line.subtotal is None for line in result.lines)

    incomplete = catalog()
    incomplete.material_prices = [
        MaterialPrice(material_code="hot_mix_asphalt_kg", unit="kg", unit_price=Decimal("65.50"))
    ]
    labor = MethodLaborRate(
        catalog_id=incomplete.id,
        repair_method=RepairMethod.HOT_MIX_PATCHING.value,
        cost_per_m2=Decimal("800"), minimum_charge=Decimal("500"), is_validated=True,
    )
    result = price_estimate(materials, incomplete, labor)
    assert result.status == "unavailable"
    assert result.materials_cost is result.labor_cost is result.total_cost is None
    assert all(line.unit_price is None and line.subtotal is None for line in result.lines)


def test_cost_requires_active_validated_catalog_matching_units_and_labor():
    materials = estimate_materials(RepairMethod.HOT_MIX_PATCHING, 3500.0, 6.2)
    valid = catalog()
    valid.material_prices = [
        MaterialPrice(material_code="hot_mix_asphalt_kg", unit="kg", unit_price=Decimal("65.50")),
        MaterialPrice(material_code="tack_coat_l", unit="liter", unit_price=Decimal("120.00")),
    ]
    labor = MethodLaborRate(
        catalog_id=valid.id,
        repair_method=RepairMethod.HOT_MIX_PATCHING.value,
        cost_per_m2=Decimal("800"), minimum_charge=Decimal("500"), is_validated=True,
    )
    result = price_estimate(materials, valid, labor)
    assert result.status == "available"
    assert result.catalog_version == "ncr-2026-q3"
    assert result.materials_cost == Decimal("3612.75")
    assert result.labor_cost == Decimal("500.00")
    assert result.total_cost == Decimal("4112.75")
    assert [(line.unit_price, line.subtotal) for line in result.lines] == [
        (Decimal("65.50"), Decimal("3595.95")),
        (Decimal("120.00"), Decimal("16.80")),
    ]

    wrong_unit = catalog()
    wrong_unit.material_prices = [
        MaterialPrice(material_code="hot_mix_asphalt_kg", unit="bag", unit_price=Decimal("65.50")),
        MaterialPrice(material_code="tack_coat_l", unit="liter", unit_price=Decimal("120.00")),
    ]
    assert price_estimate(materials, wrong_unit, labor).status == "unavailable"
    assert price_estimate(materials, catalog(active=False), labor).status == "unavailable"
    assert price_estimate(materials, catalog(validated=False), labor).status == "unavailable"
    labor.is_validated = False
    assert price_estimate(materials, valid, labor).status == "unavailable"


def test_labor_profile_from_another_catalog_never_leaks_costs():
    materials = estimate_materials(RepairMethod.HOT_MIX_PATCHING, 3500.0, 6.2)
    valid = catalog()
    valid.material_prices = [
        MaterialPrice(material_code="hot_mix_asphalt_kg", unit="kg", unit_price=Decimal("65.50")),
        MaterialPrice(material_code="tack_coat_l", unit="liter", unit_price=Decimal("120.00")),
    ]
    other_labor = MethodLaborRate(
        catalog_id="catalog-b",
        repair_method=RepairMethod.HOT_MIX_PATCHING.value,
        cost_per_m2=Decimal("800"), minimum_charge=Decimal("500"), is_validated=True,
    )
    result = price_estimate(materials, valid, other_labor)
    assert result.status == "unavailable"
    assert result.catalog_version is None
    assert result.materials_cost is result.labor_cost is result.total_cost is None
    assert all(line.unit_price is None and line.subtotal is None for line in result.lines)


def test_oversized_snapshot_cost_is_fully_unavailable_without_clamping():
    materials = estimate_materials(
        RepairMethod.HOT_MIX_PATCHING, 10_000_000.0, 500.0
    )
    valid = catalog()
    valid.material_prices = [
        MaterialPrice(material_code="hot_mix_asphalt_kg", unit="kg", unit_price=Decimal("100000.00")),
        MaterialPrice(material_code="tack_coat_l", unit="liter", unit_price=Decimal("120.00")),
    ]
    labor = MethodLaborRate(
        catalog_id=valid.id,
        repair_method=RepairMethod.HOT_MIX_PATCHING.value,
        cost_per_m2=Decimal("800"), minimum_charge=Decimal("500"), is_validated=True,
    )
    assert MAX_SNAPSHOT_MONEY == Decimal("999999999999.99")
    result = price_estimate(materials, valid, labor)
    assert result.status == "unavailable"
    assert result.catalog_version is None
    assert result.materials_cost is result.labor_cost is result.total_cost is None
    assert all(line.unit_price is None and line.subtotal is None for line in result.lines)


def test_migration_follows_004_and_has_no_duration_field():
    path = Path("migrations/versions/005_price_catalogs.py")
    spec = importlib.util.spec_from_file_location("migration_005", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    assert module.down_revision == "004_recommendation_history"
    assert "duration" not in path.read_text().lower()


def test_005_migration_upgrades_and_downgrades_on_sqlite(tmp_path):
    path = Path("migrations/versions/005_price_catalogs.py")
    spec = importlib.util.spec_from_file_location("migration_005_sqlite", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    engine = create_engine(f"sqlite:///{tmp_path / 'catalog.sqlite'}")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE recommendation_materials ("
            "quantity FLOAT NOT NULL, unit_price FLOAT, subtotal FLOAT, "
            "CONSTRAINT ck_recommendation_materials_recommendation_material_quantity CHECK (quantity > 0))"
        )
        connection.exec_driver_sql(
            "CREATE TABLE repair_recommendations ("
            "labor_cost FLOAT, materials_cost FLOAT, total_cost FLOAT)"
        )
        module.op = Operations(MigrationContext.configure(connection))
        module.upgrade()
        assert {"price_catalogs", "material_prices", "method_labor_rates"} <= set(inspect(connection).get_table_names())
        indexes = {index["name"]: index for index in inspect(connection).get_indexes("price_catalogs")}
        assert indexes["uq_price_catalogs_one_active_scope"]["unique"] == 1
        material_types = {column["name"]: str(column["type"]) for column in inspect(connection).get_columns("recommendation_materials")}
        assert material_types == {"quantity": "NUMERIC(18, 4)", "unit_price": "NUMERIC(14, 2)", "subtotal": "NUMERIC(14, 2)"}
        checks = inspect(connection).get_check_constraints("recommendation_materials")
        assert checks == [{
            "name": "ck_recommendation_materials_recommendation_material_quantity",
            "sqltext": "quantity >= 0",
        }]
        connection.exec_driver_sql(
            "INSERT INTO recommendation_materials (quantity, unit_price, subtotal) VALUES (0, 0.10, 0.00)"
        )
        module.downgrade()
        assert not ({"price_catalogs", "material_prices", "method_labor_rates"} & set(inspect(connection).get_table_names()))
        checks = inspect(connection).get_check_constraints("recommendation_materials")
        assert checks == [{
            "name": "ck_recommendation_materials_recommendation_material_quantity",
            "sqltext": "quantity >= 0",
        }]
        assert connection.exec_driver_sql("SELECT quantity FROM recommendation_materials").scalar_one() == 0.0
    engine.dispose()


def test_catalog_models_enforce_versioned_rate_contract():
    assert {"version", "currency", "region", "source", "effective_date", "is_validated", "is_active"} <= set(PriceCatalog.__table__.columns.keys())
    assert {"catalog_id", "material_code", "unit", "unit_price"} <= set(MaterialPrice.__table__.columns.keys())
    assert {"catalog_id", "repair_method", "cost_per_m2", "minimum_charge", "is_validated"} <= set(MethodLaborRate.__table__.columns.keys())


def test_database_rejects_two_active_catalogs_in_same_scope(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'scope.sqlite'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(catalog())
    db.commit()
    duplicate = catalog()
    duplicate.id = "catalog-b"
    duplicate.version = "ncr-2026-q4"
    db.add(duplicate)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.close()
    engine.dispose()
