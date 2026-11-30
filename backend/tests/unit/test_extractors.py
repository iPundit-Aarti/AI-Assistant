"""Text extraction: Docling and the plain fallback (task 1.5 Check, DESIGN §8.3).

Snapshots live in tests/fixtures/docs/snapshots/. After changing an extractor on
purpose, refresh them with:  UPDATE_SNAPSHOTS=1 uv run pytest tests/unit/test_extractors.py
"""

from __future__ import annotations

import dataclasses
import difflib
import json
import os
from pathlib import Path

import pytest

from lumen.config import Settings
from lumen.plugins import registry
from lumen.plugins.extractors import docling as docling_module
from lumen.plugins.extractors.docling import DoclingExtractor
from lumen.plugins.extractors.plain import PlainExtractor
from lumen.plugins.registry import ExtractionError, extract_with_fallback, extractor_for
from lumen.plugins.types import Block

DOCS = Path(__file__).parent.parent / "fixtures" / "docs"
SNAPSHOTS = DOCS / "snapshots"

MIME = {
    "table.pdf": "application/pdf",
    "scanned.pdf": "application/pdf",
    "headings.docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "slides.pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "sheet.xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "page.html": "text/html",
    "notes.md": "text/markdown",
    "notice.png": "image/png",
}
OCR_FILES = {"scanned.pdf", "notice.png"}  # OCR output may differ slightly between machines
PLAIN_FILES = ["table.pdf", "headings.docx", "slides.pptx", "sheet.xlsx", "page.html", "notes.md"]


def as_json(blocks: list[Block]) -> list[dict[str, object]]:
    return [dataclasses.asdict(b) for b in blocks]


def flat_text(blocks: list[dict[str, object]]) -> str:
    return " ".join(" ".join(str(b["text"]).lower().split()) for b in blocks)


