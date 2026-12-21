from __future__ import annotations

import asyncio
import io
import uuid
import zipfile
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient

from lumen.crypto.box import load_box
from lumen.ids import uuid7
from lumen.source_archives import MAX_DOWNLOAD_ALL_BYTES, SYNC_ARCHIVE_BYTES
from lumen.storage import FileStore
from tests.integration.test_admin_api import query, sign_in, work

pytest_plugins = ("tests.integration.test_admin_api",)


def test_confirmed_delete_removes_document_chunks_and_file_without_cell_values(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    conversation_id = conversation["id"]
    source_id, document_id, chunk_id, dataset_id = uuid7(), uuid7(), uuid7(), uuid7()
    storage_root = Path(env["settings"].storage.files_path)
    storage_root.mkdir(parents=True, exist_ok=True)
    file_path = storage_root / "source.enc"
    file_path.write_bytes(b"test file")

    async def seed() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            await conn.execute(
                "INSERT INTO connectors (id, type, name, config, default_access) "
                "VALUES ($1, 'upload', 'delete-test', '{}'::jsonb, '{everyone}')",
                source_id,
            )
            await conn.execute(
                "INSERT INTO documents (id, connector_id, external_id, title, access, status, "
                "file_path) VALUES ($1, $2, $3, 'Sensitive file', '{everyone}', 'indexed', $4)",
                document_id,
                source_id,
                str(document_id),
                "source.enc",
            )
            await conn.execute(
                "INSERT INTO chunks (id, document_id, position, text, token_count, access) "
                "VALUES ($1, $2, 0, 'SECRET-CELL-VALUE', 1, '{everyone}')",
                chunk_id,
                document_id,
            )
            await conn.execute(
                "INSERT INTO personal.datasets "
                "(id,name,description,owner_match_column,key_column,fields,admin_roles) "
                "VALUES ($1,'delete_dataset','Data','email',NULL,'[]'::jsonb,'{}')",
                dataset_id,
            )
            await conn.execute(
                "INSERT INTO personal.records "
                "(id,dataset_id,owner_user_id,source_key,data_enc) VALUES ($1,$2,$3,'key',$4)",
                uuid7(),
                dataset_id,
                env["users"]["admin@example.com"],
                b"encrypted record",
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    started = admin.post(
        f"/api/conversations/{conversation_id}/source-import/intent",
        json={"text": "delete source"},
    )
    assert started.status_code == 200, started.text
    card = started.json()["card"]
    selected = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{card['action_id']}/delete/select",
        json={
            "source_ids": [str(document_id), str(dataset_id)],
            "source_modes": {str(document_id): "delete"},
            "folder_ids": [],
            "folder_delete_modes": {},
        },
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["card"]["status"] == "review_delete"

    deleted = admin.post(
        f"/api/conversations/{conversation_id}/source-import/{card['action_id']}/delete/confirm",
        json={"confirmed": True},
    )

    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["card"]["status"] == "complete"
    assert not file_path.exists()

    async def verify() -> tuple[int, int, int, int, str]:
        conn = await asyncpg.connect(env["dsn"])
        try:
            documents = await conn.fetchval(
                "SELECT count(*) FROM documents WHERE id = $1", document_id
            )
            chunks = await conn.fetchval("SELECT count(*) FROM chunks WHERE id = $1", chunk_id)
            datasets = await conn.fetchval(
                "SELECT count(*) FROM personal.datasets WHERE id = $1", dataset_id
            )
            records = await conn.fetchval(
                "SELECT count(*) FROM personal.records WHERE dataset_id = $1", dataset_id
            )
            audit = await conn.fetchval(
                "SELECT coalesce(string_agg(details::text, ' '), '') FROM audit_log "
                "WHERE action = 'source_delete.confirm'"
            )
            return documents, chunks, datasets, records, audit
        finally:
            await conn.close()

    documents, chunks, datasets, records, audit = asyncio.run(verify())
    assert documents == 0
    assert chunks == 0
    assert datasets == 0
    assert records == 0
    assert str(document_id) in audit
    assert "Sensitive file" not in audit
    assert "SECRET-CELL-VALUE" not in audit


def test_delete_requires_confirmation_and_rolls_back_on_database_failure(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    document_id, source_id, chunk_id = uuid7(), uuid7(), uuid7()
    store = FileStore(
        Path(env["settings"].storage.files_path),
        load_box_sync(env),
    )
    file_path = store.save(b"stored content", "rollback.txt")

    async def seed() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            await conn.execute(
                "INSERT INTO connectors (id,type,name,config,default_access) "
                "VALUES ($1,'upload',$2,'{}'::jsonb,'{everyone}')",
                source_id,
                f"delete-rollback-{source_id}",
            )
            await conn.execute(
                "INSERT INTO documents "
                "(id,connector_id,external_id,title,access,status,file_path) "
                "VALUES ($1,$2,$3,'Rollback source','{everyone}','indexed',$4)",
                document_id,
                source_id,
                str(document_id),
                file_path,
            )
            await conn.execute(
                "INSERT INTO chunks (id,document_id,position,text,token_count,access) "
                "VALUES ($1,$2,0,'rollback text',2,'{everyone}')",
                chunk_id,
                document_id,
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "delete source"},
    )
    action_id = started.json()["card"]["action_id"]
    selected = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/select",
        json={
            "source_ids": [str(document_id)],
            "folder_ids": [],
            "folder_delete_modes": {},
        },
    )
    assert selected.status_code == 200, selected.text
    unconfirmed = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/confirm",
        json={"confirmed": False},
    )
    assert unconfirmed.status_code == 422

    async def install_failure() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            await conn.execute(
                """
                CREATE FUNCTION reject_source_delete() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN
                  RAISE EXCEPTION 'injected delete failure';
                END;
                $$
                """
            )
            await conn.execute(
                "CREATE TRIGGER reject_source_delete BEFORE DELETE ON documents "
                "FOR EACH ROW EXECUTE FUNCTION reject_source_delete()"
            )
        finally:
            await conn.close()

    asyncio.run(install_failure())
    with pytest.raises(asyncpg.PostgresError, match="injected delete failure"):
        admin.post(
            f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/confirm",
            json={"confirmed": True},
        )

    async def verify() -> tuple[int, int]:
        conn = await asyncpg.connect(env["dsn"])
        try:
            return (
                await conn.fetchval("SELECT count(*) FROM documents WHERE id=$1", document_id),
                await conn.fetchval("SELECT count(*) FROM chunks WHERE id=$1", chunk_id),
            )
        finally:
            await conn.close()

    assert asyncio.run(verify()) == (1, 1)
    assert store.open(file_path) == b"stored content"


