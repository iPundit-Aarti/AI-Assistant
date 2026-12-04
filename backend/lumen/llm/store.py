"""AI model settings in the database and what a call needs from them (task 5.1, DESIGN §12).

- `load_providers` / `load_profile` read `model_providers` and `model_profiles`.
- `call_arguments` decrypts a provider's credentials just before a call and turns them
  into LiteLLM arguments. Security critical: the result must never be logged.
- `record_usage` adds one call to `model_usage_daily`; `save_capabilities` stores the
  result of the portal's Test button.
"""

from __future__ import annotations

import json
import os
import uuid
from decimal import Decimal
from typing import Any

import asyncpg

from lumen.crypto.box import Box
from lumen.llm.types import ModelConfigError, Profile, Provider, Usage

# DESIGN §5.5. `fake` is the offline test provider (`lumen.llm.fake`), like the fake embedder.
KINDS = ("azure", "bedrock", "openai", "anthropic", "vertex", "openai_compatible", "ollama", "fake")
OLLAMA_DEFAULT = "http://localhost:11434"  # §12

# Provider settings (`config`) and the LiteLLM argument each becomes.
CONFIG_ARGUMENTS = {"endpoint": "api_base", "api_version": "api_version"}
REGION_ARGUMENT = {"bedrock": "aws_region_name", "vertex": "vertex_location"}
PROJECT_ARGUMENT = {"vertex": "vertex_project"}
# Credentials (`secrets_enc`) passed on unchanged; any other name is ignored.
SECRET_ARGUMENTS = (
    "api_key",
    "aws_access_key_id",
    "aws_secret_access_key",
    "aws_session_token",
    "vertex_credentials",
)


def _json(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    data: dict[str, Any] = json.loads(value) if isinstance(value, str) else dict(value)
    return data


async def load_providers(conn: asyncpg.Connection) -> dict[str, Provider]:
    """Every provider by name, credentials still encrypted."""
    rows = await conn.fetch("SELECT id, kind, name, config, secrets_enc FROM model_providers")
    return {
        row["name"]: Provider(
            id=row["id"],
            kind=row["kind"],
            name=row["name"],
            config=_json(row["config"]),
            secrets_enc=row["secrets_enc"],
        )
        for row in rows
    }


async def load_profile(conn: asyncpg.Connection, name: str | None = None) -> Profile:
    """The profile called `name`, or the default profile; ModelConfigError if there is none."""
    if name is None:
        row = await conn.fetchrow("SELECT * FROM model_profiles WHERE is_default")
    else:
        row = await conn.fetchrow("SELECT * FROM model_profiles WHERE name = $1", name)
    if row is None:
        what = f"AI model profile '{name}'" if name else "default AI model profile"
        raise ModelConfigError(f"No {what} is set up. Add one under Portal → AI models.")
    return Profile(
        id=row["id"],
        name=row["name"],
        chat_model=row["chat_model"],
        fallback_models=list(row["fallback_models"]),
        helper_model=row["helper_model"],
        vision_model=row["vision_model"],
        temperature=float(row["temperature"]),
        max_answer_tokens=row["max_answer_tokens"],
        capabilities=_json(row["capabilities"]),
        is_default=row["is_default"],
    )


async def save_capabilities(
    conn: asyncpg.Connection, profile_id: uuid.UUID, capabilities: dict[str, Any]
) -> None:
    """Store the Test result in `model_profiles.capabilities`."""
    await conn.execute(
        "UPDATE model_profiles SET capabilities = $2::jsonb WHERE id = $1",
        profile_id,
        json.dumps(capabilities),
    )


async def record_usage(conn: asyncpg.Connection, usage: Usage) -> None:
    """Add one call to today's (UTC) row for its model."""
    await conn.execute(
        """
        INSERT INTO model_usage_daily AS u
            (day, model, calls, tokens_in, tokens_out, cost_usd, unpriced_calls)
        VALUES ((now() AT TIME ZONE 'UTC')::date, $1, 1, $2, $3, coalesce($4::numeric, 0), $5)
        ON CONFLICT (day, model) DO UPDATE SET
            calls = u.calls + 1,
            tokens_in = u.tokens_in + EXCLUDED.tokens_in,
            tokens_out = u.tokens_out + EXCLUDED.tokens_out,
            cost_usd = u.cost_usd + EXCLUDED.cost_usd,
            unpriced_calls = u.unpriced_calls + EXCLUDED.unpriced_calls
        """,
        usage.model,
        usage.tokens_in,
        usage.tokens_out,
        None if usage.cost_usd is None else Decimal(str(usage.cost_usd)),
        0 if usage.cost_usd is not None else 1,
    )


def call_arguments(provider: Provider, box: Box) -> dict[str, Any]:
    """LiteLLM arguments for a call through `provider`, credentials decrypted.

    Security critical: never log the result or put it in an error.
    """
    if provider.kind not in KINDS:
        raise ModelConfigError(
            f"Provider '{provider.name}' has an unknown kind.", {"kind": provider.kind}
        )
    config = provider.config
    arguments: dict[str, Any] = {}
    for key, argument in CONFIG_ARGUMENTS.items():
        if config.get(key):
            arguments[argument] = config[key]
    if provider.kind in REGION_ARGUMENT and config.get("region"):
        arguments[REGION_ARGUMENT[provider.kind]] = config["region"]
    if provider.kind in PROJECT_ARGUMENT and config.get("project"):
        arguments[PROJECT_ARGUMENT[provider.kind]] = config["project"]
    if provider.kind == "ollama":
        arguments.setdefault("api_base", OLLAMA_DEFAULT)
    if provider.secrets_enc:
        secrets = json.loads(box.decrypt("secrets", provider.secrets_enc))
        for key in SECRET_ARGUMENTS:
            if secrets.get(key):
                arguments[key] = secrets[key]
    return arguments


def estimate_cost(model: str, tokens_in: int, tokens_out: int) -> float | None:
    """Estimated US dollars from LiteLLM's built-in price list; None if the model isn't in it
    (for example a custom Azure deployment name)."""
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # never download prices
    import litellm  # noqa: PLC0415 (slow import, only when used)

    try:
        prompt_cost, completion_cost = litellm.cost_per_token(
            model=model, prompt_tokens=tokens_in, completion_tokens=tokens_out
        )
    except Exception:  # noqa: BLE001 (LiteLLM raises several kinds for unknown models)
        return None
    return float(prompt_cost) + float(completion_cost)
