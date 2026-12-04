"""Personal datasets (task 4.5 Check, DESIGN §5.3, §6.4, §9.7):

- a 1,000-row HR file creates records owned by the matched people; unknown emails go to
  the unmatched rows;
- **no** value from the file appears in `chunks` (every value is searched for);
- a person reads only their own records under `user_session` (row-level security).

Plus: re-importing replaces the dataset, the SQL connector's personal dataset mode, file
checks, the unmatched rows list and audit rows. Real Postgres, the real app and worker
(fixtures from test_admin_api)."""

# The `env` and `admin` fixtures are imported and used as arguments.
# ruff: noqa: F811

from __future__ import annotations

import asyncio
import csv
import io
import json
import uuid
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy.engine import make_url

from lumen.crypto.box import load_box
from lumen.db.session import user_session
from lumen.ids import uuid7
from lumen.personal.datasets import owner_hash

from .test_access_admin import add_user
from .test_admin_api import (  # noqa: F401 (fixtures)
    admin,
    audit_actions,
    env,
    query,
    upload,
    upload_source,
    work,
)

PEOPLE = 50  # emp00@example.com ... emp49@example.com exist
ROWS = 1000
UNKNOWN_EVERY = 10  # every tenth row belongs to someone Lumen doesn't know

FIELDS = [
    {"name": "leave_type", "label": "Leave type", "type": "text", "description": "Kind of leave"},
    {"name": "days_left", "label": "Days left", "type": "number", "description": "Days left"},
    {
        "name": "salary",
        "label": "Salary",
        "type": "number",
        "description": "Yearly salary",
        "sensitive": True,
    },
]


def hr_rows(rows: int = ROWS) -> list[dict[str, str]]:
    """Every value is distinctive, so finding it anywhere else means it leaked."""
    found = []
    for i in range(rows):
        email = (
            f"stranger{i:04d}@example.com"
            if i % UNKNOWN_EVERY == 0
            else f"emp{i % PEOPLE:02d}@example.com"
        )
        found.append(
            {
                "employee_id": f"E{i:05d}",
                "email": email,
                "leave_type": f"leavekind{i % 7}x{i:04d}",
                "days_left": str(31000 + i),
                "salary": str(700000 + i),
            }
        )
    return found


def as_csv(rows: list[dict[str, str]]) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8-sig")  # as Excel saves it


def as_xlsx(rows: list[dict[str, str]]) -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(list(rows[0]))
    for row in rows:
        sheet.append(list(row.values()))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.fixture
def people(env: dict[str, Any]) -> dict[str, uuid.UUID]:
    return {
        f"emp{n:02d}@example.com": add_user(env["dsn"], f"emp{n:02d}@example.com")
        for n in range(PEOPLE)
    }


def create_dataset(admin: TestClient, **extra: Any) -> dict[str, Any]:
    body = {
        "name": "leave_balances",
        "description": "Each employee's leave balance and salary.",
        "owner_match_column": "email",
        "key_column": "employee_id",
        "fields": FIELDS,
        "admin_roles": ["role:hr_admin"],
        **extra,
    }
    response = admin.post("/api/admin/datasets", json=body)
    assert response.status_code == 201, response.text
    return dict(response.json())


def import_file(admin: TestClient, dataset_id: str, name: str, data: bytes) -> Any:
    return admin.post(
        f"/api/admin/datasets/{dataset_id}/import",
        files={"file": (name, data, "application/octet-stream")},
    )


def decrypted_records(env: dict[str, Any]) -> list[dict[str, Any]]:
    """Every record with its decrypted row and its owner's email (as the superuser)."""

    async def go() -> list[dict[str, Any]]:
        conn = await asyncpg.connect(env["dsn"])
        try:
            box = await load_box(conn, env["settings"])
            rows = await conn.fetch(
                "SELECT r.source_key, r.data_enc, u.email FROM personal.records r "
                "JOIN users u ON u.id = r.owner_user_id"
            )
            return [
                {
                    "key": row["source_key"],
                    "email": row["email"],
                    "data": json.loads(box.decrypt("personal", row["data_enc"])),
                    "raw": bytes(row["data_enc"]),
                }
                for row in rows
            ]
        finally:
            await conn.close()

    return asyncio.run(go())


# --- Check: a 1,000-row HR file ------------------------------------------------------------


