from fastapi import FastAPI, APIRouter
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import logging
import time
import os
from datetime import datetime

from .config import settings
from .routers import app_settings, assistant, auth, staff, editions, records, public, insights, upload, capture, stats, notify, messages
from .database import engine
from sqlalchemy import text

logger = logging.getLogger("ymr")

# Interactive API docs only outside production
app = FastAPI(
    title="YMR Counselling API",
    version="3.0.0",
    redirect_slashes=False,
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None,
    openapi_url=None if settings.is_production else "/openapi.json",
)

# Only the portal's own sites may call the API from a browser.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_origin_regex=settings.CORS_ORIGIN_REGEX or None,
    allow_credentials=False,  # bearer tokens, no cookies
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

api_router = APIRouter(prefix="/api")

api_router.include_router(auth.router)
api_router.include_router(staff.router)
api_router.include_router(editions.router)
api_router.include_router(public.router)
api_router.include_router(insights.router)
api_router.include_router(upload.router)
api_router.include_router(capture.router)
api_router.include_router(app_settings.router)
api_router.include_router(stats.router)
api_router.include_router(notify.router)
api_router.include_router(messages.router)
api_router.include_router(assistant.router)
# Last: records has a catch-all /{kind}/{id}/notes route
api_router.include_router(records.router)
# Removed in 3.0: users (open registration), counsellors (public password setup),
# the old converts/counsellee routers (replaced by records),
# notifications and templates (any signed-in user could send). Notifications
# return in a later phase behind the super-admin permission.

app.include_router(api_router)

@app.get("/")
def read_root():
    return {"service": "ymr-counselling-api", "status": "ok"}


# Health Check Endpoints for Kubernetes
@app.get("/health")
def health_check():
    """
    Basic health check endpoint for Kubernetes liveness and readiness probes.
    Returns 200 OK if the application is running.
    """
    return {
        "status": "healthy",
        "timestamp": datetime.utcnow().isoformat(),
        "service": "ai-data-capture-portal",
        "version": "3.0.0"
    }


@app.get("/health/live")
def liveness_check():
    """
    Kubernetes liveness probe endpoint.
    Returns 200 if the application process is alive.
    """
    return {
        "status": "alive",
        "timestamp": datetime.utcnow().isoformat(),
        "uptime_seconds": time.time() - start_time
    }


@app.get("/health/ready")
def readiness_check():
    """
    Kubernetes readiness probe endpoint.
    Returns 200 if the application is ready to serve traffic.
    Checks database connectivity and other dependencies.
    """
    checks = {
        "application": "ok",
        "database": "unknown",
        "dependencies": "ok"
    }
    
    try:
        # Test database connectivity
        with engine.connect() as connection:
            # Execute a simple query to test database connectivity
            result = connection.execute(text("SELECT 1"))
            result.fetchone()
            checks["database"] = "ok"
        
        # All checks passed
        health_status = {
            "status": "ready",
            "timestamp": datetime.utcnow().isoformat(),
            "checks": checks
        }
        
        return health_status
        
    except Exception as e:
        # Database or other dependency failed
        logger.warning("readiness check failed: %s", e)
        checks["database"] = "failed"
        
        # Return 503 Service Unavailable if not ready
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "timestamp": datetime.utcnow().isoformat(),
                "checks": checks,
            }
        )


@app.get("/health/startup")
def startup_check():
    """
    Kubernetes startup probe endpoint.
    Returns 200 when the application has completed startup.
    """
    return {
        "status": "started",
        "timestamp": datetime.utcnow().isoformat(),
        "startup_time": datetime.fromtimestamp(start_time).isoformat()
    }


@app.get("/health/status")
def detailed_health_status():
    """
    Comprehensive health status endpoint.
    Returns detailed information about application health and dependencies.
    """
    uptime = time.time() - start_time
    
    # Database check
    db_status = "unknown"
    db_error = None
    try:
        with engine.connect() as connection:
            result = connection.execute(text("SELECT version()"))
            db_version = result.fetchone()[0]
            db_status = "connected"
    except Exception as e:
        db_status = "failed"
        db_error = "unavailable"
        logger.warning("status check failed: %s", e)
        db_version = None
    
    return {
        "service": "ai-data-capture-portal",
        "version": "3.0.0",
        "status": "healthy" if db_status == "connected" else "degraded",
        "timestamp": datetime.utcnow().isoformat(),
        "uptime": {
            "seconds": uptime,
            "human_readable": f"{int(uptime // 3600)}h {int((uptime % 3600) // 60)}m {int(uptime % 60)}s"
        },
        "startup_time": datetime.fromtimestamp(start_time).isoformat(),
        "environment": settings.ENVIRONMENT,
        "dependencies": {
            "database": {
                "status": db_status,
                "version": db_version,
                "error": db_error
            }
        },
        "endpoints": {
            "health": "/health",
            "liveness": "/health/live",
            "readiness": "/health/ready",
            "startup": "/health/startup",
            "detailed": "/health/status"
        }
    }


# Store application start time
start_time = time.time()