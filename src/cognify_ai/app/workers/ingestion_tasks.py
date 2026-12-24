import logging
from pathlib import Path
from typing import TypedDict, Concatenate, ParamSpec

from celery import Task
from sqlalchemy.exc import OperationalError

from cognify_ai.app.config import get_settings
from cognify_ai.app.core.celery_app import celery_app
from cognify_ai.app.core.llm import LLMUnavailableError, OllamaEmbedder, OllamaProvider
from cognify_ai.app.core.s3 import get_s3_client
from cognify_ai.app.database import get_sync_session_factory
from cognify_ai.app.repositories.dataset_repository import upsert_dataset_catalog
from cognify_ai.app.schemas.ingestion import DatasetCatalog
from cognify_ai.app.services.ingestion import register_dataset
from cognify_ai.app.services.ingestion.embedding_service import embed_and_load
from cognify_ai.app.services.ingestion.pdf_pipeline import run_pdf_pipeline

logger = logging.getLogger(__name__)

_P = ParamSpec("_P")


class IngestionTaskResult(TypedDict):
    """Payload returned by the ingestion Celery task."""

    status: str
    file_type: str
    result: dict[str, object]


class RegistrationPayload(TypedDict):
    status: str
    file_type: str
    result: dict[str, object]


@celery_app.task(name="ingestion.process_uploaded_file", bind=True, max_retries=3, default_retry_delay=10)
def process_uploaded_file(self: Task[Concatenate[str, str, _P], IngestionTaskResult], key: str, bucket: str) -> IngestionTaskResult:
    """Dispatch an uploaded PDF or Parquet file to its ingestion handler

        :param self: Bound Celery task instance
        :param key: S3 object key of the uploaded file
        :param bucket: Source S3 bucket name
        :return: Ingestion status, detected file type, and serialized result
    """

    s3_client = get_s3_client()
    extension = Path(key).suffix.lower()

    logger.info("Starting ingestion task %s for %s", self.request.id, key)

    if extension == ".pdf":
        settings = get_settings()
        llm = OllamaProvider(
            base_url=settings.ollama_base_url,
            model=settings.ingestion_enrichment_model,
            timeout=settings.llm_timeout_seconds,
        )

        embedder = OllamaEmbedder(
            base_url=settings.ollama_base_url,
            model=settings.embedding_model,
            timeout=settings.llm_timeout_seconds,
        )

        try:
            processed = run_pdf_pipeline(s3_client=s3_client, bucket=bucket, key=key, llm=llm)
            chunk_count = embed_and_load(processed, embedder, get_sync_session_factory(), prefix=settings.embedding_document_prefix)
        except (LLMUnavailableError, OperationalError) as exc:
            logger.warning("Temporary failure while ingesting %s: %s", key, type(exc).__name__)
            raise self.retry(exc=exc) from exc

        logger.info("Loaded PDF %s (%d pages, %d chunks)", key, processed.page_count, chunk_count)
        result = processed.model_dump(exclude={"chunks"}) | {"chunk_count": chunk_count}
        return {"status": "loaded", "file_type": "pdf", "result": result}

    if extension == ".parquet":
        catalog = register_dataset(s3_client=s3_client, bucket=bucket, key=key)

        try:
            persist_dataset_catalog(catalog)
        except OperationalError as exc:
            logger.warning("Database unavailable while saving catalog for %s", key)
            raise self.retry(exc=exc) from exc

        logger.info("Registered dataset %s (%d rows, %d columns)", key, catalog.row_count, catalog.column_count)
        return {"status": "registered", "file_type": catalog.file_type, "result": catalog.model_dump()}

    raise ValueError(f"Unsupported file extension for ingestion: {extension}")


def persist_dataset_catalog(catalog: DatasetCatalog) -> None:
    """Persist a dataset catalog to PostgreSQL.

    :param catalog: Generated dataset catalog.
    """
    with get_sync_session_factory().begin() as session:
        upsert_dataset_catalog(session, catalog)
