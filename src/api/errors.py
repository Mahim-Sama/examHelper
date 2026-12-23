# src/api/errors.py
"""
One error format for every endpoint:

    {"error": {"code": "COURSE_NOT_FOUND", "message": "...", "details": null}}

The frontend branches on `code` (stable, machine-readable) and may show
`message` to the user. Internal details (stack traces, provider responses)
are logged on the server, never sent to the client.
"""
import logging
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from src.generation.llm import LLMError
from src.services.credits import InsufficientCredits

log = logging.getLogger(__name__)


class APIError(Exception):
    """Raise this from route code to return a specific error to the client."""

    def __init__(self, status_code: int, code: str, message: str, details=None):
        super().__init__(message)
        self.status_code = status_code
        self.code        = code
        self.message     = message
        self.details     = details


def error_response(status_code: int, code: str, message: str, details=None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details}},
    )


def describe_error(exc: Exception) -> tuple[int, dict]:
    """
    Turn any exception into (HTTP status, error body) that is safe to show.
    Used by the handlers below and by streaming replies, where the status code
    has already been sent and errors travel inside the stream.
    """
    if isinstance(exc, APIError):
        found = exc.status_code, exc.code, exc.message, exc.details
    elif isinstance(exc, InsufficientCredits):
        found = (402, "INSUFFICIENT_CREDITS",
                 "You don't have enough credits for this. Buy more or choose a cheaper model.",
                 {"balance": exc.balance, "required": exc.required})
    elif isinstance(exc, LLMError):
        log.error("LLM provider error: %s", exc)
        found = (502, "LLM_ERROR",
                 "The AI model provider failed or is misconfigured. Please try again later.", None)
    else:
        log.error("Unhandled error", exc_info=exc)
        found = 500, "INTERNAL_ERROR", "Something went wrong on the server.", None
    status_code, code, message, details = found
    return status_code, {"error": {"code": code, "message": message, "details": details}}


def _describe(exc: Exception) -> JSONResponse:
    status_code, body = describe_error(exc)
    return JSONResponse(status_code=status_code, content=body)


_HTTP_CODES = {
    400: "BAD_REQUEST", 401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED", 413: "PAYLOAD_TOO_LARGE",
}


def register_error_handlers(app: FastAPI) -> None:

    @app.exception_handler(APIError)
    async def handle_api_error(request: Request, exc: APIError):
        return _describe(exc)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        # Keep only location, message and type: the raw input could be a
        # large upload or contain things we shouldn't echo back.
        details = [{"loc": list(e.get("loc", ())), "msg": e.get("msg"), "type": e.get("type")}
                   for e in exc.errors()]
        return error_response(422, "VALIDATION_ERROR", "The request is invalid. See details.", details)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException):
        # Covers unknown URLs (404) and wrong methods (405) raised by the framework.
        code = _HTTP_CODES.get(exc.status_code, "HTTP_ERROR")
        return error_response(exc.status_code, code, str(exc.detail))

    @app.exception_handler(InsufficientCredits)
    async def handle_no_credit(request: Request, exc: InsufficientCredits):
        return _describe(exc)

    @app.exception_handler(LLMError)
    async def handle_llm_error(request: Request, exc: LLMError):
        return _describe(exc)

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception):
        log.error("Failed: %s %s", request.method, request.url.path)
        return _describe(exc)
