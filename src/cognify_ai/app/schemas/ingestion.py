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


class Element(BaseModel):
    """A paragraph, list, or table that belongs to one section."""

    type: Literal["paragraph", "list", "table"]
    page_numbers: list[int]
    text: str = ""
    items: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)


class Section(BaseModel):
    """Node of the section tree. The root has level 0 and no title.

    A section's own elements always come before its subsections in reading order.
    """

    title: str = ""
    level: int = 0
    page_number: int = 1
    elements: list[Element] = Field(default_factory=list)
    children: list["Section"] = Field(default_factory=list)


class StructuredDocument(BaseModel):
    key: str
    filename: str
    page_count: int
    root: Section
    warnings: list[str] = Field(default_factory=list)


class Chunk(BaseModel):
    chunk_id: str
    document_id: str
    chunk_index: int
    text: str
    token_count: int
    page_numbers: list[int]
    section_path: list[str] = Field(default_factory=list)
    contains_table: bool = False


class ChunkMetadata(BaseModel):
    summary: str = ""
    keywords: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)


class EnrichedChunk(Chunk, ChunkMetadata):
    pass


class ProcessedDocument(BaseModel):
    document_id: str
    key: str
    filename: str
    page_count: int
    chunks: list[EnrichedChunk]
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
    file_type: Literal["parquet"]
    size_bytes: int
    row_count: int
    column_count: int
    schema_description: str
    columns: list[ColumnCatalog]
