from typing import Any

from sqlalchemy import delete, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from cognify_ai.app.models.chunk import DocumentChunk

# Keeps each statement well under PostgreSQL's bind parameter limit.
INSERT_BATCH_SIZE = 500


def _strip_nul(value: Any) -> Any:
    """Remove NUL characters, which PostgreSQL cannot store in text columns."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_strip_nul(item) for item in value]
    return value


def replace_document_chunks(session: Session, document_id: str, rows: list[dict[str, Any]]) -> None:
    """Upsert a document's chunks and delete any left over from an earlier run.

    The caller owns the transaction, so readers never see a half-replaced document.
    """
    stale = delete(DocumentChunk).where(DocumentChunk.document_id == document_id)

    for start in range(0, len(rows), INSERT_BATCH_SIZE):
        batch = rows[start:start + INSERT_BATCH_SIZE]
        statement = insert(DocumentChunk).values(
            [{name: _strip_nul(value) for name, value in row.items()} for row in batch]
        )
        updates = {name: statement.excluded[name] for name in batch[0] if name != "chunk_id"}
        session.execute(statement.on_conflict_do_update(
            index_elements=[DocumentChunk.chunk_id],
            set_={**updates, "updated_at": func.now()},
        ))

    if rows:
        stale = stale.where(DocumentChunk.chunk_id.not_in([row["chunk_id"] for row in rows]))

    session.execute(stale)