def test_non_admin_cannot_select_or_confirm_source_deletion(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "delete sources"},
    )
    action_id = started.json()["card"]["action_id"]
    other = sign_in(env["client"], "user@example.com")

    selected = other.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/select",
        json={"source_ids": [], "folder_ids": [], "folder_delete_modes": {}},
    )
    confirmed = other.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/confirm",
        json={"confirmed": True},
    )

    assert selected.status_code == 403
    assert confirmed.status_code == 403


def test_create_folder_by_text_accepts_existing_or_new_files(
    admin: TestClient,
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "create folder Policies"},
    )
    assert started.status_code == 200, started.text
    card = started.json()["card"]
    assert card["status"] == "choose_folder_name"

    named = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{card['action_id']}/folder-name",
        json={"name": "Policies"},
    )
    assert named.status_code == 200, named.text
    assert named.json()["card"]["status"] == "choose_folder"

    existing = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{card['action_id']}/folder",
        json={"choice": "none", "source_ids": []},
    )
    assert existing.status_code == 200, existing.text
    assert existing.json()["card"]["status"] == "choose_access"


def test_update_replacement_keeps_audience_and_hash_noop(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    document_id, source_id = uuid7(), uuid7()
    stored_name = ""

    async def seed() -> None:
        nonlocal stored_name
        conn = await asyncpg.connect(env["dsn"])
        try:
            box = await load_box(conn, env["settings"])
            store = FileStore(Path(env["settings"].storage.files_path), box)
            stored_name = store.save(b"old replacement content", f"{document_id}.txt")
            await conn.execute(
                "INSERT INTO connectors (id, type, name, config, default_access) "
                "VALUES ($1, 'upload', $2, '{}'::jsonb, '{role:hr}')",
                source_id,
                f"update-{source_id}",
            )
            await conn.execute(
                "INSERT INTO documents (id, connector_id, external_id, title, mime_type, "
                "access, status, file_path) VALUES ($1,$2,$3,'Policy','text/plain',"
                "'{role:hr}','indexed',$4)",
                document_id,
                source_id,
                str(document_id),
                stored_name,
            )
            await conn.execute(
                "INSERT INTO chunks (id, document_id, position, text, token_count, access) "
                "VALUES ($1,$2,0,'old content',2,'{role:hr}')",
                uuid7(),
                document_id,
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "update source"},
    )
    card = started.json()["card"]
    selected = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{card['action_id']}/update/select",
        json={"source_id": str(document_id)},
    )
    assert selected.status_code == 200, selected.text

    identical = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{card['action_id']}/update/file",
        files={"file": ("policy.txt", b"old replacement content", "text/plain")},
    )
    assert identical.status_code == 200, identical.text
    assert identical.json()["card"]["status"] == "complete"
    assert identical.json()["card"]["result"]["unchanged"] is True


