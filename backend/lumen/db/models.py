"""SQLAlchemy models for the core schema (task 1.1).

Tables from DESIGN §5.1 (users, settings, sessions, groups, group_members, role_grants,
source_identities), §5.2 (connectors, access_rules, documents, chunks), §5.4
(conversations, messages, chat_files, chat_file_chunks), §7 (jobs, schedules) and §5.5
(audit_log, model_providers, model_profiles, answer_traces, plus model_usage_daily from
task 5.1).
Other tables come with the phases that need them. The migration in `backend/migrations/`
creates exactly this schema.
IDs are UUIDv7 made by the application (AGENTS.md); times are UTC with time zone.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, JSONB, REAL, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIMENSIONS = 1024  # DESIGN §8.6; checked at start-up against search.embedding_dimensions


class Base(DeclarativeBase):
    """Base class of every Lumen table."""


def _now() -> Any:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


# --- §5.1 People and settings ---------------------------------------------------------------


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("status IN ('active','suspended','deleted')", name="users_status_check"),
        CheckConstraint("agent_status IN ('available','away')", name="users_agent_status_check"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    email: Mapped[str] = mapped_column(CITEXT, unique=True, nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text)
    external_id: Mapped[str | None] = mapped_column(Text, unique=True)  # login provider subject
    password_hash: Mapped[str | None] = mapped_column(Text)  # local accounts only (argon2id)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="active")
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    # admin given by widget sign-in from the portal designation (pilot, migration 0026)
    admin_by_designation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    is_agent: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    # available | away: an agent's status in the agent console (task 10.3)
    agent_status: Mapped[str] = mapped_column(Text, nullable=False, server_default="away")
    # person, or anonymous: a widget's anonymous visitor, principals {public} (task 7.2)
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default="person")
    created_at: Mapped[datetime] = _now()
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Setting(Base):
    """One row per setting key, edited in the portal."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[datetime] = _now()


# --- §5.2 Sources, documents and chunks -------------------------------------------------------


class Connector(Base):
    __tablename__ = "connectors"
    __table_args__ = (
        CheckConstraint(
            "access_mode IN ('portal_roles','source_permissions')",
            name="connectors_access_mode_check",
        ),
        CheckConstraint(
            "pii_policy IN ('review','redact','allow')", name="connectors_pii_policy_check"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    config: Mapped[Any] = mapped_column(JSONB, nullable=False)  # non-secret settings
    secrets_enc: Mapped[bytes | None] = mapped_column(LargeBinary)  # encrypted credentials
    access_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default="portal_roles")
    default_access: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{everyone}'")
    )
    pii_policy: Mapped[str] = mapped_column(Text, nullable=False, server_default="review")
    schedule: Mapped[str | None] = mapped_column(Text)  # cron
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    cursor: Mapped[Any | None] = mapped_column(JSONB)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_permission_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = _now()


class AccessRule(Base):
    """Portal rule: "folder /HR/Policies -> roles {hr, managers}"; longest prefix wins."""

    __tablename__ = "access_rules"
    __table_args__ = (UniqueConstraint("connector_id", "path_prefix"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    connector_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("connectors.id", ondelete="CASCADE"), nullable=False
    )
    path_prefix: Mapped[str] = mapped_column(Text, nullable=False)
    access: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)


