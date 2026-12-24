from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from .config import get_settings
from .api.router import api_router
from .core.s3 import create_bucket, get_s3_client
from .database import dispose_db_engine, get_db_engine, Base
from .middleware import RequestLoggingMiddleware
from cognify_ai.app.core.exceptions import register_exception_handlers
from .core.request_logging import setup_logging


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Manage application lifecycle: startup and shutdown."""
    settings = get_settings()

    # Startup
    create_bucket(get_s3_client(), settings.aws_s3_bucket, settings.aws_region)
    async with get_db_engine().begin() as connection:
        # The vector type must exist before the chunk table is created.
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        # Creates missing tables only; it does not alter existing ones.
        await connection.run_sync(Base.metadata.create_all)
    yield

    # Shutdown
    await dispose_db_engine()


def create_app() -> FastAPI:
    settings = get_settings()

    setup_logging()

    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
        docs_url="/docs" if settings.debug else None,
        redoc_url="/redoc" if settings.debug else None,
        lifespan=lifespan,
    )

    application.add_middleware(RequestLoggingMiddleware)

    application.include_router(
        api_router,
        prefix="/api",
    )

    register_exception_handlers(application)

    return application


app = create_app()


@app.get("/")
async def root():
    return {"message": f"Welcome to {get_settings().app_name}"}