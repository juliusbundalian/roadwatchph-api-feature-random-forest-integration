# RoadWatch Backend

RoadWatch is a dashcam-based pothole detection and repair-assessment system. The backend idempotently stores Raspberry Pi events, processes rules and a transparently labeled bootstrap Random Forest asynchronously, snapshots materials/costs only from validated catalogs, and captures operator-validated repair outcomes. It does not estimate repair duration.

## Tech Stack
- **FastAPI** — API framework
- **PostgreSQL / PostGIS** — Relational database with geospatial support
- **scikit-learn** — Random Forest model training & inference
- **ReportLab** — DPWH PDF report generation
- **Docker Compose** — Local development environment

---

## Getting Started

### Prerequisites
- **Docker** / **OrbStack**

### Running the Application
1. Copy the environment template:
   ```bash
   cp .env.example .env
   ```
2. Start the database, API, worker, and web service:
   ```bash
   docker-compose up --build
   ```
3. Once running, open:
   - **Interactive API Documentation**: [http://localhost:8000/docs](http://localhost:8000/docs)
   - **OpenAPI Schema Contract**: [roadwatch-api-contract.yaml](roadwatch-api-contract.yaml)

---

## Project Structure

```
roadwatch/
├── app/
│   ├── api/
│   │   └── endpoints/      # Device, detection, prediction, report & material routers
│   ├── services/
│   │   ├── auth.py         # Native APIKeyHeader validation
│   │   ├── ml_model.py     # Random Forest inference service
│   │   ├── prediction_engine.py  # Repair assessments and material estimations
│   │   ├── report_gen.py   # PDF rendering engine
│   │   ├── report_manager.py # Ingestion storage coordinators
│   │   └── s3.py           # Object storage layer (with filesystem fallback)
│   ├── database.py         # SQLAlchemy engine and session configurations
│   ├── models.py           # Relational ORM models
│   ├── schemas.py          # Pydantic v2 validation models
│   └── main.py             # FastAPI entrypoint
├── ml/
│   └── train.py            # Synthetic model training script
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── README.md
```

---

## Running Tests

To run the integration test suite inside the Docker container:
```bash
OPERATOR_API_KEY=test-operator-key python -m pytest app/tests -v --tb=short
```
