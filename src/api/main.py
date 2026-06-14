import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST

from src.observability.logging import configure_logging
from src.api.routes.auth import router as auth_router
from src.api.middleware.rate_limiter import RateLimitMiddleware
from src.api.routes.query import router as query_router
from src.api.routes.documents import router as documents_router
from src.api.routes.pipeline import router as pipeline_router
from src.api.routes.meetings import router as meetings_router
from src.api.routes.compliance import router as compliance_router
from src.api.routes.evals import router as evals_router
from src.api.routes.models import router as models_router
from src.api.routes.metrics import router as metrics_router

configure_logging()   # emit JSON logs from startup

# ALLOWED_ORIGINS accepts a comma-separated list of origins.
# In production set this to the exact frontend URL, e.g.:
#   ALLOWED_ORIGINS=https://ai.example.com
# In development the default permits localhost on the known frontend ports.
_raw_origins = os.getenv(
    "ALLOWED_ORIGINS",
    "http://localhost:3010,http://localhost:3011,http://localhost:5173",
)
_allowed_origins = [o.strip() for o in _raw_origins.split(",") if o.strip()]

app = FastAPI(
    title="Enterprise AI Platform",
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

# Rate limiter must be added first so it fires before any route handler.
app.add_middleware(RateLimitMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-Forwarded-For"],
)

app.include_router(auth_router)
app.include_router(query_router)
app.include_router(documents_router)
app.include_router(pipeline_router)
app.include_router(meetings_router)
app.include_router(compliance_router)
app.include_router(evals_router)
app.include_router(models_router)
app.include_router(metrics_router)


@app.get("/health", include_in_schema=False)
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
