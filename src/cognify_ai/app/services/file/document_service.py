"""Record an upload, skip duplicate content, and queue ingestion."""

import hashlib
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from mypy_boto3_s3.client import S3Client
from sqlalchemy.orm import Session, sessionmaker

from cognify_ai.app.models.document import DocumentStatus
from cognify_ai.app.repositories import document_repository as repository
from cognify_ai.app.services.file.upload_service import build_object_key, upload_file_service
from cognify_ai.app.services.ingestion.chunking_service import document_id_for

logger = logging.getLogger(__name__)

# Called with (key, bucket, job_id).
Enqueue = Callable[[str, str, str], None]


@dataclass(frozen=True)
class UploadResult:
    document_id: str
    key: str
    job_id: str
    status: str
    duplicate: bool


def _hash_file(file: BinaryIO) -> tuple[str, int]:
    """Return the SHA-256 and size of a file, leaving it rewound."""
    digest = hashlib.sha256()
    size = 0
    file.seek(0)
    while block := file.read(1024 * 1024):
        digest.update(block)
        size += len(block)
    file.seek(0)

    return digest.hexdigest(), size


def register_upload(
    s3_client: S3Client,
    session_factory: sessionmaker[Session],
    file: BinaryIO,
    filename: str | None,
    bucket: str,
    enqueue: Enqueue,
) -> UploadResult:
    """Store a new file and queue it, or return the existing document with the same content.

    Uploading a file whose earlier ingestion failed queues it again.
    """
    key = build_object_key(filename)
    content_hash, size_bytes = _hash_file(file)
    document_id = document_id_for(key)
    job_id = str(uuid.uuid4())

    # The row is committed before queueing, so the worker always finds it.
    with session_factory.begin() as session:
        created = repository.create_document(
            session,
            id=document_id,
            s3_key=key,
            filename=Path(key).name,
            file_type=Path(key).suffix.lstrip("."),
            content_hash=content_hash,
            size_bytes=size_bytes,
            job_id=job_id,
        )

        if not created:
            existing = repository.get_document_by_hash(session, content_hash)

            if existing is None:
                raise RuntimeError("Duplicate document disappeared during upload")

            document_id, key = existing.id, existing.s3_key

            if not repository.claim_failed_document(session, document_id, job_id):
                return UploadResult(document_id, key, existing.job_id, existing.status, duplicate=True)

    try:
        upload_file_service(s3_client=s3_client, file=file, key=key, bucket=bucket)
        enqueue(key, bucket, job_id)
    except Exception:
        # A new row is removed; a retried one goes back to failed. Either way it can be uploaded again.
        with session_factory.begin() as session:
            if created:
                repository.delete_document(session, document_id)
            else:
                repository.update_document(
                    session, document_id, status=DocumentStatus.FAILED,
                    error_code="QUEUE_FAILED", error_message="Could not queue ingestion.",
                )
        raise

    return UploadResult(document_id, key, job_id, DocumentStatus.QUEUED, duplicate=False)
