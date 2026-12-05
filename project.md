RoadWatch Backend Architecture
AI-Assisted Pothole Detection and DPWH Repair Reporting System
1. System Overview
RoadWatch is a dashcam-based pothole detection and repair-assessment system. A Raspberry Pi 5 with an AI HAT+ (26 TOPS) runs YOLOv8-Seg to detect potholes in real time and derive their physical characteristics — area, diameter, and depth. These characteristics are sent to a backend service, where a Random Forest model determines the optimal repair method and estimates repair cost. The system then generates a structured report — following DPWH's format — for submission.
This document describes the backend architecture: the data flow, system components, deployment layout, database structure, and API contract.
2. Context Diagram (Data Flow Level 0)
The context diagram shows RoadWatch's boundary: what data comes in from the field, and what goes out to DPWH.

Figure 1. Context-level data flow between the Pi units, RoadWatch, and DPWH.
3. System Architecture
The architecture separates concerns into four responsibilities: edge detection (the Pi), request handling and orchestration (FastAPI), repair assessment (the Random Forest model), and persistence (PostgreSQL/PostGIS and object storage).

Figure 2. RoadWatch backend architecture and data flow.
3.1 Component Responsibilities
Pi 5 + AI HAT+: runs YOLOv8-Seg locally, extracts pothole features, and pushes only structured data (not raw video) to the backend.
FastAPI Backend: validates incoming detections, authenticates devices, and orchestrates the prediction and reporting pipeline.
Random Forest Model: predicts repair method and cost from pothole features and historical DPWH repair data.
PostgreSQL + PostGIS: stores detections, predictions, and materials, with spatial queries for map views.
Object Storage (S3): stores detection images and generated PDF reports, keeping the database lightweight.
Report Generator: compiles detection, prediction, and cost data into a DPWH-format report.

4. Deployment Diagram
The deployment diagram shows the physical/infrastructure layout — where each component actually runs and how it connects across the network. This directly informs the hosting decision: a managed container platform (Railway, Render, or AWS App Runner/Lightsail) keeps the deployment simple while still separating the API, database, and storage layers.

Figure 3. Deployment layout across field devices, cloud host, and consumers.
5. Data Model
The data model below reflects the tables required to support detection ingestion, repair prediction, and report generation.

Figure 4. UML class / entity-relationship diagram for RoadWatch.
5.1 Table Reference
Device
Attribute
Type
Description
device_id
string (PK)
Unique identifier for each Pi unit.
label
string
Human-readable device name (e.g. vehicle/route).
api_key_hash
string
Hashed API key used to authenticate device requests.
registered_at
datetime
When the device was added to the system.

DetectedPothole
Attribute
Type
Description
id
uuid (PK)
Unique identifier for the detection event.
device_id
string (FK)
Which Pi unit reported this detection.
detected_at
datetime
When YOLOv8-Seg detected the pothole on-device.
lat / lng
float
GPS coordinates of the pothole.
accuracy_m
float
GPS accuracy in meters.
image_ref
string
Reference key to the stored detection image.
model_version
string
YOLOv8-Seg model version used.
status
string
Lifecycle stage: received / predicted / reported.

PotholeInfo
Attribute
Type
Description
detected_pothole_id
uuid (FK)
Links to the parent DetectedPothole (1-to-1).
area_cm2
float
Surface area from the segmentation mask.
diameter_cm
float
Approximate diameter of the pothole.
depth_cm
float
Depth estimate — primary severity driver.
severity_class
string
minor / moderate / severe, per DPWH scale.
segmentation_confidence
float
YOLOv8-Seg confidence score (0–1).

RepairPrediction
Attribute
Type
Description
detected_pothole_id
uuid (FK)
Links to the parent DetectedPothole (1-to-1).
repair_method
string
blocking / scaling / hot_mix / cold_mix.
labor_cost
float
Estimated labor cost.
materials_cost
float
Sum of related RepairMaterial subtotals.
total_cost
float
labor_cost + materials_cost.
confidence
float
Random Forest prediction confidence (0–1).
predicted_at
datetime
When the prediction was generated.
model_version
string
Random Forest model version used.

Material
Attribute
Type
Description
id
uuid (PK)
Unique material identifier.
name
string
Material name (e.g. cold mix asphalt).
unit_cost
float
Cost per unit, from DPWH unit cost schedule.
unit
string
Unit of measurement (kg, bag, liter, etc.).

RepairMaterial
Attribute
Type
Description
prediction_id
uuid (FK)
Which repair prediction this line belongs to.
material_id
uuid (FK)
Which material is used.
quantity
float
Amount of material needed for this repair.
subtotal
float
quantity × unit_cost, recorded at prediction time.

Report
Attribute
Type
Description
id
uuid (PK)
Unique report identifier.
detected_pothole_id
uuid (FK)
Links to the source DetectedPothole (1-to-1).
pdf_url
string
Location of the generated PDF in object storage.
status
string
draft / submitted / acknowledged.
generated_at
datetime
When the report was generated.


6. Request Sequence
The table below traces a single detection through the system, from the Pi to the final DPWH report.
Step
Actor
Action
1
Pi 5 (edge)
YOLOv8-Seg detects a pothole and computes area, diameter, depth, and severity.
2
Pi 5 → FastAPI
POST /detections with location, features, model version, and image.
3
FastAPI
Validates payload, authenticates device, stores the detection and image.
4
FastAPI → Random Forest
Passes pothole features to the RF model for repair assessment.
5
Random Forest
Predicts repair method, materials needed, and total cost.
6
FastAPI
Stores the prediction and associated material line items.
7
Report Generator
Compiles detection + prediction into a DPWH-format PDF report.
8
FastAPI → DPWH
Report is made available for submission/download.

A full UML sequence diagram (Mermaid syntax) is available as a separate artifact for teams that want a visual, time-ordered version of this flow.
7. API Contract Summary
The full contract is defined in OpenAPI 3.0 format (see roadwatch-api-contract.yaml), importable into Swagger UI or Postman. Key endpoints:
Method
Path
Purpose
POST
/devices
Register a new Pi/dashcam device.
POST
/detections
Submit a new pothole detection (triggers prediction).
POST
/detections/batch
Submit multiple detections after an offline sync.
GET
/detections
List detections, filterable by location, severity, device, date.
GET
/detections/{id}
Get a single detection with its features and prediction.
GET / POST
/predictions/{detection_id}
Get or re-run the repair prediction for a detection.
GET
/reports/{detection_id}
Get or generate the DPWH report (JSON or PDF).
GET
/materials
List repair materials and unit costs.

8. Hosting Recommendation
Given the goal of easy hosting: start with Railway or Render for prototyping — a single Dockerfile deploy with a managed Postgres add-on. As the fleet grows beyond a handful of Pi units, migrate to AWS App Runner or Lightsail Containers with RDS (Postgres + PostGIS) and S3, keeping the same containerized FastAPI app with no architecture changes required.
