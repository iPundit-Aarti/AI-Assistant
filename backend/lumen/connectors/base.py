"""The connector interface and the plain data classes connectors return (DESIGN §8.2).

Modeled on the ideas of Onyx's MIT-licensed connector interface
(`backend/onyx/connectors/interfaces.py`), reduced to what Lumen needs; no code copied
(02-REUSE §2). A connector is one class registered by its `type` (`register_connector`
in `lumen.plugins.registry`), chosen by the `connectors.type` column.
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict

from lumen.config import Settings as LumenSettings
from lumen.errors import LumenError


class ConnectorError(LumenError):
    """A connector could not read its source."""

    code = "connector_error"


class CannotListAllIds(ConnectorError):
    """The source can't list every current item, so missing IDs must never be read as
    deletions (`Connector.lists_all_ids` is False)."""

    code = "cannot_list_all_ids"


class ItemRejected(ConnectorError):
    """One item can't be ingested (too big, unsafe, unreadable); the others continue."""

    code = "item_rejected"


@dataclass(frozen=True)
class ConnectorContext:
    """What every connector gets besides its own settings and secrets."""

    settings: LumenSettings
    connector_id: uuid.UUID | None = None  # None while testing a connection before saving


@dataclass(frozen=True)
class TestResult:
    """The answer to the portal's "Test connection" button."""

    __test__ = False  # not a pytest test class

    ok: bool
    message: str


@dataclass(frozen=True)
class ItemRef:
    """An item found in the source, before it is downloaded."""

    external_id: str  # stable ID in the source (path, page ID, issue key, row key)
    path: str | None = None  # for access_rules matching, like "/HR/Policies/leave.pdf"
    mime_type: str | None = None
    size_bytes: int | None = None
    updated_at: datetime | None = None
    extra: dict[str, Any] = field(default_factory=dict, compare=False)  # connector's own data


@dataclass(frozen=True)
class Deleted:
    """An item the source reports as removed."""

    external_id: str


@dataclass(frozen=True)
class Skipped:
    """An item found but not ingested, with the reason shown to the admin.
    `error` is False for things that are simply not documents (unsupported file types),
    True for items refused by a limit or a check (too big, ZIP bomb, unreadable)."""

    external_id: str
    reason: str
    error: bool = False


@dataclass(frozen=True)
class SourcePermissions:
    """Raw permissions read from the source (translated into principals in §6.3)."""

    users: tuple[str, ...] = ()  # source user IDs or emails
    groups: tuple[str, ...] = ()  # source group IDs
    public: bool = False  # everyone in the source may read it
    raw: dict[str, Any] = field(default_factory=dict, compare=False)  # for the "why" explainer


@dataclass(frozen=True)
class SourcePerson:
    """A user or group from the source system."""

    kind: Literal["user", "group"]
    id: str
    email: str | None = None
    name: str | None = None
    member_ids: tuple[str, ...] = ()  # groups only


@dataclass(frozen=True)
class FetchedItem:
    """One downloaded item: bytes (files) or text (pages, rows)."""

    external_id: str
    title: str
    content: bytes | None = None
    text: str | None = None
    mime_type: str | None = None
    url: str | None = None
    path: str | None = None
    updated_at: datetime | None = None
    permissions: SourcePermissions | None = None

    @property
    def size_bytes(self) -> int:
        """Size of the content (text counted as UTF-8)."""
        if self.content is not None:
            return len(self.content)
        return len((self.text or "").encode("utf-8"))


class Connector(ABC):
    """Base class of every connector (DESIGN §8.2)."""

    type: ClassVar[str]  # "confluence"
    display_name: ClassVar[str]  # "Confluence"
    supports_source_permissions: ClassVar[bool] = False
    detect_changes_by_metadata: ClassVar[bool] = False
    # False for sources that can't list every current item (uploads): the daily
    # deletion check (DESIGN §8.8) must skip them, and their list_all_ids raises.
    lists_all_ids: ClassVar[bool] = True
    # True: the portal stores the settings as the connector cleaned them (a bare
    # "www.example.com" saved as "https://www.example.com/"), not as typed.
    stores_clean_settings: ClassVar[bool] = False

    class Settings(BaseModel):
        """Non-secret settings (become the portal form; stored in `connectors.config`)."""

        model_config = ConfigDict(extra="forbid")

    class Secrets(BaseModel):
        """Credentials (stored encrypted in `connectors.secrets_enc`)."""

        model_config = ConfigDict(extra="forbid")

    def __init__(self, settings: Settings, secrets: Secrets, ctx: ConnectorContext) -> None:
        self.settings = settings
        self.secrets = secrets
        self.ctx = ctx

    @abstractmethod
    async def test(self) -> TestResult:
        """Called by the portal's "Test connection" button. Must not change anything."""

    @abstractmethod
    def list_changes(
        self, cursor: dict[str, Any] | None
    ) -> AsyncIterator[ItemRef | Deleted | Skipped]:
        """Yield every item changed since `cursor` (all items if None), Deleted(external_id)
        for removed items when the source can report them, and Skipped for items found
        but not taken."""

    @abstractmethod
    def list_all_ids(self) -> AsyncIterator[str]:
        """Yield every current external_id. Used once a day to find deletions.
        Connectors with `lists_all_ids = False` raise CannotListAllIds instead."""

    @abstractmethod
    async def fetch(self, ref: ItemRef) -> FetchedItem:
        """Download one item. Raises ItemRejected if this one item can't be taken."""

    async def read_permissions(self, ref: ItemRef) -> SourcePermissions | None:
        """Only for connectors with supports_source_permissions."""
        return None

    async def list_people(self) -> AsyncIterator[SourcePerson]:
        """Users and groups from the source (none by default)."""
        people: tuple[SourcePerson, ...] = ()
        for person in people:
            yield person

    @abstractmethod
    def new_cursor(self) -> dict[str, Any]:
        """The cursor to save after a complete sync."""