def test_broadening_move_requires_separate_confirmation(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import",
        json={},
    )
    action_id = started.json()["action_id"]
    folder_id, document_id, source_id = uuid7(), uuid7(), uuid7()

    async def seed() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            await conn.execute(
                "INSERT INTO connectors (id,type,name,config,default_access) "
                "VALUES ($1,'upload',$2,'{}'::jsonb,'{role:hr}')",
                source_id,
                f"broad-{source_id}",
            )
            await conn.execute(
                "INSERT INTO source_folders (id,name,audience,created_by) "
                "VALUES ($1,'Everyone folder','{everyone}',$2)",
                folder_id,
                env["users"]["admin@example.com"],
            )
            await conn.execute(
                "INSERT INTO documents (id,connector_id,external_id,title,access,status) "
                "VALUES ($1,$2,$3,'Private policy','{role:hr}','indexed')",
                document_id,
                source_id,
                str(document_id),
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    uploaded = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/file",
        files={"file": ("new-policy.txt", b"New policy", "text/plain")},
    )
    assert uploaded.status_code == 200, uploaded.text
    final = None
    for step, body in (
        ("type", {"type": "company_document"}),
        (
            "folder",
            {"choice": "existing", "folder_id": str(folder_id), "source_ids": [str(document_id)]},
        ),
        (
            "access",
            {
                "choice": "hr",
                "principals": [],
                "folder_audience_choice": "keep",
            },
        ),
        ("exclusions", {"none": True, "text": None}),
    ):
        response = admin.post(
            f"/api/conversations/{conversation['id']}/source-import/{action_id}/{step}",
            json=body,
        )
        assert response.status_code == 200, response.text
        final = response.json()["card"]
    assert final is not None and final["audience_change_warning"] is True
    normal_confirm = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/confirm",
        json={"confirmed": True, "broaden_confirmed": False},
    )
    assert normal_confirm.status_code == 409


def test_update_action_replay_by_another_user_is_rejected(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "update source"},
    )
    action_id = started.json()["card"]["action_id"]
    other = sign_in(env["client"], "user@example.com")
    replay = other.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/update/select",
        json={"source_id": str(uuid7())},
    )
    assert replay.status_code == 403


