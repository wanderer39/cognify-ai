"""Queries for the documents table. The caller owns each transaction."""
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from cognify_ai.app.models.document import Document, DocumentStatus


def create_document(session: Session, **values: object) -> bool:
    """Insert a document unless one with the same content exists.

    :return: ``True`` if a row was inserted
    """
    statement = (
        insert(Document)
        .values(**values)
        .on_conflict_do_nothing(index_elements=[Document.content_hash])
        .returning(Document.id)
    )

    return session.execute(statement).scalar_one_or_none() is not None


def get_document(session: Session, document_id: str) -> Document | None:
    return session.get(Document, document_id)


def get_document_by_hash(session: Session, content_hash: str) -> Document | None:
    return session.scalars(select(Document).where(Document.content_hash == content_hash)).one_or_none()


def get_documents_by_keys(session: Session, keys: list[str]) -> dict[str, Document]:
    """Map each S3 key that has a document row to that row."""
    documents = session.scalars(select(Document).where(Document.s3_key.in_(keys)))

    return {document.s3_key: document for document in documents}


def update_document(session: Session, document_id: str, **values: object) -> None:
    session.execute(update(Document).where(Document.id == document_id).values(**values))


def claim_failed_document(session: Session, document_id: str, job_id: str) -> bool:
    """Move a failed document back to ``queued``. Only one concurrent caller succeeds."""
    statement = (
        update(Document)
        .where(Document.id == document_id, Document.status == DocumentStatus.FAILED)
        .values(status=DocumentStatus.QUEUED, job_id=job_id, attempts=0, error_code=None, error_message=None)
        .returning(Document.id)
    )

    return session.execute(statement).scalar_one_or_none() is not None


def delete_document(session: Session, document_id: str) -> None:
    session.execute(delete(Document).where(Document.id == document_id))
