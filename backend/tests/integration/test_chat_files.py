"""Files and images in chat (task 5.4 Check, DESIGN §11): an image question works with a
fake vision model and degrades with the stated message without one; a chat file's
content never appears in another conversation. Real Postgres and the real app with the
fake model (fixtures from test_admin_api and test_conversations_api)."""

# The `env` and `user` fixtures are imported and used as arguments.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient

from lumen.chat import files as chat_files
from lumen.chat.files import IMAGE_NOTE, clean_chat_files
from lumen.config import Settings
from lumen.jobs.queue import Job
from lumen.jobs.registry import JobContext
from lumen.llm import fake

from .test_admin_api import env, query, sign_in  # noqa: F401 (fixture)
from .test_conversations_api import add_person, events, new_conversation, user  # noqa: F401

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg=="
)
CODENAME = "The secret project codename is BLUEBIRD."


@pytest.fixture(autouse=True)
def clear_fake() -> None:
    fake.calls.clear()
    fake.requests.clear()


def upload(client: TestClient, conversation_id: str, name: str, data: bytes) -> Any:
    return client.post(
        f"/api/conversations/{conversation_id}/files",
        files={"file": (name, data, "application/octet-stream")},
    )


def ask(
    client: TestClient, conversation_id: str, text: str, file_ids: list[str] | None = None
) -> list[tuple[str, Any]]:
    response = client.post(
        f"/api/conversations/{conversation_id}/messages",
        json={"text": text, "file_ids": file_ids or []},
    )
    assert response.status_code == 200, response.text
    return events(response.text)


def prompts(model: str) -> list[list[dict[str, Any]]]:
    return [messages for name, messages in fake.requests if name == model]


def everything_sent(model: str) -> str:
    return json.dumps(prompts(model))


def answer_text(stream: list[tuple[str, Any]]) -> str:
    name, data = stream[-1]
    assert name == "done", stream[-1]
    return str(data["text"])


# --- Check: an image question with a fake vision model, and without one --------------------


def test_check_an_image_goes_to_the_vision_model(user: TestClient, env: dict[str, Any]) -> None:
    query(
        env["dsn"],
        "UPDATE model_profiles SET vision_model = 'Fake:fake/vision', "
        "capabilities = capabilities || '{\"vision\": true}'",
    )
    conversation_id = new_conversation(user)
    uploaded = upload(user, conversation_id, "door.png", PNG)
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["kind"] == "image"

    stream = ask(user, conversation_id, "What does this sign say?", [uploaded.json()["id"]])
    assert stream[0][1]["model"] == "Fake:fake/vision"
    (sent,) = prompts("fake/vision")
    question = sent[-1]
    assert question["role"] == "user"
    parts = question["content"]
    assert parts[0] == {"type": "text", "text": "What does this sign say?"}
    assert parts[1]["type"] == "image_url"
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert IMAGE_NOTE not in answer_text(stream)

    messages = user.get(f"/api/conversations/{conversation_id}").json()["messages"]
    assert messages[0]["attachments"][0]["name"] == "door.png"


def test_check_without_a_vision_model_the_image_text_is_used_with_the_stated_message(
    user: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat_files, "read_text", _fake_ocr)
    conversation_id = new_conversation(user)
    uploaded = upload(user, conversation_id, "door.png", PNG).json()

    stream = ask(user, conversation_id, "What does this sign say?", [uploaded["id"]])
    assert stream[0][1]["model"] == "Fake:fake/chat"
    sent = everything_sent("fake/chat")
    assert "image_url" not in sent  # the model can't take images
    assert "EXIT ONLY - DOOR 3" in sent
    assert "Attached image: door.png" in sent
    assert answer_text(stream).endswith(IMAGE_NOTE)


def _fake_ocr(path: str, mime: str, settings: Settings) -> str:
    return "EXIT ONLY - DOOR 3" if mime.startswith("image/") else CODENAME


# --- Check: a chat file's content never appears in another conversation ---------------------


