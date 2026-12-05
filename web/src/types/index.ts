export interface DeviceRegisterRequest {
  label: string
}

export interface DeviceResponse {
  device_id: string
  label: string
  registered_at: string
}

export interface DeviceRegisterSuccess extends DeviceResponse {
  api_key: string
}

export interface PotholeInfoResponse {
  area_cm2: number
  diameter_cm: number
  depth_cm: number
  severity_class: string
  segmentation_confidence: number
}

export interface MaterialResponse {
  id: string
  name: string
  unit_cost: number
  unit: string
}

export interface RepairMaterialResponse {
  id: string
  material: MaterialResponse
  quantity: number
  subtotal: number
}

export interface RepairPredictionResponse {
  repair_method: string
  labor_cost: number
  materials_cost: number
  total_cost: number
  confidence: number
  predicted_at: string
  model_version: string
  repair_materials: RepairMaterialResponse[]
}

export interface ReportResponse {
  id: string
  pdf_url: string
  status: string
  generated_at: string
}

export interface DetectedPotholeResponse {
  id: string
  device_id: string
  detected_at: string
  lat: number
  lng: number
  accuracy_m: number
  image_ref: string
  model_version: string
  status: string
  info: PotholeInfoResponse | null
  prediction: RepairPredictionResponse | null
  report: ReportResponse | null
}

export interface DetectionsQuery {
  device_id?: string
  severity?: string
  status?: string
  limit?: number
  offset?: number
}
