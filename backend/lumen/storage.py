"""Original files under `storage.files_path` (task 1.3).

Files get random names in date folders (`2026/12/01/<32 hex>.pdf`); the original
name lives only in the database. Every path is checked to stay inside the folder.
Given a Box, files are stored encrypted with the `files` purpose (DESIGN §19.3).
"""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

from lumen.crypto.box import Box
from lumen.errors import LumenError

_EXTENSION = re.compile(r"^\.[a-z0-9]{1,10}$")


class StorageError(LumenError):
    """A file could not be stored or read, or its name is not allowed."""

    code = "storage_error"


class FileStore:
    """Save, open and delete files under one folder."""

    def __init__(self, root: Path, box: Box | None = None) -> None:
        self.root = root
        self.box = box

    def _path(self, name: str) -> Path:
        """The full path for a stored name; StorageError if it points outside the folder."""
        posix, windows = PurePosixPath(name), PureWindowsPath(name)
        if (
            not name
            or posix.is_absolute()
            or windows.is_absolute()
            or windows.drive
            or ".." in posix.parts
            or ".." in windows.parts
        ):
            raise StorageError(f"file name not allowed: {name!r}")
        root = self.root.resolve()
        path = (root / name).resolve()  # also follows links, which must stay inside too
        if not path.is_relative_to(root):
            raise StorageError(f"file name not allowed: {name!r}")
        return path

    def save(self, data: bytes, original_name: str = "") -> str:
        """Store the bytes; return the stored name (relative, with `/`)."""
        extension = PurePosixPath(original_name.replace("\\", "/")).suffix.lower()
        today = datetime.now(UTC)
        name = f"{today:%Y/%m/%d}/{secrets.token_hex(16)}"
        if _EXTENSION.match(extension):
            name += extension  # kept so extractors can tell the file type
        path = self._path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = self.box.encrypt("files", data) if self.box else data
        partial = path.with_name(path.name + ".partial")
        partial.write_bytes(payload)
        partial.replace(path)  # never leave a half-written file under the real name
        return name

    def open(self, name: str) -> bytes:
        """The stored bytes (decrypted if the store has a Box)."""
        path = self._path(name)
        if not path.is_file():
            raise StorageError(f"file not found: {name!r}")
        data = path.read_bytes()
        return self.box.decrypt("files", data) if self.box else data

    def delete(self, name: str) -> bool:
        """Remove a stored file; False if it was already gone."""
        path = self._path(name)
        if not path.is_file():
            return False
        path.unlink()
        return True
