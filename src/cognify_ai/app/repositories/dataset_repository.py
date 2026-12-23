import json
from typing import Any

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from cognify_ai.app.models.dataset import Dataset
from cognify_ai.app.schemas.ingestion import DatasetCatalog


def _strip_nul(value: Any) -> Any:
    """Remove NUL characters, which PostgreSQL cannot store in TEXT or JSONB."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_strip_nul(item) for item in value]
    if isinstance(value, dict):
        return {key: _strip_nul(item) for key, item in value.items()}
    return value


def upsert_dataset_catalog(session: Session, catalog: DatasetCatalog) -> None:
    """Insert or update a catalog, so a retried task does not create a duplicate.

    The caller owns the transaction.
    """
    # model_dump_json() writes NaN and infinity as null; JSONB rejects them otherwise.
    document = _strip_nul(json.loads(catalog.model_dump_json()))

    statement = insert(Dataset).values(
        s3_key=catalog.key,
        filename=document["filename"],
        file_type=catalog.file_type,
        row_count=catalog.row_count,
        column_count=catalog.column_count,
        catalog=document,
    )

    statement = statement.on_conflict_do_update(
        index_elements=[Dataset.s3_key],
        set_={
            "filename": statement.excluded.filename,
            "file_type": statement.excluded.file_type,
            "row_count": statement.excluded.row_count,
            "column_count": statement.excluded.column_count,
            "catalog": statement.excluded.catalog,
            "updated_at": func.now(),
        },
    )

    session.execute(statement)
