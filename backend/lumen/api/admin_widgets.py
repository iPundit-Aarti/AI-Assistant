"""Widgets (task 7.2, DESIGN §5.5, §16.2, §17.3): `/api/admin/widgets…`.

An admin creates a widget with its allowed sites. The signing secret, which the host app
uses to sign its users' tokens, is shown once (on create and on rotate), stored encrypted
with the `secrets` key and never returned again; rotating it refuses tokens signed with
the old one. `allow_anonymous` lets visitors chat without a token (principals `{public}`);
`auto_create_users` creates unknown people on first use (without any roles). Deleting a
widget ends its sessions.

Task 7.3 adds what the portal's Widget page edits: the look (`appearance`: accent colour
and window title), the greeting and suggested questions, the handover switch (in
`behaviour`) and the AI model profile. Unset values fall back to the general settings;
the widget reads them from `GET /api/assistant` (`lumen.chat.widget_settings`).

Admin designations (pilot, 2026-12-24, `behaviour.admin_designations`): host-token
designations that make a person an admin at sign-in (`lumen.auth.widgets`). Empty: off.
"""

from __future__ import annotations

import json
import secrets
import uuid
from datetime import datetime
from typing import Annotated, Any

import asyncpg
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from lumen import audit
from lumen.api.cors import forget_widget_origins
from lumen.api.deps import NotFound, SignedIn, admin_connection, require_admin, settings_of
from lumen.auth.widgets import (
    MAX_ADMIN_DESIGNATIONS,
    MAX_DESIGNATION,
    clean_designation,
    normalise_origin,
)
from lumen.chat.widget_settings import widget_chat_from
from lumen.crypto.box import load_box
from lumen.ids import uuid7

SELECT_WIDGETS = (
    "SELECT id, name, allowed_origins, allow_anonymous, appearance, behaviour, "
    "model_profile_id, created_at FROM widgets"
)
# One fixed statement per column the portal may change.
UPDATE_COLUMN = {
    "name": "UPDATE widgets SET name = $2 WHERE id = $1",
    "allowed_origins": "UPDATE widgets SET allowed_origins = $2 WHERE id = $1",
    "allow_anonymous": "UPDATE widgets SET allow_anonymous = $2 WHERE id = $1",
    "appearance": "UPDATE widgets SET appearance = $2::jsonb WHERE id = $1",
    "model_profile_id": "UPDATE widgets SET model_profile_id = $2 WHERE id = $1",
}

router = APIRouter(prefix="/api/admin/widgets", tags=["admin: widgets"])
Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]

MAX_ORIGINS = 20
MAX_NAME = 100
SECRET_BYTES = 32  # 256 bits, as HS256 needs
# As the general assistant settings (task 6.1/6.2).
MAX_GREETING = 500
MAX_SUGGESTED_QUESTIONS = 4
MAX_QUESTION_CHARACTERS = 150
MAX_TITLE = 60
# A colour the widget can put in a CSS variable as it is: "#rrggbb" only.
HEX_COLOUR = r"^#[0-9a-fA-F]{6}$"


def _check_origins(origins: list[str]) -> list[str]:
    cleaned: list[str] = []
    for origin in origins:
        site = normalise_origin(origin)
        if site is None:
            raise ValueError(
                f"{origin!r} isn't a site address like https://intranet.example.com "
                "(no path, no wildcard)"
            )
        if site not in cleaned:
            cleaned.append(site)
    if not cleaned:
        raise ValueError("add at least one site")
    return cleaned


class WidgetLook(BaseModel):
    """How the widget looks; None = Lumen's default (deep teal, the assistant's name)."""

    model_config = ConfigDict(extra="forbid")

    accent_color: str | None = Field(default=None, pattern=HEX_COLOUR)
    title: str | None = Field(default=None, max_length=MAX_TITLE)

    @field_validator("accent_color")
    @classmethod
    def _lower(cls, value: str | None) -> str | None:
        return None if value is None else value.lower()

    @field_validator("title")
    @classmethod
    def _title(cls, value: str | None) -> str | None:
        return (value.strip() or None) if value is not None else None


Question = Annotated[str, Field(max_length=MAX_QUESTION_CHARACTERS)]
Designation = Annotated[str, Field(max_length=MAX_DESIGNATION)]


def _clean_questions(questions: list[str]) -> list[str]:
    return [q.strip() for q in questions if q.strip()]


def _clean_designations(values: list[str] | Any) -> list[str]:
    """Tidied, without blanks or duplicates (case ignored), in the order given."""
    seen: set[str] = set()
    found: list[str] = []
    for value in values if isinstance(values, list) else []:
        text = clean_designation(value)
        if text is not None and text.casefold() not in seen:
            seen.add(text.casefold())
            found.append(text)
    return found


class WidgetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME)
    allowed_origins: list[str] = Field(min_length=1, max_length=MAX_ORIGINS)
    allow_anonymous: bool = False
    auto_create_users: bool = False

    _origins = field_validator("allowed_origins")(_check_origins)


class WidgetChange(BaseModel):
    """Fields to change; the others stay. `greeting` and `model_profile_id` set to null
    (and empty `suggested_questions`) go back to the general settings."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME)
    allowed_origins: list[str] | None = Field(default=None, min_length=1, max_length=MAX_ORIGINS)
    allow_anonymous: bool | None = None
    auto_create_users: bool | None = None
    appearance: WidgetLook | None = None
    greeting: str | None = Field(default=None, max_length=MAX_GREETING)
    suggested_questions: list[Question] | None = Field(
        default=None, max_length=MAX_SUGGESTED_QUESTIONS
    )
    handover_enabled: bool | None = None
    model_profile_id: uuid.UUID | None = None
    # Host-token designations that make a person an admin; empty turns it off.
    admin_designations: list[Designation] | None = Field(
        default=None, max_length=MAX_ADMIN_DESIGNATIONS
    )

    @field_validator("allowed_origins")
    @classmethod
    def _origins(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _check_origins(value)


class WidgetOut(BaseModel):
    id: uuid.UUID
    name: str
    allowed_origins: list[str]
    allow_anonymous: bool
    auto_create_users: bool
    appearance: WidgetLook
    greeting: str | None  # None: the general greeting (Settings)
    suggested_questions: list[str]  # empty: the general suggested questions
    handover_enabled: bool
    model_profile_id: uuid.UUID | None  # None: the default profile
    admin_designations: list[str]  # empty: sign-in never changes admin
    created_at: datetime


class WidgetWithSecret(WidgetOut):
    """Only on create and rotate: the secret is never shown again."""

    signing_secret: str


class NewSecret(BaseModel):
    signing_secret: str


def _out(row: asyncpg.Record) -> WidgetOut:
    behaviour = row["behaviour"]
    if isinstance(behaviour, str):
        behaviour = json.loads(behaviour)
    chat = widget_chat_from(row["appearance"], behaviour)
    return WidgetOut(
        id=row["id"],
        name=row["name"],
        allowed_origins=list(row["allowed_origins"]),
        allow_anonymous=row["allow_anonymous"],
        auto_create_users=bool(behaviour.get("auto_create_users", False)),
        appearance=WidgetLook(accent_color=chat.accent_color, title=chat.title),
        greeting=chat.greeting,
        suggested_questions=list(chat.suggested_questions),
        handover_enabled=chat.handover_enabled,
        model_profile_id=row["model_profile_id"],
        admin_designations=_clean_designations(behaviour.get("admin_designations")),
        created_at=row["created_at"],
    )


async def _row(conn: asyncpg.Connection, widget_id: uuid.UUID) -> asyncpg.Record:
    row = await conn.fetchrow(SELECT_WIDGETS + " WHERE id = $1", widget_id)
    if row is None:
        raise NotFound("This widget doesn't exist.")
    return row


@router.get("", response_model=list[WidgetOut])
async def list_widgets(admin: Admin, conn: Conn) -> list[WidgetOut]:
    """All widgets, oldest first."""
    rows = await conn.fetch(SELECT_WIDGETS + " ORDER BY created_at, id")
    return [_out(row) for row in rows]


@router.post("", status_code=201, response_model=WidgetWithSecret)
async def create_widget(
    body: WidgetIn, request: Request, admin: Admin, conn: Conn
) -> WidgetWithSecret:
    """Create a widget; the reply holds its signing secret, shown only this once."""
    secret = secrets.token_urlsafe(SECRET_BYTES)
    widget_id = uuid7()
    async with conn.transaction():
        box = await load_box(conn, settings_of(request))
        await conn.execute(
            "INSERT INTO widgets (id, name, allowed_origins, signing_secret_enc, "
            "allow_anonymous, behaviour) VALUES ($1, $2, $3, $4, $5, $6::jsonb)",
            widget_id,
            body.name.strip(),
            body.allowed_origins,
            box.encrypt("secrets", secret.encode("utf-8")),
            body.allow_anonymous,
            json.dumps({"auto_create_users": body.auto_create_users}),
        )
        await audit.write(
            conn,
            admin.id,
            "widget.create",
            target=f"widget:{widget_id}",
            details={"sites": body.allowed_origins, "allow_anonymous": body.allow_anonymous},
        )
        row = await _row(conn, widget_id)
    forget_widget_origins(request.app)
    return WidgetWithSecret(**_out(row).model_dump(), signing_secret=secret)


@router.get("/{widget_id}", response_model=WidgetOut)
async def get_widget(widget_id: uuid.UUID, admin: Admin, conn: Conn) -> WidgetOut:
    """One widget (without its secret)."""
    return _out(await _row(conn, widget_id))


@router.patch("/{widget_id}", response_model=WidgetOut)
async def update_widget(
    widget_id: uuid.UUID, body: WidgetChange, request: Request, admin: Admin, conn: Conn
) -> WidgetOut:
    """Change a widget's sites, sign-in, look, greeting, questions, handover switch, AI
    model profile or admin designations. A null name, site list or switch changes nothing."""
    changes: dict[str, Any] = body.model_dump(exclude_unset=True)
    columns: dict[str, Any] = {}
    behaviour: dict[str, Any] = {}
    for key in ("name", "allowed_origins", "allow_anonymous"):
        if changes.get(key) is not None:
            columns[key] = changes[key].strip() if key == "name" else changes[key]
    if changes.get("auto_create_users") is not None:
        behaviour["auto_create_users"] = changes["auto_create_users"]
    if changes.get("handover_enabled") is not None:
        behaviour["handover_enabled"] = changes["handover_enabled"]
    if "greeting" in changes:
        behaviour["greeting"] = (changes["greeting"] or "").strip() or None
    if "suggested_questions" in changes:
        behaviour["suggested_questions"] = _clean_questions(changes["suggested_questions"] or [])
    if body.appearance is not None:
        columns["appearance"] = json.dumps(body.appearance.model_dump())
    if "model_profile_id" in changes:
        columns["model_profile_id"] = changes["model_profile_id"]
    if changes.get("admin_designations") is not None:
        behaviour["admin_designations"] = _clean_designations(changes["admin_designations"])
    async with conn.transaction():
        await _row(conn, widget_id)
        if columns.get("model_profile_id") is not None:
            await _check_profile(conn, columns["model_profile_id"])
        for column, value in columns.items():
            await conn.execute(UPDATE_COLUMN[column], widget_id, value)
        if behaviour:
            await conn.execute(
                "UPDATE widgets SET behaviour = behaviour || $2::jsonb WHERE id = $1",
                widget_id,
                json.dumps(behaviour),
            )
        await audit.write(
            conn,
            admin.id,
            "widget.update",
            target=f"widget:{widget_id}",
            details={
                "changed": sorted(set(columns) | set(behaviour)),
                **(
                    {"admin_designations": behaviour["admin_designations"]}
                    if "admin_designations" in behaviour
                    else {}
                ),
            },
        )
        row = await _row(conn, widget_id)
    forget_widget_origins(request.app)
    return _out(row)


async def _check_profile(conn: asyncpg.Connection, profile_id: uuid.UUID) -> None:
    if not await conn.fetchval("SELECT 1 FROM model_profiles WHERE id = $1", profile_id):
        raise NotFound("This AI model profile doesn't exist.")


@router.post("/{widget_id}/secret", response_model=NewSecret)
async def rotate_secret(
    widget_id: uuid.UUID, request: Request, admin: Admin, conn: Conn
) -> NewSecret:
    """A new signing secret, shown only this once; tokens signed with the old one are
    refused from now on (sessions already started run to their end)."""
    secret = secrets.token_urlsafe(SECRET_BYTES)
    async with conn.transaction():
        await _row(conn, widget_id)
        box = await load_box(conn, settings_of(request))
        await conn.execute(
            "UPDATE widgets SET signing_secret_enc = $2 WHERE id = $1",
            widget_id,
            box.encrypt("secrets", secret.encode("utf-8")),
        )
        await audit.write(conn, admin.id, "widget.secret_rotate", target=f"widget:{widget_id}")
    return NewSecret(signing_secret=secret)


@router.delete("/{widget_id}", status_code=204)
async def delete_widget(
    widget_id: uuid.UUID, request: Request, admin: Admin, conn: Conn
) -> Response:
    """Delete a widget and end its sessions (its conversations stay with their people)."""
    async with conn.transaction():
        await _row(conn, widget_id)
        await conn.execute(
            "DELETE FROM sessions WHERE kind = 'widget' AND data->>'widget_id' = $1",
            str(widget_id),
        )
        await conn.execute("DELETE FROM widgets WHERE id = $1", widget_id)
        await audit.write(conn, admin.id, "widget.delete", target=f"widget:{widget_id}")
    forget_widget_origins(request.app)
    return Response(status_code=204)
