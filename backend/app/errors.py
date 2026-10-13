from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        errors = exc.errors()
        fields = {str(part) for error in errors for part in error.get("loc", ())}
        if {"model_mode", "model_modes"} & fields:
            code = "unsupported_model_mode"
            message = "Unsupported model mode"
        else:
            code = "validation_error"
            message = "Request validation failed"
        details = {
            "errors": [
                {
                    "location": [str(part) for part in error.get("loc", ())],
                    "message": error.get("msg", "Invalid value"),
                    "type": error.get("type", "validation_error"),
                }
                for error in errors
            ]
        }
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": code,
                    "message": message,
                    "retryable": False,
                    "details": details,
                }
            },
        )

    @app.exception_handler(HTTPException)
    async def handle_http_error(request: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict) and "code" in exc.detail:
            code = str(exc.detail["code"])
            message = str(exc.detail.get("message", code))
            retryable = bool(exc.detail.get("retryable", False))
            details = exc.detail.get("details", {})
        elif exc.status_code == 404 and request.url.path.startswith("/api/"):
            code = "route_not_found"
            message = "API route not found"
            retryable = False
            details = {}
        else:
            code = "http_error"
            message = str(exc.detail)
            retryable = False
            details = {}

        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": code,
                    "message": message,
                    "retryable": retryable,
                    "details": details,
                }
            },
        )
