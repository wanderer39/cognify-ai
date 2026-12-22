import psycopg
from psycopg.types.json import Jsonb

from cognify_ai.app.schemas.ingestion import DatasetCatalog

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS datasets (
    s3_key       TEXT PRIMARY KEY,
    filename     TEXT NOT NULL,
    file_type    TEXT NOT NULL,
    row_count    BIGINT NOT NULL,
    column_count INTEGER NOT NULL,
    catalog      JSONB NOT NULL,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""

# Upsert, so a retried Celery task does not create a duplicate record.
UPSERT = """
INSERT INTO datasets (s3_key, filename, file_type, row_count, column_count, catalog)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (s3_key) DO UPDATE SET
    filename = EXCLUDED.filename,
    file_type = EXCLUDED.file_type,
    row_count = EXCLUDED.row_count,
    column_count = EXCLUDED.column_count,
    catalog = EXCLUDED.catalog,
    updated_at = now()
"""


def save_dataset_catalog(database_url: str, catalog: DatasetCatalog) -> None:
    """Insert or update a dataset catalog. The rows themselves stay in S3."""
    with psycopg.connect(database_url) as connection:
        connection.execute(CREATE_TABLE)
        connection.execute(
            UPSERT,
            (
                catalog.key,
                catalog.filename,
                catalog.file_type,
                catalog.row_count,
                catalog.column_count,
                Jsonb(catalog.model_dump()),
            ),
        )
