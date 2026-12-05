"""AI models in the portal (task 6.2, DESIGN §12, §17.3 AI models): providers (with
encrypted credentials), profiles, the **Test** button, the default profile, usage and cost,
and Ollama's model list and downloads.

A model in a profile is written `<provider name>:<LiteLLM model>` (decided 2026-12-04), so
renaming a provider rewrites the profiles that use it, and a provider in use can't be
deleted. Credentials are encrypted with the `secrets` data key and never returned: the
API only says which credential names are saved. Chat reads the default profile for every
answer, so switching it applies to the next message.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

import asyncpg
from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from lumen import audit
from lumen.api.deps import (
    Conflict,
    NotFound,
    SignedIn,
    admin_connection,
    require_admin,
    settings_of,
)
from lumen.crypto.box import Box, load_box
from lumen.errors import LumenError
from lumen.ids import uuid7
from lumen.jobs import queue
from lumen.llm import ollama
from lumen.llm.gateway import Gateway
from lumen.llm.store import KINDS, SECRET_ARGUMENTS, load_profile, load_providers, save_capabilities
from lumen.llm.types import ModelConfigError, Profile, parse_model_ref
from lumen.runtime_settings import load_runtime_settings

router = APIRouter(prefix="/api/admin/models", tags=["admin: AI models"])

Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(admin_connection)]

# Provider settings an admin may set (`lumen.llm.store.call_arguments` uses them); the
# offline `fake` provider (tests) takes any settings.
CONFIG_KEYS = ("endpoint", "api_version", "region", "project")
MODEL_FIELDS = ("chat_model", "fallback_models", "helper_model", "vision_model")


class InvalidModelSettings(LumenError):
    code = "invalid_model_settings"
    status = 400


def _json(value: Any) -> dict[str, Any]:
    parsed = json.loads(value) if isinstance(value, str) else value
    return dict(parsed) if isinstance(parsed, dict) else {}


# --- Providers -------------------------------------------------------------------------------


class ProviderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal[
        "azure", "bedrock", "openai", "anthropic", "vertex", "openai_compatible", "ollama", "fake"
    ]
    name: str = Field(min_length=1, max_length=60)
    config: dict[str, Any] = Field(default_factory=dict)
    # Credentials by name (`api_key`, `aws_access_key_id`, …). Left out on an update: keep
    # the saved ones; given: replace them all (an empty object removes them).
    secrets: dict[str, str] | None = None


class ProviderOut(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    config: dict[str, Any]
    secret_names: list[str]  # which credentials are saved, never their values
    used_by: list[str]  # names of the profiles using it


def _check_provider(body: ProviderIn) -> str:
    """The cleaned name; InvalidModelSettings for anything a call couldn't use."""
    name = body.name.strip()
    if not name or ":" in name:
        raise InvalidModelSettings("A provider name can't be empty or contain ':'.")
    if body.kind not in KINDS:  # the Literal above; kept in step with lumen.llm.store
        raise InvalidModelSettings("Unknown provider kind.", {"kind": body.kind})
    if body.kind != "fake":
        unknown = sorted(set(body.config) - set(CONFIG_KEYS))
        if unknown:
            raise InvalidModelSettings("Unknown provider settings.", {"settings": unknown})
        for key, value in body.config.items():
            if not isinstance(value, str) or len(value) > 500:
                raise InvalidModelSettings(f"The setting '{key}' must be a short text.")
        endpoint = body.config.get("endpoint", "")
        if endpoint and not endpoint.startswith(("http://", "https://")):
            raise InvalidModelSettings("The endpoint must start with http:// or https://.")
    if body.secrets is not None:
        unknown = sorted(set(body.secrets) - set(SECRET_ARGUMENTS))
        if unknown:
            raise InvalidModelSettings("Unknown credential names.", {"credentials": unknown})
        if any(len(value) > 20000 for value in body.secrets.values()):
            raise InvalidModelSettings("A credential is too long.")
    return name


