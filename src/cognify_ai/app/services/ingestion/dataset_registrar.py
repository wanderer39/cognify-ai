import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict, cast

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
from mypy_boto3_s3.client import S3Client

from cognify_ai.app.core.exceptions import AppException
from cognify_ai.app.schemas.ingestion import ColumnCatalog, DatasetCatalog
from cognify_ai.app.services.ingestion.download_file import downloaded_object

logger = logging.getLogger(__name__)

SAMPLE_SIZE = 5
TOP_K_VALUES = 5
MAX_CATEGORICAL_DISTINCT = 50
MAX_VALUE_LENGTH = 100
DEFAULT_MEMORY_LIMIT = "512MB"
DEFAULT_THREADS = 2

DuckDBConfigValue = str | bool | int | float | list[str]
DuckDBConfig = dict[str, DuckDBConfigValue]

ScalarValue = str | int | float | bool | None

PARQUET_MAGIC = b"PAR1"
PARQUET_MIN_SIZE_BYTES = 12  # 4-byte header + 4-byte footer + 4-byte footer length


class _Queries(TypedDict):
    """SQL query builders used to inspect and profile registered datasets."""

    describe: Callable[[], str]
    row_count: Callable[[], str]
    column_stats: Callable[[str, str], str]
    column_samples: Callable[[str, int], str]
    top_values: Callable[[str, int], str]


QUERIES: _Queries = {
    "describe": lambda: "DESCRIBE dataset",
    "row_count": lambda: "SELECT count(*) FROM dataset",
    "column_stats": lambda column, mean_sql: (
        f"SELECT count({column}), count(DISTINCT {column}), "
        f"min({column})::VARCHAR, max({column})::VARCHAR, {mean_sql} FROM dataset"
    ),
    "column_samples": lambda column, limit: (
        f"SELECT DISTINCT {column}::VARCHAR FROM dataset "
        f"WHERE {column} IS NOT NULL ORDER BY 1 LIMIT {limit}"
    ),
    "top_values": lambda column, limit: (
        f"SELECT {column}::VARCHAR AS val, count(*) AS freq "
        f"FROM dataset WHERE {column} IS NOT NULL "
        f"GROUP BY 1 ORDER BY freq DESC, val ASC LIMIT {limit}"
    ),
}


@dataclass(frozen=True)
class _ColumnStats:
    """Aggregated statistics for a single dataset column."""

    non_null: int
    distinct: int
    minimum: str | None
    maximum: str | None
    mean: float | None


def _open_duckdb_connection(temp_directory: Path) -> duckdb.DuckDBPyConnection:
    """Create a configured DuckDB connection for dataset profiling

    :param temp_directory: Directory used by DuckDB for spill/temp files
    :return: Opened ``DuckDBPyConnection`` instance
    """
    config: DuckDBConfig = {
        "memory_limit": DEFAULT_MEMORY_LIMIT,
        "threads": DEFAULT_THREADS,
        "temp_directory": str(temp_directory),
    }

    return duckdb.connect(config=config)


def _load_parquet_dataset(con: duckdb.DuckDBPyConnection, path: Path) -> dict[str, pa.Field]:
    """Register a Parquet file as a ``dataset`` view and return its Arrow fields

    :param con: Active DuckDB connection
    :param path: Local path to the downloaded Parquet file
    :return: Mapping of column names to PyArrow ``Field`` metadata
    """
    relation = con.read_parquet(str(path))
    projection: list[str] = []

    # Read NaN as NULL so it counts as empty in every statistic.
    # The text comparison is deliberate: isnan() missed NaN in a FLOAT column read from Parquet.
    for name, data_type in zip(relation.columns, relation.types):
        column = _quote(name)
        if str(data_type) in ("FLOAT", "DOUBLE"):
            projection.append(f"CASE WHEN {column}::VARCHAR IN ('nan', '-nan') THEN NULL ELSE {column} END AS {column}")
        else:
            projection.append(column)

    relation.project(", ".join(projection)).create_view("dataset")
    schema = pq.read_schema(path)

    return {field.name: field for field in schema}


def _validate_parquet_magic_bytes(path: Path, size_bytes: int) -> None:
    """Verify Parquet header and footer magic bytes before opening DuckDB

    :param path: Local path to the downloaded file
    :param size_bytes: File size in bytes
    """
    if size_bytes < PARQUET_MIN_SIZE_BYTES:
        raise duckdb.InvalidInputException("File is too small to be a valid Parquet file")

    with path.open("rb") as handle:
        header = handle.read(len(PARQUET_MAGIC))
        handle.seek(-len(PARQUET_MAGIC), 2)
        footer = handle.read(len(PARQUET_MAGIC))

    if header != PARQUET_MAGIC or footer != PARQUET_MAGIC:
        raise duckdb.InvalidInputException("File is not a valid Parquet file")


