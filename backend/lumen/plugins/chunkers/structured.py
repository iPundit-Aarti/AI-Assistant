"""Structured chunker: follows the document's headings (DESIGN §8.5).

- Every heading starts a new chunk, so no chunk crosses a heading (top-level or not).
  The chunk's `heading` is the heading path, like "Travel policy > Hotels > Limits".
- Inside a section, paragraphs, lists and code are grouped until about 500 tokens;
  no chunk is over 800. A longer block is split by sentences (paragraphs) or lines
  (lists, code), and a sentence or line over 800 tokens by size.
- When a section needs several chunks, each one starts with the last sentence of
  the previous one (if that sentence is short), never across headings.
- A table is its own chunk; a table over 800 tokens is split by rows, repeating
  its header row and separator in every part.
- Tokens are counted with tiktoken `cl100k_base` (approximate counts are fine).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import tiktoken

from lumen.plugins.registry import register_chunker
from lumen.plugins.types import Block, Chunk, Chunker

TARGET_TOKENS = 500
MAX_TOKENS = 800
MAX_OVERLAP_TOKENS = 125  # longer last sentences are not repeated

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_TABLE_SEPARATOR = re.compile(r"^\|?\s*:?-{3,}")


@lru_cache(maxsize=1)
def _encoding() -> tiktoken.Encoding:
    return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    """Number of cl100k_base tokens in `text` (special-token text counts as plain text)."""
    return len(_encoding().encode(text, disallowed_special=()))


def split_by_size(text: str, limit: int) -> list[str]:
    """Cut `text` into pieces of at most `limit` tokens, at spaces where possible."""
    pieces = []
    while text:
        if count_tokens(text) <= limit:
            pieces.append(text)
            break
        cut = max(1, len(text) * limit // count_tokens(text))
        while cut > 1 and count_tokens(text[:cut]) > limit:
            cut = cut * 9 // 10
        space = text.rfind(" ", cut // 2, cut)
        if space > 0:
            cut = space
        pieces.append(text[:cut])
        text = text[cut:].lstrip()
    return [p for p in (piece.strip() for piece in pieces) if p]


def group_units(units: list[str], joiner: str, limit: int) -> list[str]:
    """Join units (sentences or lines) into pieces of at most `limit` tokens."""
    pieces: list[str] = []
    current = ""
    for unit in units:
        if count_tokens(unit) > MAX_TOKENS:
            if current:
                pieces.append(current)
                current = ""
            pieces += split_by_size(unit, MAX_TOKENS)
            continue
        candidate = f"{current}{joiner}{unit}" if current else unit
        if current and count_tokens(candidate) > limit:
            pieces.append(current)
            current = unit
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def split_block_text(block: Block) -> list[str]:
    """A block's text as pieces of at most 800 tokens (unchanged if it already fits)."""
    text = block.text.strip()
    if count_tokens(text) <= MAX_TOKENS:
        return [text]
    if block.type == "paragraph":
        return group_units(_SENTENCE_END.split(text), " ", TARGET_TOKENS)
    return group_units(text.splitlines(), "\n", TARGET_TOKENS)


def split_table(text: str) -> list[str]:
    """A Markdown table as parts of at most 800 tokens, each with the header rows."""
    text = text.strip()
    if count_tokens(text) <= MAX_TOKENS:
        return [text]
    lines = text.splitlines()
    has_header = len(lines) > 2 and bool(_TABLE_SEPARATOR.match(lines[1].strip()))
    header = "\n".join(lines[:2]) if has_header else ""
    rows = lines[2:] if has_header else lines
    if count_tokens(header) > MAX_TOKENS // 2:  # a header that big can't be repeated
        header = ""
        rows = lines
    room = MAX_TOKENS - count_tokens(header) - 2
    parts: list[str] = []
    current: list[str] = []
    for row in rows:
        pieces = split_by_size(row, room) if count_tokens(row) > room else [row]
        for piece in pieces:
            candidate = "\n".join([*current, piece])
            if current and count_tokens(candidate) > room:
                parts.append("\n".join(current))
                current = [piece]
            else:
                current.append(piece)
    if current:
        parts.append("\n".join(current))
    return [f"{header}\n{part}" if header else part for part in parts]


def last_sentence(text: str) -> str | None:
    """The last sentence of a chunk, if it is short enough to repeat."""
    tail = text.rstrip().rsplit("\n", 1)[-1]
    sentence = _SENTENCE_END.split(tail)[-1].strip()
    if sentence and count_tokens(sentence) <= MAX_OVERLAP_TOKENS:
        return sentence
    return None


@dataclass
class _Heading:
    level: int
    text: str
    used: bool = False  # True once a chunk carries this heading in its path


class _Builder:
    """Collects the chunks of one document, section by section."""

    def __init__(self) -> None:
        self.chunks: list[tuple[str, str | None, int | None]] = []  # text, heading, page
        self.headings: list[_Heading] = []
        self.current = ""
        self.page: int | None = None
        self.overlap: str | None = None

    def path(self) -> str | None:
        return " > ".join(h.text for h in self.headings) or None

    def emit(self, text: str, page: int | None) -> None:
        for heading in self.headings:
            heading.used = True
        self.chunks.append((text, self.path(), page))

    def flush(self) -> None:
        if self.current:
            self.emit(self.current, self.page)
            self.overlap = last_sentence(self.current)
        self.current, self.page = "", None

    def start_section(self, level: int, text: str) -> None:
        """A heading: close the open chunk, then put the heading on the path."""
        self.flush()
        self.overlap = None
        while self.headings and self.headings[-1].level >= level:
            self.close_heading()
        self.headings.append(_Heading(level, text))

    def close_heading(self) -> None:
        """Leave a heading; one with nothing under it becomes a chunk of its own."""
        if not self.headings[-1].used:
            self.emit(self.headings[-1].text, None)
        self.headings.pop()

    def add_text(self, piece: str, page: int | None) -> None:
        """Add a paragraph, list or code piece (at most 800 tokens) to the open chunk."""
        if self.current:
            candidate = f"{self.current}\n\n{piece}"
            if count_tokens(candidate) <= TARGET_TOKENS:
                self.current = candidate
                return
            self.flush()
        start = piece
        if self.overlap and count_tokens(f"{self.overlap} {piece}") <= MAX_TOKENS:
            start = f"{self.overlap} {piece}"
        self.current, self.page = start, page

    def add_table(self, text: str, page: int | None) -> None:
        """A table (or its parts) as chunks of their own."""
        self.flush()
        for part in split_table(text):
            self.emit(part, page)
        self.overlap = None

    def finish(self) -> list[tuple[str, str | None, int | None]]:
        self.flush()
        while self.headings:
            self.close_heading()
        return self.chunks


@register_chunker("structured")
class StructuredChunker(Chunker):
    """The default chunker (DESIGN §8.5)."""

    def split(self, blocks: list[Block], title: str) -> list[Chunk]:
        """The chunks of one document, numbered from 0. `title` is not repeated in them."""
        builder = _Builder()
        for block in blocks:
            text = block.text.strip()
            if not text:
                continue
            if block.type == "heading":
                builder.start_section(block.level or 1, " ".join(text.split()))
            elif block.type == "table":
                builder.add_table(text, block.page)
            else:
                for piece in split_block_text(block):
                    builder.add_text(piece, block.page)
        return [
            Chunk(position=n, text=text, token_count=count_tokens(text), heading=heading, page=page)
            for n, (text, heading, page) in enumerate(builder.finish())
        ]
