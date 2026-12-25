from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, UploadFile, status
from mypy_boto3_s3.client import S3Client
from sqlalchemy.orm import Session, sessionmaker

from cognify_ai.app.config import Settings, get_settings
from cognify_ai.app.core.exceptions import AppException
from cognify_ai.app.core.s3 import get_s3_client
from cognify_ai.app.core.types import S3File
from cognify_ai.app.database import get_sync_session_factory
from cognify_ai.app.repositories.document_repository import get_document, get_documents_by_keys
from cognify_ai.app.services.file.document_service import register_upload
from cognify_ai.app.workers.ingestion_tasks import process_uploaded_file

from cognify_ai.app.services.file import (
    list_file_service,
    download_file_service,
    get_filename,
)

from cognify_ai.app.schemas.document import (
    DocumentFileListResponse,
    DocumentFileResponse,
    DocumentStatusResponse,
    DocumentUploadResponse,
)
from cognify_ai.app.schemas.file import FileDownloadResponse

router = APIRouter(prefix="/file")


def _enqueue(key: str, bucket: str, job_id: str) -> None:
    process_uploaded_file.apply_async(kwargs={"key": key, "bucket": bucket}, task_id=job_id)


@router.post("", response_model=DocumentUploadResponse, status_code=status.HTTP_201_CREATED)
def upload_file(
    file: UploadFile,
    response: Response,
    s3_client: Annotated[S3Client, Depends(get_s3_client)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_sync_session_factory)],
) -> DocumentUploadResponse:
    result = register_upload(
        s3_client=s3_client,
        session_factory=session_factory,
        file=file.file,
        filename=file.filename,
        bucket=settings.aws_s3_bucket,
        enqueue=_enqueue,
    )

    if result.duplicate:
        response.status_code = status.HTTP_200_OK

    return DocumentUploadResponse(
        key=result.key,
        filename=file.filename,
        job_id=result.job_id,
        document_id=result.document_id,
        status=result.status,
        duplicate=result.duplicate,
    )


@router.get("", response_model=DocumentFileListResponse)
def list_files(
    s3_client: Annotated[S3Client, Depends(get_s3_client)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_sync_session_factory)],
) -> DocumentFileListResponse:
    files: list[S3File] = list_file_service(s3_client=s3_client, bucket=settings.aws_s3_bucket)

    with session_factory() as session:
        documents = get_documents_by_keys(session, [file["key"] for file in files])

    items: list[DocumentFileResponse] = []
    for file in files:

        document = documents.get(file["key"])

        items.append(DocumentFileResponse(
            **file,
            document_id=document.id if document else None,
            status=document.status if document else None,
        ))

    return DocumentFileListResponse(files=items)


@router.get("/status/{document_id}", response_model=DocumentStatusResponse)
def get_document_status(
    document_id: UUID,
    session_factory: Annotated[sessionmaker[Session], Depends(get_sync_session_factory)],
) -> DocumentStatusResponse:
    with session_factory() as session:
        document = get_document(session, str(document_id))

        if document is None:
            raise AppException(status_code=404, detail="Document not found.", error_code="DOCUMENT_NOT_FOUND")

        return DocumentStatusResponse.model_validate(document)


@router.get("/download/{document_id}", response_model=FileDownloadResponse)
def get_file_by_document_id(
    document_id: UUID,
    s3_client: Annotated[S3Client, Depends(get_s3_client)],
    settings: Annotated[Settings, Depends(get_settings)],
    session_factory: Annotated[sessionmaker[Session], Depends(get_sync_session_factory)],
) -> FileDownloadResponse:
    with session_factory() as session:
        document = get_document(session, str(document_id))

    if document is None:
        raise AppException(status_code=404, detail="Document not found.", error_code="DOCUMENT_NOT_FOUND")

    return get_file(key=document.s3_key, s3_client=s3_client, settings=settings)


@router.get("/{key:path}", response_model=FileDownloadResponse)
def get_file(
    key: str,
    s3_client: Annotated[S3Client, Depends(get_s3_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileDownloadResponse:
    expires_in: int = 3600  # expire time in seconds - 60 minutes
    download_url: str = download_file_service(s3_client=s3_client, bucket=settings.aws_s3_bucket, key=key, expires_in=expires_in)

    return FileDownloadResponse(key=key, filename=get_filename(key), download_url=download_url, expires_in=expires_in)
