"""Versioned preliminary quantities and all-or-nothing price estimates."""

from dataclasses import dataclass, replace
from decimal import Decimal, DecimalException, ROUND_HALF_UP
import math

from app.domain import RepairMethod, validate_material_measurements


FORMULA_VERSION = "preliminary-material-formulas-v1"
QUANTITY_PRECISION = {"kg": Decimal("0.01"), "liter": Decimal("0.01"), "m3": Decimal("0.0001")}
MONEY = Decimal("0.01")
# Numeric(14, 2) permits twelve integer digits and two fractional digits.
MAX_SNAPSHOT_MONEY = Decimal("999999999999.99")


@dataclass(frozen=True)
class MaterialLine:
    material_code: str
    name: str
    unit: str
    quantity: Decimal
    unit_price: Decimal | None = None
    subtotal: Decimal | None = None


@dataclass(frozen=True)
class MaterialEstimate:
    method: RepairMethod
    formula_version: str
    area_m2: Decimal
    lines: tuple[MaterialLine, ...]


@dataclass(frozen=True)
class PriceEstimate:
    status: str
    catalog_version: str | None
    materials_cost: Decimal | None
    labor_cost: Decimal | None
    total_cost: Decimal | None
    lines: tuple[MaterialLine, ...]


def _decimal(value: float) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError("area and depth must be positive finite numbers")
    return Decimal(str(value))


def _quantity(value: Decimal, unit: str) -> Decimal:
    resolution = QUANTITY_PRECISION[unit]
    return value.quantize(resolution, rounding=ROUND_HALF_UP)


def estimate_materials(method: RepairMethod, area_cm2: float, depth_cm: float) -> MaterialEstimate:
    try:
        method = RepairMethod(method)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"unsupported repair method: {method}") from exc
    validate_material_measurements(area_cm2, depth_cm)
    try:
        area = _decimal(area_cm2)
        depth = _decimal(depth_cm)
        area_m2 = area / Decimal("10000")
        volume_m3 = area * depth / Decimal("1000000")
        if method is RepairMethod.HOT_MIX_PATCHING:
            raw = (("hot_mix_asphalt_kg", "Hot Mix Asphalt", "kg", volume_m3 * Decimal("2300") * Decimal("1.10")),
                   ("tack_coat_l", "Tack Coat", "liter", area_m2 * Decimal("0.40")))
        elif method is RepairMethod.COLD_MIX_PATCHING:
            raw = (("cold_mix_asphalt_kg", "Cold Mix Asphalt", "kg", volume_m3 * Decimal("2200") * Decimal("1.10")),
                   ("tack_coat_l", "Tack Coat", "liter", area_m2 * Decimal("0.40")))
        elif method is RepairMethod.SCALING_REPAIR:
            raw = (("repair_mortar_m3", "Repair Mortar", "m3", volume_m3 * Decimal("1.10")),)
        elif method is RepairMethod.PAVEMENT_REBLOCKING:
            raw = (("portland_cement_concrete_m3", "Portland Cement Concrete", "m3", volume_m3 * Decimal("1.10")),)
        else:  # pragma: no cover - exhaustive enum guard
            raise ValueError(f"unsupported repair method: {method}")
        lines = tuple(MaterialLine(code, name, unit, _quantity(quantity, unit)) for code, name, unit, quantity in raw)
        return MaterialEstimate(method, FORMULA_VERSION, area_m2, lines)
    except (DecimalException, OverflowError) as exc:
        raise ValueError("material calculation exceeds supported precision") from exc


def _unavailable(materials: MaterialEstimate) -> PriceEstimate:
    clean = tuple(replace(line, unit_price=None, subtotal=None) for line in materials.lines)
    return PriceEstimate("unavailable", None, None, None, None, clean)


def _rate(value) -> Decimal | None:
    try:
        result = Decimal(str(value))
    except (ArithmeticError, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def _fits_snapshot_money(value: Decimal, *, positive: bool = False) -> bool:
    lower_bound_ok = value > 0 if positive else value >= 0
    return value.is_finite() and lower_bound_ok and value <= MAX_SNAPSHOT_MONEY


def price_estimate(materials: MaterialEstimate, catalog, labor_profile) -> PriceEstimate:
    if catalog is None or not catalog.is_active or not catalog.is_validated or catalog.deleted_at is not None:
        return _unavailable(materials)
    if (labor_profile is None or labor_profile.deleted_at is not None or not labor_profile.is_validated
            or labor_profile.catalog_id != catalog.id
            or labor_profile.repair_method != materials.method.value):
        return _unavailable(materials)
    prices = {rate.material_code: rate for rate in catalog.material_prices if rate.deleted_at is None}
    priced = []
    for line in materials.lines:
        rate = prices.get(line.material_code)
        rate_value = _rate(rate.unit_price) if rate is not None else None
        if rate is None or rate.unit != line.unit or rate_value is None or rate_value <= 0:
            return _unavailable(materials)
        try:
            unit_price = rate_value.quantize(MONEY, rounding=ROUND_HALF_UP)
            subtotal = (line.quantity * unit_price).quantize(MONEY, rounding=ROUND_HALF_UP)
        except (DecimalException, OverflowError):
            return _unavailable(materials)
        if not _fits_snapshot_money(unit_price, positive=True) or not _fits_snapshot_money(subtotal):
            return _unavailable(materials)
        priced.append(replace(line, unit_price=unit_price, subtotal=subtotal))
    try:
        materials_cost = sum(
            (line.subtotal for line in priced), Decimal("0")
        ).quantize(MONEY, rounding=ROUND_HALF_UP)
    except (DecimalException, OverflowError):
        return _unavailable(materials)
    if not _fits_snapshot_money(materials_cost):
        return _unavailable(materials)
    cost_per_m2 = _rate(labor_profile.cost_per_m2)
    minimum_charge = _rate(labor_profile.minimum_charge)
    if cost_per_m2 is None or cost_per_m2 <= 0 or minimum_charge is None or minimum_charge <= 0:
        return _unavailable(materials)
    try:
        per_area = materials.area_m2 * cost_per_m2
        labor_cost = max(minimum_charge, per_area).quantize(MONEY, rounding=ROUND_HALF_UP)
        total = (materials_cost + labor_cost).quantize(MONEY, rounding=ROUND_HALF_UP)
    except (DecimalException, OverflowError):
        return _unavailable(materials)
    if not _fits_snapshot_money(labor_cost) or not _fits_snapshot_money(total):
        return _unavailable(materials)
    return PriceEstimate("available", catalog.version, materials_cost, labor_cost, total, tuple(priced))
