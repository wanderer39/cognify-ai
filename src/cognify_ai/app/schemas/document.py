from datetime import datetime

from pydantic import BaseModel, ConfigDict

from cognify_ai.app.schemas.file import UploadResponse


class DocumentUploadResponse(UploadResponse):
    document_id: str
    status: str
    duplicate: bool


class DocumentStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    filename: str
    file_type: str
    status: str
    attempts: int
    page_count: int | None
    chunk_count: int | None
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
