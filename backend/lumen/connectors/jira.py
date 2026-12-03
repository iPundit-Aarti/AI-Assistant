"""Jira content connector (task 3.5, DESIGN §9.5).

# Ported from onyx-dot-app/onyx @ 0d4a5a3cccf8bb8862f89fab07b19eecb4c97de3
# Original: Copyright (c) DanswerAI / Onyx contributors, MIT License (see _vendor/onyx/LICENSE).
# Changes: adapted issue pagination and content extraction to Lumen's connector interface.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import Field, SecretStr, field_validator, model_validator

from lumen.connectors.base import (
    Connector,
    ConnectorContext,
    ConnectorError,
    FetchedItem,
    ItemRef,
    TestResult,
)
from lumen.connectors.common import (
    ConnectorHttp,
    ConnectorHttpError,
    HttpOptions,
    validate_public_url,
)
from lumen.plugins.registry import register_connector

USER_AGENT = "Lumen Jira Connector"
PAGE_SIZE = 50
PROJECT_KEY = re.compile(r"[A-Z][A-Z0-9_]*")
DEFAULT_FIELDS = [
    "project",
    "summary",
    "description",
    "status",
    "assignee",
    "labels",
    "components",
    "updated",
    "created",
]


def _as_text(value: Any) -> str:
    """Convert Jira plain text or Atlassian document format into readable text."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_as_text(item) for item in value)
    if not isinstance(value, dict):
        return ""
    node_type = value.get("type")
    if node_type == "text":
        text = value.get("text")
        return text if isinstance(text, str) else ""
    if node_type == "hardBreak":
        return "\n"
    content = value.get("content")
    if isinstance(content, list):
        text = "".join(_as_text(item) for item in content)
        if node_type in {
            "blockquote",
            "bulletList",
            "codeBlock",
            "listItem",
            "orderedList",
            "paragraph",
        }:
            return text + "\n"
        return text
    return ""


