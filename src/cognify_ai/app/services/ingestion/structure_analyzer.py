"""Label parsed PDF blocks as headings, paragraphs, lists, or tables and build a section tree."""

import logging
import re
from collections import Counter
from dataclasses import dataclass

from cognify_ai.app.schemas.ingestion import Block, Element, ParsedDocument, Section, StructuredDocument

logger = logging.getLogger(__name__)

# A font this much larger than body text marks a heading.
HEADING_SIZE_RATIO = 1.15
MAX_HEADING_CHARS = 150
MAX_HEADING_LINES = 3
# Page fraction at the top and bottom where running headers and footers sit.
MARGIN_RATIO = 0.08
MIN_PAGES_FOR_REPEAT = 3

LIST_MARKER = re.compile(r"^\s*(?:[•‣◦▪●■*]|[-–](?=\s)|\(cid:\d+\)|\(?\d{1,3}[.)]|\(?[a-z]\))\s+")
# Bullet glyphs, including the "(cid:N)" left by fonts without a text mapping.
BULLET_GLYPH = re.compile(r"^\s*(?:[•‣◦▪●■]|\(cid:\d+\))\s*")
SECTION_NUMBER = re.compile(r"^(\d+(?:\.\d+)*)[.)]?\s+\S")
SENTENCE_END = (".", "!", "?", ":", ";")

StyleKey = tuple[float, bool, int]


@dataclass(frozen=True)
class _PageBlock:
    page_number: int
    page_height: float
    block: Block


def _size(block: Block) -> float:
    """Font size rounded to half a point, so near-identical sizes group together."""
    return round((block.font_size or 0.0) * 2) / 2


def _body_font_size(blocks: list[_PageBlock]) -> float:
    """Return the font size that covers the most characters."""
    weights: Counter[float] = Counter()
    for item in blocks:
        if item.block.type == "text" and _size(item.block) > 0:
            weights[_size(item.block)] += len(item.block.text)

    return weights.most_common(1)[0][0] if weights else 0.0


def _margin_signature(item: _PageBlock, body_size: float) -> str | None:
    """Text of a block in the page margin with digits masked, or ``None`` for body content."""
    block = item.block
    in_margin = (block.bottom <= item.page_height * MARGIN_RATIO
                 or block.top >= item.page_height * (1 - MARGIN_RATIO))
    if block.type != "text" or not in_margin or _size(block) > body_size:
        return None

    return re.sub(r"\d+", "#", block.text.strip().lower())


def _remove_running_headers(blocks: list[_PageBlock], body_size: float, page_count: int) -> list[_PageBlock]:
    """Drop headers, footers, and page numbers that repeat on at least half of the pages."""
    if page_count < MIN_PAGES_FOR_REPEAT:
        return blocks

    pages_by_signature: dict[str, set[int]] = {}
    for item in blocks:
        signature = _margin_signature(item, body_size)
        if signature is not None:
            pages_by_signature.setdefault(signature, set()).add(item.page_number)

    threshold = max(MIN_PAGES_FOR_REPEAT, page_count / 2)
    repeated = {signature for signature, pages in pages_by_signature.items() if len(pages) >= threshold}

    return [item for item in blocks if _margin_signature(item, body_size) not in repeated]


def _join_lines(lines: list[str]) -> str:
    """Join wrapped lines, keeping words that were hyphenated across a line break together."""
    text = ""
    for line in (line.strip() for line in lines):
        if not text:
            text = line
        elif text.endswith("-") and len(text) > 1 and text[-2].isalpha() and line[:1].islower():
            # Keeps the hyphen: "year-\nend" must not become "yearend".
            text += line
        else:
            text += f" {line}"

    return text


def _heading_key(block: Block, body_size: float) -> StyleKey | None:
    """Return ``(size, is_bold, number_depth)`` when a block looks like a heading, else ``None``."""
    lines = block.text.strip().splitlines()
    text = _join_lines(lines)
    if (block.type != "text" or not text or len(lines) > MAX_HEADING_LINES
            or len(text) > MAX_HEADING_CHARS or not any(char.isalpha() for char in text)):
        return None

    size = _size(block)
    larger = body_size > 0 and size >= body_size * HEADING_SIZE_RATIO
    bold = block.is_bold and size >= body_size and len(lines) == 1 and not text.endswith((".", ",", ";", ":"))
    if not (larger or bold) or (not larger and LIST_MARKER.match(text) and not SECTION_NUMBER.match(text)):
        return None

    number = SECTION_NUMBER.match(text)
    depth = number.group(1).count(".") + 1 if number else 1

    return size, block.is_bold, depth


