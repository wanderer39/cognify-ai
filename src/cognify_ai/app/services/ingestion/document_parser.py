import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict, cast

import pdfplumber
from mypy_boto3_s3.client import S3Client
from pdfplumber.page import Page
from pdfplumber.table import Table

from cognify_ai.app.core.exceptions import AppException
from cognify_ai.app.schemas.ingestion import Block, ParsedDocument, ParsedPage
from cognify_ai.app.services.ingestion.download_file import downloaded_object

logger = logging.getLogger(__name__)

BBox = tuple[float, float, float, float]
StyleKey = tuple[float, bool]

# A vertical gap larger than this fraction of the font size starts a new block.
PARAGRAPH_GAP = 0.8
# Minimum horizontal overlap ratio required to merge two lines into the same column.
COLUMN_OVERLAP_THRESHOLD = 0.35
# Horizontal gap tolerance when clustering column x-ranges.
COLUMN_GAP_TOLERANCE = 18.0


class PdfChar(TypedDict, total=False):
    """Subset of character attributes exposed by pdfminer/pdfplumber."""

    x0: float
    x1: float
    top: float
    bottom: float
    size: float
    fontname: str
    object_type: str


class PdfLine(TypedDict):
    """Text line dictionary returned by pdfplumber's extract_text_lines."""

    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    chars: list[PdfChar]


@dataclass(frozen=True)
class _ColumnSpan:
    """Horizontal bounds for a detected page column."""

    x0: float
    x1: float
    index: int


@dataclass
class _PositionedBlock:
    """Internal block wrapper carrying column metadata for reading-order sort."""

    column_index: int
    block: Block


def _center_in_bbox(obj: PdfChar, bbox: BBox) -> bool:
    """Check whether a PDF object's center lies inside a bounding box

    :param obj: Character or object dictionary with positional bounds
    :param bbox: Target bounding box ``(x0, top, x1, bottom)``
    :return: ``True`` if the object's center is inside ``bbox``, else ``False``
    """
    x0, top, x1, bottom = bbox
    cx = (float(obj["x0"]) + float(obj["x1"])) / 2.0
    cy = (float(obj["top"]) + float(obj["bottom"])) / 2.0
    return x0 <= cx <= x1 and top <= cy <= bottom


def _line_style(line: PdfLine) -> StyleKey:
    """Compute rounded font size and bold flag for a text line

    :param line: Extracted line dictionary containing character records
    :return: Tuple of ``(font_size, is_bold)``
    """
    chars = line["chars"]
    if not chars:
        return 0.0, False

    sizes = [float(char["size"]) for char in chars if char.get("size") is not None]
    font_size = round(max(sizes), 1) if sizes else 0.0

    bold_count = sum("bold" in str(char.get("fontname", "")).lower() for char in chars)
    is_bold = bold_count > len(chars) / 2.0

    return font_size, is_bold


def _horizontal_overlap_ratio(a_x0: float, a_x1: float, b_x0: float, b_x1: float) -> float:
    """Compute overlap length divided by the narrower span width

    :param a_x0: Left edge of first span
    :param a_x1: Right edge of first span
    :param b_x0: Left edge of second span
    :param b_x1: Right edge of second span
    :return: Overlap ratio in ``[0.0, 1.0]``
    """
    overlap = max(0.0, min(a_x1, b_x1) - max(a_x0, b_x0))
    min_width = max(1e-6, min(a_x1 - a_x0, b_x1 - b_x0))

    return overlap / min_width


def _detect_columns(lines: Sequence[PdfLine], table_boxes: Sequence[BBox]) -> list[_ColumnSpan]:
    """Cluster text lines and tables into left-to-right columns

    :param lines: Non-empty text lines on a page
    :param table_boxes: Bounding boxes of detected tables on the page
    :return: Ordered list of column spans
    """
    spans: list[tuple[float, float]] = (
        [(float(line["x0"]), float(line["x1"])) for line in lines] + [(box[0], box[2]) for box in table_boxes]
    )

    if not spans:
        return []

    sorted_spans = sorted(spans, key=lambda span: (span[0], span[1]))
    merged: list[list[float]] = [[sorted_spans[0][0], sorted_spans[0][1]]]

    for x0, x1 in sorted_spans[1:]:
        current = merged[-1]
        if x0 <= current[1] + COLUMN_GAP_TOLERANCE:
            current[1] = max(current[1], x1)
        else:
            merged.append([x0, x1])

    return [
        _ColumnSpan(x0=span[0], x1=span[1], index=idx)
        for idx, span in enumerate(merged)
    ]