class SourceFolder(Base):
    __tablename__ = "source_folders"
    __table_args__ = (
        CheckConstraint("length(name) BETWEEN 1 AND 100"),
        Index("source_folders_name_ci", text("lower(name)"), unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    audience: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _now()


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("connector_id", "external_id"),
        CheckConstraint(
            "pii_status IN ('pending','clean','redacted','held','approved')",
            name="documents_pii_status_check",
        ),
        CheckConstraint(
            "status IN ('queued','processing','indexed','held','failed','deleted','excluded')",
            name="documents_status_check",
        ),
        Index("documents_access", "access", postgresql_using="gin"),
        Index("documents_status", "connector_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    connector_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("connectors.id", ondelete="CASCADE"), nullable=False
    )
    folder_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("source_folders.id", ondelete="SET NULL")
    )
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    path: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str | None] = mapped_column(Text)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    access: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    access_source: Mapped[Any | None] = mapped_column(JSONB)
    access_override: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    pii_status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    pii_findings: Mapped[Any | None] = mapped_column(JSONB)  # types, counts, positions; no values
    review_preview_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="queued")
    error: Mapped[str | None] = mapped_column(Text)
    file_path: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        Index("chunks_access", "access", postgresql_using="gin"),
        Index("chunks_search_text", "search_text", postgresql_using="gin"),
        Index(
            "chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "halfvec_cosine_ops"},
        ),
        Index("chunks_document", "document_id", "position"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    heading: Mapped[str | None] = mapped_column(Text)
    page: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    access: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False
    )  # copy of documents.access
    search_text: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', coalesce(heading,'') || ' ' || text)", persisted=True),
    )
    embedding: Mapped[Any | None] = mapped_column(HALFVEC(EMBEDDING_DIMENSIONS))
    embedding_next: Mapped[Any | None] = mapped_column(HALFVEC(EMBEDDING_DIMENSIONS))


# --- §7 Background jobs ------------------------------------------------------------------------


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued','running','done','failed')", name="jobs_status_check"),
        Index(
            "jobs_ready", text("priority DESC"), "id", postgresql_where=text("status = 'queued'")
        ),
        Index(
            "jobs_unique_active",
            "unique_key",
            unique=True,
            postgresql_where=text("status IN ('queued','running') AND unique_key IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("5"))
    run_after: Mapped[datetime] = _now()
    locked_by: Mapped[str | None] = mapped_column(Text)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    unique_key: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Schedule(Base):
    __tablename__ = "schedules"

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    cron: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))


# --- §5.1 Sessions (task 2.1) -------------------------------------------------------------


class Session(Base):
    """A signed-in browser. `id` is the sha256 of the cookie's token, never the token."""

    __tablename__ = "sessions"
    __table_args__ = (Index("sessions_user", "user_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)  # web | widget
    created_at: Mapped[datetime] = _now()
    last_seen_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    data: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))


# --- §5.5 Audit log ---------------------------------------------------------------------------


class AuditLog(Base):
    """Every search, tool call, admin change and handover. The app may only add and read rows."""

    __tablename__ = "audit_log"
    __table_args__ = (Index("audit_log_at_idx", "at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = _now()
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(Text, nullable=False)
    target: Mapped[str | None] = mapped_column(Text)
    details: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))


# --- §5.1 Groups, roles and source identities (task 4.1) ----------------------------------


class Group(Base):
    """A role (set in the portal), a group (from the login provider) or a source group."""

    __tablename__ = "groups"
    __table_args__ = (
        CheckConstraint("kind IN ('role','group','source')", name="groups_kind_check"),
        UniqueConstraint("kind", "key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)  # 'finance', 'eng', 'confluence:...'
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    managed_by: Mapped[str] = mapped_column(Text, nullable=False)  # portal | idp | connector:<id>


class GroupMember(Base):
    __tablename__ = "group_members"
    __table_args__ = (Index("group_members_user", "user_id"),)

    group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )


class RoleGrant(Base):
    """ "Everyone in group X has role Y"."""

    __tablename__ = "role_grants"

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )


class SourceIdentity(Base):
    """A person's account in a source system, matched to a Lumen user by email."""

    __tablename__ = "source_identities"

    connector_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    external_user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    email: Mapped[str | None] = mapped_column(CITEXT)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )  # NULL = not matched yet


# --- §5.5 AI models (task 5.1) --------------------------------------------------------------


