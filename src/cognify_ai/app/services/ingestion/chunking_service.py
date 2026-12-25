"""Split a section tree into chunks along natural boundaries.

- Heading detector: every chunk starts with its section path, so a heading stays with its text.
- Boundary detector: splits between paragraphs and list items, then sentences, then words.
- Table preserver: a table stays whole if it fits; otherwise it splits between rows and repeats the header.
"""

import logging
import math
import re
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from cognify_ai.app.schemas.ingestion import Chunk, Element, Section, StructuredDocument

logger = logging.getLogger(__name__)

MIN_TOKENS = 256
MAX_TOKENS = 512
# Room left for content even when the section path is very long.
MIN_BODY_TOKENS = 64

SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+")

TokenCounter = Callable[[str], int]


def _estimate_tokens(text: str) -> int:
    """Approximate the token count without loading a model-specific tokenizer."""
    return max(math.ceil(len(text.split()) * 4 / 3), math.ceil(len(text) / 4))


@dataclass(frozen=True)
class _Part:
    """A run of content from one section."""

    path: tuple[str, ...]
    body: str
    pages: frozenset[int]
    has_table: bool = False


def document_id_for(key: str) -> str:
    """Stable ID, so re-ingesting the same object updates rows instead of duplicating them."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, key))


def _walk(section: Section, path: tuple[str, ...]) -> Iterator[tuple[Section, tuple[str, ...]]]:
    if section.title:
        path = (*path, section.title)
    yield section, path
    for child in section.children:
        yield from _walk(child, path)


def _pack(units: list[str], separator: str, budget: int, count: TokenCounter) -> list[str]:
    """Greedily join units into pieces of at most ``budget`` tokens."""
    pieces: list[str] = []
    for unit in units:
        if pieces and count(f"{pieces[-1]}{separator}{unit}") <= budget:
            pieces[-1] = f"{pieces[-1]}{separator}{unit}"
        else:
            pieces.append(unit)

    return pieces


def _split_text(text: str, budget: int, count: TokenCounter) -> list[str]:
    """Split oversized prose at sentence boundaries, falling back to words, then characters."""
    if count(text) <= budget:
        return [text]

    units: list[str] = []
    for sentence in SENTENCE_BOUNDARY.split(text):
        if count(sentence) <= budget:
            units.append(sentence)
            continue
        words: list[str] = []
        for word in sentence.split():
            if count(word) <= budget:
                words.append(word)
            else:
                words.extend(word[i:i + budget] for i in range(0, len(word), budget))
        units.extend(_pack(words, " ", budget, count))

    return _pack(units, " ", budget, count)


def _table_row(row: list[str]) -> str:
    cells = (cell.replace("\n", " ").replace("|", "\\|") for cell in row)
    return f"| {' | '.join(cells)} |"


def _split_table(rows: list[list[str]], budget: int, count: TokenCounter) -> list[str]:
    """Render a table as Markdown, splitting between rows only. A huge single row stays whole."""
    header = f"{_table_row(rows[0])}\n|{'---|' * len(rows[0])}"
    pieces: list[str] = []
    current = header

    for row in map(_table_row, rows[1:]):
        if current != header and count(f"{current}\n{row}") > budget:
            pieces.append(current)
            current = header
        current = f"{current}\n{row}"

    pieces.append(current)

    return pieces


def _element_pieces(element: Element, budget: int, count: TokenCounter) -> list[str]:
    if element.type == "table":
        return _split_table(element.rows, budget, count)
    if element.type == "list":
        items = [piece for item in element.items for piece in _split_text(item, budget, count)]
        return _pack(items, "\n", budget, count)

    return _split_text(element.text, budget, count)


def _common_path(parts: list[_Part]) -> tuple[str, ...]:
    common = parts[0].path
    for part in parts[1:]:
        size = 0
        while size < min(len(common), len(part.path)) and common[size] == part.path[size]:
            size += 1
        common = common[:size]

    return common


def _render(parts: list[_Part]) -> str:
    """Join parts under their shared section path, labeling any deeper headings once."""
    common = _common_path(parts)
    blocks = [" > ".join(common)] if common else []
    previous: tuple[str, ...] = common

    for part in parts:
        if part.path != previous and part.path[len(common):]:
            blocks.append(" > ".join(part.path[len(common):]))
        previous = part.path
        if part.body:
            blocks.append(part.body)

    return "\n\n".join(blocks)


def _section_groups(section: Section, path: tuple[str, ...], max_tokens: int, count: TokenCounter) -> list[list[_Part]]:
    """Pack one section's own content into groups that each fit in a chunk."""
    if not section.elements:
        # A heading with nothing under it at all is still content worth keeping.
        if section.title and not section.children:
            return [[_Part(path, "", frozenset({section.page_number}))]]
        return []

    budget = max(MIN_BODY_TOKENS, max_tokens - count(" > ".join(path)) - 2)
    groups: list[list[_Part]] = []

    for element in section.elements:
        for body in _element_pieces(element, budget, count):
            part = _Part(path, body, frozenset(element.page_numbers), element.type == "table")
            if groups and count(_render([*groups[-1], part])) <= max_tokens:
                groups[-1].append(part)
            else:
                groups.append([part])

    return groups


def chunk_document(
    document: StructuredDocument,
    min_tokens: int = MIN_TOKENS,
    max_tokens: int = MAX_TOKENS,
    count: TokenCounter = _estimate_tokens,
) -> list[Chunk]:
    """Turn a structured document into ordered, citable chunks.

    Chunks under ``min_tokens`` merge with a neighbor when both sit under a shared heading
    and the result fits. Smaller chunks remain where merging would mix unrelated sections.

    :param document: Output of the structure analyzer
    :param min_tokens: Size below which a chunk tries to merge
    :param max_tokens: Upper limit, exceeded only by a single table row or a very long section path
    :param count: Token counter; pass the embedding model's tokenizer for exact limits
    :return: Chunks in reading order
    """
    merged: list[list[_Part]] = []

    for section, path in _walk(document.root, ()):
        for group in _section_groups(section, path, max_tokens, count):
            if merged:
                previous = merged[-1]
                candidate = [*previous, *group]
                related = previous[-1].path == group[0].path or bool(_common_path(candidate))
                small = min(count(_render(previous)), count(_render(group))) < min_tokens
                if related and small and count(_render(candidate)) <= max_tokens:
                    merged[-1] = candidate
                    continue
            merged.append(group)

    document_id = document_id_for(document.key)
    chunks: list[Chunk] = []

    for index, parts in enumerate(merged):
        text = _render(parts)
        chunks.append(Chunk(
            chunk_id=str(uuid.uuid5(uuid.UUID(document_id), str(index))),
            document_id=document_id,
            chunk_index=index,
            text=text,
            token_count=count(text),
            page_numbers=sorted(frozenset().union(*(part.pages for part in parts))),
            section_path=list(_common_path(parts)),
            contains_table=any(part.has_table for part in parts),
        ))

    logger.info("Chunked %s into %d chunks", document.key, len(chunks))

    return chunks
