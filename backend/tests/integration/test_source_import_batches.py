"""Batch lifecycle checks for chat source-import actions."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient

pytest_plugins = ("tests.integration.test_admin_api",)

CSV = b"email,id,name\nperson@example.test,1,Person\n"
DOCS = Path(__file__).parents[1] / "fixtures" / "docs"
MIXED_FORMATS = (
    ("table.pdf", "application/pdf"),
    ("headings.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ("sheet.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ("notes.md", "text/markdown"),
    ("page.html", "text/html"),
    ("staff.csv", "text/csv"),
    ("notes.txt", "text/plain"),
)


def new_action(admin: TestClient) -> tuple[str, str]:
    conversation = admin.post("/api/conversations", json={})
    assert conversation.status_code == 201, conversation.text
    conversation_id = conversation.json()["id"]
    response = admin.post(
        f"/api/conversations/{conversation_id}/source-import",
        json={},
    )
    assert response.status_code == 201, response.text
    return conversation_id, response.json()["action_id"]


def add_files(
    admin: TestClient,
    conversation_id: str,
    action_id: str,
    count: int,
) -> Any:
    response = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/file",
        files=[("files", (f"file-{index}.csv", CSV, "text/csv")) for index in range(count)],
    )
    return response


def test_batch_accepts_ten_files_and_rejects_an_eleventh(admin: TestClient) -> None:
    conversation_id, action_id = new_action(admin)
    response = add_files(admin, conversation_id, action_id, 10)

    assert response.status_code == 200, response.text
    assert response.json()["card"]["file_count"] == 10
    assert len(response.json()["card"]["files"]) == 10

    second_conversation, second_action = new_action(admin)
    rejected = add_files(admin, second_conversation, second_action, 11)
    assert rejected.status_code == 400
    assert "10" in rejected.json()["message"]


@pytest.mark.parametrize("count", [2, 5, 10])
def test_batch_accepts_mixed_supported_file_formats(admin: TestClient, count: int) -> None:
    conversation_id, action_id = new_action(admin)
    selected = [
        (
            "files",
            (
                f"mixed-{index}{Path(name).suffix}",
                (DOCS / name).read_bytes()
                if name in {"table.pdf", "headings.docx", "sheet.xlsx", "notes.md", "page.html"}
                else (CSV if name == "staff.csv" else b"Team notes for the test batch.\n"),
                mime,
            ),
        )
        for index, (name, mime) in enumerate(
            (MIXED_FORMATS * ((count + len(MIXED_FORMATS) - 1) // len(MIXED_FORMATS)))[:count]
        )
    ]

    response = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/file",
        files=selected,
    )

    assert response.status_code == 200, response.text
    files = response.json()["card"]["files"]
    assert response.json()["card"]["file_count"] == count
    assert len(files) == count
    assert all(item["status"] == "pending" for item in files)
    assert {item["name"].rsplit(".", 1)[-1] for item in files} >= {"pdf", "docx"}


def test_bad_file_does_not_discard_valid_files_in_a_batch(admin: TestClient) -> None:
    conversation_id, action_id = new_action(admin)

    response = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/file",
        files=[
            ("files", ("good.csv", CSV, "text/csv")),
            ("files", ("renamed.pdf", b"not a pdf", "application/pdf")),
            ("files", ("good.md", b"# Valid notes\n", "text/markdown")),
        ],
    )

    assert response.status_code == 200, response.text
    card = response.json()["card"]
    assert {item["name"] for item in card["files"]} == {"good.csv", "good.md"}
    assert [item["name"] for item in card["upload_errors"]] == ["renamed.pdf"]


def test_removing_a_file_erases_it_from_the_pending_batch(admin: TestClient) -> None:
    conversation_id, action_id = new_action(admin)
    uploaded = add_files(admin, conversation_id, action_id, 2)
    assert uploaded.status_code == 200, uploaded.text
    removed_id = uploaded.json()["card"]["files"][0]["id"]

    response = admin.delete(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/files/{removed_id}"
    )

    assert response.status_code == 200, response.text
    card = response.json()["card"]
    assert card["file_count"] == 1
    assert removed_id not in {item["id"] for item in card["files"]}


@pytest.mark.parametrize(
    "last_status",
    [
        "file_required",
        "choose_type",
        "choose_folder",
        "choose_access",
        "choose_exclusions",
        "review",
        "confirmed",
    ],
)
def test_cancel_at_each_step_erases_pending_file_rows(
    admin: TestClient,
    env: dict[str, Any],
    last_status: str,
) -> None:
    conversation_id, action_id = new_action(admin)
    if last_status != "file_required":
        uploaded = add_files(admin, conversation_id, action_id, 1)
        assert uploaded.status_code == 200, uploaded.text
    if last_status in {
        "choose_folder",
        "choose_access",
        "choose_exclusions",
        "review",
        "confirmed",
    }:
        response = admin.post(
            f"/api/conversations/{conversation_id}/source-import/{action_id}/type",
            json={"type": "company_document"},
        )
        assert response.status_code == 200, response.text
    if last_status in {"choose_access", "choose_exclusions", "review", "confirmed"}:
        response = admin.post(
            f"/api/conversations/{conversation_id}/source-import/{action_id}/folder",
            json={"choice": "none"},
        )
        assert response.status_code == 200, response.text
    if last_status in {"choose_exclusions", "review", "confirmed"}:
        response = admin.post(
            f"/api/conversations/{conversation_id}/source-import/{action_id}/access",
            json={"choice": "only_me", "principals": []},
        )
        assert response.status_code == 200, response.text
    if last_status in {"review", "confirmed"}:
        response = admin.post(
            f"/api/conversations/{conversation_id}/source-import/{action_id}/exclusions",
            json={"none": True, "text": None},
        )
        assert response.status_code == 200, response.text
    if last_status == "confirmed":
        response = admin.post(
            f"/api/conversations/{conversation_id}/source-import/{action_id}/confirm",
            json={"confirmed": True},
        )
        assert response.status_code == 200, response.text

    cancelled = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/cancel",
        json={},
    )

    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["card"]["status"] == "cancelled"

    async def verify() -> tuple[int, bytes | None]:
        conn = await asyncpg.connect(env["dsn"])
        try:
            count = await conn.fetchval(
                "SELECT count(*) FROM source_import_files WHERE action_id = $1",
                uuid.UUID(action_id),
            )
            legacy_file = await conn.fetchval(
                "SELECT file_enc FROM source_import_actions WHERE id = $1",
                uuid.UUID(action_id),
            )
            return count, legacy_file
        finally:
            await conn.close()

    count, legacy_file = asyncio.run(verify())
    assert count == 0
    assert legacy_file is None


def test_non_admin_cannot_cancel_or_remove_a_source_action(
    env: dict[str, Any],
) -> None:
    from tests.integration.test_admin_api import sign_in

    admin = sign_in(env["client"], "admin@example.com")
    conversation_id, action_id = new_action(admin)
    uploaded = add_files(admin, conversation_id, action_id, 1)
    assert uploaded.status_code == 200, uploaded.text
    file_id = uploaded.json()["card"]["files"][0]["id"]

    other = sign_in(env["client"], "user@example.com")
    remove = other.delete(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/files/{file_id}"
    )
    cancel = other.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/cancel",
        json={},
    )

    assert remove.status_code == 403
    assert cancel.status_code == 403


def test_legacy_single_file_import_remains_supported(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation_id, action_id = new_action(admin)
    uploaded = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/file",
        files={"file": ("policy.csv", CSV, "text/csv")},
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["card"]["file_count"] == 1

    for step, body in (
        ("type", {"type": "company_document"}),
        ("folder", {"choice": "none"}),
        ("access", {"choice": "only_me", "principals": []}),
        ("exclusions", {"none": True, "text": None}),
        ("confirm", {"confirmed": True}),
    ):
        response = admin.post(
            f"/api/conversations/{conversation_id}/source-import/{action_id}/{step}",
            json=body,
        )
        assert response.status_code == 200, response.text

    imported = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/import",
        json={},
    )

    assert imported.status_code == 200, imported.text
    assert imported.json()["card"]["status"] == "complete"
    assert imported.json()["card"]["result"]["queued"] == 1

    async def folder_assignment() -> uuid.UUID | None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            return await conn.fetchval(
                "SELECT folder_id FROM documents WHERE external_id = $1",
                f"chat-import:{action_id}",
            )
        finally:
            await conn.close()

    assert asyncio.run(folder_assignment()) is None


def test_batch_uses_per_file_settings_and_imports_all_files(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation_id, action_id = new_action(admin)
    uploaded = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/file",
        files=[
            ("files", ("first.csv", b"id,name\n1,Ari\n", "text/csv")),
            ("files", ("second.csv", b"id,name\n2,Bea\n", "text/csv")),
        ],
    )
    assert uploaded.status_code == 200, uploaded.text
    files = uploaded.json()["card"]["files"]

    for file in files:
        typed = admin.post(
            f"/api/conversations/{conversation_id}/source-import/{action_id}/type",
            json={"type": "company_document", "file_id": file["id"]},
        )
        assert typed.status_code == 200, typed.text
    folder = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/folder",
        json={"choice": "none"},
    )
    assert folder.status_code == 200, folder.text
    access = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/access",
        json={"choice": "only_me", "principals": []},
    )
    assert access.status_code == 200, access.text
    for file in files:
        exclusions = admin.post(
            f"/api/conversations/{conversation_id}/source-import/{action_id}/exclusions",
            json={"none": True, "file_id": file["id"]},
        )
        assert exclusions.status_code == 200, exclusions.text
    confirmed = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/confirm",
        json={"confirmed": True},
    )
    assert confirmed.status_code == 200, confirmed.text

    imported = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{action_id}/import",
        json={},
    )

    assert imported.status_code == 200, imported.text
    assert imported.json()["card"]["result"]["queued"] == 2
    assert [file["status"] for file in imported.json()["card"]["files"]] == [
        "waiting",
        "waiting",
    ]

    async def imported_count() -> int:
        conn = await asyncpg.connect(env["dsn"])
        try:
            return await conn.fetchval(
                "SELECT count(*) FROM documents WHERE external_id LIKE $1",
                f"chat-import:{action_id}:%",
            )
        finally:
            await conn.close()

    assert asyncio.run(imported_count()) == 2