def _seal(box: Box, secrets: dict[str, str]) -> bytes | None:
    kept = {key: value for key, value in secrets.items() if value}
    return box.encrypt("secrets", json.dumps(kept).encode("utf-8")) if kept else None


def _secret_names(box: Box, sealed: bytes | None) -> list[str]:
    if not sealed:
        return []
    return sorted(json.loads(box.decrypt("secrets", sealed)))


def _provider_of(value: str) -> str | None:
    try:
        return parse_model_ref(value).provider
    except ModelConfigError:
        return None


def _refs(row: asyncpg.Record) -> list[str]:
    return [
        row["chat_model"],
        *row["fallback_models"],
        row["helper_model"],
        *([row["vision_model"]] if row["vision_model"] else []),
    ]


async def _profiles_using(conn: asyncpg.Connection, provider: str) -> list[str]:
    rows = await conn.fetch("SELECT * FROM model_profiles ORDER BY name")
    return [row["name"] for row in rows if any(_provider_of(r) == provider for r in _refs(row))]


async def _provider_out(conn: asyncpg.Connection, box: Box, row: asyncpg.Record) -> ProviderOut:
    return ProviderOut(
        id=row["id"],
        kind=row["kind"],
        name=row["name"],
        config=_json(row["config"]),
        secret_names=_secret_names(box, row["secrets_enc"]),
        used_by=await _profiles_using(conn, row["name"]),
    )


async def _provider_row(conn: asyncpg.Connection, provider_id: uuid.UUID) -> asyncpg.Record:
    row = await conn.fetchrow("SELECT * FROM model_providers WHERE id = $1", provider_id)
    if row is None:
        raise NotFound("This provider doesn't exist.")
    return row


async def _rename_refs(conn: asyncpg.Connection, old: str, new: str) -> None:
    """Point every profile model on provider `old` at `new` (same LiteLLM model)."""

    def renamed(value: str | None) -> str | None:
        if value is None or _provider_of(value) != old:
            return value
        return f"{new}:{parse_model_ref(value).model}"

    for row in await conn.fetch("SELECT * FROM model_profiles"):
        await conn.execute(
            "UPDATE model_profiles SET chat_model = $2, fallback_models = $3, helper_model = $4, "
            "vision_model = $5 WHERE id = $1",
            row["id"],
            renamed(row["chat_model"]),
            [renamed(value) for value in row["fallback_models"]],
            renamed(row["helper_model"]),
            renamed(row["vision_model"]),
        )


@router.get("/providers")
async def list_providers(_: Admin, conn: Conn, request: Request) -> list[ProviderOut]:
    """Every provider, credentials never shown."""
    box = await load_box(conn, settings_of(request))
    rows = await conn.fetch("SELECT * FROM model_providers ORDER BY name")
    return [await _provider_out(conn, box, row) for row in rows]


@router.post("/providers", status_code=201)
async def create_provider(
    body: ProviderIn, admin: Admin, conn: Conn, request: Request
) -> ProviderOut:
    """Add a provider; its credentials are stored encrypted."""
    name = _check_provider(body)
    box = await load_box(conn, settings_of(request))
    provider_id = uuid7()
    async with conn.transaction():
        try:
            await conn.execute(
                "INSERT INTO model_providers (id, kind, name, config, secrets_enc) "
                "VALUES ($1, $2, $3, $4::jsonb, $5)",
                provider_id,
                body.kind,
                name,
                json.dumps(body.config),
                _seal(box, body.secrets or {}),
            )
        except asyncpg.UniqueViolationError:
            raise Conflict("A provider with this name already exists.") from None
        await audit.write(
            conn,
            admin.id,
            "model_provider.create",
            target=f"model_provider:{provider_id}",
            details={"kind": body.kind, "name": name, "credentials": sorted(body.secrets or {})},
        )
    return await _provider_out(conn, box, await _provider_row(conn, provider_id))


