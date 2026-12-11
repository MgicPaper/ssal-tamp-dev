"""Uniform error responses: {"error": {"code": str, "message": str}} (ARCHITECTURE.md 3-1)."""

import logging
from enum import StrEnum
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class ErrorCode(StrEnum):
    UNAUTHORIZED = "UNAUTHORIZED"
    STORE_KEY_INVALID = "STORE_KEY_INVALID"
    TOKEN_INVALID = "TOKEN_INVALID"  # noqa: S105 (error code, not a secret)
    TOKEN_EXPIRED = "TOKEN_EXPIRED"  # noqa: S105 (error code, not a secret)
    TOKEN_USED = "TOKEN_USED"  # noqa: S105 (error code, not a secret)
    COOLDOWN = "COOLDOWN"
    RATE_LIMITED = "RATE_LIMITED"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    CSRF_REJECTED = "CSRF_REJECTED"
    MANUAL_DISABLED = "MANUAL_DISABLED"
    USER_NOT_FOUND = "USER_NOT_FOUND"
    # Not in the contract table; used for framework-level errors.
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    HTTP_ERROR = "HTTP_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class AppError(Exception):
    def __init__(
        self,
        code: str,
        http_status: int,
        message: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.message = message
        self.headers = headers

    # Convenience constructors for the contract codes.
    @classmethod
    def unauthorized(cls, message: str = "Login required") -> AppError:
        return cls(ErrorCode.UNAUTHORIZED, 401, message)

    @classmethod
    def store_key_invalid(cls, message: str = "Store key missing, invalid or revoked") -> AppError:
        return cls(ErrorCode.STORE_KEY_INVALID, 401, message)

    @classmethod
    def token_invalid(cls, message: str = "Token does not exist") -> AppError:
        return cls(ErrorCode.TOKEN_INVALID, 404, message)

    @classmethod
    def token_expired(cls, message: str = "Token has expired") -> AppError:
        return cls(ErrorCode.TOKEN_EXPIRED, 410, message)

    @classmethod
    def token_used(cls, message: str = "Token has already been used") -> AppError:
        return cls(ErrorCode.TOKEN_USED, 409, message)

    @classmethod
    def cooldown(cls, message: str = "Please wait before stamping again") -> AppError:
        return cls(ErrorCode.COOLDOWN, 429, message)

    @classmethod
    def csrf_rejected(cls, message: str = "Cross-site request rejected") -> AppError:
        return cls(ErrorCode.CSRF_REJECTED, 403, message)

    @classmethod
    def manual_disabled(cls, message: str = "The owner turned off manual issuance") -> AppError:
        return cls(ErrorCode.MANUAL_DISABLED, 403, message)

    @classmethod
    def user_not_found(cls, message: str = "No active user with this id") -> AppError:
        return cls(ErrorCode.USER_NOT_FOUND, 404, message)

    @classmethod
    def rate_limited(cls, message: str = "Too many requests") -> AppError:
        return cls(ErrorCode.RATE_LIMITED, 429, message)


def error_response(
    code: str, http_status: int, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=http_status,
        content={"error": {"code": code, "message": message}},
        headers=headers,
    )


async def _app_error_handler(_: Request, exc: AppError) -> JSONResponse:
    return error_response(exc.code, exc.http_status, exc.message, exc.headers)


async def _validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Only report field locations; never echo submitted values (may contain tokens).
    locs = [".".join(str(p) for p in err.get("loc", ())) for err in exc.errors()]
    message = "Invalid request"
    if locs:
        message += ": " + ", ".join(sorted(set(locs)))
    return error_response(ErrorCode.VALIDATION_ERROR, 422, message)


_HTTP_CODES = {404: ErrorCode.NOT_FOUND, 405: ErrorCode.METHOD_NOT_ALLOWED}


async def _http_exception_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = _HTTP_CODES.get(exc.status_code, ErrorCode.HTTP_ERROR)
    try:
        message = HTTPStatus(exc.status_code).phrase
    except ValueError:
        message = "Error"
    return error_response(code, exc.status_code, message, getattr(exc, "headers", None))


async def _unhandled_error_handler(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error", exc_info=exc)
    return error_response(ErrorCode.INTERNAL_ERROR, 500, "Internal server error")


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(Exception, _unhandled_error_handler)
