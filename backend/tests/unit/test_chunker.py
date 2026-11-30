"""Structured chunker (task 1.6 Check, DESIGN §8.5).

Property tests generate documents where every word carries its top-level section
number ("s3w17"), so a chunk that mixes sections is easy to spot.
Snapshots: chunks of the 1.5 extraction snapshots, in tests/fixtures/docs/snapshots/chunks/.
Refresh after a deliberate change:  UPDATE_SNAPSHOTS=1 uv run pytest tests/unit/test_chunker.py
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from lumen.config import Settings
from lumen.plugins import registry
from lumen.plugins.chunkers.structured import (
    MAX_TOKENS,
    StructuredChunker,
    count_tokens,
)
from lumen.plugins.types import Block, Chunk, embedding_text

SNAPSHOTS = Path(__file__).parent.parent / "fixtures" / "docs" / "snapshots"
CHUNK_SNAPSHOTS = SNAPSHOTS / "chunks"


@pytest.fixture(scope="module")
def chunker() -> StructuredChunker:
    return StructuredChunker(Settings())


# --- generated documents ---------------------------------------------------------------------


def words(section: int, count: int, start: int) -> list[str]:
    return [f"s{section}w{start + i}" for i in range(count)]


@st.composite
def documents(draw: st.DrawFn) -> list[Block]:
    """Top-level sections (level 1), sub-headings, paragraphs, lists, code and tables."""
    blocks: list[Block] = []
    counter = 0
    for section in range(draw(st.integers(1, 4))):
        blocks.append(Block(type="heading", text=f"Section s{section}", level=1))
        for _ in range(draw(st.integers(0, 6))):
            kind = draw(st.sampled_from(["paragraph", "paragraph", "list", "code", "table", "sub"]))
            if kind == "sub":
                level = draw(st.integers(2, 3))
                blocks.append(Block(type="heading", text=f"Sub s{section}x{counter}", level=level))
            elif kind == "paragraph":
                sentences = []
                for _ in range(draw(st.integers(1, 40))):
                    n = draw(st.integers(1, 60))
                    sentences.append(" ".join(words(section, n, counter)) + ".")
                    counter += n
                blocks.append(Block(type="paragraph", text=" ".join(sentences)))
            elif kind in ("list", "code"):
                lines = []
                for _ in range(draw(st.integers(1, 60))):
                    n = draw(st.integers(1, 15))
                    prefix = "- " if kind == "list" else ""
                    lines.append(prefix + " ".join(words(section, n, counter)))
                    counter += n
                blocks.append(Block(type=kind, text="\n".join(lines)))
            else:
                columns = draw(st.integers(1, 5))
                header = "| " + " | ".join(f"s{section}h{c}" for c in range(columns)) + " |"
                rows = []
                for _ in range(draw(st.integers(1, 150))):
                    cells = words(section, columns, counter)
                    counter += columns
                    rows.append("| " + " | ".join(cells) + " |")
                separator = "| " + " | ".join(["---"] * columns) + " |"
                blocks.append(Block(type="table", text="\n".join([header, separator, *rows])))
    return blocks


def body_words(blocks: list[Block]) -> list[str]:
    return [w for b in blocks if b.type != "heading" for w in re.findall(r"s\d+w\d+", b.text)]


PROPERTY_SETTINGS = settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)


# --- The Check: properties -------------------------------------------------------------------


@PROPERTY_SETTINGS
@given(documents())
def test_no_chunk_above_800_tokens(blocks: list[Block]) -> None:
    for chunk in StructuredChunker(Settings()).split(blocks, "Doc"):
        assert chunk.token_count <= MAX_TOKENS
        assert chunk.token_count == count_tokens(chunk.text)


@PROPERTY_SETTINGS
@given(documents())
def test_all_document_text_is_covered(blocks: list[Block]) -> None:
    chunks = StructuredChunker(Settings()).split(blocks, "Doc")
    # Every body word appears, in order (overlap and repeated table headers add extras).
    found = iter(w for c in chunks for w in re.findall(r"s\d+w\d+", c.text))
    for word in body_words(blocks):
        assert any(w == word for w in found), f"{word} missing or out of order"
    # Every heading appears in some chunk's heading path or text.
    for block in blocks:
        if block.type == "heading":
            assert any(block.text in (c.heading or "") or block.text in c.text for c in chunks)


@PROPERTY_SETTINGS
@given(documents())
def test_no_chunk_crosses_a_top_level_heading(blocks: list[Block]) -> None:
    for chunk in StructuredChunker(Settings()).split(blocks, "Doc"):
        sections = set(re.findall(r"s(\d+)[wh]\d+", chunk.text))
        sections |= set(re.findall(r"s(\d+)", chunk.heading or "")[:1])
        assert len(sections) <= 1, f"chunk mixes sections {sections}: {chunk.heading}"
        if sections and chunk.heading:
            assert chunk.heading.startswith(f"Section s{sections.pop()}")


@PROPERTY_SETTINGS
@given(documents())
def test_split_tables_repeat_their_header(blocks: list[Block]) -> None:
    chunks = StructuredChunker(Settings()).split(blocks, "Doc")
    for table in (b for b in blocks if b.type == "table"):
        header, separator = table.text.splitlines()[:2]
        parts = [c for c in chunks if c.text.splitlines()[0] == header]
        for part in parts:
            assert part.text.splitlines()[:2] == [header, separator]
        rows = table.text.splitlines()[2:]
        assert sum(len(p.text.splitlines()) - 2 for p in parts) >= len(rows)


# --- Behaviour details ----------------------------------------------------------------------


def test_each_heading_starts_a_chunk_with_its_path(chunker: StructuredChunker) -> None:
    blocks = [
        Block(type="heading", text="Travel policy", level=1),
        Block(type="paragraph", text="Book early."),
        Block(type="heading", text="Hotels", level=2),
        Block(type="heading", text="Limits", level=3),
        Block(type="paragraph", text="At most 140 EUR per night.", page=2),
        Block(type="heading", text="Meals", level=2),
        Block(type="paragraph", text="Dinner up to 45 EUR."),
    ]
    chunks = chunker.split(blocks, "Travel")
    assert [(c.heading, c.text, c.page) for c in chunks] == [
        ("Travel policy", "Book early.", None),
        ("Travel policy > Hotels > Limits", "At most 140 EUR per night.", 2),
        ("Travel policy > Meals", "Dinner up to 45 EUR.", None),
    ]
    assert [c.position for c in chunks] == [0, 1, 2]


def test_paragraphs_are_grouped_up_to_the_target(chunker: StructuredChunker) -> None:
    small = [Block(type="paragraph", text=f"Sentence number {i} is short.") for i in range(5)]
    assert len(chunker.split(small, "T")) == 1


def test_long_section_overlaps_by_one_sentence(chunker: StructuredChunker) -> None:
    sentences = [f"This is sentence {i} of a long policy section." for i in range(200)]
    chunks = chunker.split([Block(type="paragraph", text=" ".join(sentences))], "T")
    assert len(chunks) > 1
    for previous, current in zip(chunks, chunks[1:], strict=False):
        last = re.findall(r"[^.]+\.", previous.text)[-1].strip()
        assert current.text.startswith(last)


def test_no_overlap_across_headings(chunker: StructuredChunker) -> None:
    blocks = [
        Block(type="heading", text="A", level=1),
        Block(type="paragraph", text="Alpha ends here."),
        Block(type="heading", text="B", level=1),
        Block(type="paragraph", text="Beta starts here."),
    ]
    assert [c.text for c in chunker.split(blocks, "T")] == ["Alpha ends here.", "Beta starts here."]


def test_small_table_is_one_chunk_of_its_own(chunker: StructuredChunker) -> None:
    table = "| a | b |\n| --- | --- |\n| 1 | 2 |"
    blocks = [Block(type="paragraph", text="Before."), Block(type="table", text=table)]
    assert [c.text for c in chunker.split(blocks, "T")] == ["Before.", table]


def test_huge_word_is_split_by_tokens(chunker: StructuredChunker) -> None:
    chunks = chunker.split([Block(type="paragraph", text="x" * 20000)], "T")
    assert len(chunks) > 1
    assert all(c.token_count <= MAX_TOKENS for c in chunks)
    assert "".join(c.text for c in chunks).replace(" ", "") == "x" * 20000


def test_empty_heading_at_the_end_is_kept(chunker: StructuredChunker) -> None:
    blocks = [
        Block(type="paragraph", text="Body."),
        Block(type="heading", text="Appendix", level=1),
    ]
    chunks = chunker.split(blocks, "T")
    assert chunks[-1].text == "Appendix"


def test_empty_document_gives_no_chunks(chunker: StructuredChunker) -> None:
    assert chunker.split([], "T") == []


def test_embedding_text_adds_title_and_heading() -> None:
    chunk = Chunk(position=0, text="Up to 140 EUR.", token_count=6, heading="Travel > Hotels")
    assert (
        embedding_text("Travel Policy", chunk) == "Travel Policy\nTravel > Hotels\n\nUp to 140 EUR."
    )
    no_heading = dataclasses.replace(chunk, heading=None)
    assert embedding_text("Travel Policy", no_heading) == "Travel Policy\n\n\nUp to 140 EUR."


def test_registered_and_chosen_by_settings() -> None:
    registry.load_plugins()
    assert isinstance(registry.make_chunker(Settings()), StructuredChunker)


# --- The Check: snapshots on the fixtures ----------------------------------------------------


@pytest.mark.parametrize("source", sorted(p.name for p in SNAPSHOTS.glob("*.json")))
def test_chunk_snapshot(source: str, chunker: StructuredChunker) -> None:
    blocks = [Block(**b) for b in json.loads((SNAPSHOTS / source).read_text(encoding="utf-8"))]
    actual = [dataclasses.asdict(c) for c in chunker.split(blocks, source.split(".")[0])]
    path = CHUNK_SNAPSHOTS / source
    if os.environ.get("UPDATE_SNAPSHOTS") == "1" or not path.exists():
        CHUNK_SNAPSHOTS.mkdir(exist_ok=True)
        path.write_text(json.dumps(actual, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if os.environ.get("UPDATE_SNAPSHOTS") != "1":
            pytest.fail(f"snapshot {path.name} was missing and has been written; check it in")
        return
    assert actual == json.loads(path.read_text(encoding="utf-8"))
