from uuid import uuid4
from typing import Any, Optional
from pydantic import BaseModel, Field
from fastapi import Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
import structlog

logger = structlog.get_logger()


class ErrorResponse(BaseModel):
    requestId: str = Field(default_factory=lambda: str(uuid4()))
    code: str = Field(..., description="Machine-readable error code (UPPER_SNAKE)")
    message: str = Field(..., description="Human-readable message safe for display")
    details: Optional[dict[str, Any]] = Field(default=None, description="Optional structured details")


class Error(BaseModel):
    error: ErrorResponse


# Standard error codes from the OpenAPI spec
class ErrorCode:
    # Auth
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    ACCOUNT_DISABLED = "ACCOUNT_DISABLED"
    REFRESH_EXPIRED = "REFRESH_EXPIRED"
    TOO_MANY_REQUESTS = "TOO_MANY_REQUESTS"

    # Validation
    VALIDATION_ERROR = "VALIDATION_ERROR"
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
    IDEMPOTENCY_IN_FLIGHT = "IDEMPOTENCY_IN_FLIGHT"

    # Device
    DEVICE_REVOKED = "DEVICE_REVOKED"

    # Routing/Graph
    OUTSIDE_NETWORK = "OUTSIDE_NETWORK"
    NO_ROUTE = "NO_ROUTE"
    NO_GRAPH_PUBLISHED = "NO_GRAPH_PUBLISHED"
    ORIGIN_INVALID = "ORIGIN_INVALID"

    # Codes
    CODE_FORMAT_INVALID = "CODE_FORMAT_INVALID"
    CODE_CHECKSUM_INVALID = "CODE_CHECKSUM_INVALID"

    # Sync
    SERVER_BUSY = "SERVER_BUSY"

    # Generic
    INTERNAL_ERROR = "INTERNAL_ERROR"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"


ERROR_MESSAGES = {
    "ZONE_NOT_ASSIGNED": "This mapper is not assigned to this zone.",
    "UNAUTHENTICATED": "Please sign in to continue.",
    "FORBIDDEN_ROLE": "Your role does not allow this action.",
    "INVALID_CREDENTIALS": "Check your username and password.",
    "RATE_LIMITED": "Too many attempts. Wait before trying again.",
    "DEVICE_OWNED_BY_OTHER": "Use the device registered to your account.",
    "CURSOR_INVALID": "The cursor is invalid. Refresh and retry.",
    ErrorCode.UNAUTHORIZED: "Please log in to continue.",
    ErrorCode.FORBIDDEN: "You don't have permission to perform this action.",
    ErrorCode.ACCOUNT_DISABLED: "This account has been disabled. Contact an administrator.",
    ErrorCode.REFRESH_EXPIRED: "Your session has expired. Please log in again.",
    ErrorCode.TOO_MANY_REQUESTS: "Too many attempts. Please wait before trying again.",
    ErrorCode.VALIDATION_ERROR: "The request data is invalid.",
    ErrorCode.IDEMPOTENCY_KEY_REUSED: "This request was already processed with different data.",
    ErrorCode.IDEMPOTENCY_IN_FLIGHT: "A request with this key is already being processed. Please retry shortly.",
    ErrorCode.DEVICE_REVOKED: "This device has been revoked. Contact an administrator.",
    ErrorCode.OUTSIDE_NETWORK: "The target is outside the walkable network.",
    ErrorCode.NO_ROUTE: "No walkable route exists to the target.",
    ErrorCode.NO_GRAPH_PUBLISHED: "No path graph has been published yet.",
    ErrorCode.ORIGIN_INVALID: "Invalid or missing origin access point.",
    ErrorCode.CODE_FORMAT_INVALID: "Invalid code format. Check the code and try again.",
    ErrorCode.CODE_CHECKSUM_INVALID: "The code's check character is invalid. Ask the caller to repeat it.",
    ErrorCode.SERVER_BUSY: "The server is busy. Please retry in a few seconds.",
    ErrorCode.INTERNAL_ERROR: "An unexpected error occurred.",
    ErrorCode.NOT_FOUND: "The requested resource was not found.",
    ErrorCode.CONFLICT: "The request conflicts with the current state.",
}


def error_response(code: str, message: Optional[str] = None, details: Optional[dict] = None, status_code: int = 400) -> JSONResponse:
    """Create a standardized error response."""
    return JSONResponse(
        status_code=status_code,
        content=Error(error=ErrorResponse(
            code=code,
            message=message or ERROR_MESSAGES.get(code, "An error occurred"),
            details=details,
        )).model_dump(),
    )


async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return error_response(
        ErrorCode.VALIDATION_ERROR,
        "The request data is invalid.",
        status_code=422,
    )


async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    defaults = {
        401: "UNAUTHENTICATED",
        403: "FORBIDDEN_ROLE",
        404: ErrorCode.NOT_FOUND,
        409: ErrorCode.CONFLICT,
        422: ErrorCode.VALIDATION_ERROR,
        429: "RATE_LIMITED",
    }
    code = defaults.get(exc.status_code, ErrorCode.INTERNAL_ERROR)
    if isinstance(exc.detail, str) and exc.detail in ERROR_MESSAGES:
        code = exc.detail
    response = error_response(code, status_code=exc.status_code)
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def generic_exception_handler(request: Request, exc: Exception):
    logger.error("unhandled_error", exception_type=type(exc).__name__)
    return error_response(ErrorCode.INTERNAL_ERROR, status_code=500)