class ModelProvider(Base):
    """An AI account: where to connect (`config`) and its encrypted credentials."""

    __tablename__ = "model_providers"
    __table_args__ = (
        CheckConstraint(
            "name <> '' AND position(':' in name) = 0", name="model_providers_name_check"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)  # azure | bedrock | openai | ...
    name: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    config: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    secrets_enc: Mapped[bytes | None] = mapped_column(LargeBinary)


class ModelProfile(Base):
    """Which models answer: each written `<provider name>:<LiteLLM model>`."""

    __tablename__ = "model_profiles"
    __table_args__ = (
        Index(
            "model_profiles_one_default",
            "is_default",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    chat_model: Mapped[str] = mapped_column(Text, nullable=False)
    fallback_models: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'")
    )
    helper_model: Mapped[str] = mapped_column(Text, nullable=False)
    vision_model: Mapped[str | None] = mapped_column(Text)
    temperature: Mapped[float] = mapped_column(REAL, nullable=False, server_default=text("0.2"))
    max_answer_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1200")
    )
    capabilities: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class Widget(Base):
    """An embedded chat on another site (§5.5, §16, task 7.2). The host app signs its
    users' tokens with the signing secret, stored encrypted (`secrets` key)."""

    __tablename__ = "widgets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    allowed_origins: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    signing_secret_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    allow_anonymous: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    appearance: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    behaviour: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    model_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_profiles.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _now()


class WidgetTokenUse(Base):
    """A host token already used (its `jti`), kept 10 minutes: tokens work once (§16.2)."""

    __tablename__ = "widget_token_uses"
    __table_args__ = (Index("widget_token_uses_used_at", "used_at"),)

    widget_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("widgets.id", ondelete="CASCADE"), primary_key=True
    )
    jti: Mapped[str] = mapped_column(Text, primary_key=True)
    used_at: Mapped[datetime] = _now()


class Consent(Base):
    """A person's memory choice for one category (§5.4, §14.1, task 9.1), for one version
    of the memory policy text."""

    __tablename__ = "consents"
    __table_args__ = (
        CheckConstraint(
            "category IN ('preferences','work_context')", name="consents_category_check"
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    category: Mapped[str] = mapped_column(Text, primary_key=True)
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    policy_version: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class Memory(Base):
    """Something remembered about a person (§5.4, §14, task 9.1). Row-level security:
    `lumen_app` sees only the person's own rows (§6.4). Content is encrypted
    (`messages` key)."""

    __tablename__ = "memories"
    __table_args__ = (
        Index("memories_user", "user_id", "created_at"),
        Index("memories_expires", "expires_at"),  # task 9.2: daily expiry clean-up
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(Text, nullable=False)
    content_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    embedding: Mapped[Any | None] = mapped_column(HALFVEC(EMBEDDING_DIMENSIONS))
    needs_access: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    source_conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Tool(Base):
    """A live tool the model may call (§5.5, §13, task 8.1): an MCP server's tool or an
    HTTP tool. Its secrets are stored encrypted (`secrets` key); `allowed` holds the
    principals that may use it; `needs_confirmation` makes a person allow each call."""

    __tablename__ = "tools"
    __table_args__ = (CheckConstraint("kind IN ('mcp','http')", name="tools_kind_check"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    config: Mapped[Any] = mapped_column(JSONB, nullable=False)
    secrets_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    allowed: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{everyone}'")
    )
    needs_confirmation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))


class ModelUsageDaily(Base):
    """Calls, tokens and estimated cost per model and day (the usage page, §12)."""

    __tablename__ = "model_usage_daily"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    calls: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    tokens_in: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    tokens_out: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(14, 6), nullable=False, server_default=text("0")
    )
    unpriced_calls: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))


# --- §5.4 Conversations and §5.5 answer traces (task 5.2) -----------------------------------


class Conversation(Base):
    """One chat. A user reads only their own (checked in application code, §6.4)."""

    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("channel IN ('app','widget')", name="conversations_channel_check"),
        CheckConstraint(
            "state IN ('bot','waiting_for_agent','with_agent','closed')",
            name="conversations_state_check",
        ),
        Index("conversations_user", "user_id", text("last_message_at DESC")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    channel: Mapped[str] = mapped_column(Text, nullable=False)  # app | widget
    widget_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("widgets.id", ondelete="SET NULL")
    )
    title: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default="bot")
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    remember: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    # the agents' notes, encrypted with the `messages` data key (task 10.3)
    agent_notes_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    started_at: Mapped[datetime] = _now()
    last_message_at: Mapped[datetime] = _now()


