import hashlib
import json
import time
from typing import Callable
from fastapi import Request, Response, HTTPException, status
from starlette.middleware.base import BaseHTTPMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.database import RegistrySessionLocal
from app.models import IdempotencyKey
from app.errors import error_response, ErrorCode
import structlog

logger = structlog.get_logger()


class IdempotencyMiddleware(BaseHTTPMiddleware):
    """Middleware for handling Idempotency-Key header on state-changing POST requests."""

    IDEMPOTENT_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Skip for non-state-changing methods
        if request.method not in self.IDEMPOTENT_METHODS:
            return await call_next(request)

        # Skip for certain paths that don't need idempotency
        if request.url.path in [
            "/auth/login", "/auth/refresh", "/auth/logout", "/health", "/config",
            "/sync/push", "/sync/pull",
        ]:
            return await call_next(request)

        idempotency_key = request.headers.get("Idempotency-Key")
        if not idempotency_key:
            # For sync push, clientOpId provides idempotency instead
            if request.url.path == "/sync/push":
                return await call_next(request)
            return error_response(
                ErrorCode.VALIDATION_ERROR,
                "Idempotency-Key header is required for this request.",
                status_code=422,
            )

        # Compute request hash
        body = await request.body()
        request_hash = hashlib.sha256(body).hexdigest()[:64]

        async with RegistrySessionLocal() as db:
            # Check if key exists
            result = await db.execute(
                select(IdempotencyKey).where(IdempotencyKey.key == idempotency_key)
            )
            existing = result.scalar_one_or_none()

            if existing:
                if existing.in_flight:
                    # Another request with same key is still processing
                    return error_response(
                        ErrorCode.IDEMPOTENCY_IN_FLIGHT,
                        "A request with this key is already being processed. Please retry shortly.",
                        status_code=409,
                    )

                if existing.request_hash != request_hash:
                    # Same key, different request body
                    return error_response(
                        ErrorCode.IDEMPOTENCY_KEY_REUSED,
                        "Idempotency key reused with different request body.",
                        details={"original_hash": existing.request_hash[:16], "new_hash": request_hash[:16]},
                        status_code=422,
                    )

                # Replay: return original response
                logger.info("idempotency_replay", key=idempotency_key[:16])
                if existing.response_status is None:
                    # Previous request failed, process normally
                    pass
                else:
                    return Response(
                        content=json.dumps(existing.response_body),
                        status_code=existing.response_status,
                        media_type="application/json",
                        headers={"Idempotent-Replayed": "true"},
                    )

            # Create new idempotency key record (in-flight)
            new_key = IdempotencyKey(
                key=idempotency_key,
                request_hash=request_hash,
                in_flight=True,
            )
            db.add(new_key)
            await db.commit()
            await db.refresh(new_key)

        try:
            # Process the request
            response = await call_next(request)

            # Capture response body
            response_body = b""
            async for chunk in response.body_iterator:
                response_body += chunk

            # Store response for future replays
            async with RegistrySessionLocal() as db:
                result = await db.execute(
                    select(IdempotencyKey).where(IdempotencyKey.key == idempotency_key)
                )
                key_record = result.scalar_one_or_none()
                if key_record:
                    key_record.in_flight = False
                    key_record.response_status = response.status_code
                    key_record.response_body = json.loads(response_body.decode()) if response_body else None
                    key_record.completed_at = func.now()
                    await db.commit()

            # Return response with replay header if it was a replay
            return Response(
                content=response_body,
                status_code=response.status_code,
                headers=dict(response.headers),
                media_type=response.media_type,
            )

        except Exception as e:
            # Mark as failed on exception
            async with RegistrySessionLocal() as db:
                result = await db.execute(
                    select(IdempotencyKey).where(IdempotencyKey.key == idempotency_key)
                )
                key_record = result.scalar_one_or_none()
                if key_record:
                    key_record.in_flight = False
                    await db.commit()
            raise


class ConcurrencyLimitMiddleware(BaseHTTPMiddleware):
    """Middleware to limit concurrent requests (RT-03)."""

    def __init__(self, app, max_concurrent: int = 200):
        super().__init__(app)
        self.max_concurrent = max_concurrent
        self.current = 0

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Skip health checks
        if request.url.path == "/health":
            return await call_next(request)

        if self.current >= self.max_concurrent:
            logger.warning("concurrency_limit_reached", current=self.current, max=self.max_concurrent)
            retry_after = 5
            return error_response(
                ErrorCode.SERVER_BUSY,
                "Server is busy. Please retry shortly.",
                status_code=503,
            )

        self.current += 1
        try:
            return await call_next(request)
        finally:
            self.current -= 1


class LoggingMiddleware(BaseHTTPMiddleware):
    """Structured logging middleware (B2.2 - log scrubber)."""

    SENSITIVE_PATHS = {
        "/consents",
        "/units/",
        "/occupants",
    }

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        start_time = time.time()

        # Determine if this is a sensitive route
        is_sensitive = any(request.url.path.startswith(p) for p in self.SENSITIVE_PATHS)

        # Log request (without body for sensitive routes)
        log_data = {
            "method": request.method,
            "path": request.url.path,
            "query": str(request.query_params),
            "client_ip": request.client.host if request.client else None,
        }

        if not is_sensitive:
            body = await request.body()
            if body:
                try:
                    log_data["body"] = json.loads(body.decode())
                except Exception:
                    log_data["body"] = "<binary>"

        logger.info("request_started", **log_data)

        try:
            response = await call_next(request)
            duration_ms = (time.time() - start_time) * 1000

            logger.info(
                "request_completed",
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                duration_ms=round(duration_ms, 2),
            )
            return response

        except Exception as e:
            duration_ms = (time.time() - start_time) * 1000
            logger.error(
                "request_failed",
                method=request.method,
                path=request.url.path,
                error=str(e),
                duration_ms=round(duration_ms, 2),
            )
            raise