def _quote(identifier: str) -> str:
    """Quote a column identifier originating from an untrusted file

    :param identifier: Raw column name
    :return: Double-quoted SQL identifier with internal quotes escaped
    """
    escaped = identifier.replace('"', '""')
    return f'"{escaped}"'


def _clip(value: ScalarValue) -> str | None:
    """Clip a scalar value to ``MAX_VALUE_LENGTH`` characters

    :param value: Scalar value or ``None``
    :return: Truncated string representation, or ``None`` if input is ``None``
    """
    if value is None:
        return None

    return str(value)[:MAX_VALUE_LENGTH]


def _format_top_values(top_values: list[tuple[str, int]]) -> str | None:
    """Format top categorical value frequencies for catalog notes

    :param top_values: List of ``(value, count)`` pairs ordered by frequency
    :return: Formatted summary string, or ``None`` if empty
    """
    if not top_values:
        return None

    formatted = ", ".join(f"{val} ({freq})" for val, freq in top_values)

    return f"Top values: {formatted}."


def _column_notes(row_count: int, non_null: int, distinct: int, top_values: list[tuple[str, int]]) -> str | None:
    """Build concise profiling notes to help downstream SQL generation

    :param row_count: Total number of rows in the dataset
    :param non_null: Number of non-null values in the column
    :param distinct: Number of distinct non-null values in the column
    :param top_values: Top frequency pairs for categorical columns
    :return: Summary note string, or ``None`` when no note applies
    """

    if row_count == 0:
        return None
    if non_null == 0:
        return "Every value is empty."

    notes: list[str] = []
    if non_null < row_count:
        notes.append(f"{row_count - non_null} of {row_count} values are empty.")
    if distinct == 1:
        notes.append("Holds a single distinct value.")
    elif distinct == row_count:
        notes.append("Every value is unique; possible identifier.")

    top_summary = _format_top_values(top_values)
    if top_summary is not None:
        notes.append(top_summary)

    return " ".join(notes) or None


def _is_numeric_arrow_type(arrow_type: pa.DataType) -> bool:
    """Check whether a PyArrow data type is numeric and non-nested

    :param arrow_type: PyArrow ``DataType`` to inspect
    :return: ``True`` if integer, floating, or decimal, else ``False``
    """

    if pa.types.is_nested(arrow_type):
        return False

    return pa.types.is_integer(arrow_type) or pa.types.is_floating(arrow_type) or pa.types.is_decimal(arrow_type)


def _is_numeric_column(data_type: str, arrow_field: pa.Field | None) -> bool:
    """Determine whether a column is numeric using PyArrow type predicates

    :param data_type: DuckDB column type string
    :param arrow_field: Optional PyArrow ``Field`` from Parquet schema metadata
    :return: ``True`` if numeric, else ``False``
    """
    normalized = data_type.strip().upper()
    if normalized.endswith("]") or "LIST" in normalized or "STRUCT" in normalized:
        return False

    if arrow_field is not None:
        return _is_numeric_arrow_type(arrow_field.type)

    return False


def _fetch_column_stats(con: duckdb.DuckDBPyConnection, quoted_column: str, is_numeric: bool) -> _ColumnStats:
    """Execute aggregate statistics query for a single column

    :param con: Active DuckDB connection
    :param quoted_column: Escaped SQL column identifier
    :param is_numeric: Whether to compute ``avg`` for the column
    :return: Populated ``_ColumnStats`` record
    """

    mean_sql = f"avg({quoted_column})" if is_numeric else "NULL"
    row = con.execute(QUERIES["column_stats"](quoted_column, mean_sql)).fetchone()
    if row is None:
        return _ColumnStats(non_null=0, distinct=0, minimum=None, maximum=None, mean=None)

    non_null = int(row[0] or 0)
    distinct = int(row[1] or 0)
    minimum = _clip(cast(ScalarValue, row[2]))
    maximum = _clip(cast(ScalarValue, row[3]))
    raw_mean = cast(ScalarValue, row[4])
    mean = None if raw_mean is None else float(raw_mean)

    return _ColumnStats(non_null=non_null, distinct=distinct, minimum=minimum, maximum=maximum, mean=mean)


