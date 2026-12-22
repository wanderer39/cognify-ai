import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from botocore.exceptions import ClientError
from mypy_boto3_s3.client import S3Client

from cognify_ai.app.core.exceptions import AppException

logger = logging.getLogger(__name__)


@contextmanager
def downloaded_object(s3_client: S3Client, bucket: str, key: str) -> Iterator[Path]:
    """Download an S3 object to a temporary file, removed when the block exits."""
    with TemporaryDirectory() as directory:
        path = Path(directory) / f"source{Path(key).suffix.lower()}"

        try:
            s3_client.download_file(bucket, key, str(path))
        except ClientError as exc:
            logger.exception("Failed to download %s from bucket %s", key, bucket)
            raise AppException(status_code=502, detail="Failed to download file.", error_code="S3_DOWNLOAD_FAILED") from exc

        yield path
