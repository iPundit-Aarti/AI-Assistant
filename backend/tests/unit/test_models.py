"""SQLAlchemy models for the core schema (task 1.1, DESIGN §5.1, §5.2, §5.5, §7)."""

from __future__ import annotations

from pgvector.sqlalchemy import HALFVEC
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, JSONB, TSVECTOR

from lumen.db.models import Base

CORE_TABLES = {
    "users",
    "settings",
    "connectors",
    "access_rules",
    "source_folders",
    "documents",
    "chunks",
    "jobs",
    "schedules",
    "audit_log",
    "sessions",  # task 2.1
    "groups",  # task 4.1
    "group_members",
    "role_grants",
    "source_identities",
    "model_providers",  # task 5.1
    "model_profiles",
    "model_usage_daily",
    "conversations",  # task 5.2
    "messages",
    "answer_traces",
    "chat_files",  # task 5.4
    "chat_file_chunks",
    "personal.datasets",  # task 4.5
    "personal.records",
    "personal.unmatched_rows",
    "widgets",  # task 7.2
    "widget_token_uses",
    "handover_events",  # task 10.2
    "tools",  # task 8.1
    "consents",  # task 9.1
    "memories",
}


def test_core_tables_and_no_others() -> None:
    """Only the tables built so far (1.1-5.4, 4.5, 7.2, 8.1, 9.1, 10.2); later phases add others."""
    assert set(Base.metadata.tables) == CORE_TABLES


def test_chunk_embedding_is_halfvec_1024_and_search_text_is_generated() -> None:
    chunks = Base.metadata.tables["chunks"]
    assert isinstance(chunks.c.embedding.type, HALFVEC)
    assert chunks.c.embedding.type.dim == 1024
    assert isinstance(chunks.c.search_text.type, TSVECTOR)
    assert chunks.c.search_text.computed is not None
    assert isinstance(chunks.c.access.type, ARRAY)


def test_user_email_is_case_insensitive() -> None:
    assert isinstance(Base.metadata.tables["users"].c.email.type, CITEXT)


def test_audit_details_never_hold_message_text_by_shape() -> None:
    audit = Base.metadata.tables["audit_log"]
    assert set(audit.c.keys()) == {"id", "at", "actor_id", "action", "target", "details"}
    assert isinstance(audit.c.details.type, JSONB)


def test_access_columns_are_required() -> None:
    """Fail closed (AGENTS rule 3): a document or chunk without access can't be stored."""
    tables = Base.metadata.tables
    assert tables["documents"].c.access.nullable is False
    assert tables["chunks"].c.access.nullable is False


def test_indexes_from_the_design() -> None:
    names = {index.name for table in Base.metadata.tables.values() for index in table.indexes}
    assert {
        "documents_access",
        "documents_status",
        "chunks_access",
        "chunks_search_text",
        "chunks_embedding",
        "chunks_document",
        "jobs_ready",
        "jobs_unique_active",
    } <= names