@router.put("/providers/{provider_id}")
async def update_provider(
    provider_id: uuid.UUID, body: ProviderIn, admin: Admin, conn: Conn, request: Request
) -> ProviderOut:
    """Change a provider. Renaming it updates the profiles that use it; leaving out
    `secrets` keeps the saved credentials."""
    name = _check_provider(body)
    box = await load_box(conn, settings_of(request))
    async with conn.transaction():
        await conn.execute("LOCK TABLE model_profiles IN SHARE ROW EXCLUSIVE MODE")
        current = await _provider_row(conn, provider_id)
        changed = [
            field
            for field, old, new in (
                ("kind", current["kind"], body.kind),
                ("name", current["name"], name),
                ("config", _json(current["config"]), body.config),
            )
            if old != new
        ]
        sealed = current["secrets_enc"]
        if body.secrets is not None:
            sealed = _seal(box, body.secrets)
            changed.append("credentials")
        try:
            await conn.execute(
                "UPDATE model_providers SET kind = $2, name = $3, config = $4::jsonb, "
                "secrets_enc = $5 WHERE id = $1",
                provider_id,
                body.kind,
                name,
                json.dumps(body.config),
                sealed,
            )
        except asyncpg.UniqueViolationError:
            raise Conflict("A provider with this name already exists.") from None
        if name != current["name"]:
            await _rename_refs(conn, current["name"], name)
        await audit.write(
            conn,
            admin.id,
            "model_provider.update",
            target=f"model_provider:{provider_id}",
            details={"fields": sorted(changed)},
        )
    return await _provider_out(conn, box, await _provider_row(conn, provider_id))


@router.delete("/providers/{provider_id}", status_code=204)
async def delete_provider(provider_id: uuid.UUID, admin: Admin, conn: Conn) -> Response:
    """Delete a provider no profile uses."""
    async with conn.transaction():
        await conn.execute("LOCK TABLE model_profiles IN SHARE ROW EXCLUSIVE MODE")
        row = await _provider_row(conn, provider_id)
        if used_by := await _profiles_using(conn, row["name"]):
            raise Conflict(
                "Profiles still use this provider. Change them first.", {"profiles": used_by}
            )
        await conn.execute("DELETE FROM model_providers WHERE id = $1", provider_id)
        await audit.write(
            conn,
            admin.id,
            "model_provider.delete",
            target=f"model_provider:{provider_id}",
            details={"name": row["name"]},
        )
    return Response(status_code=204)


# --- Profiles --------------------------------------------------------------------------------


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    chat_model: str = Field(min_length=3, max_length=300)
    fallback_models: list[Annotated[str, Field(min_length=3, max_length=300)]] = Field(
        default_factory=list, max_length=5
    )
    helper_model: str = Field(min_length=3, max_length=300)
    vision_model: str | None = Field(default=None, max_length=300)
    temperature: float = Field(default=0.2, ge=0, le=2)
    max_answer_tokens: int = Field(default=1200, ge=64, le=32000)


class ProfileOut(BaseModel):
    id: uuid.UUID
    name: str
    chat_model: str
    fallback_models: list[str]
    helper_model: str
    vision_model: str | None
    temperature: float
    max_answer_tokens: int
    capabilities: dict[str, Any]  # the last Test result; empty until tested
    is_default: bool


def _profile_out(profile: Profile) -> ProfileOut:
    values = {field: getattr(profile, field) for field in ProfileOut.model_fields}
    values["temperature"] = round(profile.temperature, 3)  # stored as `real`
    return ProfileOut(**values)


def _changed(current: Profile, values: dict[str, Any]) -> list[str]:
    """Fields whose value differs (temperature is stored as `real`, so roughly)."""
    return [
        field
        for field, value in values.items()
        if (
            abs(current.temperature - value) > 1e-6
            if field == "temperature"
            else getattr(current, field) != value
        )
    ]


async def _profile(conn: asyncpg.Connection, profile_id: uuid.UUID) -> Profile:
    name = await conn.fetchval("SELECT name FROM model_profiles WHERE id = $1", profile_id)
    if name is None:
        raise NotFound("This profile doesn't exist.")
    return await load_profile(conn, name)