def _fetch_top_values(con: duckdb.DuckDBPyConnection, quoted_column: str, distinct: int, is_numeric: bool) -> list[tuple[str, int]]:
    """Fetch top value frequencies for low-cardinality categorical columns

    :param con: Active DuckDB connection
    :param quoted_column: Escaped SQL column identifier
    :param distinct: Distinct non-null value count for the column
    :param is_numeric: Whether the column is numeric
    :return: List of ``(clipped_value, frequency)`` tuples
    """
    if is_numeric or distinct <= 1 or distinct > MAX_CATEGORICAL_DISTINCT:
        return []

    rows = con.execute(QUERIES["top_values"](quoted_column, TOP_K_VALUES)).fetchall()
    top_values: list[tuple[str, int]] = []

    for raw_val, raw_freq in rows:
        clipped = _clip(cast(ScalarValue, raw_val))
        if clipped is not None:
            top_values.append((clipped, int(raw_freq or 0)))

    return top_values


def _profile_column(
    con: duckdb.DuckDBPyConnection,
    name: str,
    data_type: str,
    row_count: int,
    arrow_field: pa.Field | None,
) -> ColumnCatalog:
    """Compute catalog metadata, statistics, and sample values for one column

    :param con: Active DuckDB connection
    :param name: Column name
    :param data_type: DuckDB data type string
    :param row_count: Total rows in ``dataset``
    :param arrow_field: Optional PyArrow field metadata
    :return: Populated ``ColumnCatalog`` entry
    """
    quoted = _quote(name)
    is_numeric = _is_numeric_column(data_type, arrow_field)
    stats = _fetch_column_stats(con, quoted, is_numeric)
    top_values = _fetch_top_values(con, quoted, stats.distinct, is_numeric)

    sample_rows = con.execute(QUERIES["column_samples"](quoted, SAMPLE_SIZE)).fetchall()
    samples: list[str] = []
    for sample_row in sample_rows:
        clipped = _clip(cast(ScalarValue, sample_row[0]))
        if clipped is not None:
            samples.append(clipped)

    return ColumnCatalog(
        name=name,
        data_type=data_type,
        null_count=max(0, row_count - stats.non_null),
        distinct_count=stats.distinct,
        min_value=stats.minimum,
        max_value=stats.maximum,
        mean=stats.mean,
        sample_values=samples,
        notes=_column_notes(row_count, stats.non_null, stats.distinct, top_values),
    )


def register_dataset(s3_client: S3Client, bucket: str, key: str) -> DatasetCatalog:
    """Inspect a Parquet file in S3 and build its catalog entry

    Downloads the file temporarily, loads it into DuckDB alongside PyArrow schema metadata, and profiles every column.

    :param s3_client: S3 client used to fetch the object
    :param bucket: Source S3 bucket name
    :param key: Object key inside the S3 bucket
    :return: Catalog metadata describing the dataset and its columns
    """
    file_type = Path(key).suffix.lower().lstrip(".")
    if file_type != "parquet":
        raise ValueError(f"Unsupported dataset type: {file_type}")

    with downloaded_object(s3_client, bucket, key) as path:
        size_bytes = path.stat().st_size

        try:
            if size_bytes == 0:
                raise duckdb.InvalidInputException("File is empty")

            _validate_parquet_magic_bytes(path, size_bytes)

            with _open_duckdb_connection(path.parent) as con:
                arrow_fields = _load_parquet_dataset(con, path)

                schema_rows = con.execute(QUERIES["describe"]()).fetchall()
                count_row = con.execute(QUERIES["row_count"]()).fetchone()
                row_count = int(count_row[0]) if count_row is not None else 0

                columns = [
                    _profile_column(
                        con=con,
                        name=str(row[0]),
                        data_type=str(row[1]),
                        row_count=row_count,
                        arrow_field=arrow_fields.get(str(row[0])),
                    )
                    for row in schema_rows
                ]
        except duckdb.Error as exc:
            logger.exception("Failed to register dataset %s", key)
            raise AppException(status_code=422, detail="Failed to read dataset.", error_code="DATASET_READ_FAILED") from exc

    description = ", ".join(f"{column.name} ({column.data_type})" for column in columns)

    return DatasetCatalog(
        key=key,
        filename=Path(key).name,
        file_type=file_type,
        size_bytes=size_bytes,
        row_count=row_count,
        column_count=len(columns),
        schema_description=description,
        columns=columns,
    )
