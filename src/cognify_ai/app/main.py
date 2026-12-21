from fastapi import FastAPI

from .config import get_settings
from .api.router import api_router
from .middleware import RequestLoggingMiddleware
from .exceptions import register_exception_handlers
from .core.request_logging import setup_logging


def create_app() -> FastAPI:
    settings = get_settings()

    setup_logging()

    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
        docs_url="/docs" if settings.debug else None,
        redoc_url="/redoc" if settings.debug else None,
    )

    application.add_middleware(RequestLoggingMiddleware)

    application.include_router(
        api_router,
        prefix="/api",
    )

    register_exception_handlers(application)

    return application


app = create_app()
