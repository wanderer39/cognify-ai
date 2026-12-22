from datetime import datetime
from typing import Literal, TypeAlias, TypedDict

from mypy_boto3_s3.literals import BucketLocationConstraintType

S3Region: TypeAlias = Literal["us-east-1"] | BucketLocationConstraintType


class S3File(TypedDict):
    key: str
    filename: str
    size: int
    last_modified: datetime