def test_archive_choice_removes_source_from_search_and_stores_encrypted_safe_zip(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    document_id, source_id = uuid7(), uuid7()
    store = FileStore(
        Path(env["settings"].storage.files_path),
        load_box_sync(env),
    )
    stored_path = store.save(b"name,department\nAda,Engineering\n", "staff.csv")

    async def seed() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            await conn.execute(
                "INSERT INTO connectors (id,type,name,config,default_access) "
                "VALUES ($1,'upload',$2,'{}'::jsonb,'{role:hr}')",
                source_id,
                f"archive-{source_id}",
            )
            await conn.execute(
                "INSERT INTO documents (id,connector_id,external_id,title,mime_type,path,"
                "access,status,file_path,size_bytes) "
                "VALUES ($1,$2,$3,'staff.csv','text/csv','/HR/staff.csv',"
                "'{role:hr}','indexed',$4,32)",
                document_id,
                source_id,
                str(document_id),
                stored_path,
            )
            await conn.execute(
                "INSERT INTO chunks (id,document_id,position,text,token_count,access) "
                "VALUES ($1,$2,0,'Ada Engineering',2,'{role:hr}')",
                uuid7(),
                document_id,
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "delete source"},
    )
    assert started.status_code == 200, started.text
    action_id = started.json()["card"]["action_id"]
    selected = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/select",
        json={
            "source_ids": [str(document_id)],
            "source_modes": {str(document_id): "archive"},
            "folder_ids": [],
            "folder_delete_modes": {},
        },
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["card"]["status"] == "review_archive"
    archived = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/archive/confirm",
        json={"confirmed": True},
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["card"]["status"] == "complete"

    async def verify() -> tuple[int, int, Any, int]:
        conn = await asyncpg.connect(env["dsn"])
        try:
            return (
                await conn.fetchval("SELECT count(*) FROM documents WHERE id=$1", document_id),
                await conn.fetchval(
                    "SELECT count(*) FROM chunks WHERE document_id=$1", document_id
                ),
                await conn.fetchrow(
                    "SELECT id,name,original_folder,audience_label,size_bytes,file_path,hash,"
                    "archived_by,archived_at "
                    "FROM source_archives WHERE original_document_id=$1",
                    document_id,
                ),
                await conn.fetchval(
                    "SELECT count(*) FROM source_folders WHERE name='Older files' AND is_system"
                ),
            )
        finally:
            await conn.close()

    document_count, chunk_count, archive, system_folder_count = asyncio.run(verify())
    assert document_count == 0
    assert chunk_count == 0
    assert archive["original_folder"] == "/HR"
    assert archive["audience_label"] == "HR"
    assert archive["size_bytes"] > 0
    assert len(archive["hash"]) == 64
    assert archive["archived_by"] == env["users"]["admin@example.com"]
    assert archive["archived_at"] is not None
    assert system_folder_count == 1
    raw_archive = (Path(env["settings"].storage.files_path) / archive["file_path"]).read_bytes()
    assert raw_archive != store.open(archive["file_path"])
    with zipfile.ZipFile(io.BytesIO(store.open(archive["file_path"]))) as zipped:
        assert zipped.namelist() == ["staff.csv"]
        assert zipped.read("staff.csv") == b"name,department\nAda,Engineering\n"
    assert not (Path(env["settings"].storage.files_path) / stored_path).exists()


def test_archive_failure_keeps_document_chunks_and_original_file(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    document_id, source_id, chunk_id = uuid7(), uuid7(), uuid7()
    store = FileStore(Path(env["settings"].storage.files_path), load_box_sync(env))
    stored_path = store.save(b"safe content", "unsafe.csv")

    async def seed() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            await conn.execute(
                "INSERT INTO connectors (id,type,name,config,default_access) "
                "VALUES ($1,'upload',$2,'{}'::jsonb,'{everyone}')",
                source_id,
                f"unsafe-archive-{source_id}",
            )
            await conn.execute(
                "INSERT INTO documents (id,connector_id,external_id,title,mime_type,access,"
                "status,file_path) VALUES ($1,$2,$3,'../unsafe.csv','text/csv',"
                "'{everyone}','indexed',$4)",
                document_id,
                source_id,
                str(document_id),
                stored_path,
            )
            await conn.execute(
                "INSERT INTO chunks (id,document_id,position,text,token_count,access) "
                "VALUES ($1,$2,0,'safe content',2,'{everyone}')",
                chunk_id,
                document_id,
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "delete source"},
    )
    action_id = started.json()["card"]["action_id"]
    selected = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/select",
        json={
            "source_ids": [str(document_id)],
            "source_modes": {str(document_id): "archive"},
            "folder_ids": [],
            "folder_delete_modes": {},
        },
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["card"]["status"] == "review_archive"

    result = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/archive/confirm",
        json={"confirmed": True},
    )

    assert result.status_code >= 400
    assert (Path(env["settings"].storage.files_path) / stored_path).exists()

    async def counts() -> tuple[int, int]:
        conn = await asyncpg.connect(env["dsn"])
        try:
            return (
                await conn.fetchval("SELECT count(*) FROM documents WHERE id=$1", document_id),
                await conn.fetchval("SELECT count(*) FROM chunks WHERE id=$1", chunk_id),
            )
        finally:
            await conn.close()

    assert asyncio.run(counts()) == (1, 1)


