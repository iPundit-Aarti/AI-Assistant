"""Citation previews (task 6.1, DESIGN §17.2, §18: `GET /api/citations/{chunk_id}`, access
re-checked): the chat screen's hover card and source panel read a cited passage through
this route. It answers only with passages the person may read now: a knowledge-base
passage through `visible_chunks` in their `user_session`, a chat file's passage only in
their own conversation. Everything else is "not found". Real Postgres and the real app
with the fake model (fixtures from test_admin_api and test_conversations_api)."""

# The `env` and `user` fixtures are imported and used as arguments.
# ruff: noqa: F811

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient

from lumen.access.principals import forget

from .test_admin_api import env, query, sign_in  # noqa: F401 (fixture)
from .test_chat_files import upload
from .test_conversations_api import (
    add_document_sync,
    add_person,
    new_conversation,
    send,
    user,  # noqa: F401 (fixture)
)


def cited(client: TestClient) -> dict[str, Any]:
    """Ask the leave question; the one citation of the answer."""
    stream = send(client, new_conversation(client), "How many days of leave do I get?")
    (citations,) = [data for name, data in stream if name == "citations"]
    assert len(citations) == 1, citations
    return dict(citations[0])


def test_a_cited_passage_can_be_previewed(user: TestClient, env: dict[str, Any]) -> None:
    query(
        env["dsn"],
        "UPDATE documents SET url = 'https://wiki.example.com/leave', "
        "source_updated_at = '2026-11-02T09:00:00+00' WHERE title = 'Leave policy'",
    )
    citation = cited(user)
    response = user.get(f"/api/citations/{citation['chunk_id']}")
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["chunk_id"] == citation["chunk_id"]
    assert preview["document_id"] == citation["document_id"]
    assert preview["title"] == "Leave policy"
    assert preview["text"] == "Employees get 20 days of annual leave."  # the full passage
    assert preview["url"] == "https://wiki.example.com/leave"
    assert preview["updated_at"].startswith("2026-11-02T09:00:00")
    assert preview["source_type"] == "upload"
    assert preview["source_name"] == "Wiki"
    assert preview["origin"] == "knowledge"


def test_access_is_checked_again_when_previewing(user: TestClient, env: dict[str, Any]) -> None:
    """A passage cited earlier is refused once the document is no longer visible to them."""
    chunk_id = cited(user)["chunk_id"]
    query(env["dsn"], "UPDATE chunks SET access = '{role:finance}'")
    query(env["dsn"], "UPDATE documents SET access = '{role:finance}'")
    response = user.get(f"/api/citations/{chunk_id}")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    assert "annual leave" not in response.text


def test_passages_of_documents_nobody_shared_are_not_found(
    user: TestClient, env: dict[str, Any]
) -> None:
    add_document_sync(env["dsn"], "Salaries", "The CEO earns 900,000 a year.", ["role:finance"])
    (row,) = query(
        env["dsn"],
        "SELECT c.id FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE d.title = 'Salaries'",
    )
    response = user.get(f"/api/citations/{row['id']}")
    assert response.status_code == 404
    assert "900,000" not in response.text
    unknown = user.get(f"/api/citations/{uuid.uuid4()}")
    assert unknown.status_code == 404


def test_a_chat_file_passage_only_in_its_own_conversation(
    user: TestClient, env: dict[str, Any]
) -> None:
    conversation_id = new_conversation(user)
    uploaded = upload(user, conversation_id, "notes.txt", b"The codename is BLUEBIRD.")
    assert uploaded.status_code == 201, uploaded.text
    (row,) = query(env["dsn"], "SELECT id FROM chat_file_chunks")

    mine = user.get(f"/api/citations/{row['id']}")
    assert mine.status_code == 200, mine.text
    preview = mine.json()
    assert preview["origin"] == "chat_file"
    assert preview["title"] == "notes.txt"
    assert "BLUEBIRD" in preview["text"]
    assert preview["url"] is None

    add_person(env["dsn"], "other@example.com")
    forget()
    other = sign_in(env["client"], "other@example.com")
    theirs = other.get(f"/api/citations/{row['id']}")
    assert theirs.status_code == 404
    assert "BLUEBIRD" not in theirs.text


def test_signed_out_previews_are_refused(env: dict[str, Any]) -> None:
    response = env["client"].get(f"/api/citations/{uuid.uuid4()}")
    assert response.status_code == 401
