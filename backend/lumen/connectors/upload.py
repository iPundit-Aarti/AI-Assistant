"""The upload connector (DESIGN §9): files, folders (kept as relative paths) and ZIP files.

Items are named by their path relative to what was given: a folder `docs` gives
`docs/HR/leave.pdf`, a ZIP gives `policies.zip/HR/leave.pdf`. That path (with a
leading `/`) is what portal access rules match. Limits from §8.3: `ingest.max_file_mb`
per file; ZIPs are unpacked one level deep, at most 1,000 files and 1 GB unpacked,
otherwise the whole ZIP is rejected.
"""

from __future__ import annotations

import asyncio
import zipfile
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import Field

from lumen.connectors.base import (
    CannotListAllIds,
    Connector,
    ConnectorContext,
    Deleted,
    FetchedItem,
    ItemRef,
    ItemRejected,
    Skipped,
    TestResult,
)
from lumen.plugins.registry import register_connector

# The formats of DESIGN §8.3, by file extension.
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
MAX_ZIP_FILES = 1000
MAX_ZIP_UNPACKED_BYTES = 1024**3  # 1 GB
READ_BLOCK = 1024 * 1024


def mime_type_for(name: str) -> str | None:
    """The MIME type of a supported file, by extension; None for anything else."""
    return MIME_TYPES.get(PurePosixPath(name).suffix.lower())


def _size_text(size: int) -> str:
    gigabytes = size / 1024**3
    if gigabytes >= 1:
        return f"{gigabytes:.1f} GB".replace(".0 GB", " GB")
    return f"{size / 1024**2:.1f} MB".replace(".0 MB", " MB")


def _is_unsafe(name: str) -> bool:
    """True for ZIP member names that are absolute or climb out (`../`, `C:/`, `\\`)."""
    posix = PurePosixPath(name.replace("\\", "/"))
    return (
        posix.is_absolute()
        or ".." in posix.parts
        or (len(name) > 1 and name[1] == ":")
        or name.startswith("\\")
    )


def _hidden(path: PurePosixPath) -> bool:
    return any(part.startswith(".") or part == "__MACOSX" for part in path.parts)


