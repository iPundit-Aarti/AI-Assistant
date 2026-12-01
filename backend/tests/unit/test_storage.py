"""File storage under storage.files_path (task 1.3 Check)."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from lumen.crypto.box import PURPOSES, Box
from lumen.storage import FileStore, StorageError


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "files")


# --- The Check: save, read, delete -------------------------------------------------------------


def test_check_save_read_delete(store: FileStore) -> None:
    name = store.save(b"%PDF-1.7 travel policy", original_name="Travel Policy.pdf")
    assert store.open(name) == b"%PDF-1.7 travel policy"
    assert store.delete(name) is True
    assert store.delete(name) is False  # already gone
    with pytest.raises(StorageError, match="not found"):
        store.open(name)


def test_files_get_random_names_in_date_folders(store: FileStore) -> None:
    first = store.save(b"a", original_name="report.docx")
    second = store.save(b"a", original_name="report.docx")
    assert first != second
    assert re.fullmatch(r"\d{4}/\d{2}/\d{2}/[0-9a-f]{32}\.docx", first)
    assert "report" not in first  # the original name is not on disk


def test_odd_extensions_are_dropped(store: FileStore) -> None:
    assert not store.save(b"a", original_name="x.<script>").endswith(">")
    assert re.fullmatch(r"\d{4}/\d{2}/\d{2}/[0-9a-f]{32}", store.save(b"a", original_name="noext"))


# --- The Check: path traversal --------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "../../etc/passwd",
        "..\\..\\Windows\\win.ini",
        "2026/01/01/../../../outside",
        "/etc/passwd",
        "C:\\Windows\\System32\\drivers\\etc\\hosts",
        "",
    ],
)
def test_check_paths_outside_the_files_folder_are_rejected(store: FileStore, bad: str) -> None:
    for action in (store.open, store.delete):
        with pytest.raises(StorageError, match="not allowed"):
            action(bad)


def test_a_link_pointing_outside_is_rejected(store: FileStore, tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    store.root.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(outside, store.root / "link.txt")
    except (OSError, NotImplementedError):
        pytest.skip("this machine can't create symbolic links")
    with pytest.raises(StorageError, match="not allowed"):
        store.open("link.txt")


# --- Encrypted originals (DESIGN §19.3) ---


def test_with_a_box_files_are_encrypted_on_disk(tmp_path: Path) -> None:
    keys = {purpose: os.urandom(32) for purpose in PURPOSES}
    store = FileStore(tmp_path / "files", box=Box(keys))
    name = store.save(b"salary table", original_name="pay.xlsx")
    on_disk = (store.root / name).read_bytes()
    assert b"salary table" not in on_disk
    assert store.open(name) == b"salary table"
