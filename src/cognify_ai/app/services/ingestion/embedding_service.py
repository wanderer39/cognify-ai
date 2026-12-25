"""Embed enriched chunks and load them into PostgreSQL with pgvector."""

import logging
import time

from sqlalchemy.orm import Session, sessionmaker

from cognify_ai.app.core.llm import EmbeddingProvider, LLMError
from cognify_ai.app.models.chunk import EMBEDDING_DIMENSIONS
from cognify_ai.app.repositories.chunk_repository import replace_document_chunks
from cognify_ai.app.schemas.ingestion import EnrichedChunk, ProcessedDocument

logger = logging.getLogger(__name__)

# Chunks per embedding request.
BATCH_SIZE = 32


def _embedding_input(chunk: EnrichedChunk, prefix: str) -> str:
    """Text to embed. The questions help a query match a chunk that words things differently."""
    return prefix + "\n\n".join(part for part in (chunk.text, "\n".join(chunk.questions)) if part)


def _embed_chunks(chunks: list[EnrichedChunk], embedder: EmbeddingProvider, prefix: str = "") -> list[list[float]]:
    """Create one vector per chunk and check its shape.

    :raises LLMError: The model returned the wrong number of vectors or the wrong dimension
    """
    vectors: list[list[float]] = []

    for start in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[start:start + BATCH_SIZE]
        started = time.perf_counter()
        result = embedder.embed([_embedding_input(chunk, prefix) for chunk in batch])
        logger.info(
            "llm_call role=embeddings provider=%s model=%s latency_ms=%.0f inputs=%d",
            embedder.provider, embedder.model, (time.perf_counter() - started) * 1000, len(batch),
        )

        if len(result) != len(batch):
            raise LLMError(f"Expected {len(batch)} embeddings, got {len(result)}")
        if any(len(vector) != EMBEDDING_DIMENSIONS for vector in result):
            raise LLMError(f"Model {embedder.model} does not return {EMBEDDING_DIMENSIONS}-dimensional vectors")

        vectors.extend(result)

    return vectors


def embed_and_load(
    document: ProcessedDocument,
    embedder: EmbeddingProvider,
    session_factory: sessionmaker[Session],
    prefix: str = "",
) -> int:
    """Embed every chunk, then replace the document's rows in one transaction.

    Vectors are created first so no database transaction stays open during model calls.

    :return: Number of chunks stored
    """
    vectors = _embed_chunks(document.chunks, embedder, prefix)
    rows = [
        {
            **chunk.model_dump(),
            "s3_key": document.key,
            "filename": document.filename,
            "embedding": vector,
            "embedding_model": embedder.model,
        }
        for chunk, vector in zip(document.chunks, vectors, strict=True)
    ]

    with session_factory.begin() as session:
        replace_document_chunks(session, document.document_id, rows)

    logger.info("Stored %d chunks for %s", len(rows), document.key)

    return len(rows)
