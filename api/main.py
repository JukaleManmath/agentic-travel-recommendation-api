from __future__ import annotations

import time

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from api.config import Settings, get_member_client, get_partner_client, settings
from api.exceptions import MemberNotFoundError, PartnerNotFoundError, ServiceUnavailableError
from api.models import MemberProfile, PartnerConfig, RecommendationResponse
from api.services.member_service import MemberServiceClient
from api.services.partner_service import PartnerServiceClient
from api.services.recommendation_engine import RecommendationEngine
from api.utils.logger import configure_root_logger, get_logger

configure_root_logger(settings.log_level)
logger = get_logger(__name__)

app = FastAPI(
    title="Agentic Travel Recommendations API",
    description="MCP-enabled service powering arrivia's AI Concierge feature.",
    version="1.0.0",
)


# ---------------------------------------------------------------------------
# Dependency — one engine instance per request, injected by FastAPI
# ---------------------------------------------------------------------------

def get_engine(
    member_client: MemberServiceClient = Depends(get_member_client),
    partner_client: PartnerServiceClient = Depends(get_partner_client),
) -> RecommendationEngine:
    return RecommendationEngine(
        member_client=member_client,
        partner_client=partner_client,
        data_dir=settings.data_dir,
        timeout_seconds=settings.upstream_timeout_seconds,
    )


# ---------------------------------------------------------------------------
# Exception handlers — convert domain exceptions to structured JSON responses
# ---------------------------------------------------------------------------

@app.exception_handler(MemberNotFoundError)
async def member_not_found_handler(request: Request, exc: MemberNotFoundError) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={"error": "member_not_found", "member_id": exc.member_id},
    )


@app.exception_handler(PartnerNotFoundError)
async def partner_not_found_handler(request: Request, exc: PartnerNotFoundError) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={"error": "partner_not_found", "partner_id": exc.partner_id},
    )


@app.exception_handler(ServiceUnavailableError)
async def service_unavailable_handler(request: Request, exc: ServiceUnavailableError) -> JSONResponse:
    error_code = "upstream_timeout" if exc.reason == "timeout" else "upstream_unavailable"
    return JSONResponse(
        status_code=503,
        content={"error": error_code, "service": exc.service, "message": exc.reason},
    )


# ---------------------------------------------------------------------------
# Request logging middleware
# ---------------------------------------------------------------------------

@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.monotonic()
    response = await call_next(request)
    duration_ms = round((time.monotonic() - start) * 1000)
    logger.info(
        "request",
        extra={
            "endpoint": request.url.path,
            "method": request.method,
            "status_code": response.status_code,
            "duration_ms": duration_ms,
        },
    )
    return response


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@app.get("/members/{member_id}", response_model=MemberProfile)
async def get_member(
    member_id: str,
    partner_id: str = Query(..., description="Partner ID for context"),
    engine: RecommendationEngine = Depends(get_engine),
) -> MemberProfile:
    logger.info("get_member", extra={"member_id": member_id, "partner_id": partner_id})
    return await engine.get_member(member_id)


@app.get("/recommendations", response_model=RecommendationResponse)
async def get_recommendations(
    member_id: str = Query(..., description="Member ID"),
    partner_id: str = Query(..., description="Partner ID"),
    engine: RecommendationEngine = Depends(get_engine),
) -> RecommendationResponse:
    logger.info("get_recommendations", extra={"member_id": member_id, "partner_id": partner_id})
    return await engine.get_recommendations(member_id, partner_id)


@app.get("/debug/partner-config", response_model=PartnerConfig)
async def debug_partner_config(
    partner_id: str = Query(...),
    partner_client: PartnerServiceClient = Depends(get_partner_client),
) -> PartnerConfig:
    if settings.app_env == "production":
        raise HTTPException(status_code=404, detail="Not found")
    return await partner_client.get_partner_config(partner_id)