def test_large_archive_uses_worker_and_reports_completion(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    document_id, source_id = uuid7(), uuid7()
    store = FileStore(Path(env["settings"].storage.files_path), load_box_sync(env))
    stored_path = store.save(b"stored content", "large-source.txt")

    async def seed() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            await conn.execute(
                "INSERT INTO connectors (id,type,name,config,default_access) "
                "VALUES ($1,'upload',$2,'{}'::jsonb,'{everyone}')",
                source_id,
                f"large-archive-{source_id}",
            )
            await conn.execute(
                "INSERT INTO documents "
                "(id,connector_id,external_id,title,mime_type,access,status,file_path,size_bytes) "
                "VALUES ($1,$2,$3,'large-source.txt','text/plain','{everyone}','indexed',$4,$5)",
                document_id,
                source_id,
                str(document_id),
                stored_path,
                SYNC_ARCHIVE_BYTES + 1,
            )
            await conn.execute(
                "INSERT INTO chunks (id,document_id,position,text,token_count,access) "
                "VALUES ($1,$2,0,'stored content',2,'{everyone}')",
                uuid7(),
                document_id,
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "delete source"},
    )
    action_id = started.json()["card"]["action_id"]
    selected = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/select",
        json={
            "source_ids": [str(document_id)],
            "source_modes": {str(document_id): "archive"},
            "folder_ids": [],
            "folder_delete_modes": {},
        },
    )
    assert selected.status_code == 200, selected.text
    queued = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/archive/confirm",
        json={"confirmed": True},
    )
    assert queued.status_code == 200, queued.text
    assert queued.json()["card"]["status"] == "archive_processing"
    assert query(env["dsn"], "SELECT status FROM source_archives")[0]["status"] == "processing"
    assert query(env["dsn"], "SELECT id FROM documents WHERE id=$1", document_id)

    work(env)
    refreshed = admin.get(f"/api/conversations/{conversation['id']}/source-import/{action_id}")
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["card"]["status"] == "complete"
    assert query(env["dsn"], "SELECT id FROM documents WHERE id=$1", document_id) == []
    archive = query(
        env["dsn"],
        "SELECT status,file_path FROM source_archives WHERE original_document_id=$1",
        document_id,
    )[0]
    assert archive["status"] == "ready"
    assert not (Path(env["settings"].storage.files_path) / stored_path).exists()
    with zipfile.ZipFile(io.BytesIO(store.open(archive["file_path"]))) as zipped:
        assert zipped.namelist() == ["large-source.txt"]
        assert zipped.read("large-source.txt") == b"stored content"


