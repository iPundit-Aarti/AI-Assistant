"""File type checks (DESIGN §19.1 "Harmful uploads"): a file's first bytes must match
the type its name claims, so a program renamed to `report.pdf` is refused before it is
stored, instead of reaching a parser."""

from __future__ import annotations

import io
import zipfile
from pathlib import PurePosixPath

from lumen.connectors.base import ItemRejected

PDF = "application/pdf"
OFFICE = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
IMAGES = {"image/png": (b"\x89PNG\r\n\x1a\n",), "image/jpeg": (b"\xff\xd8\xff",)}
UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")  # Excel's "Unicode text" CSV
TEXT_SAMPLE = 8192


def content_matches(mime: str, data: bytes) -> bool:
    """True if `data` looks like a file of type `mime`. Types without a check pass."""
    if mime == PDF:
        return b"%PDF-" in data[:1024]  # the header may follow a little junk
    if mime in OFFICE:
        return data.startswith(b"PK\x03\x04") and _is_office_zip(data)
    if mime in IMAGES:
        return data.startswith(IMAGES[mime])
    if mime.startswith("text/") or mime in {"message/rfc822", "application/xhtml+xml"}:
        # Text never holds NUL bytes (except UTF-16, which starts with a byte order mark).
        return data.startswith(UTF16_BOMS) or b"\x00" not in data[:TEXT_SAMPLE]
    return True


def check_content(name: str, mime: str | None, data: bytes) -> None:
    """Raise ItemRejected if the content does not match the type of `name`."""
    if mime and not content_matches(mime, data):
        suffix = PurePosixPath(name).suffix or mime
        raise ItemRejected(f"the content is not a real {suffix} file (renamed?)")


def _is_office_zip(data: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return "[Content_Types].xml" in archive.namelist()
    except zipfile.BadZipFile:
        return False


def name_for_storage(name: str, mime: str | None) -> str:
    """The name whose extension the stored copy keeps (extractors pick their reader by
    it). Items named without an extension, like a wiki page `page-1` of type
    `text/markdown`, get the extension of their type."""
    from lumen.connectors.upload import MIME_TYPES  # noqa: PLC0415 (connector module)

    if PurePosixPath(name).suffix.lower() in MIME_TYPES or not mime:
        return name
    extension = next((ext for ext, kind in MIME_TYPES.items() if kind == mime), "")
    return f"{name}{extension}"