def check_snapshot(name: str, blocks: list[Block], fuzzy: bool = False) -> None:
    """Compare with the stored snapshot (or write it when UPDATE_SNAPSHOTS=1)."""
    path = SNAPSHOTS / f"{name}.json"
    actual = as_json(blocks)
    if os.environ.get("UPDATE_SNAPSHOTS") == "1" or not path.exists():
        path.write_text(json.dumps(actual, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if os.environ.get("UPDATE_SNAPSHOTS") != "1":
            pytest.fail(f"snapshot {path.name} was missing and has been written; check it in")
        return
    expected = json.loads(path.read_text(encoding="utf-8"))
    if fuzzy:
        ratio = difflib.SequenceMatcher(None, flat_text(expected), flat_text(actual)).ratio()
        assert ratio >= 0.9, f"OCR text differs too much ({ratio:.2f}):\n{flat_text(actual)}"
    else:
        assert actual == expected


@pytest.fixture(scope="module")
def settings() -> Settings:
    return Settings()


# --- The Check: snapshots ------------------------------------------------------------------


@pytest.mark.models
@pytest.mark.parametrize("name", list(MIME))
def test_docling_snapshot(name: str, settings: Settings) -> None:
    extractor = DoclingExtractor(settings)
    assert extractor.can_handle(MIME[name])
    check_snapshot(f"{name}.docling", extractor.extract(DOCS / name), fuzzy=name in OCR_FILES)


@pytest.mark.parametrize("name", PLAIN_FILES)
def test_plain_snapshot(name: str, settings: Settings) -> None:
    extractor = PlainExtractor(settings)
    assert extractor.can_handle(MIME[name])
    check_snapshot(f"{name}.plain", extractor.extract(DOCS / name))


@pytest.mark.models
def test_scanned_pdf_text_comes_from_ocr(settings: Settings) -> None:
    text = flat_text(as_json(DoclingExtractor(settings).extract(DOCS / "scanned.pdf")))
    assert "visitor" in text
    assert "reception" in text


@pytest.mark.models
def test_pdf_table_becomes_a_markdown_table(settings: Settings) -> None:
    blocks = DoclingExtractor(settings).extract(DOCS / "table.pdf")
    tables = [b for b in blocks if b.type == "table"]
    assert len(tables) == 1
    assert "| Hotel per night" in tables[0].text


# --- The Check: fallback when Docling fails ---------------------------------------------------


def broken_docling(self: DoclingExtractor, path: Path) -> list[Block]:
    raise ExtractionError("docling failed on purpose")


def test_docling_failure_falls_back_to_plain(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry.load_plugins()
    monkeypatch.setattr(DoclingExtractor, "extract", broken_docling)
    blocks = extract_with_fallback(DOCS / "table.pdf", MIME["table.pdf"], settings)
    assert blocks == PlainExtractor(settings).extract(DOCS / "table.pdf")


@pytest.mark.models
def test_docling_over_time_limit_falls_back_to_plain(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry.load_plugins()
    monkeypatch.setattr(docling_module, "TIME_LIMIT_SECONDS", 0.000001)
    docling_module.converter.cache_clear()
    try:
        with pytest.raises(ExtractionError, match="time limit|did not finish"):
            DoclingExtractor(settings).extract(DOCS / "table.pdf")
        blocks = extract_with_fallback(DOCS / "table.pdf", MIME["table.pdf"], settings)
    finally:
        docling_module.converter.cache_clear()
    assert blocks == PlainExtractor(settings).extract(DOCS / "table.pdf")


def test_all_extractors_failing_names_each(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry.load_plugins()
    monkeypatch.setattr(DoclingExtractor, "extract", broken_docling)
    with pytest.raises(ExtractionError, match="docling.*plain") as error:
        extract_with_fallback(DOCS / "scanned.pdf", MIME["scanned.pdf"], settings)
    assert "no text" in str(error.value)


def test_no_extractor_for_images_without_docling(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry.load_plugins()
    monkeypatch.setattr(DoclingExtractor, "extract", broken_docling)
    with pytest.raises(ExtractionError, match="docling"):
        extract_with_fallback(DOCS / "notice.png", MIME["notice.png"], settings)


# --- Registration and file types --------------------------------------------------------------


def test_both_extractors_are_registered_and_docling_comes_first(settings: Settings) -> None:
    registry.load_plugins()
    assert {"docling", "plain"} <= set(registry.EXTRACTORS.names())
    assert isinstance(extractor_for("application/pdf", settings), DoclingExtractor)
    assert isinstance(extractor_for("text/plain", settings), PlainExtractor)


@pytest.mark.parametrize(
    ("mime", "docling", "plain"),
    [
        ("application/pdf", True, True),
        ("image/png", True, False),
        ("image/jpeg", True, False),
        ("text/plain", False, True),
        ("text/csv", True, True),
        ("message/rfc822", True, False),
        ("audio/mpeg", False, False),  # 02 §3.1: no audio or video extras
        ("video/mp4", False, False),
        ("application/zip", False, False),
    ],
)
def test_file_types(mime: str, docling: bool, plain: bool, settings: Settings) -> None:
    assert DoclingExtractor(settings).can_handle(mime) is docling
    assert PlainExtractor(settings).can_handle(mime) is plain


def test_plain_text_and_csv(tmp_path: Path, settings: Settings) -> None:
    (tmp_path / "a.txt").write_text("First line.\n\nSecond paragraph.\n", encoding="utf-8")
    (tmp_path / "b.csv").write_text("name,days\nAnnual,25\n", encoding="utf-8")
    plain = PlainExtractor(settings)
    assert plain.extract(tmp_path / "a.txt") == [
        Block(type="paragraph", text="First line."),
        Block(type="paragraph", text="Second paragraph."),
    ]
    assert plain.extract(tmp_path / "b.csv") == [
        Block(type="table", text="| name | days |\n| --- | --- |\n| Annual | 25 |")
    ]
