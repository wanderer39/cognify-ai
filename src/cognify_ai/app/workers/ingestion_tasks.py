import logging
from pathlib import Path
from typing import Any, TypedDict, Concatenate, ParamSpec

from celery import Task
from mypy_boto3_s3 import S3Client
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from cognify_ai.app.config import get_settings
from cognify_ai.app.core.celery_app import celery_app
from cognify_ai.app.core.llm import LLMUnavailableError, OllamaEmbedder, OllamaProvider
from cognify_ai.app.core.s3 import get_s3_client
from cognify_ai.app.database import get_sync_session_factory
from cognify_ai.app.models.document import Document, DocumentStatus
from cognify_ai.app.repositories.dataset_repository import upsert_dataset_catalog
from cognify_ai.app.repositories.document_repository import update_document
from cognify_ai.app.schemas.ingestion import DatasetCatalog
from cognify_ai.app.services.ingestion import register_dataset
from cognify_ai.app.services.ingestion.chunking_service import document_id_for
from cognify_ai.app.services.ingestion.embedding_service import embed_and_load
from cognify_ai.app.services.ingestion.pdf_pipeline import run_pdf_pipeline

logger = logging.getLogger(__name__)

_P = ParamSpec("_P")


class IngestionTaskResult(TypedDict):
    """Payload returned by the ingestion Celery task."""

    status: str
    file_type: str
    result: dict[str, object]


@celery_app.task(name="ingestion.process_uploaded_file", bind=True, max_retries=3, default_retry_delay=10)
def process_uploaded_file(self: Task[Concatenate[str, str, _P], IngestionTaskResult], key: str, bucket: str) -> IngestionTaskResult:
    """Ingest an uploaded file and keep its document row up to date

        :param self: Bound Celery task instance
        :param key: S3 object key of the uploaded file
        :param bucket: Source S3 bucket name
        :return: Ingestion status, detected file type, and serialized result
    """
    document_id = document_id_for(key)
    logger.info("Starting ingestion task %s for %s", self.request.id, key)

    try:
        _set_document(document_id, status=DocumentStatus.RUNNING, attempts=Document.attempts + 1)

        outcome = _ingest(key, bucket)
        result = outcome["result"]

        _set_document(
            document_id,
            status=DocumentStatus.SUCCEEDED,
            page_count=result.get("page_count"),
            chunk_count=result.get("chunk_count"),
            error_code=None,
            error_message=None,
        )
    except (LLMUnavailableError, OperationalError) as exc:
        retries_left = self.max_retries is None or self.request.retries < self.max_retries

        _record_error(document_id, DocumentStatus.QUEUED if retries_left else DocumentStatus.FAILED, exc)

        logger.warning("Temporary failure while ingesting %s: %s", key, type(exc).__name__)
        raise self.retry(exc=exc) from exc
    except Exception as exc:
        _record_error(document_id, DocumentStatus.FAILED, exc)
        raise

    return outcome


def _ingest(key: str, bucket: str) -> IngestionTaskResult:
    """Dispatch a PDF or Parquet file to its pipeline."""
    s3_client: S3Client = get_s3_client()
    extension = Path(key).suffix.lower()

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

        processed = run_pdf_pipeline(s3_client=s3_client, bucket=bucket, key=key, llm=llm)
        chunk_count = embed_and_load(processed, embedder, get_sync_session_factory(), prefix=settings.embedding_document_prefix)

        logger.info("Loaded PDF %s (%d pages, %d chunks)", key, processed.page_count, chunk_count)
        result = processed.model_dump(exclude={"chunks"}) | {"chunk_count": chunk_count}
        return {"status": "loaded", "file_type": "pdf", "result": result}

    if extension == ".parquet":
        catalog = register_dataset(s3_client=s3_client, bucket=bucket, key=key)
        _persist_dataset_catalog(catalog)

        logger.info("Registered dataset %s (%d rows, %d columns)", key, catalog.row_count, catalog.column_count)
        return {"status": "registered", "file_type": catalog.file_type, "result": catalog.model_dump()}

    raise ValueError(f"Unsupported file extension for ingestion: {extension}")


def _set_document(document_id: str, **values: Any) -> None:
    with get_sync_session_factory().begin() as session:
        update_document(session, document_id, **values)


def _record_error(document_id: str, status: DocumentStatus, exc: Exception) -> None:
    """Save a failure without hiding the original error if the database is also down."""
    try:
        _set_document(
            document_id,
            status=status,
            error_code=str(getattr(exc, "error_code", type(exc).__name__)),
            error_message=str(getattr(exc, "detail", exc))[:500],
        )
    except SQLAlchemyError:
        logger.exception("Could not record the failure of document %s", document_id)


def _persist_dataset_catalog(catalog: DatasetCatalog) -> None:
    """Persist a dataset catalog to PostgreSQL.

    :param catalog: Generated dataset catalog.
    """
    with get_sync_session_factory().begin() as session:
        upsert_dataset_catalog(session, catalog)
