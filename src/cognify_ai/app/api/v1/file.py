from typing import Annotated

from fastapi import APIRouter, Depends, UploadFile, status
from mypy_boto3_s3.client import S3Client

from cognify_ai.app.config import Settings, get_settings
from cognify_ai.app.core.s3 import get_s3_client
from cognify_ai.app.schemas.file import UploadResponse
from cognify_ai.app.services import upload_service

router = APIRouter(prefix="/file")


@router.post("", response_model=UploadResponse, status_code=status.HTTP_201_CREATED)
def upload_file(
    file: UploadFile,
    s3_client: Annotated[S3Client, Depends(get_s3_client)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> UploadResponse:
    key = upload_service.upload_file(
        s3_client=s3_client,
        file=file.file,
        filename=file.filename,
        bucket=settings.aws_s3_bucket,
    )
    return UploadResponse(key=key, filename=file.filename)