def test_change_access_has_a_separate_broadening_confirmation(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    document_id, source_id, chunk_id = uuid7(), uuid7(), uuid7()

    async def seed() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            await conn.execute(
                "INSERT INTO connectors (id,type,name,config,default_access) "
                "VALUES ($1,'upload',$2,'{}'::jsonb,'{role:hr}')",
                source_id,
                f"change-access-{source_id}",
            )
            await conn.execute(
                "INSERT INTO documents (id,connector_id,external_id,title,access,status) "
                "VALUES ($1,$2,$3,'Private policy','{role:hr}','indexed')",
                document_id,
                source_id,
                str(document_id),
            )
            await conn.execute(
                "INSERT INTO chunks (id,document_id,position,text,token_count,access) "
                "VALUES ($1,$2,0,'private text',2,'{role:hr}')",
                chunk_id,
                document_id,
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "delete source"},
    )
    action_id = started.json()["card"]["action_id"]
    selected = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/select",
        json={
            "source_ids": [str(document_id)],
            "source_modes": {str(document_id): "access"},
            "folder_ids": [],
            "folder_delete_modes": {},
        },
    )
    assert selected.status_code == 200, selected.text
    assert selected.json()["card"]["status"] == "change_access"
    changed = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/access",
        json={"choice": "everyone", "principals": ["everyone"]},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["card"]["audience_change_warning"] is True
    confirmation = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/access/confirm",
        json={"confirmed": True, "broaden_confirmed": False},
    )
    assert confirmation.status_code == 409
    broadened = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/access/confirm",
        json={"confirmed": True, "broaden_confirmed": True},
    )
    assert broadened.status_code == 200, broadened.text
    assert broadened.json()["card"]["status"] == "complete"

    async def verify() -> tuple[list[str], list[str]]:
        conn = await asyncpg.connect(env["dsn"])
        try:
            return (
                await conn.fetchval("SELECT access FROM documents WHERE id=$1", document_id),
                await conn.fetchval("SELECT access FROM chunks WHERE id=$1", chunk_id),
            )
        finally:
            await conn.close()

    assert asyncio.run(verify()) == (["everyone"], ["everyone"])


def test_narrowing_access_needs_one_confirmation_and_cancel_changes_nothing(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    document_id, source_id, chunk_id = uuid7(), uuid7(), uuid7()

    async def seed() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            await conn.execute(
                "INSERT INTO connectors (id,type,name,config,default_access) "
                "VALUES ($1,'upload',$2,'{}'::jsonb,'{everyone}')",
                source_id,
                f"narrow-access-{source_id}",
            )
            await conn.execute(
                "INSERT INTO documents (id,connector_id,external_id,title,access,status) "
                "VALUES ($1,$2,$3,'Private file','{everyone}','indexed')",
                document_id,
                source_id,
                str(document_id),
            )
            await conn.execute(
                "INSERT INTO chunks (id,document_id,position,text,token_count,access) "
                "VALUES ($1,$2,0,'private text',2,'{everyone}')",
                chunk_id,
                document_id,
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "delete source"},
    )
    action_id = started.json()["card"]["action_id"]
    selected = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/select",
        json={
            "source_ids": [str(document_id)],
            "source_modes": {str(document_id): "access"},
            "folder_ids": [],
            "folder_delete_modes": {},
        },
    )
    assert selected.status_code == 200, selected.text
    narrowed = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/access",
        json={"choice": "only_me", "principals": []},
    )
    assert narrowed.status_code == 200, narrowed.text
    assert narrowed.json()["card"]["audience_change_warning"] is False
    completed = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/delete/access/confirm",
        json={"confirmed": True, "broaden_confirmed": False},
    )
    assert completed.status_code == 200, completed.text

    second = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "delete source"},
    )
    cancel_action_id = second.json()["card"]["action_id"]
    select_again = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{cancel_action_id}/delete/select",
        json={
            "source_ids": [str(document_id)],
            "source_modes": {str(document_id): "access"},
            "folder_ids": [],
            "folder_delete_modes": {},
        },
    )
    assert select_again.status_code == 200, select_again.text
    proposed_broaden = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{cancel_action_id}/delete/access",
        json={"choice": "everyone", "principals": ["everyone"]},
    )
    assert proposed_broaden.status_code == 200, proposed_broaden.text
    assert proposed_broaden.json()["card"]["audience_change_warning"] is True
    cancelled = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{cancel_action_id}/cancel"
    )
    assert cancelled.status_code == 200, cancelled.text

    async def verify() -> tuple[list[str], list[str]]:
        conn = await asyncpg.connect(env["dsn"])
        try:
            return (
                await conn.fetchval("SELECT access FROM documents WHERE id=$1", document_id),
                await conn.fetchval("SELECT access FROM chunks WHERE id=$1", chunk_id),
            )
        finally:
            await conn.close()

    expected = [f"user:{env['users']['admin@example.com']}"]
    assert asyncio.run(verify()) == (expected, expected)


