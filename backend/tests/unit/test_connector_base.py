"""Connector interface, data classes and registry (task 1.9, DESIGN §8.2 and §2.1)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from lumen.access.principals import PrincipalError, parse_principals
from lumen.config import Settings
from lumen.connectors.base import (
    Connector,
    ConnectorContext,
    Deleted,
    FetchedItem,
    ItemRef,
    Skipped,
    TestResult,
)
from lumen.ids import uuid7
from lumen.plugins import registry
from lumen.plugins.registry import CONNECTORS, PluginError, UnknownPluginError, make_connector


class TinyConnector(Connector):
    """The smallest connector: only the required methods."""

    type = "tiny"
    display_name = "Tiny"

    async def test(self) -> TestResult:
        return TestResult(ok=True, message="ok")

    async def list_changes(self, cursor: dict | None) -> AsyncIterator[ItemRef | Deleted | Skipped]:
        yield ItemRef("a", path="/a")
        yield Deleted("b")

    async def list_all_ids(self) -> AsyncIterator[str]:
        yield "a"

    async def fetch(self, ref: ItemRef) -> FetchedItem:
        return FetchedItem(external_id=ref.external_id, title="A", text="hello")

    def new_cursor(self) -> dict:
        return {}


def context() -> ConnectorContext:
    return ConnectorContext(settings=Settings(), connector_id=uuid.uuid4())


async def test_a_connector_needs_only_the_required_methods() -> None:
    tiny = TinyConnector(TinyConnector.Settings(), TinyConnector.Secrets(), context())
    items = [item async for item in tiny.list_changes(None)]
    assert items == [ItemRef("a", path="/a"), Deleted("b")]
    assert await tiny.read_permissions(items[0]) is None  # no source permissions by default
    assert [person async for person in tiny.list_people()] == []
    assert not TinyConnector.supports_source_permissions
    assert TinyConnector.lists_all_ids  # connectors can list every item unless they say not


def test_settings_and_secrets_reject_unknown_fields() -> None:
    with pytest.raises(ValueError, match="extra"):
        TinyConnector.Settings.model_validate({"surprise": 1})


def test_upload_is_registered() -> None:
    registry.load_plugins()
    assert "upload" in CONNECTORS.names()
    assert any(
        line.startswith("connectors: ") and "upload" in line for line in registry.describe_plugins()
    )


def test_make_connector_validates_settings_by_type(tmp_path: Path) -> None:
    registry.load_plugins()
    upload = make_connector("upload", {"paths": [str(tmp_path)]}, {}, context())
    assert upload.type == "upload"
    with pytest.raises(UnknownPluginError, match="Unknown connector 'nope'"):
        make_connector("nope", {}, {}, context())


def test_a_connector_class_must_implement_the_interface() -> None:
    with pytest.raises(PluginError, match="is not an Connector"):
        CONNECTORS.add("broken", object)


def test_fetched_item_size() -> None:
    assert FetchedItem("x", "X", content=b"abc").size_bytes == 3
    assert FetchedItem("x", "X", text="é").size_bytes == 2


def test_uuid7_is_time_ordered_version_7() -> None:
    first, second = uuid7(), uuid7()
    assert first.version == 7 and first.variant == uuid.RFC_4122
    assert first.int >> 80 <= second.int >> 80  # millisecond timestamp first


@pytest.mark.parametrize(
    "given,expected",
    [
        (["role:finance"], ["role:finance"]),
        (["role:finance,role:hr", "everyone"], ["everyone", "role:finance", "role:hr"]),
        ([f"user:{uuid.UUID(int=1)}"], [f"user:{uuid.UUID(int=1)}"]),
    ],
)
def test_principals_are_parsed(given: list[str], expected: list[str]) -> None:
    assert parse_principals(given) == expected


@pytest.mark.parametrize("bad", ["finance", "role:", "user:bob", "role:a b", "everybody"])
def test_bad_principals_are_refused(bad: str) -> None:
    with pytest.raises(PrincipalError, match="not a valid principal"):
        parse_principals([bad])
