from functools import lru_cache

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


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
