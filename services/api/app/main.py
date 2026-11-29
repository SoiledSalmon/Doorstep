from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
import structlog

from app.config import settings
from app.database import init_db, close_db, get_registry_db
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
from app.models import Account, AccountRole, LiveEvent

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
        emergency_numbers = settings.get_emergency_numbers()
        if not settings.test_dispatch_number:
            logger.error("startup_failed", reason="TEST_DISPATCH_NUMBER not set")
        else:
            logger.error("startup_failed", reason="TEST_DISPATCH_NUMBER is an emergency number", number=settings.test_dispatch_number)
        raise RuntimeError(
            "Server startup refused: TEST_DISPATCH_NUMBER is not set or is an emergency number. "
            "Set a valid test number in .env"
        )

    logger.info("test_number_validated", number=settings.test_dispatch_number)

    # Initialize database
    await init_db()
    logger.info("database_initialized")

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


# B1.7: Health endpoint with per-component status
@app.get("/health", tags=["admin"])
async def health_check(db: AsyncSession = Depends(get_registry_db)):
    """Health check with per-component status. API stays up even if DB or vault is down."""
    health = {
        "status": "healthy",
        "components": {
            "api": "healthy",
            "registry_db": "unknown",
            "vault": "unknown",
        },
    }

    # Check registry DB
    try:
        await db.execute(select(1))
        health["components"]["registry_db"] = "healthy"
    except Exception as e:
        logger.warning("health_check_registry_db_failed", error=str(e))
        health["components"]["registry_db"] = "unhealthy"
        health["status"] = "degraded"

    # Check vault service
    try:
        import httpx
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{settings.vault_base_url}/health")
            if resp.status_code == 200:
                health["components"]["vault"] = "healthy"
            else:
                health["components"]["vault"] = "unhealthy"
                health["status"] = "degraded"
    except Exception as e:
        logger.warning("health_check_vault_failed", error=str(e))
        health["components"]["vault"] = "unhealthy"
        health["status"] = "degraded"

    status_code = 200 if health["status"] == "healthy" else 503
    return JSONResponse(content=health, status_code=status_code)


# B2.13: GET /config from env
@app.get("/config", tags=["auth"])
async def get_client_config():
    """Runtime settings clients cache for offline use."""
    return {
        "testDispatchNumber": settings.test_dispatch_number,
        "maxConcurrentRequests": settings.max_concurrent_requests,
        "codePrefix": "RV",  # From zone config
        "gpsAccuracyThreshold": 20,  # meters
        "photoMaxSizeBytes": 5 * 1024 * 1024,  # 5MB
        "photoAllowedTypes": ["image/jpeg", "image/png", "image/webp"],
        "syncPullPageSize": 100,
    }


# Auth endpoints
from pydantic import BaseModel, EmailStr


class LoginRequest(BaseModel):
    username: str
    password: str


class SessionResponse(BaseModel):
    accessToken: str
    refreshToken: str
    account: dict


class RefreshRequest(BaseModel):
    refreshToken: str


@app.post("/auth/login", response_model=SessionResponse, tags=["auth"])
async def login(request: LoginRequest, db: AsyncSession = Depends(get_registry_db)):
    """Staff login (admin, reviewer, dispatcher, mapper)."""
    result = await db.execute(select(Account).where(Account.username == request.username))
    account = result.scalar_one_or_none()

    if not account or not verify_password(request.password, account.password_hash):
        # Throttling would be implemented here (AC-01)
        raise HTTPException(status_code=401, detail="Invalid credentials")

    if account.disabled:
        raise HTTPException(status_code=401, detail="ACCOUNT_DISABLED")

    access_token = create_access_token({"sub": str(account.id), "role": account.role.value})
    refresh_token = create_refresh_token({"sub": str(account.id)})

    return SessionResponse(
        accessToken=access_token,
        refreshToken=refresh_token,
        account={"id": str(account.id), "username": account.username, "role": account.role.value},
    )


@app.post("/auth/refresh", response_model=SessionResponse, tags=["auth"])
async def refresh_session(request: RefreshRequest, db: AsyncSession = Depends(get_registry_db)):
    """Exchange a refresh token for a new session."""
    try:
        payload = decode_token(request.refreshToken, settings.refresh_token_secret)
        if payload.get("type") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid token type")
    except JWTError:
        raise HTTPException(status_code=401, detail="REFRESH_EXPIRED")

    account_id = payload.get("sub")
    result = await db.execute(select(Account).where(Account.id == account_id))
    account = result.scalar_one_or_none()

    if not account:
        raise HTTPException(status_code=401, detail="Account not found")

    if account.disabled:
        raise HTTPException(status_code=401, detail="ACCOUNT_DISABLED")

    access_token = create_access_token({"sub": str(account.id), "role": account.role.value})
    refresh_token = create_refresh_token({"sub": str(account.id)})

    return SessionResponse(
        accessToken=access_token,
        refreshToken=refresh_token,
        account={"id": str(account.id), "username": account.username, "role": account.role.value},
    )


@app.post("/auth/logout", status_code=204, tags=["auth"])
async def logout(account: Account = Depends(get_current_account)):
    """Revoke the current refresh token (client-side only for now)."""
    # In a full implementation, we'd maintain a revocation list
    return


@app.get("/me", tags=["auth"])
async def get_me(account: Account = Depends(get_current_account)):
    """Current account (role is read fresh on every request - AC-04)."""
    return {
        "id": str(account.id),
        "username": account.username,
        "role": account.role.value,
        "disabled": account.disabled,
    }


# Import at the end to avoid circular imports
from app.security import hash_password, verify_password, create_access_token, create_refresh_token, decode_token
from jose import JWTError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

# Mount routers
from app.admin import router as admin_router
from app.devices import router as devices_router
from app.zones import router as zones_router
from app.sync import router as sync_router
from app.photos import router as photos_router
from app.registry import router as registry_router
from app.review import router as review_router
from app.graph import router as graph_router
from app.routing import router as routing_router
from app.tasks import router as tasks_router
from app.grievances import router as grievances_router
from app.incidents import router as incidents_router
from app.consent import router as consent_router
from app.public import router as public_router
from app.live import router as live_router
from app.imagery import router as imagery_router

app.include_router(admin_router)
app.include_router(devices_router)
app.include_router(zones_router)
app.include_router(sync_router)
app.include_router(photos_router)
app.include_router(registry_router)
app.include_router(review_router)
app.include_router(graph_router)
app.include_router(routing_router)
app.include_router(tasks_router)
app.include_router(grievances_router)
app.include_router(incidents_router)
app.include_router(consent_router)
app.include_router(public_router)
app.include_router(live_router)
app.include_router(imagery_router)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.app_host, port=settings.app_port)