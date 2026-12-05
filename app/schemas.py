from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from datetime import date, datetime
from decimal import Decimal
from typing import Dict, List, Literal, Optional
from .domain import MAX_AREA_CM2, MAX_DEPTH_CM, MAX_DIAMETER_CM, RepairMethod

# Device Schemas
class DeviceCreate(BaseModel):
    label: str = Field(..., min_length=1, max_length=100, example="vehicle-route-01")

class DeviceResponse(BaseModel):
    device_id: str
    label: str
    registered_at: datetime

    class Config:
        from_attributes = True

class DeviceRegisterSuccess(DeviceResponse):
    api_key: str

class DeviceUpdate(BaseModel):
    label: Optional[str] = Field(None, min_length=1, max_length=100)


# Pothole Info Schemas
class PotholeInfoBase(BaseModel):
    area_cm2: float = Field(..., gt=0, le=MAX_AREA_CM2)
    diameter_cm: float = Field(..., gt=0, le=MAX_DIAMETER_CM)
    depth_cm: float = Field(..., gt=0, le=MAX_DEPTH_CM)
    segmentation_confidence: float = Field(..., ge=0, le=1)

class PotholeInfoCreate(PotholeInfoBase):
    pass

class PotholeInfoResponse(PotholeInfoBase):
    severity_class: str
    severity_level: Optional[str] = None
    edge_severity_level: Optional[str] = None
    max_depth_cm: Optional[float] = None
    measurement_confidence: Optional[float] = None
    calibration_version: Optional[str] = None
    depth_model_version: Optional[str] = None
    measurement_method: Optional[str] = None

    class Config:
        from_attributes = True

class PotholeInfoUpdate(BaseModel):
    area_cm2: Optional[float] = Field(None, gt=0, le=MAX_AREA_CM2)
    diameter_cm: Optional[float] = Field(None, gt=0, le=MAX_DIAMETER_CM)
    depth_cm: Optional[float] = Field(None, gt=0, le=MAX_DEPTH_CM)
    segmentation_confidence: Optional[float] = Field(None, ge=0, le=1)


# Material Schemas
class MaterialBase(BaseModel):
    name: str = Field(..., min_length=1)
    unit_cost: float = Field(..., gt=0)
    unit: str = Field(..., min_length=1)

class MaterialResponse(MaterialBase):
    id: str

    class Config:
        from_attributes = True

class MaterialCreate(MaterialBase):
    pass

class MaterialUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1)
    unit_cost: Optional[float] = Field(None, gt=0)
    unit: Optional[str] = Field(None, min_length=1)


# Repair Material Schemas
class RepairMaterialResponse(BaseModel):
    id: str
    material: MaterialResponse
    quantity: float = Field(..., gt=0)
    subtotal: float = Field(..., ge=0)

    class Config:
        from_attributes = True


# Repair Prediction Schemas
class RepairPredictionResponse(BaseModel):
    repair_method: str
    labor_cost: Optional[float] = Field(None, ge=0)
    materials_cost: Optional[float] = Field(None, ge=0)
    total_cost: Optional[float] = Field(None, ge=0)
    confidence: float = Field(..., ge=0, le=1)
    predicted_at: datetime
    model_version: str = Field(..., min_length=1)
    repair_materials: List[RepairMaterialResponse] = Field(default_factory=list)

    class Config:
        from_attributes = True


class RecommendationMaterialResponse(BaseModel):
    material_code: str
    name: str
    unit: str
    quantity: Decimal = Field(..., ge=0, max_digits=18, decimal_places=4)
    unit_price: Optional[Decimal] = Field(None, gt=0, max_digits=14, decimal_places=2)
    subtotal: Optional[Decimal] = Field(None, ge=0, max_digits=14, decimal_places=2)

    class Config:
        from_attributes = True


