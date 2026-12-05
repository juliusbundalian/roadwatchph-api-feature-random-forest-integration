import logging
import os
import time

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from .database import engine, Base, SessionLocal, text
from .models import Material
from .middleware.body_limit import RequestBodyLimitMiddleware
from .api.endpoints import catalogs, devices, detections, outcomes, predictions, recommendations, reports, materials

logger = logging.getLogger(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
)

app = FastAPI(
    title="RoadWatch Backend API",
    description="AI-Assisted Pothole Detection and DPWH Repair Reporting System",
    version="1.0.0"
)

_cors_origins = [item.strip() for item in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if item.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False if "*" in _cors_origins else True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(
    RequestBodyLimitMiddleware,
    max_body_size=11 * 1024 * 1024,
    paths={("POST", "/detections"), ("POST", "/detections/")},
)

# Mount local storage folder as static files (for S3 storage fallback local development)
local_storage_dir = "local_storage"
os.makedirs(local_storage_dir, exist_ok=True)
app.mount("/static", StaticFiles(directory=local_storage_dir), name="static")

# Include routers
app.include_router(devices.router, prefix="/devices", tags=["Devices"])
app.include_router(detections.router, prefix="/detections", tags=["Detections"])
app.include_router(predictions.router, prefix="/predictions", tags=["Predictions"])
app.include_router(recommendations.router, prefix="/recommendations", tags=["Recommendations"])
app.include_router(reports.router, prefix="/reports", tags=["Reports"])
app.include_router(materials.router, prefix="/materials", tags=["Materials"])
app.include_router(catalogs.router, prefix="/catalogs", tags=["Price Catalogs"])
app.include_router(outcomes.router, prefix="/outcomes", tags=["Repair Outcomes"])

logger.info("Routers mounted: devices, detections, predictions, recommendations, reports, materials, catalogs, outcomes")
logger.info("Static directory: %s", local_storage_dir)
logger.info("Allowed CORS origins: %s", _cors_origins)

from .seed import run_seed

@app.on_event("startup")
def startup_populate():
    if os.getenv("ENVIRONMENT") == "test":
        logger.info("ENVIRONMENT=test, skipping seed")
        return
    db = SessionLocal()
    try:
        db.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
        db.commit()
        logger.info("PostGIS extension enabled")
    except Exception as e:
        logger.warning("Could not enable PostGIS: %s", e)
    finally:
        db.close()
    logger.info("Running startup seed...")
    run_seed()
    logger.info("Startup seed complete")


@app.middleware("http")
async def log_requests(request, call_next):
    start = time.time()
    response = await call_next(request)
    duration = time.time() - start
    logger.info(
        "%s %s %s %.0fms",
        request.method, request.url.path, response.status_code, duration * 1000,
    )
    return response


frontend_dist = "web/dist"
if os.path.isdir(frontend_dist):
    app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")
    logger.info("Frontend mounted from %s", frontend_dist)
else:
    @app.get("/")
    def read_root():
        return {
            "name": "RoadWatch Ingestion & Assessment Service API",
            "status": "healthy",
            "docs_url": "/docs"
        }