def _updated_at(issue: dict[str, Any]) -> datetime | None:
    fields = issue.get("fields")
    updated = fields.get("updated") if isinstance(fields, dict) else None
    if not isinstance(updated, str):
        return None
    try:
        parsed = datetime.fromisoformat(updated.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def _field_text(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("displayName", "name", "value", "key"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate:
                return candidate
        return _as_text(value).strip()
    if isinstance(value, list):
        return ", ".join(text for item in value if (text := _field_text(item)))
    if isinstance(value, (str, int, float, bool)):
        return str(value)
    return ""


def _jql_date(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ConnectorError("Jira sync cursor contains an invalid update time") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).strftime("%Y-%m-%d %H:%M")


@register_connector("jira")
class JiraConnector(Connector):
    """Read Jira issues as documents, using JQL updated-time sync."""

    type = "jira"
    display_name = "Jira"

    class Settings(Connector.Settings):
        base_url: str = Field(min_length=1)
        deployment: Literal["cloud", "datacenter"] = "cloud"
        projects: list[str] = Field(default_factory=list)
        jql_filter: str | None = None
        include_comments: bool = True
        include_attachments: bool = False
        fields_to_include: list[str] = Field(default_factory=lambda: DEFAULT_FIELDS.copy())
        allow_private_network: bool = False

        @field_validator("base_url")
        @classmethod
        def _clean_base_url(cls, value: str) -> str:
            value = value.strip().rstrip("/")
            try:
                parts = urlsplit(value)
                _ = parts.port
                valid = (
                    parts.scheme in {"http", "https"}
                    and parts.hostname is not None
                    and parts.username is None
                    and parts.password is None
                    and not parts.query
                    and not parts.fragment
                )
            except ValueError:
                valid = False
            if not valid:
                raise ValueError("base_url must be an http or https URL without credentials")
            return value

        @field_validator("projects")
        @classmethod
        def _valid_projects(cls, projects: list[str]) -> list[str]:
            normalized = [project.strip().upper() for project in projects]
            if any(not PROJECT_KEY.fullmatch(project) for project in normalized):
                raise ValueError("projects must contain valid Jira project keys")
            if len(set(normalized)) != len(normalized):
                raise ValueError("projects must be unique")
            return normalized

        @field_validator("jql_filter")
        @classmethod
        def _clean_jql_filter(cls, value: str | None) -> str | None:
            if value is None:
                return None
            value = value.strip()
            return value or None

        @field_validator("fields_to_include")
        @classmethod
        def _clean_fields(cls, fields: list[str]) -> list[str]:
            normalized = [field.strip() for field in fields if field.strip()]
            if len(set(normalized)) != len(normalized):
                raise ValueError("fields_to_include values must be unique")
            return normalized

        @model_validator(mode="after")
        def _validate_scope(self) -> JiraConnector.Settings:
            if bool(self.projects) == bool(self.jql_filter):
                raise ValueError("configure exactly one of projects or jql_filter")
            return self

    class Secrets(Connector.Secrets):
        username: str | None = None
        token: SecretStr = Field(min_length=1)

    settings: JiraConnector.Settings
    secrets: JiraConnector.Secrets

    def __init__(
        self,
        settings: JiraConnector.Settings,
        secrets: JiraConnector.Secrets,
        ctx: ConnectorContext,
    ) -> None:
        if settings.deployment == "cloud" and not secrets.username:
            raise ValueError("username is required for Jira Cloud")
        super().__init__(settings, secrets, ctx)
        self._sync_started_at: datetime | None = None

    def _api_version(self) -> str:
        return "3" if self.settings.deployment == "cloud" else "2"

    def _http(self) -> ConnectorHttp:
        token = self.secrets.token.get_secret_value()
        username = self.secrets.username or ""
        headers = {"User-Agent": USER_AGENT}
        auth: httpx.Auth | None = None
        if self.settings.deployment == "cloud":
            auth = httpx.BasicAuth(username, token)
        else:
            headers["Authorization"] = f"Bearer {token}"
        return ConnectorHttp(
            base_url=self.settings.base_url,
            headers=headers,
            auth=auth,
            secrets=[token, username],
            options=HttpOptions(requests_per_second=2.0),
        )

    async def _validate_base_url(self) -> None:
        await validate_public_url(
            self.settings.base_url,
            allow_private_network=self.settings.allow_private_network,
        )

    def _jql(self, cursor: dict[str, Any] | None) -> str:
        if self.settings.projects:
            project_keys = ",".join(f'"{key}"' for key in self.settings.projects)
            scope = f"project in ({project_keys})"
        else:
            filter_clause = re.split(
                r"\s+ORDER\s+BY\s+", self.settings.jql_filter or "", maxsplit=1, flags=re.I
            )[0]
            scope = f"({filter_clause})"
        if cursor and cursor.get("updated_at"):
            scope += f' AND updated >= "{_jql_date(str(cursor["updated_at"]))}"'
        return f"{scope} ORDER BY updated ASC, key ASC"

    def _requested_fields(self) -> list[str]:
        fields = list(self.settings.fields_to_include)
        for field in ("project", "summary", "updated"):
            if field not in fields:
                fields.append(field)
        if self.settings.include_comments and "comment" not in fields:
            fields.append("comment")
        if self.settings.include_attachments and "attachment" not in fields:
            fields.append("attachment")
        return fields

    async def test(self) -> TestResult:
        """Check Jira connectivity without changing the source."""
        await self._validate_base_url()
        async with self._http() as http:
            try:
                response = await http.get(f"/rest/api/{self._api_version()}/myself")
            except ConnectorHttpError as error:
                return TestResult(ok=False, message=f"Jira connection failed: {error}")
        return (
            TestResult(ok=True, message="Connected to Jira.")
            if response.status_code == 200
            else (TestResult(ok=False, message=f"Jira returned HTTP {response.status_code}."))
        )

    async def _search(
        self,
        http: ConnectorHttp,
        cursor: dict[str, Any] | None,
    ) -> AsyncIterator[dict[str, Any]]:
        jql = self._jql(cursor)
        fields = ",".join(self._requested_fields())
        if self.settings.deployment == "cloud":
            token: str | None = None
            while True:
                params: dict[str, str] = {
                    "jql": jql,
                    "maxResults": str(PAGE_SIZE),
                    "fields": fields,
                }
                if token:
                    params["nextPageToken"] = token
                response = await http.get(
                    "/rest/api/3/search/jql",
                    params=params,
                )
                data = response.json()
                issues = data.get("issues", [])
                if not isinstance(issues, list):
                    raise ConnectorError("Jira returned an invalid issue page")
                for issue in issues:
                    if not isinstance(issue, dict):
                        raise ConnectorError("Jira returned an invalid issue")
                    yield issue
                next_token = data.get("nextPageToken")
                if data.get("isLast") is True:
                    return
                if not isinstance(next_token, str) or not next_token:
                    if data.get("isLast") is False or len(issues) >= PAGE_SIZE:
                        raise ConnectorError("Jira omitted the next-page token")
                    return
                token = next_token
        else:
            start_at = 0
            while True:
                response = await http.get(
                    "/rest/api/2/search",
                    params={
                        "jql": jql,
                        "startAt": str(start_at),
                        "maxResults": str(PAGE_SIZE),
                        "fields": fields,
                    },
                )
                data = response.json()
                issues = data.get("issues", [])
                if not isinstance(issues, list):
                    raise ConnectorError("Jira returned an invalid issue page")
                for issue in issues:
                    if not isinstance(issue, dict):
                        raise ConnectorError("Jira returned an invalid issue")
                    yield issue
                if not issues:
                    return
                start_at += len(issues)
                total = data.get("total")
                if isinstance(total, int) and start_at >= total:
                    return
                if len(issues) < PAGE_SIZE:
                    return

    async def list_changes(self, cursor: dict[str, Any] | None) -> AsyncIterator[ItemRef]:
        """Yield Jira issues updated since the saved cursor, or all scoped issues."""
        await self._validate_base_url()
        self._sync_started_at = datetime.now(UTC)
        async with self._http() as http:
            async for issue in self._search(http, cursor):
                key = issue.get("key")
                fields = issue.get("fields")
                if not isinstance(key, str) or not isinstance(fields, dict):
                    raise ConnectorError("Jira returned an issue without its key or fields")
                project = fields.get("project")
                project_key = project.get("key") if isinstance(project, dict) else None
                if not isinstance(project_key, str):
                    raise ConnectorError(f"Jira issue {key} has no project key")
                ref = ItemRef(
                    external_id=key,
                    path=f"project:{project_key}",
                    mime_type="text/plain",
                    updated_at=_updated_at(issue),
                    extra={
                        "key": key,
                        "project_key": project_key,
                        "kind": "issue",
                    },
                )
                yield ref
                if self.settings.include_attachments:
                    attachments = fields.get("attachment", [])
                    if isinstance(attachments, list):
                        for attachment in attachments:
                            if not isinstance(attachment, dict):
                                continue
                            attachment_id = attachment.get("id")
                            content_url = attachment.get("content")
                            if not isinstance(attachment_id, str) or not isinstance(
                                content_url, str
                            ):
                                continue
                            yield ItemRef(
                                external_id=f"{key}:attachment:{attachment_id}",
                                path=ref.path,
                                mime_type=str(
                                    attachment.get("mimeType") or "application/octet-stream"
                                ),
                                updated_at=ref.updated_at,
                                extra={
                                    "kind": "attachment",
                                    "key": key,
                                    "project_key": project_key,
                                    "attachment_id": attachment_id,
                                    "filename": str(attachment.get("filename") or attachment_id),
                                    "content_url": content_url,
                                },
                            )

    async def list_all_ids(self) -> AsyncIterator[str]:
        """List every current issue and included attachment for deletion detection."""
        async for ref in self.list_changes(None):
            yield ref.external_id

    def _issue_url(self, key: str) -> str:
        return f"{self.settings.base_url}/browse/{key}"

    async def fetch(self, ref: ItemRef) -> FetchedItem:
        """Fetch an issue and render its configured fields and comments as text."""
        await self._validate_base_url()
        async with self._http() as http:
            if ref.extra.get("kind") == "attachment":
                content_url = str(ref.extra.get("content_url", ""))
                parsed = urlsplit(content_url)
                base = urlsplit(self.settings.base_url)
                if parsed.netloc and parsed.netloc != base.netloc:
                    raise ConnectorError("Jira attachment URL left the configured server")
                response = await http.get(content_url)
                return FetchedItem(
                    external_id=ref.external_id,
                    title=str(ref.extra.get("filename", ref.external_id)),
                    content=response.content,
                    mime_type=ref.mime_type,
                    url=content_url,
                    path=ref.path,
                )

            key = str(ref.extra.get("key", ref.external_id))
            response = await http.get(
                f"/rest/api/{self._api_version()}/issue/{key}",
                params={"fields": ",".join(self._requested_fields())},
            )
        issue = response.json()
        fields = issue.get("fields")
        if not isinstance(fields, dict):
            raise ConnectorError(f"Jira issue {key} returned no fields")

        summary = _as_text(fields.get("summary")).strip()
        lines = [f"Key: {key}", f"Summary: {summary}"]
        description = _as_text(fields.get("description")).strip()
        if description:
            lines.extend(["", "Description:", description])
        for field, label in (("status", "Status"), ("assignee", "Assignee")):
            value = fields.get(field)
            if isinstance(value, dict):
                display = value.get("name") or value.get("displayName")
                if isinstance(display, str) and display:
                    lines.append(f"{label}: {display}")
        labels = fields.get("labels")
        if isinstance(labels, list) and labels:
            lines.append("Labels: " + ", ".join(str(label) for label in labels))
        components = fields.get("components")
        if isinstance(components, list) and components:
            names = [
                component["name"]
                for component in components
                if isinstance(component, dict) and isinstance(component.get("name"), str)
            ]
            if names:
                lines.append("Components: " + ", ".join(names))
        handled_fields = {
            "assignee",
            "attachment",
            "comment",
            "components",
            "created",
            "description",
            "labels",
            "project",
            "status",
            "summary",
            "updated",
        }
        for field in self.settings.fields_to_include:
            if field in handled_fields:
                continue
            value = _field_text(fields.get(field))
            if value:
                label = field.removeprefix("customfield_").replace("_", " ").title()
                lines.append(f"{label}: {value}")
        if self.settings.include_comments:
            comment_data = fields.get("comment")
            comments = comment_data.get("comments", []) if isinstance(comment_data, dict) else []
            if isinstance(comments, list):
                for comment in comments:
                    if not isinstance(comment, dict):
                        continue
                    body = _as_text(comment.get("body")).strip()
                    if not body:
                        continue
                    author_data = comment.get("author")
                    author = (
                        author_data.get("displayName") or author_data.get("name") or "Unknown"
                        if isinstance(author_data, dict)
                        else "Unknown"
                    )
                    created = comment.get("created")
                    date = created if isinstance(created, str) else ""
                    lines.extend(["", f"Comment by {author} ({date}):", body])

        return FetchedItem(
            external_id=key,
            title=f"{key}: {summary}",
            text="\n".join(lines),
            mime_type="text/plain",
            url=self._issue_url(key),
            path=ref.path,
            updated_at=_updated_at(issue),
        )

    def new_cursor(self) -> dict[str, Any]:
        """Save the sync start time as the next updated-time boundary."""
        return {
            "updated_at": (self._sync_started_at or datetime.now(UTC))
            .isoformat()
            .replace("+00:00", "Z")
        }
