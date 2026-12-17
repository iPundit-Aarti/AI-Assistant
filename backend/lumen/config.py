"""Settings from one YAML file plus `LUMEN_` environment variables (DESIGN §22).

Priority, highest first: environment variables (`LUMEN_SERVER__PORT=9000`), the
YAML file, then the defaults below. Secrets never go in the YAML file.

Which YAML file: the one passed to `load_settings`, else `$LUMEN_CONFIG`, else
`~/.lumen/lumen.yaml` (local), else `/etc/lumen/lumen.yaml` (VM), else none.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PrivateAttr, field_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

VM_CONFIG_FILE = Path("/etc/lumen/lumen.yaml")

# A path where "~" means the user's home folder.
HomePath = Annotated[Path, AfterValidator(lambda p: p.expanduser())]


def _lumen_home(*parts: str) -> Path:
    return Path.home().joinpath(".lumen", *parts)


class Section(BaseModel):
    """Base for config sections: unknown keys are errors, so typos don't go unnoticed."""

    model_config = ConfigDict(extra="forbid")


class ServerSettings(Section):
    host: str = "127.0.0.1"
    port: int = 8600
    public_url: str = "http://127.0.0.1:8600"

    @property
    def base_path(self) -> str:
        """The path part of `public_url` without a trailing slash: "/chatbot" when Lumen is
        published under a path of another site (the company portal's reverse proxy,
        pilot 2026-12-08), "" at a site's root. The browser-facing addresses (the page's
        `<base>`, sign-in redirects, the sign-in flow cookie) start with it; the API
        itself is still served from "/" (the proxy, or Lumen's Caddy, removes the path)."""
        return urlsplit(self.public_url).path.rstrip("/")


class DatabaseSettings(Section):
    # Passwords come from the key store or systemd credentials, never from here.
    url: str = "postgresql+asyncpg://lumen_app@localhost/lumen"
    worker_url: str = "postgresql+asyncpg://lumen_worker@localhost/lumen"
    admin_url: str = "postgresql+asyncpg://lumen_admin@localhost/lumen"
    # `lumen migrate` only (task 1.1; the table owner, DESIGN §5.6).
    migrator_url: str = "postgresql+asyncpg://lumen_migrator@localhost/lumen"


class StorageSettings(Section):
    files_path: HomePath = Field(default_factory=lambda: _lumen_home("files"))


class SecuritySettings(Section):
    key_provider: Literal["keyring", "systemd", "file", "azure_keyvault", "aws_kms", "vault"] = (
        "keyring"
    )
    session_hours: int = 8
    idle_minutes: int = 30
    # Where secrets are kept when key_provider is "file" (no OS key store), task 0.6.
    secrets_path: HomePath = Field(default_factory=lambda: _lumen_home("secrets"))
    # Rate limits (task 11.2, DESIGN §19.1); 0 switches one off. Counted per person, not
    # per address: behind the company portal's bridge every employee has the same address.
    chat_per_minute: int = Field(default=10, ge=0)  # questions, asked again or edited
    chat_per_hour: int = Field(default=100, ge=0)
    live_sockets_per_person: int = Field(default=10, ge=0)  # open /api/live sockets
    live_requests_per_minute: int = Field(default=120, ge=0)  # per socket
    # Widget sign-ins (task 11.2): per person for host tokens, per address for anonymous
    # visitors. The portal's bridge signs in for every question and poll (about 15 a minute).
    widget_sign_ins_per_minute: int = Field(default=60, ge=0)
    # Request sizes (task 11.2, §19.1 "Harmful uploads"): bigger requests are refused with
    # 413 before they are read. Admin uploads (files, folders, ZIPs, data sets) get
    # `max_upload_mb`; chat attachments their own limit (§11); everything else this.
    max_request_mb: int = Field(default=2, ge=1)
    max_upload_mb: int = Field(default=1024, ge=1)


class SearchSettings(Section):
    # Plugin names (embedder, reranker) are checked by the plugin registry (DESIGN §2.1).
    language: Literal["english", "simple"] = "english"
    embedder: str = "sentence_transformers"
    embedding_model: str = "microsoft/harrier-oss-v1-0.6b"  # ADR 0001 (D1)
    embedding_dimensions: int = 1024
    query_instruction: str = (
        "Given a question from an employee, retrieve company documents that answer it"
    )
    # ADR 0001 (D2): no reranker on CPU; the model is used where reranking is switched on.
    reranker: str = "none"
    reranker_model: str = "Qwen/Qwen3-Reranker-0.6B"
    rerank_top: int = 20
    min_rerank_score: float = 0.1
    max_sources: int = 8


class PiiPattern(Section):
    """A custom personal-data pattern (DESIGN §8.4), like an employee ID `EMP-\\d{6}`."""

    name: str = Field(pattern=r"^[A-Z][A-Z0-9_]*$")  # finding type and label, like EMP_ID
    regex: str
    score: float = Field(default=0.8, ge=0, le=1)
    sensitive_with_person: bool = True  # a name close to it makes the document sensitive

    @field_validator("regex")
    @classmethod
    def _compiles(cls, value: str) -> str:
        try:
            re.compile(value)
        except re.error as error:
            raise ValueError(f"not a valid regular expression: {error}") from None
        return value


