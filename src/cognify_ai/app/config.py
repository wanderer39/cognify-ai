from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from cognify_ai.app.core.types import S3Region


class Settings(BaseSettings):

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application
    app_name: str = "Cognify AI"
    app_version: str = "1.0.0"
    debug: bool = False
    environment: str = "development"

    # S3
    aws_endpoint_url: str | None = None
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    aws_region: S3Region = "ap-south-1"
    aws_s3_bucket: str

    # Database
    database_url: str
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout: int = 30
    db_pool_recycle: int = 1800

    # Redis
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_password: str | None = None

    # Celery (derived after env values are loaded)
    celery_broker_url: str | None = None
    celery_result_backend: str | None = None

    @model_validator(mode="after")
    def populate_redis_urls(self) -> Settings:
        auth = f":{self.redis_password}@" if self.redis_password else ""
        base = f"redis://{auth}{self.redis_host}:{self.redis_port}"

        if not self.celery_broker_url:
            self.celery_broker_url = f"{base}/0"
        if not self.celery_result_backend:
            self.celery_result_backend = f"{base}/1"

        return self

    # LLM
    ollama_base_url: str = "http://localhost:11434"
    ingestion_enrichment_model: str = "qwen3:4b-instruct"
    llm_timeout_seconds: float = 120.0
    embedding_model: str = "nomic-embed-text"
    # nomic-embed-text expects a task prefix. Queries must use "search_query: ".
    embedding_document_prefix: str = "search_document: "


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
