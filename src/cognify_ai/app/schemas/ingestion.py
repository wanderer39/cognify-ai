from typing import Literal

from pydantic import BaseModel, Field


class Block(BaseModel):
    """One text block or table, listed in reading order within its page."""

    block_index: int
    type: Literal["text", "table"]
    top: float
    bottom: float
    text: str = ""
    rows: list[list[str]] = Field(default_factory=list)
    font_size: float | None = None
    is_bold: bool = False


class ParsedPage(BaseModel):
    page_number: int
    width: float
    height: float
    blocks: list[Block] = Field(default_factory=list)


class ParsedDocument(BaseModel):
    key: str
    filename: str
    page_count: int
    metadata: dict[str, str] = Field(default_factory=dict)
    pages: list[ParsedPage]
    warnings: list[str] = Field(default_factory=list)


class ColumnCatalog(BaseModel):
    name: str
    data_type: str
    null_count: int
    distinct_count: int
    min_value: str | None = None
    max_value: str | None = None
    mean: float | None = None
    sample_values: list[str] = Field(default_factory=list)
    notes: str | None = None


class DatasetCatalog(BaseModel):
    key: str
    filename: str
    file_type: Literal["csv", "parquet"]
    size_bytes: int
    row_count: int
    column_count: int
    schema_description: str
    columns: list[ColumnCatalog]
