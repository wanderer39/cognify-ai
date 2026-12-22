import logging
from datetime import datetime

from botocore.exceptions import ClientError
from mypy_boto3_s3 import S3Client, ListObjectsV2Paginator

from cognify_ai.app.core.exceptions import AppException
from cognify_ai.app.core.types import S3File

logger = logging.getLogger(__name__)


def get_filename(key: str) -> str:
    """'uploads/<uuid>/File_Name.pdf' -> 'File_Name.pdf'"""
    return key.rsplit("/", 1)[-1]


def list_file_service(s3_client: S3Client, bucket: str, prefix: str = "uploads/") -> list[S3File]:
    """List S3 objects without generating download URLs."""

    try:
        paginator: ListObjectsV2Paginator = s3_client.get_paginator("list_objects_v2")
        files: list[S3File] = []

        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                key: str | None = obj.get("Key")
                size: int | None = obj.get("Size")
                last_modified: datetime | None = obj.get("LastModified")

                if key is None or size is None or last_modified is None:
                    continue

                files.append({"key": key, "filename": get_filename(key), "size": size, "last_modified": last_modified})

        return files
    except ClientError as exc:
        logger.exception("Failed to list files in bucket %s", bucket)
        raise AppException(status_code=502, detail="Failed to list files.", error_code="S3_FILE_LIST_FAILED") from exc


def download_file_service(s3_client: S3Client, bucket: str, key: str, expires_in: int = 3600) -> str:
    """Generate a temporary download URL for an S3 object."""

    try:
        return s3_client.generate_presigned_url(
            ClientMethod="get_object",
            Params={
                "Bucket": bucket,
                "Key": key,
                "ResponseContentDisposition": (
                    f'attachment; filename="{get_filename(key)}"'
                ),
            },
            ExpiresIn=expires_in,
        )
    except ClientError as exc:
        logger.exception("Failed to generate download URL for %s", key)
        raise AppException(status_code=502, detail="Failed to generate download URL.", error_code="S3_DOWNLOAD_URL_FAILED") from exc