class IngestSettings(Section):
    chunker: str = "structured"
    pii_screener: str = "presidio"
    max_file_mb: int = 100
    pii_names_only_is_sensitive: bool = False
    # Countries whose national ID numbers are detected (decided 2026-11-30: India and UK).
    pii_id_countries: list[str] = Field(default_factory=lambda: ["IN", "UK"])
    # Set in the portal later; until then here (task 1.8).
    pii_custom_patterns: list[PiiPattern] = Field(default_factory=list)


class ModelsSettings(Section):
    cache_path: HomePath = Field(default_factory=lambda: _lumen_home("models"))
    cpu_threads: int = 6
    # Hosted chat models (§12): one request, or the wait between two streamed parts.
    chat_timeout_seconds: float = Field(default=60.0, gt=0)


class JobsSettings(Section):
    process_document_workers: int = 6
    # Hard limits per file for reading and screening (DESIGN §19.1), task 1.10.
    process_timeout_seconds: int = 300
    process_memory_mb: int = 6144  # per pool process, Linux only; 0 = no limit


Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_TIME_RANGE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")
_EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class BusinessHours(Section):
    """When people from support work (task 10.4, DESIGN §15.3 `handover.hours`): one
    "HH:MM-HH:MM" range per open day, in `timezone`. A day that isn't listed is closed;
    the end time is excluded and must come after the start (no ranges past midnight)."""

    timezone: str = "UTC"
    days: dict[Weekday, str] = Field(default_factory=dict)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"unknown time zone: {value}") from None
        return value

    @field_validator("days")
    @classmethod
    def _time_ranges(cls, value: dict[Weekday, str]) -> dict[Weekday, str]:
        for day, hours in value.items():
            match = _TIME_RANGE.match(hours)
            if match is None:
                raise ValueError(f"{day}: write the hours as HH:MM-HH:MM, e.g. 09:00-17:30")
            start = int(match[1]) * 60 + int(match[2])
            end = int(match[3]) * 60 + int(match[4])
            if end <= start:
                raise ValueError(f"{day}: the end must come after the start")
        return value


class HandoverSettings(Section):
    enabled: bool = True
    time_limit_minutes: int = Field(default=10, ge=0, le=1440)
    low_confidence_count: int = Field(default=2, ge=0, le=20)
    thumbs_down_count: int = Field(default=2, ge=0, le=20)
    auto: bool = False
    wait_alert_seconds: int = Field(default=120, ge=0, le=86400)
    # Task 10.4: None = always open. Outside these hours, or with no agent Available, a
    # person can leave a message, emailed to `support_email` (SMTP set in the portal).
    hours: BusinessHours | None = None
    support_email: Annotated[str, Field(max_length=254)] = ""

    @field_validator("support_email")
    @classmethod
    def _address(cls, value: str) -> str:
        value = value.strip()
        if value and not re.match(_EMAIL, value):
            raise ValueError("the support email must be an address like help@example.com")
        return value


class MemorySettings(Section):
    enabled: bool = True
    expire_months: int = 12


class ToolsSettings(Section):
    # Task 8.2 (DESIGN §13): MCP servers started as a local command (stdio) run a program
    # on the Lumen machine, so they are for local runs only; servers with a URL always work.
    allow_stdio: bool = False


class RetentionSettings(Section):
    conversations_days: int = 365
    chat_files_days: int = 30
    audit_days: int = 730


class Settings(BaseSettings):
    """All settings in the config file (DESIGN §22)."""

    model_config = SettingsConfigDict(
        env_prefix="LUMEN_", env_nested_delimiter="__", extra="forbid"
    )

    server: ServerSettings = Field(default_factory=ServerSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    search: SearchSettings = Field(default_factory=SearchSettings)
    ingest: IngestSettings = Field(default_factory=IngestSettings)
    models: ModelsSettings = Field(default_factory=ModelsSettings)
    jobs: JobsSettings = Field(default_factory=JobsSettings)
    handover: HandoverSettings = Field(default_factory=HandoverSettings)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    tools: ToolsSettings = Field(default_factory=ToolsSettings)
    retention: RetentionSettings = Field(default_factory=RetentionSettings)
    _provider_api_key: str | None = PrivateAttr(default=None)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Environment variables win over the YAML file; no .env or secrets folder."""
        yaml_file = settings_cls.model_config.get("yaml_file")
        if yaml_file is None:
            return init_settings, env_settings
        return init_settings, env_settings, YamlConfigSettingsSource(settings_cls, yaml_file)


def find_config_file() -> Path | None:
    """The YAML file to use when none is given (see the module docstring)."""
    if chosen := os.environ.get("LUMEN_CONFIG"):
        return Path(chosen).expanduser()
    for candidate in (_lumen_home("lumen.yaml"), VM_CONFIG_FILE):
        if candidate.is_file():
            return candidate
    return None


def load_settings(config_file: Path | None = None) -> Settings:
    """Load settings; raises FileNotFoundError for a missing chosen file, ValidationError
    for bad values."""
    path = config_file or find_config_file()
    if path is None:
        return Settings()
    if not path.is_file():
        raise FileNotFoundError(f"config file not found: {path}")

    class FileSettings(Settings):
        model_config = SettingsConfigDict(yaml_file=path, yaml_file_encoding="utf-8")

    # Returned as a plain Settings with the same values: a class defined in here can't be
    # pickled, and the worker's process pool must send settings to its processes.
    return Settings.model_validate(FileSettings().model_dump())
