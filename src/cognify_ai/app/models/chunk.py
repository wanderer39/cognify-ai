from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, DateTime, Index, Integer, Text, Uuid, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from cognify_ai.app.database import Base

# Changing this (a new embedding model) means recreating the column and re-embedding every chunk.
EMBEDDING_DIMENSIONS = 768


class DocumentChunk(Base):
    """One searchable chunk of an ingested document, with its vector."""

    __tablename__ = "document_chunks"

    chunk_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    document_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), index=True)
    s3_key: Mapped[str] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(Text)
    chunk_index: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int] = mapped_column(Integer)
    page_numbers: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    section_path: Mapped[list[str]] = mapped_column(ARRAY(Text))
    contains_table: Mapped[bool] = mapped_column(Boolean)
    summary: Mapped[str] = mapped_column(Text)
    keywords: Mapped[list[str]] = mapped_column(ARRAY(Text))
    questions: Mapped[list[str]] = mapped_column(ARRAY(Text))
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    embedding_model: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index(
            "ix_document_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )
