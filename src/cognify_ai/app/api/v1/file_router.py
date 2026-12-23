from typing import Annotated

from fastapi import APIRouter, Depends, UploadFile, status
from mypy_boto3_s3.client import S3Client

from cognify_ai.app.config import Settings, get_settings
from cognify_ai.app.core.s3 import get_s3_client
from cognify_ai.app.core.types import S3File
from cognify_ai.app.workers.ingestion_tasks import process_uploaded_file

from cognify_ai.app.services.file import (
    upload_file_service,
    list_file_service,
    download_file_service,
    get_filename,
)

from cognify_ai.app.schemas.file import (
    FileDownloadResponse,
    FileListResponse,
    FileResponse,
    UploadResponse,
)

router = APIRouter(prefix="/file")


@router.post("", response_model=UploadResponse, status_code=status.HTTP_201_CREATED)
def upload_file(
    file: UploadFile,
    s3_client: Annotated[S3Client, Depends(get_s3_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> UploadResponse:
    key: str = upload_file_service(s3_client=s3_client, file=file.file, filename=file.filename, bucket=settings.aws_s3_bucket)
    task = process_uploaded_file.delay(key=key, bucket=settings.aws_s3_bucket)
    return UploadResponse(key=key, filename=file.filename, job_id=task.id)


@router.get("", response_model=FileListResponse)
def list_files(
    s3_client: Annotated[S3Client, Depends(get_s3_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileListResponse:
    files: list[S3File] = list_file_service(s3_client=s3_client, bucket=settings.aws_s3_bucket)
    return FileListResponse(files=[FileResponse(**file) for file in files])


@router.get("/{key:path}", response_model=FileDownloadResponse)
def get_file(
    key: str,
    s3_client: Annotated[S3Client, Depends(get_s3_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileDownloadResponse:
    expires_in: int = 3600  # expire time in seconds - 60 minutes
    download_url: str = download_file_service(s3_client=s3_client, bucket=settings.aws_s3_bucket, key=key, expires_in=expires_in)

    return FileDownloadResponse(key=key, filename=get_filename(key), download_url=download_url, expires_in=expires_in)