def test_check_a_1000_row_hr_file_creates_records_owned_by_matched_people(
    admin: TestClient, env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    dataset = create_dataset(admin)
    rows = hr_rows()
    response = import_file(admin, dataset["id"], "leave.csv", as_csv(rows))
    assert response.status_code == 200, response.text
    unknown = ROWS // UNKNOWN_EVERY
    assert response.json() == {
        "rows": ROWS,
        "matched": ROWS - unknown,
        "unmatched": unknown,
        "removed": 0,
    }

    records = {r["key"]: r for r in decrypted_records(env)}
    assert len(records) == ROWS - unknown
    for row in rows:
        if row["email"].startswith("stranger"):
            assert row["employee_id"] not in records
            continue
        record = records[row["employee_id"]]
        assert record["email"] == row["email"]  # owned by the matched person
        assert record["data"] == {
            "leave_type": row["leave_type"],
            "days_left": row["days_left"],
            "salary": row["salary"],
        }
        assert row["salary"].encode() not in record["raw"]  # stored encrypted

    unmatched = query(
        env["dsn"], "SELECT source_key, owner_value_hash FROM personal.unmatched_rows"
    )
    assert len(unmatched) == unknown
    strangers = {r["employee_id"]: r["email"] for r in rows if r["email"].startswith("stranger")}
    for item in unmatched:
        email = strangers[item["source_key"]]
        assert item["owner_value_hash"] == owner_hash(email)
        assert "stranger" not in item["owner_value_hash"]  # never the email itself

    listed = admin.get(f"/api/admin/datasets/{dataset['id']}/unmatched").json()
    assert {item["source_key"] for item in listed} == set(strangers)
    assert "stranger" not in json.dumps(listed)

    summary = admin.get(f"/api/admin/datasets/{dataset['id']}").json()
    owners = {r["email"] for r in rows if not r["email"].startswith("stranger")}
    assert (summary["records"], summary["unmatched"], summary["people"]) == (
        ROWS - unknown,
        unknown,
        len(owners),
    )
    assert summary["last_import_at"] is not None


# --- Check: no value from the file in chunks -----------------------------------------------


def test_check_no_value_from_the_file_appears_in_chunks(
    admin: TestClient, env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    source = upload_source(admin)
    upload(admin, source["id"], {"handbook.md": b"# Handbook\n\nEveryone gets 20 days of leave.\n"})
    work(env)
    dataset = create_dataset(admin)
    rows = hr_rows()
    assert import_file(admin, dataset["id"], "leave.csv", as_csv(rows)).status_code == 200
    work(env)  # anything the import might have queued has run

    chunks = query(env["dsn"], "SELECT text FROM chunks")
    chunk_text = " ".join(r["text"] for r in chunks)
    assert "Everyone gets 20 days" in chunk_text  # the search for values below is real
    titles = " ".join(r["title"] or "" for r in query(env["dsn"], "SELECT title FROM documents"))
    values = {value for row in rows for value in row.values()}
    assert len(values) > 4 * ROWS  # every cell is searched for
    assert sorted(value for value in values if value in chunk_text or value in titles) == []
    # Jobs and audit rows hold IDs whose digits could match a number by chance, so there
    # only values with letters (emails, employee IDs, leave types) are searched for.
    records_of_work = " ".join(
        [
            *(str(r["payload"]) for r in query(env["dsn"], "SELECT payload FROM jobs")),
            *(str(r["details"]) for r in query(env["dsn"], "SELECT details FROM audit_log")),
        ]
    )
    worded = {value for value in values if any(c.isalpha() for c in value)}
    assert sorted(value for value in worded if value in records_of_work) == []
    assert query(env["dsn"], "SELECT count(*) AS n FROM documents")[0]["n"] == 1
    assert len(chunks) == 1  # the import added no chunks


# --- Check: each person reads only their own records ---------------------------------------


def run_as_app(dsn: str, work: Any) -> Any:
    """Run `work(conn)` as `lumen_app` (the role answering people's requests)."""

    async def go() -> Any:
        conn = await asyncpg.connect(dsn)
        try:
            await conn.execute('SET ROLE "lumen_app"')
            return await work(conn)
        finally:
            await conn.close()

    return asyncio.run(go())


def test_check_a_person_reads_only_their_own_records_under_user_session(
    admin: TestClient, env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    dataset = create_dataset(admin)
    rows = hr_rows()
    import_file(admin, dataset["id"], "leave.csv", as_csv(rows))
    alice, bob = people["emp01@example.com"], people["emp02@example.com"]
    alice_keys = {r["employee_id"] for r in rows if r["email"] == "emp01@example.com"}
    assert alice_keys

    def as_person(user_id: uuid.UUID | None) -> Any:
        async def work(conn: asyncpg.Connection) -> set[str]:
            async with user_session(conn, ["everyone", f"user:{user_id}"], user_id):
                found = await conn.fetch("SELECT source_key, owner_user_id FROM personal.records")
            assert {r["owner_user_id"] for r in found} <= {user_id}
            return {r["source_key"] for r in found}

        return work

    assert run_as_app(env["dsn"], as_person(alice)) == alice_keys
    bob_keys = run_as_app(env["dsn"], as_person(bob))
    assert bob_keys and not bob_keys & alice_keys
    assert run_as_app(env["dsn"], as_person(None)) == set()  # no person: nothing

    async def without_session(conn: asyncpg.Connection) -> int:
        return int(await conn.fetchval("SELECT count(*) FROM personal.records"))

    assert run_as_app(env["dsn"], without_session) == 0

    async def unmatched(conn: asyncpg.Connection) -> None:
        await conn.fetchval("SELECT count(*) FROM personal.unmatched_rows")

    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        run_as_app(env["dsn"], unmatched)

    async def write(conn: asyncpg.Connection) -> None:
        async with user_session(conn, [f"user:{alice}"], alice):
            await conn.execute("UPDATE personal.records SET source_key = 'x'")

    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        run_as_app(env["dsn"], write)

    async def datasets(conn: asyncpg.Connection) -> list[str]:
        return [r["name"] for r in await conn.fetch("SELECT name FROM personal.datasets")]

    assert run_as_app(env["dsn"], datasets) == ["leave_balances"]  # for the AI model (5.5)


# --- Re-import, XLSX, matching later --------------------------------------------------------


def test_reimporting_replaces_the_dataset_and_xlsx_works(
    admin: TestClient, env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    dataset = create_dataset(admin)
    rows = hr_rows(100)
    import_file(admin, dataset["id"], "leave.csv", as_csv(rows))
    changed = rows[:60]
    changed[1] = {**changed[1], "days_left": "99999"}
    response = import_file(admin, dataset["id"], "leave.xlsx", as_xlsx(changed))
    assert response.status_code == 200, response.text
    assert response.json() == {"rows": 60, "matched": 54, "unmatched": 6, "removed": 36}
    records = {r["key"]: r for r in decrypted_records(env)}
    assert len(records) == 54
    assert records[changed[1]["employee_id"]]["data"]["days_left"] == "99999"
    assert len(query(env["dsn"], "SELECT * FROM personal.unmatched_rows")) == 6


def test_a_person_added_later_is_matched_on_the_next_import(
    admin: TestClient, env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    dataset = create_dataset(admin)
    rows = hr_rows(20)
    import_file(admin, dataset["id"], "leave.csv", as_csv(rows))
    add_user(env["dsn"], "Stranger0000@Example.com")  # emails match without case
    response = import_file(admin, dataset["id"], "leave.csv", as_csv(rows)).json()
    assert (response["matched"], response["unmatched"]) == (19, 1)
    owners = {r["key"]: r["email"] for r in decrypted_records(env)}
    assert owners["E00000"].lower() == "stranger0000@example.com"


# --- File and set-up checks -----------------------------------------------------------------


def test_files_are_checked_without_showing_values(
    admin: TestClient, people: dict[str, uuid.UUID]
) -> None:
    dataset = create_dataset(admin)
    rows = hr_rows(10)
    missing = [{k: v for k, v in r.items() if k != "salary"} for r in rows]
    response = import_file(admin, dataset["id"], "leave.csv", as_csv(missing))
    assert response.status_code == 400 and "salary" in response.json()["message"]

    duplicate = [*rows, rows[3]]
    response = import_file(admin, dataset["id"], "leave.csv", as_csv(duplicate))
    assert response.status_code == 400
    assert "E00003" not in response.text  # row numbers, never values

    no_key = [{**rows[0], "employee_id": ""}, *rows[1:]]
    assert import_file(admin, dataset["id"], "leave.csv", as_csv(no_key)).status_code == 400
    assert import_file(admin, dataset["id"], "leave.csv", b"").status_code == 400
    assert import_file(admin, dataset["id"], "leave.pdf", b"%PDF-1.4").status_code == 415
    assert import_file(admin, dataset["id"], "leave.xlsx", b"not a workbook").status_code == 400


def test_dataset_set_up_is_checked(admin: TestClient, env: dict[str, Any]) -> None:
    def create(**changes: Any) -> int:
        body = {
            "name": "leave_balances",
            "description": "Leave balances.",
            "owner_match_column": "email",
            "key_column": "employee_id",
            "fields": FIELDS,
            **changes,
        }
        return int(admin.post("/api/admin/datasets", json=body).status_code)

    assert create(admin_roles=["everyone"]) == 422  # only roles may look others up
    assert create(admin_roles=["user:x"]) == 422
    assert create(name="Leave Balances!") == 422  # a name the AI model can use
    assert create(fields=[]) == 422
    assert create(key_column=None) == 400  # a file dataset needs its key column
    assert create(connector_id=str(uuid.uuid4())) == 400  # unknown source
    assert create() == 201
    assert create() == 409  # names are unique


def test_change_and_delete_a_dataset_with_audit(
    admin: TestClient, env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    dataset = create_dataset(admin)
    import_file(admin, dataset["id"], "leave.csv", as_csv(hr_rows(20)))
    changed = admin.put(
        f"/api/admin/datasets/{dataset['id']}",
        json={"description": "Leave balances only.", "admin_roles": ["role:hr"]},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["admin_roles"] == ["role:hr"]
    assert [d["name"] for d in admin.get("/api/admin/datasets").json()] == ["leave_balances"]
    assert admin.delete(f"/api/admin/datasets/{dataset['id']}").status_code == 204
    assert query(env["dsn"], "SELECT count(*) AS n FROM personal.records")[0]["n"] == 0
    assert query(env["dsn"], "SELECT count(*) AS n FROM personal.unmatched_rows")[0]["n"] == 0
    actions = audit_actions(env["dsn"])
    for action in ("dataset.create", "dataset.import", "dataset.update", "dataset.delete"):
        assert action in actions
    details = query(env["dsn"], "SELECT details FROM audit_log WHERE action = 'dataset.import'")
    assert json.loads(details[0]["details"]) == {
        "rows": 20,
        "matched": 18,
        "unmatched": 2,
        "removed": 0,
    }


# --- SQL connector, personal dataset mode (§9.7) --------------------------------------------


def test_sql_personal_dataset_mode_fills_records_never_documents(
    admin: TestClient, env: dict[str, Any], people: dict[str, uuid.UUID]
) -> None:
    dsn = env["dsn"]
    query(dsn, "CREATE TABLE hr_leave (id integer PRIMARY KEY, email text, days_left text)")
    for n in range(5):
        query(
            dsn,
            "INSERT INTO hr_leave VALUES ($1, $2, $3)",
            n,
            f"emp{n:02d}@example.com",
            f"4242{n}",
        )
    query(dsn, "INSERT INTO hr_leave VALUES (9, 'nobody@example.com', '42429')")
    url = make_url(dsn)
    source = admin.post(
        "/api/admin/sources",
        json={
            "type": "sql_database",
            "name": "HR database",
            "config": {
                "database_type": "postgres",
                "host": url.host,
                "port": url.port,
                "database": url.database,
                "table_name": "hr_leave",
                "primary_key_column": "id",
                "mode": "personal_dataset",
            },
            "secrets": {"username": url.username, "password": url.password},
        },
    )
    assert source.status_code == 201, source.text
    source_id = source.json()["id"]
    dataset = create_dataset(
        admin,
        connector_id=source_id,
        key_column=None,
        fields=[
            {"name": "days_left", "label": "Days left", "type": "number", "description": "Days"}
        ],
    )
    assert dataset["key_column"] == "id"  # the source's primary key
    assert (
        admin.post(
            f"/api/admin/datasets/{dataset['id']}/import", files={"file": ("a.csv", b"x")}
        ).status_code
        == 400
    )

    assert admin.post(f"/api/admin/sources/{source_id}/sync").status_code < 300
    work(env)
    records = {r["key"]: r for r in decrypted_records(env)}
    assert set(records) == {"0", "1", "2", "3", "4"}
    assert records["2"]["email"] == "emp02@example.com"
    assert records["2"]["data"] == {"days_left": "42422"}
    assert len(query(dsn, "SELECT * FROM personal.unmatched_rows")) == 1
    assert query(dsn, "SELECT count(*) AS n FROM documents")[0]["n"] == 0  # nothing indexed
    assert query(dsn, "SELECT count(*) AS n FROM chunks")[0]["n"] == 0

    query(dsn, "DELETE FROM hr_leave WHERE id = 3")
    admin.post(f"/api/admin/sources/{source_id}/sync")
    work(env)
    assert {r["key"] for r in decrypted_records(env)} == {"0", "1", "2", "4"}

    preview = admin.get(f"/api/admin/sources/{source_id}/delete-preview").json()
    assert preview == {"documents": 0, "chunks": 0, "personal_records": 4}
    deleted = admin.delete(f"/api/admin/sources/{source_id}", params={"documents": 0})
    assert deleted.status_code == 204
    assert query(dsn, "SELECT count(*) AS n FROM personal.datasets")[0]["n"] == 0


def test_a_sql_dataset_needs_a_source_in_personal_dataset_mode(
    admin: TestClient, env: dict[str, Any]
) -> None:
    source_id = uuid7()
    query(
        env["dsn"],
        "INSERT INTO connectors (id, type, name, config) "
        "VALUES ($1, 'sql_database', 'Products', $2)",
        source_id,
        json.dumps({"mode": "knowledge", "primary_key_column": "id"}),
    )
    response = admin.post(
        "/api/admin/datasets",
        json={
            "name": "products",
            "description": "Not personal.",
            "owner_match_column": "email",
            "connector_id": str(source_id),
            "fields": FIELDS,
        },
    )
    assert response.status_code == 400