def _assign_column(x0: float, x1: float, columns: Sequence[_ColumnSpan]) -> int:
    """Assign a horizontal span to the best-matching column index

    :param x0: Left coordinate of the block or line
    :param x1: Right coordinate of the block or line
    :param columns: Detected column spans
    :return: Zero-based column index
    """
    if not columns:
        return 0

    best_idx = 0
    best_score = -1.0
    center_x = (x0 + x1) / 2.0

    for col in columns:
        ratio = _horizontal_overlap_ratio(x0, x1, col.x0, col.x1)
        distance_penalty = 0.0 if col.x0 <= center_x <= col.x1 else 0.01 * abs(center_x - (col.x0 + col.x1) / 2.0)
        score = ratio - distance_penalty

        if score > best_score:
            best_score = score
            best_idx = col.index

    return best_idx


def _has_table_between(prev_bottom: float, curr_top: float, line_x0: float, line_x1: float, table_boxes: Sequence[BBox]) -> bool:
    """Check whether a table sits vertically between two lines in the same column

    :param prev_bottom: Bottom y-coordinate of the previous line
    :param curr_top: Top y-coordinate of the current line
    :param line_x0: Left x-coordinate of the current line
    :param line_x1: Right x-coordinate of the current line
    :param table_boxes: Bounding boxes of detected tables
    :return: ``True`` if a table separates the two lines, else ``False``
    """
    for box in table_boxes:
        t_x0, t_top, t_x1, t_bottom = box
        vertically_between = prev_bottom <= t_top and t_bottom <= curr_top
        horizontally_aligned = (_horizontal_overlap_ratio(line_x0, line_x1, t_x0, t_x1) >= COLUMN_OVERLAP_THRESHOLD)
        if vertically_between and horizontally_aligned:
            return True

    return False


def _text_blocks_for_column(lines: Sequence[PdfLine], table_boxes: Sequence[BBox], column_index: int) -> list[_PositionedBlock]:
    """Group neighboring lines within one column into positioned text blocks

    :param lines: Lines assigned to a single column, ordered top-to-bottom
    :param table_boxes: Bounding boxes of tables on the page
    :param column_index: Zero-based column index for sorting
    :return: List of positioned text blocks
    """
    if not lines:
        return []

    styled_lines: list[tuple[PdfLine, StyleKey]] = [(line, _line_style(line)) for line in lines]
    groups: list[list[tuple[PdfLine, StyleKey]]] = []

    for line, style in styled_lines:
        if not groups:
            groups.append([(line, style)])
            continue

        prev_line, prev_style = groups[-1][-1]
        font_size = style[0] if style[0] > 0 else prev_style[0]
        gap = float(line["top"]) - float(prev_line["bottom"])

        starts_block = (
            style != prev_style
            or gap > PARAGRAPH_GAP * max(font_size, 1.0)
            or _has_table_between(
            prev_bottom=float(prev_line["bottom"]),
            curr_top=float(line["top"]),
            line_x0=float(line["x0"]),
            line_x1=float(line["x1"]),
            table_boxes=table_boxes,
        )
        )

        if starts_block:
            groups.append([(line, style)])
        else:
            groups[-1].append((line, style))

    positioned: list[_PositionedBlock] = []

    for group in groups:
        first_line, first_style = group[0]
        last_line, _ = group[-1]
        block = Block(
            block_index=0,
            type="text",
            top=round(float(first_line["top"]), 2),
            bottom=round(float(last_line["bottom"]), 2),
            text="\n".join(line["text"] for line, _ in group),
            font_size=first_style[0],
            is_bold=first_style[1],
        )
        positioned.append(_PositionedBlock(column_index=column_index, block=block))

    return positioned


def _normalize_rotation(page: Page) -> Page:
    """Return a page view normalized to upright 0-degree orientation when rotated

    :param page: Source ``pdfplumber`` page
    :return: Upright page (or original page if already 0 degrees or unsupported)
    """
    rotation = int(getattr(page, "rotation", 0) or 0) % 360
    if rotation == 0:
        return page

    rotate_attr = getattr(page, "rotate", None)
    if callable(rotate_attr):
        rotate_fn = cast(Callable[[int], Page], rotate_attr)
        return rotate_fn(rotation)

    return page


