"""Portal-edited settings stored in Postgres (DESIGN §5.1 and §22)."""

from __future__ import annotations

import base64
import json
import os
from typing import Any

import asyncpg

from lumen.config import Settings
from lumen.crypto.box import load_box

PORTAL_SETTINGS_KEY = "portal.search_ingest"
PORTAL_CREDENTIALS_KEY = "portal.provider_credentials"
# Retention periods (DESIGN §19.4, §22), edited on the portal's Settings page (task 6.2). Kept
# apart from `portal.search_ingest`, which the re-embedding job rewrites.
PORTAL_RETENTION_KEY = "portal.retention"
# Handover settings (DESIGN §15, §17.3 Handover), edited on the portal's Handover page
# (task 10.4): switch, triggers, business hours, wait alert and support email.
PORTAL_HANDOVER_KEY = "portal.handover"


def _json_value(value: Any) -> dict[str, Any]:
    """Decode a JSONB value returned as a mapping or text."""
    parsed = json.loads(value) if isinstance(value, str) else value
    return parsed if isinstance(parsed, dict) else {}


async def read_portal_settings(conn: asyncpg.Connection) -> dict[str, Any]:
    """The saved settings object, or an empty mapping before the portal is configured."""
    value = await conn.fetchval("SELECT value FROM settings WHERE key = $1", PORTAL_SETTINGS_KEY)
    return _json_value(value)


async def read_retention(conn: asyncpg.Connection) -> dict[str, Any]:
    """The retention periods saved in the portal (only the ones changed there)."""
    value = await conn.fetchval("SELECT value FROM settings WHERE key = $1", PORTAL_RETENTION_KEY)
    return _json_value(value)


async def read_handover(conn: asyncpg.Connection) -> dict[str, Any]:
    """The handover settings saved in the portal (only the ones changed there)."""
    value = await conn.fetchval("SELECT value FROM settings WHERE key = $1", PORTAL_HANDOVER_KEY)
    return _json_value(value)


async def load_runtime_settings(conn: asyncpg.Connection, base: Settings) -> Settings:
    """Apply portal settings beneath environment variables and decrypt hosted credentials."""
    saved = await read_portal_settings(conn)
    saved["retention"] = await read_retention(conn)
    saved["handover"] = await read_handover(conn)
    data = base.model_dump(mode="python")
    for section in ("search", "ingest", "retention", "handover"):
        values = saved.get(section, {})
        if not isinstance(values, dict):
            raise ValueError(f"saved portal {section} settings are invalid")
        for key, value in values.items():
            env_name = f"LUMEN_{section.upper()}__{key.upper()}"
            if env_name not in os.environ:
                data[section][key] = value
    settings = Settings.model_validate(data)
    settings._provider_api_key = await _provider_api_key(conn, base)
    return settings


async def _provider_api_key(conn: asyncpg.Connection, settings: Settings) -> str | None:
    """Decrypt the hosted provider key, if one has been saved."""
    value = await conn.fetchval("SELECT value FROM settings WHERE key = $1", PORTAL_CREDENTIALS_KEY)
    stored = _json_value(value)
    encrypted = stored.get("api_key")
    if not encrypted:
        return None
    try:
        ciphertext = base64.b64decode(encrypted, validate=True)
    except (ValueError, TypeError):
        raise ValueError("saved provider credentials are invalid") from None
    box = await load_box(conn, settings)
    return box.decrypt("secrets", ciphertext).decode("utf-8")
