"""Small fixes after the 1.10 review: content must match the file type (DESIGN §19.1),
and unexpected processing errors are explained in plain words."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import asyncpg
import pytest

from lumen.connectors.base import ItemRejected
from lumen.ingest.filetypes import check_content, content_matches
from lumen.ingest.process import EMBEDDING_STEP, explain
from lumen.jobs.pool import WorkerProcessCrashed

FIXTURES = Path(__file__).parents[1] / "fixtures" / "docs"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
EXE = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff"


@pytest.mark.parametrize(
    "name,mime",
    [
        ("table.pdf", "application/pdf"),
        ("scanned.pdf", "application/pdf"),
        ("headings.docx", DOCX),
        (
            "slides.pptx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ),
        ("sheet.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("notice.png", "image/png"),
        ("notes.md", "text/markdown"),
        ("page.html", "text/html"),
    ],
)
def test_every_real_fixture_passes(name: str, mime: str) -> None:
    assert content_matches(mime, (FIXTURES / name).read_bytes())


@pytest.mark.parametrize(
    "mime",
    ["application/pdf", DOCX, "image/png", "image/jpeg", "text/plain", "text/csv", "text/markdown"],
)
def test_a_renamed_program_is_refused(mime: str) -> None:
    with pytest.raises(ItemRejected, match=r"not a real \.pdf file"):
        check_content("docs/report.pdf", mime, EXE)


def test_a_plain_zip_is_not_an_office_file() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("payload.txt", "x")
    assert not content_matches(DOCX, buffer.getvalue())


def test_text_files_may_be_utf16_with_a_byte_order_mark() -> None:
    assert content_matches("text/csv", "Name,Salary\n".encode("utf-16"))
    assert content_matches("text/plain", "Grüße, 東京".encode())
    assert content_matches("image/jpeg", b"\xff\xd8\xff\xe0rest")


def test_types_without_a_check_pass() -> None:
    assert content_matches("application/x-something", EXE)


def test_errors_are_explained_in_plain_words() -> None:
    assert "could not be reached" in explain(ConnectionRefusedError(), "Saving")
    assert "could not be reached" in explain(asyncpg.InterfaceError("closed"), "Saving")
    assert "run `lumen doctor`" in explain(OSError("no model files"), EMBEDDING_STEP)
    assert "stopped unexpectedly" in explain(WorkerProcessCrashed("stopped unexpectedly"), "x")
    # Other libraries' messages could quote the file: only the error type is kept.
    message = explain(ValueError("secret text from the file"), "Extracting text")
    assert message == "unexpected error (ValueError)"


def test_items_without_an_extension_are_stored_with_their_types_extension() -> None:
    from lumen.ingest.filetypes import name_for_storage  # noqa: PLC0415

    assert name_for_storage("page-1", "text/markdown") == "page-1.md"
    assert name_for_storage("docs/report.pdf", "application/pdf") == "docs/report.pdf"
    assert name_for_storage("row-17", None) == "row-17"
    assert name_for_storage("odd", "application/x-unknown") == "odd"
