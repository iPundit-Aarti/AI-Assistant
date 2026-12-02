"""MIME types accepted from file-based connectors."""

from __future__ import annotations

from pathlib import PurePosixPath

MIME_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".html": "text/html",
    ".htm": "text/html",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".eml": "message/rfc822",
}


def mime_type_for(name: str) -> str | None:
    """The MIME type of a supported file, by extension; None for anything else."""
    return MIME_TYPES.get(PurePosixPath(name).suffix.lower())
