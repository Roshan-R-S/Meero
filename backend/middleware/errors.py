"""Private-by-default FastAPI exception handling."""

from __future__ import annotations

import logging
import uuid

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

import config

logger = logging.getLogger(__name__)


def request_error_id(request) -> str:
    error_id = getattr(request.state, "error_id", None)
    if error_id is None:
        error_id = uuid.uuid4().hex
        request.state.error_id = error_id
    return error_id


async def http_exception_handler(request, exc: HTTPException):
    error_id = request_error_id(request)
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "error_id": error_id},
        headers={**(exc.headers or {}), "X-Request-ID": error_id},
    )


async def validation_exception_handler(request, exc: RequestValidationError):
    error_id = request_error_id(request)
    errors = [
        {key: value for key, value in error.items() if key in {"type", "loc", "msg"}}
        for error in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={"detail": errors, "error_id": error_id},
        headers={"X-Request-ID": error_id},
    )


async def global_exception_handler(request, exc):
    error_id = request_error_id(request)
    logger.exception(
        "Unhandled exception during request: method=%s path=%s error_id=%s",
        request.method,
        request.url.path,
        error_id,
    )
    content = {"error": "Internal server error", "error_id": error_id}
    if getattr(config, "DEBUG_ERRORS", False):
        content["detail"] = str(exc)
    return JSONResponse(
        status_code=500,
        content=content,
        headers={"X-Request-ID": error_id},
    )
