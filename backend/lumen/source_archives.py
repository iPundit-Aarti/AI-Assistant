"""Safe archive bundles for already-stored source copies."""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterable
from pathlib import PurePosixPath, PureWindowsPath

from lumen.errors import LumenError

MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
SYNC_ARCHIVE_BYTES = 2 * 1024 * 1024
MAX_DOWNLOAD_ALL_BYTES = 50 * 1024 * 1024
_INVALID_NAME = re.compile(r'[<>:"|?*\x00-\x1f]')


class ArchiveError(LumenError):
    """A stored source cannot be added to a safe archive."""

    code = "source_archive_invalid"


class DownloadBundleTooLarge(LumenError):
    """The selected archive set must be downloaded in smaller parts."""

    code = "source_archive_bundle_too_large"
    status = 413


def safe_member_name(name: str) -> str:
    """Return one safe zip member name; reject paths and traversal attempts."""
    normalized = name.replace("\\", "/").strip()
    posix, windows = PurePosixPath(normalized), PureWindowsPath(name)
    if (
        not normalized
        or posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or any(part in {"", ".", ".."} for part in posix.parts)
        or "/" in normalized
        or len(normalized) > 200
    ):
        raise ArchiveError("This file name cannot be safely archived.")
    cleaned = _INVALID_NAME.sub("_", normalized).rstrip(" .")
    if not cleaned or cleaned in {".", ".."}:
        raise ArchiveError("This file name cannot be safely archived.")
    return cleaned


def make_archive(name: str, data: bytes) -> bytes:
    """Zip one already-filtered, stored file; refuse oversized source or output."""
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ArchiveError("This file is too large to archive.")
    member = safe_member_name(name)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(member, data)
    result = output.getvalue()
    if len(result) > MAX_ARCHIVE_BYTES:
        raise ArchiveError("This archive exceeds the size limit.")
    return result


def make_download_bundle(entries: Iterable[tuple[str, bytes]]) -> bytes:
    """Bundle ready archive files under safe, unique names within the total limit."""
    materialized = list(entries)
    if sum(len(data) for _, data in materialized) > MAX_DOWNLOAD_ALL_BYTES:
        raise DownloadBundleTooLarge(
            "The combined download exceeds the size limit; download files in parts."
        )
    output = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in materialized:
            member = safe_member_name(name)
            if member in used:
                stem, suffix = PurePosixPath(member).stem, PurePosixPath(member).suffix
                member = safe_member_name(f"{stem}-{len(used) + 1}{suffix}")
            used.add(member)
            archive.writestr(member, data)
            if output.tell() > MAX_DOWNLOAD_ALL_BYTES:
                raise DownloadBundleTooLarge(
                    "The combined download exceeds the size limit; download files in parts."
                )
    return output.getvalue()