async def _check_profile(conn: asyncpg.Connection, body: ProfileIn) -> dict[str, Any]:
    """The cleaned values; every model must name an existing provider."""
    values = body.model_dump()
    values["name"] = body.name.strip()
    values["vision_model"] = (body.vision_model or "").strip() or None
    providers = {row["name"] for row in await conn.fetch("SELECT name FROM model_providers")}
    for field in MODEL_FIELDS:
        value = values[field]
        for ref in value if isinstance(value, list) else [value]:
            if ref is None:
                continue
            provider = parse_model_ref(ref).provider
            if provider not in providers:
                raise InvalidModelSettings(
                    f"No provider is called '{provider}'. Add it first.", {"field": field}
                )
    for field in ("chat_model", "helper_model", "vision_model"):
        if values[field] is not None:
            values[field] = str(parse_model_ref(values[field]))
    values["fallback_models"] = [str(parse_model_ref(ref)) for ref in values["fallback_models"]]
    return values


@router.get("/profiles")
async def list_profiles(_: Admin, conn: Conn) -> list[ProfileOut]:
    """Every profile with its last Test result; the default first."""
    names = await conn.fetch("SELECT name FROM model_profiles ORDER BY is_default DESC, name")
    return [_profile_out(await load_profile(conn, row["name"])) for row in names]


@router.post("/profiles", status_code=201)
async def create_profile(body: ProfileIn, admin: Admin, conn: Conn) -> ProfileOut:
    """Add a profile. The first profile becomes the default."""
    profile_id = uuid7()
    async with conn.transaction():
        await conn.execute("LOCK TABLE model_profiles IN SHARE ROW EXCLUSIVE MODE")
        values = await _check_profile(conn, body)
        has_default = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM model_profiles WHERE is_default)"
        )
        try:
            await conn.execute(
                "INSERT INTO model_profiles (id, name, chat_model, fallback_models, helper_model, "
                "vision_model, temperature, max_answer_tokens, is_default) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
                profile_id,
                values["name"],
                values["chat_model"],
                values["fallback_models"],
                values["helper_model"],
                values["vision_model"],
                values["temperature"],
                values["max_answer_tokens"],
                not has_default,
            )
        except asyncpg.UniqueViolationError:
            raise Conflict("A profile with this name already exists.") from None
        await audit.write(
            conn,
            admin.id,
            "model_profile.create",
            target=f"model_profile:{profile_id}",
            details={"name": values["name"], "default": not has_default},
        )
    return _profile_out(await _profile(conn, profile_id))


@router.put("/profiles/{profile_id}")
async def update_profile(
    profile_id: uuid.UUID, body: ProfileIn, admin: Admin, conn: Conn
) -> ProfileOut:
    """Change a profile. Changing a model clears its Test result (test it again)."""
    async with conn.transaction():
        await conn.execute("LOCK TABLE model_profiles IN SHARE ROW EXCLUSIVE MODE")
        current = await _profile(conn, profile_id)
        values = await _check_profile(conn, body)
        changed = _changed(current, values)
        retest = any(field in MODEL_FIELDS for field in changed)
        try:
            await conn.execute(
                "UPDATE model_profiles SET name = $2, chat_model = $3, fallback_models = $4, "
                "helper_model = $5, vision_model = $6, temperature = $7, max_answer_tokens = $8, "
                "capabilities = CASE WHEN $9 THEN '{}'::jsonb ELSE capabilities END WHERE id = $1",
                profile_id,
                values["name"],
                values["chat_model"],
                values["fallback_models"],
                values["helper_model"],
                values["vision_model"],
                values["temperature"],
                values["max_answer_tokens"],
                retest,
            )
        except asyncpg.UniqueViolationError:
            raise Conflict("A profile with this name already exists.") from None
        await audit.write(
            conn,
            admin.id,
            "model_profile.update",
            target=f"model_profile:{profile_id}",
            details={"fields": sorted(changed)},
        )
    return _profile_out(await _profile(conn, profile_id))


