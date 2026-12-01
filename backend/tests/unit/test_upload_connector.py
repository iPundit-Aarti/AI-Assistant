"""The upload connector: files, folders as relative paths, ZIPs with limits (task 1.9)."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from lumen.config import Settings
from lumen.connectors.base import (
    CannotListAllIds,
    ConnectorContext,
    ItemRef,
    ItemRejected,
    Skipped,
)
from lumen.connectors.upload import UploadConnector

FIXTURES = Path(__file__).parents[1] / "fixtures" / "docs"
SUPPORTED_FIXTURES = sorted(
    path.name
    for path in FIXTURES.iterdir()
    if path.suffix in {".docx", ".md", ".png", ".html", ".pdf", ".xlsx", ".pptx"}
)


def connector(*paths: Path, max_file_mb: int = 100) -> UploadConnector:
    settings = Settings.model_validate({"ingest": {"max_file_mb": max_file_mb}})
    return UploadConnector(
        UploadConnector.Settings(paths=[str(path) for path in paths]),
        UploadConnector.Secrets(),
        ConnectorContext(settings=settings),
    )


async def scan(upload: UploadConnector) -> tuple[list[ItemRef], list[Skipped]]:
    refs, skipped = [], []
    async for item in upload.list_changes(None):
        if isinstance(item, ItemRef):
            refs.append(item)
        elif isinstance(item, Skipped):
            skipped.append(item)
    return refs, skipped


async def test_a_folder_gives_one_item_per_supported_file_with_relative_paths() -> None:
    refs, skipped = await scan(connector(FIXTURES))
    assert sorted(ref.external_id for ref in refs) == [f"docs/{n}" for n in SUPPORTED_FIXTURES]
    assert {ref.path for ref in refs} == {f"/docs/{n}" for n in SUPPORTED_FIXTURES}
    # The fixture generator script and the JSON snapshots are not documents.
    assert "docs/make_fixtures.py" in {item.external_id for item in skipped}
    assert all(not item.error for item in skipped)


async def test_subfolders_keep_their_relative_path(tmp_path: Path) -> None:
    (tmp_path / "HR" / "Policies").mkdir(parents=True)
    (tmp_path / "HR" / "Policies" / "leave.md").write_text("# Leave", encoding="utf-8")
    (tmp_path / ".hidden.md").write_text("x", encoding="utf-8")
    refs, _ = await scan(connector(tmp_path))
    assert [ref.external_id for ref in refs] == [f"{tmp_path.name}/HR/Policies/leave.md"]
    assert refs[0].path == f"/{tmp_path.name}/HR/Policies/leave.md"
    assert refs[0].mime_type == "text/markdown"


async def test_links_inside_a_folder_are_not_followed(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("server secret", encoding="utf-8")
    folder = tmp_path / "upload"
    folder.mkdir()
    try:
        (folder / "innocent.txt").symlink_to(secret)
    except OSError:
        pytest.skip("this account may not create links (Windows without developer mode)")
    refs, skipped = await scan(connector(folder))
    assert refs == []
    assert skipped[0].external_id == "upload/innocent.txt"
    assert "links are not followed" in skipped[0].reason


async def test_a_relative_dot_keeps_the_folder_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.md").write_text("# A", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    refs, _ = await scan(connector(Path(".")))
    assert [ref.external_id for ref in refs] == [f"{tmp_path.name}/a.md"]


async def test_fetch_returns_the_bytes_title_and_type(tmp_path: Path) -> None:
    note = tmp_path / "Travel policy.md"
    note.write_text("# Hotels\nUp to 120 EUR.", encoding="utf-8")
    upload = connector(note)
    refs, _ = await scan(upload)
    item = await upload.fetch(refs[0])
    assert refs[0].external_id == "Travel policy.md"
    assert item.content == note.read_bytes()
    assert item.title == "Travel policy.md"
    assert item.mime_type == "text/markdown"
    assert item.updated_at is not None and item.updated_at.tzinfo is not None


async def test_a_file_over_the_size_limit_is_rejected(tmp_path: Path) -> None:
    big = tmp_path / "big.txt"
    big.write_bytes(b"a" * (1024 * 1024 + 1))
    refs, skipped = await scan(connector(big, max_file_mb=1))
    assert refs == []
    assert skipped[0].error
    assert "limit 1 MB" in skipped[0].reason


async def test_test_reports_missing_paths(tmp_path: Path) -> None:
    assert (await connector(tmp_path).test()).ok
    result = await connector(tmp_path / "nope").test()
    assert not result.ok
    assert "not found" in result.message


# ZIP files (DESIGN §8.3): one level deep, at most 1,000 files and 1 GB unpacked.


def make_zip(path: Path, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return path


async def test_zip_members_become_items_under_the_zip_path(tmp_path: Path) -> None:
    archive = make_zip(
        tmp_path / "policies.zip",
        {"HR/leave.md": b"# Leave", "travel.txt": b"Hotels", "inner.zip": b"PK", "tool.exe": b""},
    )
    upload = connector(archive)
    refs, skipped = await scan(upload)
    assert sorted(ref.external_id for ref in refs) == [
        "policies.zip/HR/leave.md",
        "policies.zip/travel.txt",
    ]
    reasons = {item.external_id: item.reason for item in skipped}
    assert "not unpacked" in reasons["policies.zip/inner.zip"]  # one level deep only
    assert "policies.zip/tool.exe" in reasons
    leave = next(ref for ref in refs if ref.external_id.endswith("leave.md"))
    assert (await upload.fetch(leave)).content == b"# Leave"


async def test_check_zip_bomb_is_rejected_with_a_clear_error(zip_bomb: Path) -> None:
    refs, skipped = await scan(connector(zip_bomb))
    assert refs == []
    assert len(skipped) == 1
    assert skipped[0].error
    assert skipped[0].external_id == zip_bomb.name
    assert "unpacks to 1.1 GB" in skipped[0].reason
    assert "limit 1 GB" in skipped[0].reason


async def test_a_zip_with_too_many_files_is_rejected(tmp_path: Path) -> None:
    archive = make_zip(tmp_path / "many.zip", {f"{i}.txt": b"x" for i in range(1001)})
    refs, skipped = await scan(connector(archive))
    assert refs == []
    assert skipped[0].error
    assert "1,001 files (limit 1,000)" in skipped[0].reason


@pytest.mark.parametrize("bad", ["../escape.txt", "/etc/passwd.txt", "C:/Windows/x.txt"])
async def test_a_zip_with_unsafe_names_is_rejected(tmp_path: Path, bad: str) -> None:
    archive = make_zip(tmp_path / "slip.zip", {"ok.txt": b"fine", bad: b"bad"})
    refs, skipped = await scan(connector(archive))
    assert refs == []
    assert skipped[0].error
    assert "unsafe file name" in skipped[0].reason


async def test_a_broken_zip_is_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "broken.zip"
    archive.write_bytes(b"this is not a zip file")
    _, skipped = await scan(connector(archive))
    assert skipped[0].error
    assert "not a valid ZIP" in skipped[0].reason


async def test_a_zip_member_over_the_file_limit_is_rejected(tmp_path: Path) -> None:
    archive = make_zip(tmp_path / "a.zip", {"big.txt": b"a" * (1024 * 1024 + 1), "ok.txt": b"x"})
    refs, skipped = await scan(connector(archive, max_file_mb=1))
    assert [ref.external_id for ref in refs] == ["a.zip/ok.txt"]
    assert skipped[0].external_id == "a.zip/big.txt"
    assert skipped[0].error


async def test_a_member_whose_header_lies_about_its_size_is_rejected(tmp_path: Path) -> None:
    """The central directory says 10 bytes; the data unpacks to more. zipfile stops at the
    stated size and the checksum fails, so fetch refuses the member."""
    archive = make_zip(tmp_path / "liar.zip", {"liar.txt": b"b" * 5000})
    data = bytearray(archive.read_bytes())
    central = data.rfind(b"PK\x01\x02")
    data[central + 24 : central + 28] = (10).to_bytes(4, "little")  # uncompressed size
    archive.write_bytes(bytes(data))
    upload = connector(archive)
    refs, _ = await scan(upload)
    with pytest.raises(ItemRejected, match="could not be unpacked"):
        await upload.fetch(refs[0])


async def test_list_all_ids_is_refused_so_deletion_checks_cannot_misread_it(
    tmp_path: Path,
) -> None:
    """An empty or partial list would look like every other uploaded document was deleted
    (DESIGN §8.8 daily check). Uploads say so up front and refuse the call."""
    (tmp_path / "a.md").write_text("# A", encoding="utf-8")
    upload = connector(tmp_path)
    assert UploadConnector.lists_all_ids is False
    with pytest.raises(CannotListAllIds, match="only when an admin deletes them"):
        async for _ in upload.list_all_ids():
            pass
