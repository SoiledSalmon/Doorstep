from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
import os
from fastapi import APIRouter, FastAPI, Request, Response, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
import structlog

from app.config import settings
from app.database import close_db, get_registry_db
from app.errors import (
    error_response,
    validation_exception_handler,
    http_exception_handler,
    generic_exception_handler,
    ErrorCode,
)
from app.middleware import IdempotencyMiddleware, ConcurrencyLimitMiddleware, LoggingMiddleware
from app.security import get_current_account, require_admin
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, text
from app.models import Account, AccountRole, Incident, IncidentStatus, LiveEvent, Structure, StructureStatus

# Configure structlog
structlog.configure(
    processors=[
        structlog.stdlib.filter_by_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        structlog.processors.JSONRenderer(),
    ],
    context_class=dict,
    logger_factory=structlog.stdlib.LoggerFactory(),
    wrapper_class=structlog.stdlib.BoundLogger,
    cache_logger_on_first_use=True,
)

logger = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info("starting_up")

    # B1.2: Startup guard - validate TEST_DISPATCH_NUMBER
    if not settings.validate_test_number():
        if not settings.test_dispatch_number:
            logger.error("startup_failed", reason="TEST_DISPATCH_NUMBER not set")
        else:
            logger.error("startup_failed", reason="Invalid TEST_DISPATCH_NUMBER or unavailable deny-list")
        raise RuntimeError(
            "Server startup refused: TEST_DISPATCH_NUMBER is not set or is an emergency number. "
            "Set a valid test number in .env"
        )

    logger.info("test_number_validated")

    yield

    # Shutdown
    logger.info("shutting_down")
    await close_db()


