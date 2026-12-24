"""Connector types for the portal's **Add source** wizard (DESIGN §17.3, task 2.5): each
type's settings and secrets as JSON Schema (the wizard turns them into a form), and
"Test connection" before the source is saved."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from lumen import audit
from lumen.api.admin_sources import Conn, TestOut, check_type_and_settings
from lumen.api.deps import SignedIn, require_admin, settings_of
from lumen.connectors.base import ConnectorContext
from lumen.plugins.registry import CONNECTORS, load_plugins, make_connector

router = APIRouter(prefix="/api/admin/connector-types", tags=["admin: sources"])

Admin = Annotated[SignedIn, Depends(require_admin)]
NO_SYNC = frozenset({"upload", "search_link"})
HIDDEN = "x-lumen-hidden"  # a settings field the portal never shows (`lumen ingest` only)


class ConnectorTypeOut(BaseModel):
    type: str
    display_name: str
    can_sync: bool  # uploads receive files, search links store nothing; the rest sync
    supports_source_permissions: bool
    settings_schema: dict[str, Any]  # JSON Schema of the non-secret settings
    secrets_schema: dict[str, Any]  # JSON Schema of the credentials (stored encrypted)


class TrialIn(BaseModel):
    config: dict[str, Any] = {}
    secrets: dict[str, Any] = {}


def form_schema(model: type[BaseModel]) -> dict[str, Any]:
    """A model's JSON Schema without the fields marked hidden."""
    schema = model.model_json_schema()
    properties = {
        name: field for name, field in schema.get("properties", {}).items() if not field.get(HIDDEN)
    }
    schema["properties"] = properties
    if "required" in schema:
        schema["required"] = [name for name in schema["required"] if name in properties]
    return schema


@router.get("")
async def list_types(_: Admin) -> list[ConnectorTypeOut]:
    """Every connector type that can be added, with the forms it needs."""
    load_plugins()
    return [
        ConnectorTypeOut(
            type=name,
            display_name=cls.display_name,
            can_sync=name not in NO_SYNC,
            supports_source_permissions=cls.supports_source_permissions,
            settings_schema=form_schema(cls.Settings),
            secrets_schema=form_schema(cls.Secrets),
        )
        for name, cls in sorted(CONNECTORS.classes.items(), key=lambda item: item[1].display_name)
    ]


@router.post("/{type_}/test")
async def test_before_saving(
    type_: str, body: TrialIn, request: Request, admin: Admin, conn: Conn
) -> TestOut:
    """Try the connection with these settings; nothing is saved."""
    check_type_and_settings(type_, body.config, body.secrets)
    connector = make_connector(
        type_, body.config, body.secrets, ConnectorContext(settings=settings_of(request))
    )
    result = await connector.test()
    await audit.write(
        conn, admin.id, "source.test", target=f"type:{type_}", details={"ok": result.ok}
    )
    return TestOut(ok=result.ok, message=result.message)