@router.delete("/profiles/{profile_id}", status_code=204)
async def delete_profile(profile_id: uuid.UUID, admin: Admin, conn: Conn) -> Response:
    """Delete a profile that isn't the default."""
    async with conn.transaction():
        await conn.execute("LOCK TABLE model_profiles IN SHARE ROW EXCLUSIVE MODE")
        profile = await _profile(conn, profile_id)
        if profile.is_default:
            raise Conflict("This is the default profile. Make another profile the default first.")
        await conn.execute("DELETE FROM model_profiles WHERE id = $1", profile_id)
        await audit.write(
            conn,
            admin.id,
            "model_profile.delete",
            target=f"model_profile:{profile_id}",
            details={"name": profile.name},
        )
    return Response(status_code=204)


@router.post("/profiles/{profile_id}/default")
async def make_default(profile_id: uuid.UUID, admin: Admin, conn: Conn) -> ProfileOut:
    """Make this the default profile; the next chat message uses it."""
    async with conn.transaction():
        await conn.execute("LOCK TABLE model_profiles IN SHARE ROW EXCLUSIVE MODE")
        profile = await _profile(conn, profile_id)
        await conn.execute("UPDATE model_profiles SET is_default = false WHERE is_default")
        await conn.execute("UPDATE model_profiles SET is_default = true WHERE id = $1", profile_id)
        await audit.write(
            conn,
            admin.id,
            "model_profile.default",
            target=f"model_profile:{profile_id}",
            details={"name": profile.name},
        )
    return _profile_out(await _profile(conn, profile_id))


@router.post("/profiles/{profile_id}/test")
async def test_profile(
    profile_id: uuid.UUID, admin: Admin, conn: Conn, request: Request
) -> ProfileOut:
    """The Test button: a tiny prompt, a tool call and (if a vision model is set, or the
    chat model answered) a small image. Saves what worked in `capabilities`; chat adapts
    (no tools: the direct `get_my_record` path; no vision: text from images only)."""
    base = settings_of(request)
    settings = await load_runtime_settings(conn, base)
    profile = await _profile(conn, profile_id)
    gateway = Gateway(
        await load_providers(conn), await load_box(conn, base), settings.models.chat_timeout_seconds
    )
    capabilities = await gateway.run_test(profile)
    async with conn.transaction():
        await save_capabilities(conn, profile_id, capabilities)
        await audit.write(
            conn,
            admin.id,
            "model_profile.test",
            target=f"model_profile:{profile_id}",
            details={key: capabilities[key] for key in ("chat", "tools", "vision")},
        )
    return _profile_out(await _profile(conn, profile_id))


# --- Usage and cost --------------------------------------------------------------------------


class UsageRow(BaseModel):
    day: date
    model: str
    calls: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    unpriced_calls: int  # calls whose price LiteLLM doesn't know (not in cost_usd)


class UsageTotal(BaseModel):
    model: str
    calls: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    unpriced_calls: int


class UsageOut(BaseModel):
    since: date
    rows: list[UsageRow]  # per day and model, newest first
    totals: list[UsageTotal]  # per model, most expensive first
    cost_usd: float
    unpriced_calls: int


@router.get("/usage")
async def usage(_: Admin, conn: Conn, days: Annotated[int, Query(ge=1, le=366)] = 30) -> UsageOut:
    """Tokens, calls and estimated cost per day and model (UTC days)."""
    since = await conn.fetchval("SELECT (now() AT TIME ZONE 'UTC')::date - ($1::int - 1)", days)
    rows = await conn.fetch(
        "SELECT day, model, calls, tokens_in, tokens_out, cost_usd, unpriced_calls "
        "FROM model_usage_daily WHERE day >= $1 ORDER BY day DESC, model",
        since,
    )
    totals: dict[str, dict[str, Any]] = {}
    for row in rows:
        total = totals.setdefault(
            row["model"],
            {
                "model": row["model"],
                "calls": 0,
                "tokens_in": 0,
                "tokens_out": 0,
                "cost_usd": 0.0,
                "unpriced_calls": 0,
            },
        )
        for key in ("calls", "tokens_in", "tokens_out", "unpriced_calls"):
            total[key] += row[key]
        total["cost_usd"] += float(row["cost_usd"])
    ordered = sorted(totals.values(), key=lambda t: (-t["cost_usd"], t["model"]))
    return UsageOut(
        since=since,
        rows=[UsageRow(**{**dict(row), "cost_usd": float(row["cost_usd"])}) for row in rows],
        totals=[UsageTotal(**total) for total in ordered],
        cost_usd=round(sum(t["cost_usd"] for t in ordered), 6),
        unpriced_calls=sum(t["unpriced_calls"] for t in ordered),
    )


