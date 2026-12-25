import logging
import re
import uuid
from pathlib import Path
from typing import BinaryIO

from botocore.exceptions import ClientError
from mypy_boto3_s3.client import S3Client

from cognify_ai.app.core.constants import ALLOWED_EXTENSIONS
from cognify_ai.app.core.exceptions import AppException

logger = logging.getLogger(__name__)


def _get_extension(filename: str | None) -> str:
    return Path(filename or "").suffix.lower()


def _sanitize_filename(filename: str | None, extension: str) -> str:
    """Keep the original name, but make it safe to use as part of an S3 key."""
    stem = Path(Path(filename or "").name).stem
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._")
    return f"{stem[:100] or 'file'}{extension}"


def _validate_file_type(filename: str | None) -> str:
    """Validate that the file is an allowed PDF or Parquet document

        :param filename: Original client-supplied filename
        :return: Validated lowercased extension
    """
    extension = _get_extension(filename)
    if extension not in ALLOWED_EXTENSIONS:
        raise AppException(
            status_code=415,
            detail=f"Unsupported file type. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
            error_code="UNSUPPORTED_FILE_TYPE",
        )
    return extension


def build_object_key(filename: str | None, prefix: str = "uploads") -> str:
    """Generate the S3 key server-side (never taken as-is from the client filename)."""
    extension = _validate_file_type(filename)
    return f"{prefix}/{uuid.uuid4().hex}/{_sanitize_filename(filename, extension)}"


def upload_file_service(s3_client: S3Client, file: BinaryIO, key: str, bucket: str) -> None:
    """Upload a PDF or Parquet file to an S3 bucket

    ContentType comes from own extension map, not the client-sent header.

    :param s3_client: S3 client
    :param file: File to upload
    :param key: Object key from ``build_object_key``
    :param bucket: Bucket to upload to
    """
    try:
        s3_client.upload_fileobj(file, bucket, key, ExtraArgs={"ContentType": ALLOWED_EXTENSIONS[_get_extension(key)]})
    except ClientError as exc:
        logger.exception("Failed to upload %s to bucket %s", key, bucket)
        raise AppException(status_code=502, detail="Failed to upload file.", error_code="S3_UPLOAD_FAILED") from exc