def _list_elements(block: Block, page_number: int) -> list[Element]:
    """Split a text block into a lead-in paragraph and/or a list."""
    lines = [line for line in block.text.splitlines() if line.strip()]
    first = next((i for i, line in enumerate(lines) if LIST_MARKER.match(line)), None)

    # A marker in the middle of a sentence is a wrapped line, not the start of a list.
    if first is None or (first > 0 and not lines[first - 1].rstrip().endswith((".", ":"))):
        return [Element(type="paragraph", page_numbers=[page_number], text=_join_lines(lines))] if lines else []

    elements: list[Element] = []
    if first > 0:
        elements.append(Element(type="paragraph", page_numbers=[page_number], text=_join_lines(lines[:first])))

    items: list[list[str]] = []
    for line in lines[first:]:
        if LIST_MARKER.match(line):
            items.append([line])
        else:
            items[-1].append(line)

    elements.append(Element(type="list", page_numbers=[page_number], items=[BULLET_GLYPH.sub("- ", _join_lines(item)) for item in items]))

    return elements


def _append(section: Section, element: Element) -> None:
    """Add an element, merging lists and content that continues onto the next page."""
    previous = section.elements[-1] if section.elements else None

    if previous is not None and previous.type == element.type:
        next_page = element.page_numbers[0] == previous.page_numbers[-1] + 1
        pages = sorted(set(previous.page_numbers + element.page_numbers))

        if element.type == "list" and (next_page or element.page_numbers[0] == previous.page_numbers[-1]):
            previous.items.extend(element.items)
            previous.page_numbers = pages
            return

        if (element.type == "paragraph" and next_page
                and not previous.text.endswith(SENTENCE_END) and element.text[:1].islower()):
            previous.text = _join_lines([previous.text, element.text])
            previous.page_numbers = pages
            return

        # Only a repeated header row is strong enough evidence that a table continues.
        if element.type == "table" and next_page and element.rows[:1] == previous.rows[:1]:
            previous.rows.extend(element.rows[1:])
            previous.page_numbers = pages
            return

    section.elements.append(element)


def _heading_rank(key: StyleKey) -> tuple[float, bool, int]:
    """Sort order for heading styles: the lowest value is the top level."""
    size, is_bold, depth = key
    return -size, not is_bold, depth

def analyze_structure(document: ParsedDocument) -> StructuredDocument:
    """Build a section tree from a parsed document.

    Headings are detected from font size and weight, so a PDF whose headings look exactly
    like body text yields a single untitled section.

    :param document: Output of the document parser
    :return: Section tree with paragraphs, lists, and tables in reading order
    """
    blocks = [
        _PageBlock(page.page_number, page.height, block)
        for page in document.pages
        for block in page.blocks
    ]
    body_size = _body_font_size(blocks)
    blocks = _remove_running_headers(blocks, body_size, document.page_count)

    keys = [_heading_key(item.block, body_size) for item in blocks]
    unique_keys: set[StyleKey] = {key for key in keys if key is not None}
    # Bigger first, then bold, then shallower numbering.
    ranked = sorted(unique_keys, key=_heading_rank)
    levels = {key: level for level, key in enumerate(ranked, start=1)}

    root = Section()
    stack = [root]

    for item, key in zip(blocks, keys):
        block = item.block

        if key is not None:
            level = levels[key]
            while stack[-1].level >= level:
                stack.pop()
            section = Section(title=_join_lines(block.text.splitlines()), level=level, page_number=item.page_number)
            stack[-1].children.append(section)
            stack.append(section)
        elif block.type == "table":
            rows = [row for row in block.rows if any(cell.strip() for cell in row)]
            if rows:
                _append(stack[-1], Element(type="table", page_numbers=[item.page_number], rows=rows))
        else:
            for element in _list_elements(block, item.page_number):
                _append(stack[-1], element)

    warnings = list(document.warnings)
    if blocks and not ranked:
        warnings.append("No headings detected; the document is treated as a single section.")

    logger.info("Analyzed structure of %s (%d heading levels)", document.key, len(ranked))

    return StructuredDocument(
        key=document.key,
        filename=document.filename,
        page_count=document.page_count,
        root=root,
        warnings=warnings,
    )