@register_connector("upload")
class UploadConnector(Connector):
    """Files and folders given at upload time (`lumen ingest`, later the portal)."""

    type = "upload"
    display_name = "Upload"
    lists_all_ids = False  # an upload names only its own files, never the whole source

    class Settings(Connector.Settings):
        # Files or folders to take now. Not saved with the source: every upload names
        # its own files (hidden from the portal's form).
        paths: list[str] = Field(default=[], json_schema_extra={"x-lumen-hidden": True})

    settings: UploadConnector.Settings

    def __init__(
        self, settings: Connector.Settings, secrets: Connector.Secrets, ctx: ConnectorContext
    ) -> None:
        super().__init__(settings, secrets, ctx)
        self.max_file_bytes = ctx.settings.ingest.max_file_mb * 1024 * 1024

    async def test(self) -> TestResult:
        """Every given path exists."""
        missing = await asyncio.to_thread(
            lambda: [p for p in self.settings.paths if not Path(p).exists()]
        )
        if missing:
            return TestResult(False, f"not found: {', '.join(missing)}")
        return TestResult(True, f"{len(self.settings.paths)} path(s) found")

    async def list_changes(
        self, cursor: dict[str, Any] | None
    ) -> AsyncIterator[ItemRef | Deleted | Skipped]:
        """Every file under the given paths (uploads have no cursor: all items each time)."""
        for item in await asyncio.to_thread(lambda: list(self._scan())):
            yield item

    async def list_all_ids(self) -> AsyncIterator[str]:
        """Refused: an empty or partial list here would look like every other uploaded
        document had been deleted. Uploads are deleted only by an admin."""
        raise CannotListAllIds(
            "Upload sources can't list their documents; deletions happen only when an "
            "admin deletes them."
        )
        yield  # pragma: no cover (makes this an async generator, like the interface)

    async def fetch(self, ref: ItemRef) -> FetchedItem:
        """The file's bytes; for a ZIP member, its unpacked bytes (size checked again)."""
        content = await asyncio.to_thread(self._read, ref)
        return FetchedItem(
            external_id=ref.external_id,
            title=PurePosixPath(ref.external_id).name,
            content=content,
            mime_type=ref.mime_type,
            path=ref.path,
            updated_at=ref.updated_at,
        )

    def _scan(self) -> Iterator[ItemRef | Skipped]:
        for given in self.settings.paths:
            root = Path(given).resolve()  # "." becomes its folder name
            if root.is_dir():
                for file in sorted(root.rglob("*")):
                    inside = PurePosixPath(*file.relative_to(root).parts)
                    name = PurePosixPath(root.name) / inside
                    if file.is_symlink():
                        # A link could point anywhere on the server: never followed.
                        yield Skipped(str(name), "is a link; links are not followed")
                    elif file.is_file() and not _hidden(inside):
                        yield from self._items_for_file(file, name)
            elif root.is_file():
                yield from self._items_for_file(root, PurePosixPath(root.name))
            else:
                yield Skipped(root.name, "not found", error=True)

    def _read(self, ref: ItemRef) -> bytes:
        file = Path(ref.extra["file"])
        member = ref.extra.get("member")
        try:
            if member is None:
                with file.open("rb") as handle:
                    return self._read_limited(handle, ref.external_id)
            with zipfile.ZipFile(file) as archive, archive.open(member) as handle:
                return self._read_limited(handle, ref.external_id)
        except (zipfile.BadZipFile, RuntimeError, EOFError, OSError) as error:
            what = "could not be unpacked" if member is not None else "could not be read"
            raise ItemRejected(f"{ref.external_id} {what} ({type(error).__name__})") from None

    def new_cursor(self) -> dict[str, Any]:
        """Uploads keep no cursor."""
        return {}

    def _read_limited(self, handle: Any, name: str) -> bytes:
        """Read at most the file limit; a file that turns out bigger is rejected."""
        parts, total = [], 0
        while block := handle.read(READ_BLOCK):
            total += len(block)
            if total > self.max_file_bytes:
                raise ItemRejected(f"{name} is over the {self._limit_text()} limit")
            parts.append(block)
        return b"".join(parts)

    def _limit_text(self) -> str:
        return f"{self.max_file_bytes // (1024 * 1024)} MB"

    def _too_big(self, size: int) -> bool:
        return size > self.max_file_bytes

    def _items_for_file(self, file: Path, relative: PurePosixPath) -> Iterator[ItemRef | Skipped]:
        name = str(relative)
        stat = file.stat()
        if relative.suffix.lower() == ".zip":
            yield from self._items_for_zip(file, relative)
        elif (mime := mime_type_for(name)) is None:
            yield Skipped(name, f"file type {relative.suffix or '(none)'} is not supported")
        elif self._too_big(stat.st_size):
            yield Skipped(
                name, f"is {_size_text(stat.st_size)} (limit {self._limit_text()})", error=True
            )
        else:
            yield ItemRef(
                external_id=name,
                path=f"/{name}",
                mime_type=mime,
                size_bytes=stat.st_size,
                updated_at=datetime.fromtimestamp(stat.st_mtime, UTC),
                extra={"file": str(file)},
            )

    def _items_for_zip(self, file: Path, relative: PurePosixPath) -> Iterator[ItemRef | Skipped]:
        """The ZIP's members, or one rejection for the whole ZIP if it breaks a limit."""
        name = str(relative)
        try:
            with zipfile.ZipFile(file) as archive:
                members = [m for m in archive.infolist() if not m.is_dir()]
        except (zipfile.BadZipFile, OSError):
            yield Skipped(name, "is not a valid ZIP file", error=True)
            return
        problem = self._zip_problem(members)
        if problem:
            yield Skipped(name, problem, error=True)
            return
        for member in members:
            inner = PurePosixPath(member.filename)
            member_name = f"{name}/{inner}"
            if _hidden(inner):
                continue
            if inner.suffix.lower() == ".zip":
                yield Skipped(member_name, "ZIP files inside ZIP files are not unpacked")
            elif (mime := mime_type_for(member.filename)) is None:
                yield Skipped(member_name, f"file type {inner.suffix or '(none)'} is not supported")
            elif member.flag_bits & 0x1:
                yield Skipped(member_name, "is password-protected", error=True)
            elif self._too_big(member.file_size):
                size = _size_text(member.file_size)
                yield Skipped(member_name, f"is {size} (limit {self._limit_text()})", error=True)
            else:
                yield ItemRef(
                    external_id=member_name,
                    path=f"/{member_name}",
                    mime_type=mime,
                    size_bytes=member.file_size,
                    updated_at=datetime(*member.date_time, tzinfo=UTC),
                    extra={"file": str(file), "member": member.filename},
                )

    @staticmethod
    def _zip_problem(members: list[zipfile.ZipInfo]) -> str | None:
        """Why the whole ZIP is refused (DESIGN §8.3), or None. Sizes come from the ZIP's
        directory; zipfile never unpacks a member past its stated size (and then fails
        its checksum), so a lying directory can't get more through."""
        if len(members) > MAX_ZIP_FILES:
            return f"ZIP has {len(members):,} files (limit {MAX_ZIP_FILES:,})"
        unpacked = sum(m.file_size for m in members)
        if unpacked > MAX_ZIP_UNPACKED_BYTES:
            return (
                f"ZIP unpacks to {_size_text(unpacked)} "
                f"(limit {_size_text(MAX_ZIP_UNPACKED_BYTES)})"
            )
        if any(_is_unsafe(m.filename) for m in members):
            return "ZIP contains an unsafe file name (absolute, or with ..)"
        return None
