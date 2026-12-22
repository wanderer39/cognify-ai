import logging
from functools import lru_cache

from boto3 import Session
from botocore.client import Config
from botocore.exceptions import ClientError
from mypy_boto3_s3 import S3Client

from cognify_ai.app.config import Settings, get_settings
from cognify_ai.app.core.exceptions import AppException
from cognify_ai.app.core.types import S3Region

logger = logging.getLogger(__name__)


def create_s3_client(settings: Settings) -> S3Client:
    """Create an S3 client from application settings."""

    session = Session(
        aws_access_key_id=settings.aws_access_key_id,
        aws_secret_access_key=settings.aws_secret_access_key,
        region_name=settings.aws_region,
    )

    return session.client(
        "s3",
        endpoint_url=settings.aws_endpoint_url,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
        ),
    )


@lru_cache(maxsize=1)
def get_s3_client() -> S3Client:
    """Process-wide cached boto3 client"""
    settings = get_settings()
    return create_s3_client(settings)


def create_bucket(s3_client: S3Client, bucket_name: str, region: S3Region = 'us-east-1') -> bool:
    """Create an S3 bucket in a specified region

    If a region is not specified, the bucket is created in the S3 default region (us-east-1).

    :param s3_client: S3 client
    :param bucket_name: Bucket to create
    :param region: String region to create bucket in, e.g., 'us-west-2'
    :return: True if bucket created, else False
    """

    # Create bucket
    try:
        if region == "us-east-1":
            s3_client.create_bucket(Bucket=bucket_name)
        else:
            s3_client.create_bucket(Bucket=bucket_name, CreateBucketConfiguration={"LocationConstraint": region})

        logger.info("S3 bucket created: %s", bucket_name)
    except ClientError as exc:
        error_code = exc.response.get("Error", {}).get("Code", "Unknown")

        if error_code == "BucketAlreadyOwnedByYou":
            logger.info("S3 bucket already exists: %s", bucket_name)
            return True

        logger.exception("Failed to create S3 bucket %s", bucket_name)

        raise AppException(status_code=502, detail="Failed to create S3 bucket.", error_code="S3_BUCKET_CREATE_FAILED") from exc

    return True


@lru_cache(maxsize=1)
def get_bucket_list(s3_client: S3Client):
    response = s3_client.list_buckets()
    return response["Buckets"]
