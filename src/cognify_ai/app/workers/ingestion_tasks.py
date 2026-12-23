import logging
from pathlib import Path
from typing import TypedDict, Concatenate, ParamSpec

from celery import Task
from mypy_boto3_s3 import S3Client
from sqlalchemy.exc import OperationalError

from cognify_ai.app.core.celery_app import celery_app
from cognify_ai.app.core.s3 import get_s3_client
from cognify_ai.app.database import get_sync_session_factory
from cognify_ai.app.repositories.dataset_repository import upsert_dataset_catalog
from cognify_ai.app.schemas.ingestion import DatasetCatalog
from cognify_ai.app.services.ingestion import parse_pdf_document, register_dataset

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
        parsed = parse_pdf_document(s3_client=s3_client, bucket=bucket, key=key)
        logger.info("Parsed PDF %s (%d pages)", key, parsed.page_count)
        return {"status": "parsed", "file_type": "pdf", "result": parsed.model_dump()}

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