# --- Ollama ----------------------------------------------------------------------------------


class OllamaModelOut(BaseModel):
    name: str
    size: int
    modified_at: datetime | None
    litellm_model: str  # what to write after the provider name in a profile


class PullOut(BaseModel):
    job_id: int
    model: str
    status: Literal["queued", "running", "done", "failed"]
    progress: str  # Ollama's last status text
    completed: int
    total: int
    error: str | None


class OllamaOut(BaseModel):
    base_url: str
    reachable: bool
    models: list[OllamaModelOut]
    pulls: list[PullOut]  # the latest downloads at this address


class PullIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: uuid.UUID | None = None  # None: Ollama's default address
    model: str = Field(pattern=ollama.MODEL_NAME.pattern)


async def _ollama_url(conn: asyncpg.Connection, provider_id: uuid.UUID | None) -> str:
    if provider_id is None:
        return ollama.base_url(None)
    row = await _provider_row(conn, provider_id)
    if row["kind"] != "ollama":
        raise InvalidModelSettings("This provider isn't an Ollama provider.")
    return ollama.base_url(_json(row["config"]))


def _pull_out(row: asyncpg.Record) -> PullOut:
    payload = _json(row["payload"])
    return PullOut(
        job_id=row["id"],
        model=str(payload.get("model", "")),
        status=row["status"],
        progress=str(payload.get("status", "queued")),
        completed=int(payload.get("completed", 0)),
        total=int(payload.get("total", 0)),
        error=row["last_error"],
    )


@router.get("/ollama")
async def ollama_status(_: Admin, conn: Conn, provider_id: uuid.UUID | None = None) -> OllamaOut:
    """Whether Ollama responds at the provider's address (or the default one), its
    installed models and the latest downloads."""
    url = await _ollama_url(conn, provider_id)
    try:
        models = await ollama.list_models(url)
        reachable = True
    except ollama.OllamaError:
        models, reachable = [], False
    pulls = await conn.fetch(
        "SELECT id, status, payload, last_error FROM jobs WHERE kind = $1 "
        "AND payload ->> 'base_url' = $2 ORDER BY id DESC LIMIT 10",
        ollama.PULL_KIND,
        url,
    )
    return OllamaOut(
        base_url=url,
        reachable=reachable,
        models=[
            OllamaModelOut(
                name=m.name,
                size=m.size,
                modified_at=m.modified_at,
                litellm_model=f"ollama_chat/{m.name}",
            )
            for m in models
        ],
        pulls=[_pull_out(row) for row in pulls],
    )


@router.post("/ollama/pull", status_code=202)
async def ollama_pull(body: PullIn, admin: Admin, conn: Conn) -> PullOut:
    """Start downloading a model into Ollama (a background job; see `GET /ollama`)."""
    url = await _ollama_url(conn, body.provider_id)
    async with conn.transaction():
        job_id = await queue.enqueue(
            conn,
            ollama.PULL_KIND,
            {"base_url": url, "model": body.model, "status": "queued", "completed": 0, "total": 0},
            unique_key=f"{ollama.PULL_KIND}:{url}:{body.model}",
        )
        if job_id is None:
            raise Conflict("This model is already being downloaded.")
        await audit.write(
            conn,
            admin.id,
            "ollama.pull",
            target=f"ollama:{url}",
            details={"model": body.model},
        )
        row = await conn.fetchrow(
            "SELECT id, status, payload, last_error FROM jobs WHERE id = $1", job_id
        )
    return _pull_out(row)
