import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger("app.exceptions")


class AppException(Exception):
    """Base exception for application-level errors."""

    def __init__(self, status_code: int, detail: str, error_code: str | None = None) -> None:
        self.status_code = status_code
        self.detail = detail
        self.error_code = error_code

        super().__init__(detail)


def register_exception_handlers(application: FastAPI) -> None:

    @application.exception_handler(AppException)
    async def app_exception_handler(request: Request, exc: AppException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "message": exc.detail,
                    "code": exc.error_code or "APPLICATION_ERROR",
                    "status": exc.status_code,
                },
            },
        )

    @application.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            headers=exc.headers,
            content={
                "error": {
                    "message": str(exc.detail),
                    "code": "HTTP_ERROR",
                    "status": exc.status_code,
                },
            },
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "message": "Request validation failed",
                    "code": "VALIDATION_ERROR",
                    "status": 422,
                    "details": exc.errors(),
                },
            },
        )

    @application.exception_handler(Exception)
    async def general_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled error at %s %s", request.method, request.url.path, exc_info=(type(exc), exc, exc.__traceback__))

        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "message": "Something went wrong.",
                    "code": "INTERNAL_ERROR",
                    "status": 500,
                },
            },
        )