def test_download_all_rejects_non_admin_and_enforces_bundle_size_limit(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    admin_user = uuid.UUID(str(env["users"]["admin@example.com"]))
    archive_id = uuid7()
    query(
        env["dsn"],
        "INSERT INTO source_archives "
        "(id,original_document_id,name,original_folder,audience_label,size_bytes,"
        "archived_by,status) "
        "VALUES ($1,$2,'large.zip','/HR','HR',$3,$4,'ready')",
        archive_id,
        uuid7(),
        MAX_DOWNLOAD_ALL_BYTES + 1,
        admin_user,
    )
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "show older files"},
    )
    assert started.status_code == 200, started.text
    action_id = started.json()["card"]["action_id"]
    path = (
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/"
        "older-files/download-all"
    )

    oversized = admin.get(path)
    other = sign_in(env["client"], "user@example.com")
    denied = other.get(path)
    other.cookies.clear()
    unknown = other.get(path)

    assert denied.status_code == 403
    assert unknown.status_code == 401
    assert oversized.status_code == 413
    assert "download files in parts" in oversized.text


def test_archived_file_download_is_admin_only_and_audits_ids_without_names(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    admin_user = uuid.UUID(str(env["users"]["admin@example.com"]))
    archive_id = uuid7()
    store = FileStore(Path(env["settings"].storage.files_path), load_box_sync(env))
    file_path = store.save(b"private archive bytes", "older.zip")

    async def seed() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            await conn.execute(
                "INSERT INTO source_folders (id,name,audience,created_by,is_system) "
                "VALUES ($1,'Older files',ARRAY[]::text[],$2,true) "
                "ON CONFLICT (lower(name)) DO NOTHING",
                uuid7(),
                admin_user,
            )
            await conn.execute(
                "INSERT INTO source_archives "
                "(id,original_document_id,name,original_folder,audience_label,size_bytes,hash,"
                "file_path,archived_by) VALUES ($1,$5,'private-title.zip','/HR','HR',21,$2,$3,$4)",
                archive_id,
                "a" * 64,
                file_path,
                admin_user,
                uuid7(),
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    started = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "show older files"},
    )
    assert started.status_code == 200, started.text
    action_id = started.json()["card"]["action_id"]
    downloaded = admin.get(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/"
        f"archives/{archive_id}/download"
    )
    other = sign_in(env["client"], "user@example.com")
    denied = other.get(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/"
        f"archives/{archive_id}/download"
    )

    assert downloaded.status_code == 200
    assert downloaded.content == b"private archive bytes"
    assert denied.status_code == 403
    other.cookies.clear()
    unknown = other.get(
        f"/api/conversations/{conversation['id']}/source-import/{action_id}/"
        f"archives/{archive_id}/download"
    )
    assert unknown.status_code == 401

    async def audit_details() -> str:
        conn = await asyncpg.connect(env["dsn"])
        try:
            return await conn.fetchval(
                "SELECT coalesce(string_agg(details::text, ' '), '') FROM audit_log "
                "WHERE action='source_archive.download'"
            )
        finally:
            await conn.close()

    details = asyncio.run(audit_details())
    assert str(archive_id) in details
    assert "private-title.zip" not in details


