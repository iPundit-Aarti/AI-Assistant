"""The CPU-heavy steps of processing one document (DESIGN §8.1), as plain functions that
run in the worker's process pool (`lumen.jobs.pool`): extracting text (Docling) and
screening, redacting and chunking it (Presidio, tiktoken). They take and return plain
data classes, which travel between processes."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from lumen.config import Settings
from lumen.plugins.registry import (
    ExtractionError,
    extract_with_fallback,
    load_plugins,
    make_chunker,
    make_pii_screener,
)
from lumen.plugins.types import Block, Chunk, Findings, ReviewPreview

SEPARATOR = "\n\n"  # between blocks in the text that is hashed and screened
REVIEW_PREVIEW_LIMIT = 12_000


@dataclass(frozen=True)
class Prepared:
    """The result of screening and chunking one document's text."""

    pii_status: str  # clean | redacted | held | approved (allow, or a reviewer approved it)
    findings: Findings | None  # None when not screened
    chunks: list[Chunk]  # empty when held
    review_preview: ReviewPreview | None = None


def extract(path: str, mime: str, settings: Settings) -> list[Block]:
    """The file's blocks (Docling, then the plain fallback). ExtractionError if none
    works or the file holds no text."""
    load_plugins()
    blocks = [b for b in extract_with_fallback(Path(path), mime, settings) if b.text.strip()]
    if not blocks:
        raise ExtractionError("No text was found in the file (an image without readable text?)")
    return blocks


def full_text(blocks: list[Block]) -> str:
    """The document's text as screened and hashed."""
    return SEPARATOR.join(block.text for block in blocks)


def content_hash(title: str, blocks: list[Block]) -> str:
    """sha256 of the title and text: unchanged means the stored chunks are still right
    (the title is part of every embedded text, §8.5)."""
    return hashlib.sha256(f"{title}\n{full_text(blocks)}".encode()).hexdigest()


def review_preview(text: str) -> ReviewPreview:
    """Keep only a small, markable excerpt for the admin review queue."""
    return ReviewPreview(
        text=text[:REVIEW_PREVIEW_LIMIT],
        truncated=len(text) > REVIEW_PREVIEW_LIMIT,
    )


def prepare(blocks: list[Block], title: str, pii_policy: str, settings: Settings) -> Prepared:
    """Screen for personal data and apply the policy (§8.4), then chunk. `pii_policy` is
    the source's (`review`, `redact`, `allow`) or, after a reviewer's decision on this
    content, `reviewed` (screened for the record, indexed as is)."""
    load_plugins()
    if pii_policy == "allow":
        return Prepared("approved", None, make_chunker(settings).split(blocks, title))
    screener = make_pii_screener(settings)
    text = full_text(blocks)
    findings = screener.screen(text)
    if pii_policy == "reviewed":
        return Prepared("approved", findings, make_chunker(settings).split(blocks, title))
    if pii_policy == "review" and findings.sensitive:
        return Prepared("held", findings, [], review_preview(text))
    status = "clean"
    if pii_policy == "redact" and findings.items:
        blocks = redact_blocks(blocks, findings, screener.redact)
        status = "redacted"
    return Prepared(status, findings, make_chunker(settings).split(blocks, title))


def redact_blocks(
    blocks: list[Block], findings: Findings, redact: Callable[[str, Findings], str]
) -> list[Block]:
    """Each block with the findings inside it replaced by labels. Positions in `findings`
    are in `full_text(blocks)`; a finding that crosses two blocks is cut at the border."""
    result, start = [], 0
    for block in blocks:
        end = start + len(block.text)
        inside = tuple(
            replace(f, start=max(f.start, start) - start, end=min(f.end, end) - start)
            for f in findings.items
            if f.start < end and f.end > start
        )
        text = redact(block.text, Findings(inside)) if inside else block.text
        result.append(replace(block, text=text))
        start = end + len(SEPARATOR)
    return result