app = FastAPI(
    title="Doorstep Core API",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS for development
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Middleware order matters - inner to outer
app.add_middleware(LoggingMiddleware)
app.add_middleware(IdempotencyMiddleware)
app.add_middleware(ConcurrencyLimitMiddleware, max_concurrent=settings.max_concurrent_requests)

# Exception handlers
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(Exception, generic_exception_handler)


api_router = APIRouter(prefix="/api/v1")

# B1.7: Health endpoint with per-component status
@app.get("/health", include_in_schema=False)
@api_router.get("/health", tags=["admin"])
async def health_check(db: AsyncSession = Depends(get_registry_db)):
    """Health check with per-component status. API stays up even if DB or vault is down."""
    components = {
        "registryDb": "unknown", "vault": "unknown", "photoStore": "unknown",
        "worker": "unknown", "tunnel": "unknown",
    }
    try:
        await db.execute(select(1))
        components["registryDb"] = "up"
    except Exception as error:
        components["registryDb"] = "down"
        logger.warning("registry_health_check_failed", exception_type=type(error).__name__)

    try:
        import httpx
        async with httpx.AsyncClient(timeout=2.0) as client:
            response = await client.get(f"{settings.vault_base_url}/v1/health")
            components["vault"] = "up" if response.is_success else "down"
    except httpx.HTTPError:
        components["vault"] = "down"

    photo_store = Path("/app/photos")
    components["photoStore"] = "up" if photo_store.is_dir() and os.access(photo_store, os.W_OK) else "down"
    return {
        "status": "degraded" if "down" in components.values() else "ok",
        "components": components,
        "checkedAt": datetime.now(timezone.utc),
    }


# B2.13: GET /config from env
@api_router.get("/config", tags=["auth"])
async def get_client_config():
    """Runtime settings clients cache for offline use."""
    return {
        "testDispatchNumber": settings.test_dispatch_number,
        "maxConcurrentRequests": settings.max_concurrent_requests,
        "codePrefix": "RV",  # From zone config
        "gpsAccuracyThreshold": 20,  # meters
        "gpsAccuracyThresholdM": 20,
        "snapThresholdM": 20,
        "photoMaxBytes": 5 * 1024 * 1024,
        "sosEscalateAfterSeconds": SOS_ESCALATION_SECONDS,
        "lockTtlSeconds": LOCK_TTL_SECONDS,
        "emergencyNumberDenyList": sorted(settings.get_emergency_numbers()),
        "photoMaxSizeBytes": 5 * 1024 * 1024,  # 5MB
        "photoAllowedTypes": ["image/jpeg", "image/png", "image/webp"],
        "syncPullPageSize": 100,
    }


@api_router.get("/public/stats", tags=["public"])
async def get_public_stats(response: Response, db: AsyncSession = Depends(get_registry_db)):
    structures = select(func.count()).select_from(Structure).where(Structure.status != StructureStatus.retired)
    incidents = select(func.count()).select_from(Incident).where(Incident.status.in_((
        IncidentStatus.incoming,
        IncidentStatus.acknowledged,
        IncidentStatus.assigned,
        IncidentStatus.en_route,
    )))
    result = await db.execute(select(structures.scalar_subquery(), incidents.scalar_subquery()))
    structure_count, active_incident_count = result.one()
    response.headers["Cache-Control"] = "no-store"
    return {"structureCount": structure_count, "activeIncidentCount": active_incident_count}


# Auth endpoints
from pydantic import BaseModel


class LoginRequest(BaseModel):
    username: str
    password: str


class SessionResponse(BaseModel):
    accessToken: str
    accessExpiresAt: datetime
    refreshToken: str
    refreshExpiresAt: datetime
    account: dict


class RefreshRequest(BaseModel):
    refreshToken: str


@api_router.post("/auth/login", response_model=SessionResponse, tags=["auth"])
async def login(request: LoginRequest, db: AsyncSession = Depends(get_registry_db)):
    """Staff login (admin, reviewer, dispatcher, mapper)."""
    result = await db.execute(select(Account).where(Account.username == request.username))
    account = result.scalar_one_or_none()

    if not account or not verify_password(request.password, account.password_hash):
        # Throttling would be implemented here (AC-01)
        raise HTTPException(status_code=401, detail="INVALID_CREDENTIALS")

    if account.disabled:
        raise HTTPException(status_code=401, detail="ACCOUNT_DISABLED")

    return issue_session(account, await assigned_zones(db, account.id))


def account_payload(account: Account, zone_ids=()):
    return {
        "id": str(account.id),
        "username": account.username,
        "role": account.role.value,
        "status": "disabled" if account.disabled else "active",
        "zoneIds": [str(zone_id) for zone_id in zone_ids],
        "createdAt": account.created_at,
        "updatedAt": account.updated_at,
    }


def issue_session(account: Account, zone_ids=()) -> SessionResponse:
    claims = {"sub": str(account.id)}
    access = create_access_token({**claims, "role": account.role.value})
    refresh = create_refresh_token(claims)
    return SessionResponse(
        accessToken=access,
        accessExpiresAt=datetime.fromtimestamp(decode_token(access, settings.secret_key)["exp"], timezone.utc),
        refreshToken=refresh,
        refreshExpiresAt=datetime.fromtimestamp(
            decode_token(refresh, settings.refresh_token_secret)["exp"], timezone.utc
        ),
        account=account_payload(account, zone_ids),
    )


@api_router.post("/auth/refresh", response_model=SessionResponse, tags=["auth"])
async def refresh_session(request: RefreshRequest, db: AsyncSession = Depends(get_registry_db)):
    """Exchange a refresh token for a new session."""
    try:
        payload = decode_token(request.refreshToken, settings.refresh_token_secret)
        if payload.get("type") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid token type")
    except HTTPException:
        raise HTTPException(status_code=401, detail="REFRESH_EXPIRED") from None

    account_id = payload.get("sub")
    result = await db.execute(select(Account).where(Account.id == account_id))
    account = result.scalar_one_or_none()

    if not account:
        raise HTTPException(status_code=401, detail="Account not found")

    if account.disabled:
        raise HTTPException(status_code=401, detail="ACCOUNT_DISABLED")

    return issue_session(account, await assigned_zones(db, account.id))


@api_router.post("/auth/logout", status_code=204, tags=["auth"])
async def logout(account: Account = Depends(get_current_account)):
    """Revoke the current refresh token (client-side only for now)."""
    # In a full implementation, we'd maintain a revocation list
    return


@api_router.get("/me", tags=["auth"])
async def get_me(
    account: Account = Depends(get_current_account),
    db: AsyncSession = Depends(get_registry_db),
):
    """Current account (role is read fresh on every request - AC-04)."""
    return account_payload(account, await assigned_zones(db, account.id))


# Import at the end to avoid circular imports
from app.security import hash_password, verify_password, create_access_token, create_refresh_token, decode_token
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

# Mount routers
from app.admin import router as admin_router
from app.accounts import router as accounts_router
from app.zone_scope import assigned_zones
from app.devices import router as devices_router
from app.zones import router as zones_router
from app.bootstrap import router as bootstrap_router
from app.sync import router as sync_router
from app.photos import router as photos_router
from app.registry import router as registry_router
from app.review import router as review_router
from app.graph import router as graph_router
from app.traces import router as traces_router
from app.routing import router as routing_router
from app.walk_route import router as walk_route_router
from app.tasks import router as tasks_router
from app.grievances import router as grievances_router
from app.dispatch import router as dispatch_router
from app.location_share import router as location_share_router
from app.service_records import router as service_records_router
from app.registry_admin import router as registry_admin_router
from app.registry_lifecycle import router as registry_lifecycle_router
from app.registry_edits import router as registry_edits_router
from app.registry_query import router as registry_query_router
from app.incidents import LOCK_TTL_SECONDS, SOS_ESCALATION_SECONDS, router as incidents_router
from app.residents import router as residents_router
from app.consent import router as consent_router
from app.live import router as live_router
from app.imagery import router as imagery_router

api_router.include_router(admin_router)
api_router.include_router(accounts_router)
api_router.include_router(devices_router)
api_router.include_router(zones_router)
api_router.include_router(bootstrap_router)
api_router.include_router(sync_router)
api_router.include_router(photos_router)
api_router.include_router(registry_router)
api_router.include_router(registry_query_router)
api_router.include_router(registry_edits_router)
api_router.include_router(registry_lifecycle_router)
api_router.include_router(registry_admin_router)
api_router.include_router(service_records_router)
api_router.include_router(review_router)
api_router.include_router(graph_router)
api_router.include_router(traces_router)
api_router.include_router(routing_router)
api_router.include_router(walk_route_router)
api_router.include_router(tasks_router)
api_router.include_router(grievances_router)
api_router.include_router(dispatch_router)
api_router.include_router(location_share_router)
api_router.include_router(incidents_router)
api_router.include_router(residents_router)
api_router.include_router(consent_router)
api_router.include_router(live_router)
api_router.include_router(imagery_router)


app.include_router(api_router)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.app_host, port=settings.app_port)
