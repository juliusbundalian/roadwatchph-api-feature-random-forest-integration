# RoadWatch API — Data Flow

## Complete Pothole Lifecycle

```
Device Registration → Detection Submission → Auto Prediction → Report Generation → Frontend Viewer
```

---

### 1. Device Registration

**Request:** `POST /devices`

Registers a dashcam unit. The returned API key is shown **once** and must be stored by the caller.

```
┌──────────┐     POST /devices      ┌──────────┐
│  Device   │ ──────────────────────→│  API     │
│  (Pi/Cam) │ ←──────────────────────│  Server  │
└──────────┘   201 { api_key, ... }  └──────────┘
                                            │
                                     stores in `devices` table
                                            │
                                     api_key_hash (bcrypt)
```

**Table:** `devices` — `device_id`, `label`, `api_key_hash`, `registered_at`

---

### 2. Detection Submission

**Request:** `POST /detections` (multipart/form-data)

Submit a pothole detection with image. Requires `X-Device-API-Key` header.

```
┌──────────┐     POST /detections     ┌──────────┐
│  Device   │ ── multipart form ────→│  API     │
│  (Pi/Cam) │    image + metadata     │  Server  │
└──────────┘                          └────┬─────┘
                                           │
                     ┌─────────────────────┼─────────────────────┐
                     │                     │                     │
                     ▼                     ▼                     ▼
              ┌──────────────┐    ┌──────────────┐     ┌──────────────┐
              │  Upload to   │    │ Create       │     │ Create       │
              │  S3/Storage  │    │ Detected-    │     │ PotholeInfo  │
              │  (image_ref) │    │ Pothole      │     │ (severity)   │
              └──────────────┘    │ status:      │     └──────────────┘
                                  │ "received"   │
                                  └──────┬───────┘
                                         │
                                         ▼
                               ┌──────────────────┐
                               │ Auto-trigger     │
                               │ Prediction       │
                               │ Engine           │
                               └──────────────────┘
```

**Tables:** `detected_potholes` + `pothole_info`

---

### 3. Repair Prediction (Auto-Triggered)

Runs automatically after detection submission. No separate API call needed.

```
┌──────────────────────┐
│  Prediction Engine   │
│  (Random Forest ML)  │
└──────┬───────────────┘
       │
       ├─→ Determines severity class (minor/moderate/severe)
       ├─→ Selects repair method (blocking/scaling/hot_mix/cold_mix)
       ├─→ Calculates labor cost
       ├─→ Calculates materials cost 🛢
       └─→ Links required materials via RepairMaterial
                      │
                      ▼
              ┌───────────────┐
              │ Repair-        │
              │ Prediction     │
              │ status: active │
              └───────┬───────┘
                      │
                      ▼
           ┌─────────────────────┐
           │ Updates detection   │
           │ status → "predicted" │
           └─────────────────────┘
```

**Tables:** `repair_predictions` + `repair_materials`

**Reference:** `GET /materials` — shows the material catalog

---

### 4. Report Generation (On-Demand)

**Request:** `GET /reports/:detection_id?format=json` — returns metadata
**Request:** `GET /reports/:detection_id?format=pdf` — redirects to PDF

```
GET /reports/det-2026-001?format=json
┌──────────┐                     ┌──────────┐
│  Client  │ ───────────────────→│  API     │
│  (Web)   │ ←───────────────────│  Server  │
└──────────┘   200 { report }    └────┬─────┘
                                      │
                    ┌─────────────────┼─────────────────┐
                    │                 │                 │
                    ▼                 ▼                 ▼
             ┌────────────┐   ┌────────────┐   ┌──────────────┐
             │ Build PDF  │   │ Upload to  │   │ Create      │
             │ (ReportLab)│   │ S3/Storage │   │ Report DB   │
             │ DPWH fmt   │   │ (pdf_url)  │   │ record      │
             └────────────┘   └────────────┘   │ status:     │
                                               │ "draft"     │
                                               └──────┬───────┘
                                                      │
                                                      ▼
                                            ┌──────────────────┐
                                            │ Update detection │
                                            │ status → "reported"│
                                            └──────────────────┘
```

**Tables:** `reports` (1:1 with detected_potholes)

---

### 5. Frontend Viewing

The web UI at `http://localhost:5173` displays the full lifecycle:

| Route | Shows |
|-------|-------|
| `/detections` | Table of all detections with image thumbnails & severity badges |
| `/detections/:id` | Full detail: image, location, pothole measurements, prediction with cost breakdown |
| `/detections/:id/report` | Report metadata + DPWH PDF download link |
| `/devices/register` | Registered devices + register new device |
| `/materials` | Material catalog with unit costs |
| `/` | Dashboard summary |

---

## End-to-End Flow Diagram

```
─── Step 1 ───     ─── Step 2 ───     ─── Step 3 ───     ─── Step 4 ───     ─── Step 5 ───
                                                                                    
Register Device    Submit Detection   Prediction (auto)   Generate Report    View in Web
                                                                                    
POST /devices      POST /detections   ML model runs       GET /reports/:id   /detections/:id
     │                   │                  │                    │                  │
     ▼                   ▼                  ▼                    ▼                  ▼
┌──────────┐     ┌────────────────┐   ┌──────────────┐   ┌──────────────┐   ┌──────────────┐
│ Device   │     │ Pothole        │   │ Repair       │   │ PDF Report   │   │ React        │
│ + API    │────→│ + Info         │──→│ Prediction   │──→│ (DPWH Format)│──→│ Frontend     │
│ Key      │     │ (severity)     │   │ (cost + mats)│   │ + DB record  │   │ (shows all)  │
└──────────┘     └────────────────┘   └──────────────┘   └──────────────┘   └──────────────┘
```

## Bruno v3 Compatibility

Breaking changes from v2 → v3 applied to this collection:

| Change | v2 (broken) | v3 (fixed) |
|--------|------------|------------|
| Multipart body mode | `body: multipart-form` | `body: multipartForm` |
| Path params | `:id` + `params:path {}` | `{{detectionId}}` inline in URL |
| Redundant query | `?key=val` in URL + `params:query {}` | `params:query {}` only |

The old kebab-case body mode silently dropped all form fields from the UI. The body definition block `body:multipart-form { ... }` stays unchanged — only the declaration in the `post {}` block changed.

## Running the Demo Flow in Bruno

1. Open Bruno → Load collection from `bruno/`
2. Select **Local** environment (vars: `baseUrl`, `apiKey`, `detectionId`)
3. Run requests in sequence:
   - **Optional:** `01 - Register Device` to get a new API key
   - **01 - List Devices** → see registered devices
   - **03 - Get Detection** → view seed pothole `det-2026-001`
   - **04 - Get Prediction** → view its repair prediction
   - **05 - Re-run Prediction** → re-run ML model
   - **06 - Get Report (JSON)** → view report metadata
   - **07 - Get Report (PDF)** → download DPWH report
   - **02 - Submit Detection** → submit a NEW detection (attach image)
   - **08 - Submit Batch** → batch sync (offline scenario)
   - **02 - List Detections** → see all detections including your new one
