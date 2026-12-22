from datetime import datetime

from pydantic import BaseModel


class UploadResponse(BaseModel):
    key: str
    filename: str | None = None
    job_id: str | None = None


class FileResponse(BaseModel):
    key: str
    filename: str
    size: int
    last_modified: datetime


class FileListResponse(BaseModel):
    files: list[FileResponse]


class FileDownloadResponse(BaseModel):
    key: str
    filename: str
    download_url: str
    expires_in: int