class RepairRecommendationResponse(BaseModel):
    id: str
    detected_pothole_id: str
    version: int = Field(..., ge=1)
    status: str
    repair_method: Optional[str] = None
    confidence: Optional[float] = Field(None, ge=0, le=1)
    alternative_scores: Dict[str, float]
    explanations: List[str]
    rule_version: Optional[str] = None
    model_version: Optional[str] = None
    training_source: Optional[str] = None
    formula_version: Optional[str] = None
    catalog_version: Optional[str] = None
    labor_cost: Optional[Decimal] = Field(None, ge=0, max_digits=14, decimal_places=2)
    materials_cost: Optional[Decimal] = Field(None, ge=0, max_digits=14, decimal_places=2)
    total_cost: Optional[Decimal] = Field(None, ge=0, max_digits=14, decimal_places=2)
    cost_status: str
    failure_reason: Optional[str] = None
    is_current: bool
    created_at: datetime
    updated_at: datetime
    materials: List[RecommendationMaterialResponse] = Field(default_factory=list)

    class Config:
        from_attributes = True


class RecommendationJobResponse(BaseModel):
    detected_pothole_id: str
    state: str
    attempt_count: int = Field(..., ge=0)
    next_attempt_at: datetime
    last_error: Optional[str] = None

    class Config:
        from_attributes = True


# Report Schemas
class ReportResponse(BaseModel):
    id: str
    pdf_url: str
    status: str
    generated_at: datetime

    class Config:
        from_attributes = True


# Detected Pothole Schemas
class DetectedPotholeCreate(BaseModel):
    detected_at: datetime
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)
    accuracy_m: float = Field(..., ge=0)
    model_version: str = Field(..., min_length=1)
    area_cm2: float = Field(..., gt=0, le=MAX_AREA_CM2)
    diameter_cm: float = Field(..., gt=0, le=MAX_DIAMETER_CM)
    depth_cm: float = Field(..., gt=0, le=MAX_DEPTH_CM)
    segmentation_confidence: float = Field(..., ge=0, le=1)

class DetectedPotholeResponse(BaseModel):
    id: str
    device_id: str
    client_event_id: Optional[str] = None
    scene_id: Optional[str] = None
    detected_at: datetime
    lat: float
    lng: float
    accuracy_m: float
    antenna_lat: Optional[float] = None
    antenna_lng: Optional[float] = None
    gps_fix_age_ms: Optional[int] = None
    gps_quality: Optional[str] = None
    satellite_count: Optional[int] = None
    hdop: Optional[float] = None
    heading_deg: Optional[float] = None
    pothole_offset_east_m: Optional[float] = None
    pothole_offset_north_m: Optional[float] = None
    coordinates_corrected: Optional[bool] = None
    surface_type: Optional[str] = None
    surface_source: Optional[str] = None
    image_ref: str
    evidence_sha256: Optional[str] = None
    model_version: str
    status: str
    ingestion_status: str
    measurement_status: str
    recommendation_status: str
    repair_status: str
    info: Optional[PotholeInfoResponse] = None
    prediction: Optional[RepairPredictionResponse] = None
    report: Optional[ReportResponse] = None

    class Config:
        from_attributes = True

class DetectionIngestionResponse(DetectedPotholeResponse):
    duplicate: bool

class DetectedPotholeUpdate(BaseModel):
    lat: Optional[float] = Field(None, ge=-90, le=90)
    lng: Optional[float] = Field(None, ge=-180, le=180)
    accuracy_m: Optional[float] = Field(None, ge=0)
    model_version: Optional[str] = Field(None, min_length=1)
    status: Optional[str] = Field(None)
    info: Optional[PotholeInfoUpdate] = None