def test_all_sources_lists_folders_personal_datasets_and_downloads_only_uploads(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    admin_user = uuid.UUID(str(env["users"]["admin@example.com"]))
    folder_id, upload_id, connector_id, remote_id, dataset_id = (
        uuid7(),
        uuid7(),
        uuid7(),
        uuid7(),
        uuid7(),
    )
    store = FileStore(Path(env["settings"].storage.files_path), load_box_sync(env))
    file_path = store.save(b"stored safe copy", "handbook.txt")

    async def seed() -> None:
        conn = await asyncpg.connect(env["dsn"])
        try:
            await conn.execute(
                "INSERT INTO source_folders (id,name,audience,created_by) "
                "VALUES ($1,'Policies','{everyone}',$2)",
                folder_id,
                admin_user,
            )
            await conn.execute(
                "INSERT INTO connectors (id,type,name,config,default_access) VALUES "
                "($1,'upload','list-upload','{}'::jsonb,'{everyone}'),"
                "($2,'sharepoint','list-connector','{}'::jsonb,'{everyone}')",
                connector_id,
                remote_id,
            )
            await conn.execute(
                "INSERT INTO documents (id,connector_id,external_id,title,path,access,status,"
                "file_path,size_bytes,folder_id) VALUES "
                "($1,$2,$3,'handbook.txt','/Policies/handbook.txt','{everyone}','indexed',$4,16,$5),"
                "($6,$7,$8,'connector-plan.txt','/Plans/connector-plan.txt','{everyone}',"
                "'indexed',NULL,42,NULL)",
                upload_id,
                connector_id,
                str(upload_id),
                file_path,
                folder_id,
                uuid7(),
                remote_id,
                str(uuid7()),
            )
            await conn.execute(
                "INSERT INTO personal.datasets "
                "(id,name,description,owner_match_column,key_column,fields,admin_roles) "
                "VALUES ($1,'people_data','People','email',NULL,'[]'::jsonb,'{}')",
                dataset_id,
            )
        finally:
            await conn.close()

    asyncio.run(seed())
    listed = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "show all files"},
    )
    assert listed.status_code == 200, listed.text
    card = listed.json()["card"]
    upload = next(item for item in card["source_items"] if item["id"] == str(upload_id))
    connector = next(
        item
        for item in card["source_items"]
        if item["id"] != str(upload_id) and item["kind"] == "document"
    )
    dataset = next(item for item in card["source_items"] if item["kind"] == "personal_dataset")
    assert upload["folder_name"] == "Policies"
    assert upload["audience_label"] == "Everyone"
    assert upload["downloadable"] is True
    assert connector["downloadable"] is False
    assert connector["download_reason"] == "managed by connector"
    assert dataset["kind"] == "personal_dataset"

    downloaded = admin.get(
        f"/api/conversations/{conversation['id']}/source-import/{card['action_id']}/"
        f"documents/{upload_id}/download"
    )
    other = sign_in(env["client"], "user@example.com")
    denied = other.get(
        f"/api/conversations/{conversation['id']}/source-import/{card['action_id']}/"
        f"documents/{upload_id}/download"
    )
    assert downloaded.status_code == 200
    assert downloaded.content == b"stored safe copy"
    assert denied.status_code == 403
    other.cookies.clear()
    unknown = other.get(
        f"/api/conversations/{conversation['id']}/source-import/{card['action_id']}/"
        f"documents/{upload_id}/download"
    )
    assert unknown.status_code == 401


def test_older_files_system_folder_is_not_selectable_or_user_creatable(
    admin: TestClient,
    env: dict[str, Any],
) -> None:
    conversation = admin.post("/api/conversations", json={}).json()
    folder_id = uuid7()
    query(
        env["dsn"],
        "INSERT INTO source_folders (id,name,audience,created_by,is_system) "
        "VALUES ($1,'Older files',ARRAY[]::text[],$2,true)",
        folder_id,
        env["users"]["admin@example.com"],
    )

    delete_card = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "delete source"},
    ).json()["card"]
    assert all(item["id"] != str(folder_id) for item in delete_card["folder_items"])
    crafted = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/{delete_card['action_id']}/delete/select",
        json={
            "source_ids": [],
            "folder_ids": [str(folder_id)],
            "folder_delete_modes": {str(folder_id): "folder_only"},
        },
    )
    assert crafted.status_code == 400

    create = admin.post(
        f"/api/conversations/{conversation['id']}/source-import/intent",
        json={"text": "create folder Older files"},
    )
    assert create.status_code == 400


def load_box_sync(env: dict[str, Any]) -> Any:
    async def get_box() -> Any:
        conn = await asyncpg.connect(env["dsn"])
        try:
            return await load_box(conn, env["settings"])
        finally:
            await conn.close()

    return asyncio.run(get_box())
