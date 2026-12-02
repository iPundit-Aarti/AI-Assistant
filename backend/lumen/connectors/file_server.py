"""A connector for a folder mounted by the operating system (DESIGN §9.1)."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from pydantic import Field

from lumen.connectors.base import (
    Connector,
    ConnectorContext,
    ConnectorError,
    FetchedItem,
    ItemRef,
    ItemRejected,
    Skipped,
    TestResult,
)
from lumen.connectors.file_types import mime_type_for
from lumen.plugins.registry import register_connector

READ_BLOCK = 1024 * 1024
DEFAULT_EXCLUDES = ["~$*", ".git/**", "Thumbs.db"]


@register_connector("file_server")
class FileServerConnector(Connector):
    """Read supported documents from a locally mounted file share."""

    type = "file_server"
    display_name = "File server"
    detect_changes_by_metadata = True

    class Settings(Connector.Settings):
        root_path: Path
        include_patterns: list[str] = Field(default_factory=list)
        exclude_patterns: list[str] = Field(default_factory=lambda: DEFAULT_EXCLUDES.copy())
        max_file_mb: int = Field(default=100, ge=1)

    class Secrets(Connector.Secrets):
        pass

    settings: FileServerConnector.Settings

    def __init__(
        self,
        settings: FileServerConnector.Settings,
        secrets: FileServerConnector.Secrets,
        ctx: ConnectorContext,
    ) -> None:
        super().__init__(settings, secrets, ctx)
        self.max_file_bytes = settings.max_file_mb * 1024 * 1024

    async def test(self) -> TestResult:
        """Check that the configured root is a readable directory."""
        try:
            await asyncio.to_thread(self._check_root)
        except OSError as error:
            return TestResult(
                False, f"root_path is not a readable directory ({type(error).__name__})"
            )
        return TestResult(True, "root_path is a readable directory")

    def _check_root(self) -> None:
        root = self.settings.root_path.expanduser()
        with os.scandir(root):
            pass

    async def list_changes(self, cursor: dict[str, Any] | None) -> AsyncIterator[ItemRef | Skipped]:
        """Walk the mounted tree; ingestion compares file size and mtime with stored rows."""
        items = await asyncio.to_thread(lambda: list(self._scan()))
        for item in items:
            yield item

    async def list_all_ids(self) -> AsyncIterator[str]:
        """List every current supported file for the daily deletion check."""
        items = await asyncio.to_thread(lambda: list(self._scan()))
        for item in items:
            if isinstance(item, ItemRef):
                yield item.external_id
            elif item.error and mime_type_for(item.external_id):
                # Keep an over-limit supported file in the listing so it isn't mistaken
                # for a deletion while the share is still reporting it.
                yield item.external_id

    async def fetch(self, ref: ItemRef) -> FetchedItem:
        """Read one file, enforcing the configured limit again at read time."""
        content, stat = await asyncio.to_thread(self._read, ref.external_id)
        return FetchedItem(
            external_id=ref.external_id,
            title=PurePosixPath(ref.external_id).name,
            content=content,
            mime_type=ref.mime_type,
            path=ref.path,
            updated_at=datetime.fromtimestamp(stat.st_mtime, UTC),
        )

    def new_cursor(self) -> dict[str, Any]:
        """A mounted folder has no remote cursor; every sync compares its current listing."""
        return {}

    def _scan(self) -> Iterator[ItemRef | Skipped]:
        root = self.settings.root_path.expanduser()
        try:
            root = root.resolve(strict=True)
            with os.scandir(root):
                pass
        except OSError as error:
            raise ConnectorError(
                f"file server root is not a readable directory ({type(error).__name__})"
            ) from None

        def fail_walk(error: OSError) -> None:
            raise ConnectorError(f"file server scan failed ({type(error).__name__})") from None

        for directory, subdirectories, filenames in os.walk(
            root, topdown=True, followlinks=False, onerror=fail_walk
        ):
            current = Path(directory)
            subdirectories[:] = [
                name
                for name in sorted(subdirectories)
                if not ((current / name).is_symlink() or (current / name).is_junction())
                and not self._excluded_directory((current / name).relative_to(root).as_posix())
            ]
            for name in sorted(filenames):
                file = current / name
                relative = file.relative_to(root).as_posix()
                if self._excluded(relative):
                    continue
                if file.is_symlink() or file.is_junction():
                    yield Skipped(relative, "is a link; links are not followed")
                    continue
                if self.settings.include_patterns and not any(
                    self._matches(relative, pattern) for pattern in self.settings.include_patterns
                ):
                    continue
                mime_type = mime_type_for(relative)
                if mime_type is None:
                    suffix = PurePosixPath(relative).suffix or "(none)"
                    yield Skipped(relative, f"file type {suffix} is not supported")
                    continue
                try:
                    stat = file.stat(follow_symlinks=False)
                except OSError as error:
                    raise ConnectorError(
                        f"file server scan failed ({type(error).__name__})"
                    ) from None
                if stat.st_size > self.max_file_bytes:
                    yield Skipped(
                        relative,
                        f"is over the {self.settings.max_file_mb} MB limit",
                        error=True,
                    )
                    continue
                yield ItemRef(
                    external_id=relative,
                    path=f"/{relative}",
                    mime_type=mime_type,
                    size_bytes=stat.st_size,
                    updated_at=datetime.fromtimestamp(stat.st_mtime, UTC),
                )

    def _excluded(self, relative: str) -> bool:
        name = PurePosixPath(relative).name
        return name.startswith("~$") or any(
            self._matches(relative, pattern) for pattern in self.settings.exclude_patterns
        )

    def _excluded_directory(self, relative: str) -> bool:
        return any(
            self._matches(relative, pattern) or self._matches(f"{relative}/.lumen-scan", pattern)
            for pattern in self.settings.exclude_patterns
        )

    @staticmethod
    def _matches(relative: str, pattern: str) -> bool:
        path = PurePosixPath(relative)
        return path.match(pattern) or (pattern.startswith("**/") and path.match(pattern[3:]))

    def _read(self, external_id: str) -> tuple[bytes, os.stat_result]:
        relative = PurePosixPath(external_id)
        windows_path = PureWindowsPath(external_id)
        if (
            relative.is_absolute()
            or windows_path.drive
            or windows_path.root
            or ".." in relative.parts
            or "\\" in external_id
        ):
            raise ItemRejected(f"{external_id} has an unsafe path")
        root = self.settings.root_path.expanduser().resolve()
        file = root.joinpath(*relative.parts)
        try:
            if file.is_symlink() or file.is_junction():
                raise ItemRejected(f"{external_id} is a link; links are not followed")
            resolved = file.resolve(strict=True)
            if not resolved.is_relative_to(root) or not resolved.is_file():
                raise ItemRejected(f"{external_id} is not a file inside the mounted folder")
            stat = resolved.stat()
            if stat.st_size > self.max_file_bytes:
                raise ItemRejected(
                    f"{external_id} is over the {self.settings.max_file_mb} MB limit"
                )
            content = self._read_limited(resolved, external_id)
            return content, stat
        except OSError:
            raise ItemRejected(f"{external_id} could not be read") from None

    def _read_limited(self, file: Path, external_id: str) -> bytes:
        parts: list[bytes] = []
        total = 0
        with file.open("rb") as handle:
            while block := handle.read(READ_BLOCK):
                total += len(block)
                if total > self.max_file_bytes:
                    raise ItemRejected(
                        f"{external_id} is over the {self.settings.max_file_mb} MB limit"
                    )
                parts.append(block)
        return b"".join(parts)
