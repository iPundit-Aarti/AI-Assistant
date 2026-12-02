"""Mounted file-server connector (task 3.1, DESIGN §9.1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from lumen.config import Settings
from lumen.connectors.base import ConnectorContext, ItemRef, ItemRejected
from lumen.connectors.file_server import FileServerConnector
from lumen.plugins.registry import load_plugins, make_connector


def connector(root: Path, **settings: object) -> FileServerConnector:
    config = {"root_path": root, **settings}
    return FileServerConnector(
        FileServerConnector.Settings.model_validate(config),
        FileServerConnector.Secrets(),
        ConnectorContext(settings=Settings()),
    )


async def test_lists_nested_files_with_relative_paths_and_ignores_lock_files(
    tmp_path: Path,
) -> None:
    root = tmp_path / "share"
    nested = root / "HR" / "Policies"
    nested.mkdir(parents=True)
    document = nested / "leave.md"
    document.write_text("# Leave", encoding="utf-8")
    (nested / "~$report.docx").write_bytes(b"lock")
    (root / "Thumbs.db").write_bytes(b"thumbnail")
    (root / ".git" / "archive").mkdir(parents=True)
    (root / ".git" / "archive" / "old.md").write_text("ignored", encoding="utf-8")

    file_server = connector(root)
    refs = [item async for item in file_server.list_changes(None) if isinstance(item, ItemRef)]

    assert [ref.external_id for ref in refs] == ["HR/Policies/leave.md"]
    ref = refs[0]
    assert ref.path == "/HR/Policies/leave.md"
    assert ref.size_bytes == document.stat().st_size
    assert ref.updated_at is not None and ref.updated_at.tzinfo is not None
    assert [external_id async for external_id in file_server.list_all_ids()] == [
        "HR/Policies/leave.md"
    ]


async def test_include_and_exclude_patterns_apply_to_relative_paths(tmp_path: Path) -> None:
    root = tmp_path / "share"
    (root / "HR").mkdir(parents=True)
    (root / "Finance").mkdir()
    (root / "HR" / "policy.md").write_text("policy", encoding="utf-8")
    (root / "HR" / "private.md").write_text("private", encoding="utf-8")
    (root / "Finance" / "budget.md").write_text("budget", encoding="utf-8")
    (root / "HR" / "notes.txt").write_text("notes", encoding="utf-8")

    file_server = connector(
        root,
        include_patterns=["**/*.md"],
        exclude_patterns=["HR/private.md", "Finance/**"],
    )
    refs = [item async for item in file_server.list_changes(None) if isinstance(item, ItemRef)]

    assert [ref.external_id for ref in refs] == ["HR/policy.md"]


async def test_maximum_file_size_is_enforced_without_misreporting_deletion(
    tmp_path: Path,
) -> None:
    root = tmp_path / "share"
    root.mkdir()
    (root / "large.md").write_bytes(b"x" * (1024 * 1024 + 1))
    file_server = connector(root, max_file_mb=1)

    items = [item async for item in file_server.list_changes(None)]

    assert len(items) == 1
    assert items[0].error
    assert "1 MB limit" in items[0].reason
    assert [external_id async for external_id in file_server.list_all_ids()] == ["large.md"]


async def test_fetch_returns_file_bytes_and_reports_missing_files(tmp_path: Path) -> None:
    root = tmp_path / "share"
    root.mkdir()
    document = root / "policy.md"
    document.write_text("# Policy", encoding="utf-8")
    file_server = connector(root)
    (ref,) = [item async for item in file_server.list_changes(None) if isinstance(item, ItemRef)]

    fetched = await file_server.fetch(ref)
    assert fetched.external_id == "policy.md"
    assert fetched.title == "policy.md"
    assert fetched.path == "/policy.md"
    assert fetched.mime_type == "text/markdown"
    assert fetched.content == b"# Policy"

    document.unlink()
    with pytest.raises(ItemRejected, match="could not be read"):
        await file_server.fetch(ref)


@pytest.mark.parametrize("external_id", ["../outside.md", r"..\outside.md", "C:/outside.md"])
async def test_fetch_rejects_paths_outside_the_mounted_folder(
    tmp_path: Path, external_id: str
) -> None:
    root = tmp_path / "share"
    root.mkdir()
    file_server = connector(root)

    with pytest.raises(ItemRejected, match="unsafe path"):
        await file_server.fetch(ItemRef(external_id=external_id))


async def test_test_requires_an_existing_readable_directory(tmp_path: Path) -> None:
    missing = await connector(tmp_path / "missing").test()
    assert not missing.ok
    assert "directory" in missing.message

    (tmp_path / "share").mkdir()
    present = await connector(tmp_path / "share").test()
    assert present.ok


def test_file_server_is_available_through_the_connector_registry(tmp_path: Path) -> None:
    load_plugins()
    file_server = make_connector(
        "file_server", {"root_path": str(tmp_path)}, {}, ConnectorContext(Settings())
    )
    assert isinstance(file_server, FileServerConnector)