def test_check_a_chat_file_never_appears_in_another_conversation(
    user: TestClient, env: dict[str, Any]
) -> None:
    first, second = new_conversation(user), new_conversation(user)
    uploaded = upload(user, first, "notes.txt", CODENAME.encode())
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["kind"] == "document"

    ask(user, first, "What is the project codename?")
    assert "BLUEBIRD" in everything_sent("fake/chat")

    fake.requests.clear()
    ask(user, second, "What is the project codename?")
    assert "BLUEBIRD" not in everything_sent("fake/chat")

    add_person(env["dsn"], "other@example.com")
    other = sign_in(env["client"], "other@example.com")
    fake.requests.clear()
    ask(other, new_conversation(other), "What is the project codename?")
    assert "BLUEBIRD" not in everything_sent("fake/chat")


def test_chat_file_text_is_stored_encrypted(user: TestClient, env: dict[str, Any]) -> None:
    upload(user, new_conversation(user), "notes.txt", CODENAME.encode())
    (file_row,) = query(env["dsn"], "SELECT * FROM chat_files")
    assert b"BLUEBIRD" not in bytes(file_row["extracted_text_enc"])
    for row in query(env["dsn"], "SELECT text_enc FROM chat_file_chunks"):
        assert b"BLUEBIRD" not in bytes(row["text_enc"])
    stored = Path(env["settings"].storage.files_path) / file_row["file_path"]
    assert b"BLUEBIRD" not in stored.read_bytes()


def test_files_of_another_conversation_cannot_be_attached(user: TestClient) -> None:
    first, second = new_conversation(user), new_conversation(user)
    file_id = upload(user, first, "notes.txt", CODENAME.encode()).json()["id"]
    response = user.post(
        f"/api/conversations/{second}/messages", json={"text": "Read it", "file_ids": [file_id]}
    )
    assert response.status_code == 404


def test_uploading_to_someone_elses_conversation_is_not_found(
    user: TestClient, env: dict[str, Any]
) -> None:
    conversation_id = new_conversation(user)
    add_person(env["dsn"], "other@example.com")
    other = sign_in(env["client"], "other@example.com")
    response = upload(other, conversation_id, "notes.txt", CODENAME.encode())
    assert response.status_code == 404


# --- Screening, limits, file types ----------------------------------------------------------


def test_personal_data_is_flagged_but_kept(user: TestClient, env: dict[str, Any]) -> None:
    text = b"Salary review: Alice Smith earns 85000 a year."
    upload(user, new_conversation(user), "review.txt", text)
    (row,) = query(env["dsn"], "SELECT has_personal_data, pii_findings FROM chat_files")
    assert row["has_personal_data"] is True
    assert json.loads(row["pii_findings"]) == {"PERSON": 1, "SALARY": 1}  # counts, no values


def test_too_big_and_unsupported_files_are_refused(user: TestClient) -> None:
    conversation_id = new_conversation(user)
    too_big = upload(user, conversation_id, "big.png", PNG + b"\0" * (10 * 1024 * 1024))
    assert too_big.status_code == 413
    assert upload(user, conversation_id, "tool.exe", b"MZ...").status_code == 415
    renamed = upload(user, conversation_id, "report.pdf", b"MZ this is a program")
    assert renamed.status_code == 415


# --- Clean-up job ---------------------------------------------------------------------------


def test_old_chat_files_are_deleted_by_the_clean_up_job(
    user: TestClient, env: dict[str, Any]
) -> None:
    old, recent = new_conversation(user), new_conversation(user)
    upload(user, old, "old.txt", b"Old notes.")
    upload(user, recent, "new.txt", b"New notes.")
    query(
        env["dsn"],
        "UPDATE conversations SET last_message_at = $2 WHERE id = $1",
        uuid.UUID(old),
        datetime.now(UTC) - timedelta(days=31),
    )
    old_path = query(env["dsn"], "SELECT file_path FROM chat_files WHERE name = 'old.txt'")[0]

    async def run() -> None:
        pool = await asyncpg.create_pool(env["dsn"], min_size=1, max_size=2)
        try:
            job = Job(
                id=1,
                kind="clean_chat_files",
                payload={},
                priority=0,
                status="running",
                attempts=1,
                max_attempts=3,
                locked_by="test",
            )
            await clean_chat_files({}, JobContext(env["settings"], pool, job))
        finally:
            await pool.close()

    asyncio.run(run())
    names = [r["name"] for r in query(env["dsn"], "SELECT name FROM chat_files")]
    assert names == ["new.txt"]
    assert not (Path(env["settings"].storage.files_path) / old_path["file_path"]).exists()
    assert query(env["dsn"], "SELECT count(*) AS n FROM chat_file_chunks")[0]["n"] == 1
