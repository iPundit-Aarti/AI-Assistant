"""Document-folder policy shared by chat imports and source administration."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence

import asyncpg

from lumen.access.principals import PrincipalError, parse_principals
from lumen.errors import LumenError


class InvalidFolder(LumenError):
    """A folder name or audience is not valid."""

    code = "invalid_source_folder"


class SourceFolderNotFound(LumenError):
    """The selected folder does not exist."""

    code = "not_found"
    status = 404


def validate_folder_name(name: str) -> str:
    """Normalize and validate a human-readable workspace folder name."""
    normalized = name.strip()
    if (
        not normalized
        or len(normalized) > 100
        or "/" in normalized
        or "\\" in normalized
        or normalized in {".", ".."}
        or normalized.casefold() == "older files"
    ):
        raise InvalidFolder(
            "Use a folder name up to 100 characters without path separators; "
            "'Older files' is reserved."
        )
    return normalized


def validate_folder_audience(values: Sequence[str]) -> list[str]:
    """Return a canonical principal list for a folder, failing closed."""
    try:
        return parse_principals(values)
    except PrincipalError:
        raise InvalidFolder("Choose a valid folder audience.") from None


def readable_audience(
    principals: Sequence[str],
    *,
    owner_id: uuid.UUID | None = None,
    labels: Mapping[str, str] | None = None,
) -> str:
    """Render a principal set as a readable label without exposing principal IDs."""
    unique = sorted(set(principals))
    if owner_id is not None and unique == [f"user:{owner_id}"]:
        return "Only me"
    if unique == ["everyone"]:
        return "Everyone"
    if unique and any(
        value in {"role:hr", "group:hr"} for value in (principal.casefold() for principal in unique)
    ):
        return "HR"
    if not unique:
        return "Nobody"
    readable = sorted(
        {(labels or {}).get(principal, "Selected audience") for principal in unique},
        key=str.casefold,
    )
    return "Custom: " + ", ".join(readable)


async def update_folder_audience(
    conn: asyncpg.Connection, folder_id: uuid.UUID, audience: Sequence[str]
) -> int:
    """Update a folder and all of its documents and chunks in one transaction."""
    canonical = validate_folder_audience(audience)
    async with conn.transaction():
        exists = await conn.fetchval(
            "SELECT EXISTS (SELECT FROM source_folders WHERE id = $1 AND NOT is_system)",
            folder_id,
        )
        if not exists:
            raise SourceFolderNotFound("Source folder not found.")
        await conn.execute(
            "UPDATE source_folders SET audience = $2 WHERE id = $1", folder_id, canonical
        )
        documents = await conn.fetch(
            "UPDATE documents SET access = $2, access_override = NULL "
            "WHERE folder_id = $1 RETURNING id",
            folder_id,
            canonical,
        )
        document_ids = [row["id"] for row in documents]
        if document_ids:
            await conn.execute(
                "UPDATE chunks SET access = $2 WHERE document_id = ANY($1::uuid[])",
                document_ids,
                canonical,
            )
    return len(document_ids)
