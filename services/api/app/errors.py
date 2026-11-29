from typing import Any, Optional
from pydantic import BaseModel, Field
from fastapi import Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
import structlog

logger = structlog.get_logger()


class ErrorResponse(BaseModel):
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
    logger.warning("validation_error", errors=exc.errors(), path=request.url.path)
    # Convert errors to JSON-serializable format
    serializable_errors = []
    for error in exc.errors():
        serializable_error = {}
        for key, value in error.items():
            if isinstance(value, bytes):
                serializable_error[key] = value.decode('utf-8', errors='replace')
            else:
                serializable_error[key] = value
        serializable_errors.append(serializable_error)
    
    return error_response(
        ErrorCode.VALIDATION_ERROR,
        "The request data is invalid.",
        details={"errors": serializable_errors},
        status_code=422,
    )


async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 401:
        return error_response(ErrorCode.UNAUTHORIZED, status_code=401)
    elif exc.status_code == 403:
        return error_response(ErrorCode.FORBIDDEN, status_code=403)
    elif exc.status_code == 404:
        return error_response(ErrorCode.NOT_FOUND, status_code=404)
    elif exc.status_code == 409:
        return error_response(ErrorCode.CONFLICT, status_code=409)
    elif exc.status_code == 429:
        return error_response(ErrorCode.TOO_MANY_REQUESTS, status_code=429)
    return error_response(ErrorCode.INTERNAL_ERROR, str(exc.detail), status_code=exc.status_code)


async def generic_exception_handler(request: Request, exc: Exception):
    logger.exception("unhandled_error", path=request.url.path, error=str(exc))
    return error_response(ErrorCode.INTERNAL_ERROR, status_code=500)