def _build_table_blocks(tables: Sequence[Table], columns: Sequence[_ColumnSpan]) -> list[_PositionedBlock]:
    """Convert detected pdfplumber tables into positioned ``Block`` entries

    :param tables: Detected tables on a page
    :param columns: Detected page columns
    :return: Positioned table blocks
    """
    positioned: list[_PositionedBlock] = []
    for table in tables:
        x0, top, x1, bottom = table.bbox
        col_idx = _assign_column(float(x0), float(x1), columns)
        rows = [[(cell or "").strip() for cell in row] for row in table.extract()]
        block = Block(
            block_index=0,
            type="table",
            top=round(float(top), 2),
            bottom=round(float(bottom), 2),
            rows=rows,
        )
        positioned.append(_PositionedBlock(column_index=col_idx, block=block))

    return positioned


def _parse_page(page: Page) -> ParsedPage:
    """Extract ordered text and table blocks from a single PDF page

    :param page: ``pdfplumber`` page to parse
    :return: Parsed page representation with indexed blocks
    """
    upright_page = _normalize_rotation(page)
    found_tables: list[Table] = upright_page.find_tables()
    table_boxes: list[BBox] = [
        (float(t.bbox[0]), float(t.bbox[1]), float(t.bbox[2]), float(t.bbox[3]))
        for t in found_tables
    ]

    # Exclude characters belonging to tables so table content is not duplicated.
    body = upright_page.filter(
        lambda obj: obj.get("object_type") != "char" or not any(_center_in_bbox(cast(PdfChar, obj), box) for box in table_boxes),
    )

    raw_lines = body.extract_text_lines()
    lines: list[PdfLine] = [cast(PdfLine, line) for line in raw_lines if line.get("chars")]

    columns = _detect_columns(lines, table_boxes)
    lines_by_col: dict[int, list[PdfLine]] = {col.index: [] for col in columns} or {0: []}

    for line in lines:
        col_idx = _assign_column(float(line["x0"]), float(line["x1"]), columns)
        lines_by_col.setdefault(col_idx, []).append(line)

    positioned_blocks: list[_PositionedBlock] = []
    for col_idx, col_lines in lines_by_col.items():
        ordered_lines = sorted(col_lines, key=lambda ln: (float(ln["top"]), float(ln["x0"])))
        positioned_blocks.extend(_text_blocks_for_column(ordered_lines, table_boxes, col_idx))

    positioned_blocks.extend(_build_table_blocks(found_tables, columns))

    # Reading order: column-by-column left-to-right, then top-to-bottom within each column.
    positioned_blocks.sort(key=lambda item: (item.column_index, item.block.top))
    blocks = [item.block for item in positioned_blocks]
    for index, blk in enumerate(blocks):
        blk.block_index = index

    return ParsedPage(
        page_number=int(page.page_number),
        width=float(upright_page.width),
        height=float(upright_page.height),
        blocks=blocks,
    )


def parse_pdf_document(s3_client: S3Client, bucket: str, key: str) -> ParsedDocument:
    """Extract text, tables, and page metadata from a PDF stored in S3

    Downloads the object via a context manager, parses each page with rotation normalization and multi-column ordering,
    and raises ``AppException`` on unrecoverable PDF parsing errors.

    :param s3_client: S3 client used to fetch the object
    :param bucket: Source S3 bucket name
    :param key: Object key inside the S3 bucket
    :return: Structured ``ParsedDocument`` with pages and extraction warnings
    """
    with downloaded_object(s3_client, bucket, key) as path:
        try:
            with pdfplumber.open(path) as pdf:
                pages: list[ParsedPage] = []

                for page in pdf.pages:
                    pages.append(_parse_page(page))
                    page.close()

                raw_metadata = pdf.metadata or {}
                metadata = {str(name): str(value) for name, value in raw_metadata.items()}
        except Exception as exc:
            logger.exception("Failed to parse PDF %s", key)
            raise AppException(
                status_code=422,
                detail="Failed to parse PDF. It may be corrupt or password protected.",
                error_code="PDF_PARSE_FAILED",
            ) from exc

    warnings = [
        f"Page {page.page_number} has no extractable text (it may be scanned)."
        for page in pages
        if not page.blocks
    ]

    return ParsedDocument(
        key=key,
        filename=Path(key).name,
        page_count=len(pages),
        metadata=metadata,
        pages=pages,
        warnings=warnings,
    )