class SurfaceReviewRequest(BaseModel):
    surface_type: Literal["asphalt", "concrete"]
    reason: str = Field(..., min_length=1, max_length=500)

    @field_validator("reason", mode="before")
    @classmethod
    def normalize_reason(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("reason must not be blank")
        return normalized


class CatalogCreate(BaseModel):
    version: str = Field(..., min_length=1, max_length=100)
    currency: str = Field(..., min_length=3, max_length=3)
    region: str = Field(..., min_length=1, max_length=100)
    source: str = Field(..., min_length=1, max_length=500)
    effective_date: date
    is_validated: bool = False

    @field_validator("version", "source", mode="before")
    @classmethod
    def strip_nonempty(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("value must not be blank")
        return normalized

    @field_validator("currency", mode="before")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("region", mode="before")
    @classmethod
    def normalize_region(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("region must not be blank")
        return normalized


class CatalogUpdate(BaseModel):
    currency: Optional[str] = Field(None, min_length=3, max_length=3)
    region: Optional[str] = Field(None, min_length=1, max_length=100)
    source: Optional[str] = Field(None, min_length=1, max_length=500)
    effective_date: Optional[date] = None
    is_validated: Optional[bool] = None

    @field_validator("source", mode="before")
    @classmethod
    def strip_source(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("source must not be blank")
        return normalized

    @field_validator("currency", mode="before")
    @classmethod
    def update_currency(cls, value: Optional[str]) -> Optional[str]:
        return value.strip().upper() if value is not None else None

    @field_validator("region", mode="before")
    @classmethod
    def update_region(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip().upper()
        if not normalized:
            raise ValueError("region must not be blank")
        return normalized


class MaterialPriceUpsert(BaseModel):
    unit: Literal["kg", "liter", "m3"]
    unit_price: Decimal = Field(..., gt=0, max_digits=14, decimal_places=2)


class LaborRateUpsert(BaseModel):
    cost_per_m2: Decimal = Field(..., gt=0, max_digits=14, decimal_places=2)
    minimum_charge: Decimal = Field(..., gt=0, max_digits=14, decimal_places=2)
    is_validated: bool = False


class MaterialPriceResponse(BaseModel):
    id: str
    material_code: str
    unit: str
    unit_price: Decimal = Field(..., max_digits=14, decimal_places=2)

    class Config:
        from_attributes = True


class LaborRateResponse(BaseModel):
    id: str
    repair_method: str
    cost_per_m2: Decimal = Field(..., max_digits=14, decimal_places=2)
    minimum_charge: Decimal = Field(..., max_digits=14, decimal_places=2)
    is_validated: bool

    class Config:
        from_attributes = True


class CatalogResponse(BaseModel):
    id: str
    version: str
    currency: str
    region: str
    source: str
    effective_date: date
    is_validated: bool
    is_active: bool
    activated_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    material_prices: List[MaterialPriceResponse] = Field(default_factory=list)
    labor_rates: List[LaborRateResponse] = Field(default_factory=list)

    class Config:
        from_attributes = True


class PriceCatalogSummaryResponse(BaseModel):
    id: str
    version: str
    currency: str
    region: str
    source: str
    effective_date: date
    is_validated: bool
    is_active: bool
    activated_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# Repair outcome schemas
class ActualMaterialLineCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    material_code: str = Field(..., pattern=r"^[a-z][a-z0-9_]{0,99}$")
    name: str = Field(..., min_length=1, max_length=200)
    unit: Literal["kg", "liter", "m3"]
    quantity: Decimal = Field(..., gt=0, max_digits=18, decimal_places=4)
    unit_price: Decimal = Field(..., ge=0, max_digits=14, decimal_places=2)

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("name must not be blank")
        return normalized

    @field_validator("quantity", "unit_price")
    @classmethod
    def require_finite_decimal(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("numeric values must be finite")
        return value


class ActualMaterialLineResponse(ActualMaterialLineCreate):
    subtotal: Decimal = Field(..., ge=0, max_digits=14, decimal_places=2)


class RepairOutcomeFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actual_method: RepairMethod
    actual_materials: List[ActualMaterialLineCreate] = Field(default_factory=list, max_length=200)
    actual_material_cost: Optional[Decimal] = Field(
        None, ge=0, max_digits=14, decimal_places=2
    )
    actual_labor_cost: Optional[Decimal] = Field(
        None, ge=0, max_digits=14, decimal_places=2
    )
    completion_status: Literal["completed", "partial", "failed"] = "completed"
    follow_up_condition: str = Field(..., min_length=1, max_length=500)
    rework_required: bool = False

    @field_validator("follow_up_condition", mode="before")
    @classmethod
    def normalize_follow_up(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("follow_up_condition must not be blank")
        return normalized

    @field_validator("actual_material_cost", "actual_labor_cost")
    @classmethod
    def require_finite_cost(cls, value: Optional[Decimal]) -> Optional[Decimal]:
        if value is not None and not value.is_finite():
            raise ValueError("cost must be finite")
        return value

    @model_validator(mode="after")
    def material_codes_are_unique(self):
        codes = [line.material_code for line in self.actual_materials]
        if len(codes) != len(set(codes)):
            raise ValueError("actual material codes must be unique")
        return self


class RepairOutcomeCreate(RepairOutcomeFields):
    pass


class RepairOutcomeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=1, max_length=500)
    actual_method: Optional[RepairMethod] = None
    actual_materials: Optional[List[ActualMaterialLineCreate]] = Field(
        None, max_length=200
    )
    actual_material_cost: Optional[Decimal] = Field(
        None, ge=0, max_digits=14, decimal_places=2
    )
    actual_labor_cost: Optional[Decimal] = Field(
        None, ge=0, max_digits=14, decimal_places=2
    )
    completion_status: Optional[Literal["completed", "partial", "failed"]] = None
    follow_up_condition: Optional[str] = Field(None, min_length=1, max_length=500)
    rework_required: Optional[bool] = None

    @field_validator("reason", "follow_up_condition", mode="before")
    @classmethod
    def normalize_text(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("value must not be blank")
        return normalized

    @field_validator("actual_material_cost", "actual_labor_cost")
    @classmethod
    def require_finite_cost(cls, value: Optional[Decimal]) -> Optional[Decimal]:
        if value is not None and not value.is_finite():
            raise ValueError("cost must be finite")
        return value

    @model_validator(mode="after")
    def require_update_and_unique_materials(self):
        changed_fields = self.model_fields_set - {"reason"}
        if not changed_fields:
            raise ValueError("at least one outcome field is required")
        nullable_fields = {"actual_material_cost", "actual_labor_cost"}
        for field in changed_fields - nullable_fields:
            if getattr(self, field) is None:
                raise ValueError(f"{field} must not be null")
        if self.actual_materials is not None:
            codes = [line.material_code for line in self.actual_materials]
            if len(codes) != len(set(codes)):
                raise ValueError("actual material codes must be unique")
        return self


class OutcomeValidationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=1, max_length=500)

    @field_validator("reason", mode="before")
    @classmethod
    def normalize_reason(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("reason must not be blank")
        return normalized


class RepairOutcomeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    detected_pothole_id: str
    actual_method: str
    actual_materials: List[ActualMaterialLineResponse]
    actual_material_cost: Optional[Decimal] = Field(None, max_digits=14, decimal_places=2)
    actual_labor_cost: Optional[Decimal] = Field(None, max_digits=14, decimal_places=2)
    actual_total_cost: Optional[Decimal] = Field(None, max_digits=14, decimal_places=2)
    completion_status: str
    follow_up_condition: str
    rework_required: bool
    validation_status: str
    training_eligible: bool
    validated_by: Optional[str] = None
    validated_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


# Batch Upload Schemas
class BatchDetectionItem(BaseModel):
    detected_at: datetime
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)
    accuracy_m: float = Field(..., ge=0)
    model_version: str = Field(..., min_length=1)
    area_cm2: float = Field(..., gt=0, le=MAX_AREA_CM2)
    diameter_cm: float = Field(..., gt=0, le=MAX_DIAMETER_CM)
    depth_cm: float = Field(..., gt=0, le=MAX_DEPTH_CM)
    segmentation_confidence: float = Field(..., ge=0, le=1)
    image_base64: str = Field(..., min_length=1)