class Message(Base):
    """One message; the text is encrypted with the `messages` data key (§19.3)."""

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(
            "role IN ('user','assistant','agent','system')", name="messages_role_check"
        ),
        CheckConstraint("feedback IN (-1, 1)", name="messages_feedback_check"),
        Index("messages_conversation", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    author_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    content_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    attachments: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    citations: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    tool_calls: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    confidence: Mapped[float | None] = mapped_column(REAL)
    model: Mapped[str | None] = mapped_column(Text)
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    feedback: Mapped[int | None] = mapped_column(SmallInteger)
    feedback_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class AnswerTrace(Base):
    """How one answer was found, for the quality pages. Never message text."""

    __tablename__ = "answer_traces"

    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    search_query_hash: Mapped[str | None] = mapped_column(Text)
    results: Mapped[Any] = mapped_column(JSONB, nullable=False)
    memory_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(UUID(as_uuid=True)))
    tool_names: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    timings: Mapped[Any] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = _now()


# --- §5.4 Files and images in chat (task 5.4) -----------------------------------------------


class ChatFile(Base):
    """A file attached in chat (not part of the knowledge base)."""

    __tablename__ = "chat_files"
    __table_args__ = (Index("chat_files_conversation", "conversation_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    extracted_text_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    has_personal_data: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    pii_findings: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    hash: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(Text)


class ChatFileChunk(Base):
    """A chunk of a chat file, searchable only in its conversation."""

    __tablename__ = "chat_file_chunks"
    __table_args__ = (Index("chat_file_chunks_conversation", "conversation_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    chat_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_files.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    text_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    embedding: Mapped[Any] = mapped_column(HALFVEC(EMBEDDING_DIMENSIONS))


# --- §5.4 Handover (task 10.2) ---------------------------------------------------------------


class HandoverEvent(Base):
    """One handover step of a conversation (§15.1); its current state is
    `conversations.state`."""

    __tablename__ = "handover_events"
    __table_args__ = (
        CheckConstraint(
            "event IN ('offered','requested','accepted','message','returned_to_bot',"
            "'closed','no_agent')",
            name="handover_events_event_check",
        ),
        CheckConstraint(
            "reason IN ('user_request','time_limit','low_confidence','thumbs_down')",
            name="handover_events_reason_check",
        ),
        Index("handover_events_conversation", "conversation_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    event: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


# --- §5.3 Personal records (task 4.5): never embedded, never in `chunks` -----------------


class PersonalDataset(Base):
    """A set of personal records, such as leave balances, described for the AI model."""

    __tablename__ = "datasets"
    __table_args__ = {"schema": "personal"}

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    connector_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("connectors.id", ondelete="CASCADE"), unique=True
    )
    owner_match_column: Mapped[str] = mapped_column(Text, nullable=False)
    key_column: Mapped[str | None] = mapped_column(Text)  # file datasets
    fields: Mapped[Any] = mapped_column(JSONB, nullable=False)
    admin_roles: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'")
    )
    created_at: Mapped[datetime] = _now()
    last_import_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PersonalRecord(Base):
    """One person's row of a dataset, encrypted; each person reads only their own (§6.4)."""

    __tablename__ = "records"
    __table_args__ = (
        UniqueConstraint("dataset_id", "source_key"),
        Index("records_owner_dataset", "owner_user_id", "dataset_id"),
        {"schema": "personal"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("personal.datasets.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    source_key: Mapped[str] = mapped_column(Text, nullable=False)
    data_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    updated_at: Mapped[datetime] = _now()


class PersonalUnmatchedRow(Base):
    """A row whose owner matched no person (only a hash of the owner value is kept)."""

    __tablename__ = "unmatched_rows"
    __table_args__ = {"schema": "personal"}

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("personal.datasets.id", ondelete="CASCADE"), primary_key=True
    )
    source_key: Mapped[str] = mapped_column(Text, primary_key=True)
    owner_value_hash: Mapped[str] = mapped_column(Text, nullable=False)
    seen_at: Mapped[datetime] = _now()
