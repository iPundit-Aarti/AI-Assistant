"""Recorded-response tests for the Jira content connector (task 3.5)."""

from __future__ import annotations

from typing import Any

import httpx
import respx
from pydantic import SecretStr

from lumen.config import Settings
from lumen.connectors.base import ConnectorContext, FetchedItem, ItemRef
from lumen.connectors.jira import JiraConnector
from lumen.plugins import registry
from lumen.plugins.registry import CONNECTORS

BASE = "https://jira.example.com"


def connector() -> JiraConnector:
    settings = JiraConnector.Settings(
        base_url=BASE,
        deployment="cloud",
        projects=["OPS", "FIN"],
        allow_private_network=True,
    )
    secrets = JiraConnector.Secrets(
        username="aarti@example.com",
        token=SecretStr("test-token"),  # noqa: S106
    )
    return JiraConnector(settings, secrets, ConnectorContext(Settings()))


def issue(
    key: str,
    project: str,
    *,
    summary: str | None = None,
    updated: str = "2026-12-01T10:00:00.000+0000",
) -> dict[str, Any]:
    return {
        "id": key,
        "key": key,
        "fields": {
            "project": {"key": project, "name": project},
            "summary": summary or f"Issue {key}",
            "description": f"Description for {key}",
            "status": {"name": "Open"},
            "assignee": {"displayName": "Alex User"},
            "labels": ["customer"],
            "components": [{"name": "Portal"}],
            "updated": updated,
            "comment": {"comments": []},
        },
    }


def test_jira_connector_is_registered() -> None:
    registry.load_plugins()
    assert "jira" in CONNECTORS.names()


@respx.mock
async def test_cloud_sync_paginates_twenty_issues_across_projects() -> None:
    jira = connector()

    first_page = [issue(f"OPS-{n}", "OPS") for n in range(1, 11)]
    second_page = [issue(f"FIN-{n}", "FIN") for n in range(1, 11)]

    route = respx.get(f"{BASE}/rest/api/3/search/jql").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "issues": first_page,
                    "nextPageToken": "next-page",
                    "isLast": False,
                },
            ),
            httpx.Response(
                200,
                json={
                    "issues": second_page,
                    "isLast": True,
                },
            ),
        ]
    )

    refs = [item async for item in jira.list_changes(None)]

    assert len(refs) == 20
    assert {ref.path for ref in refs} == {"project:OPS", "project:FIN"}
    assert route.call_count == 2
    assert "nextPageToken" not in route.calls[0].request.url.params
    assert route.calls[1].request.url.params["nextPageToken"] == "next-page"


@respx.mock
async def test_incremental_sync_queries_only_updated_issues() -> None:
    jira = connector()

    route = respx.get(f"{BASE}/rest/api/3/search/jql").mock(
        return_value=httpx.Response(
            200,
            json={
                "issues": [
                    issue(
                        "FIN-7",
                        "FIN",
                        updated="2026-12-03T08:30:00.000+0000",
                    )
                ],
                "isLast": True,
            },
        )
    )

    refs = [item async for item in jira.list_changes({"updated_at": "2026-12-03T08:00:00Z"})]

    assert [ref.external_id for ref in refs] == ["FIN-7"]

    jql = route.calls.last.request.url.params["jql"]

    assert 'project in ("OPS","FIN")' in jql
    assert 'updated >= "2026-12-03 08:00"' in jql


def test_jql_filter_drops_its_ordering_before_incremental_clause() -> None:
    settings = JiraConnector.Settings(
        base_url=BASE,
        deployment="cloud",
        jql_filter='project = "OPS" ORDER BY created DESC',
        allow_private_network=True,
    )

    jira = JiraConnector(
        settings,
        JiraConnector.Secrets(
            username="aarti@example.com",
            token=SecretStr("test-token"),
        ),  # noqa: S106
        ConnectorContext(Settings()),
    )

    assert jira._jql(None) == ('(project = "OPS") ORDER BY updated ASC, key ASC')


@respx.mock
async def test_issue_document_contains_comments_and_selected_fields() -> None:
    jira = connector()

    route = respx.get(f"{BASE}/rest/api/3/issue/OPS-4").mock(
        return_value=httpx.Response(
            200,
            json={
                **issue("OPS-4", "OPS", summary="Portal login"),
                "fields": {
                    **issue("OPS-4", "OPS")["fields"],
                    "summary": "Portal login",
                    "comment": {
                        "comments": [
                            {
                                "author": {"displayName": "Jamie Admin"},
                                "created": "2026-12-02T10:00:00.000+0000",
                                "body": {
                                    "type": "doc",
                                    "content": [
                                        {
                                            "type": "paragraph",
                                            "content": [
                                                {
                                                    "type": "text",
                                                    "text": "The login issue is fixed.",
                                                }
                                            ],
                                        }
                                    ],
                                },
                            }
                        ]
                    },
                },
            },
        )
    )

    fetched = await jira.fetch(
        ItemRef(
            "OPS-4",
            path="project:OPS",
            updated_at=None,
            extra={
                "key": "OPS-4",
                "project_key": "OPS",
            },
        )
    )

    assert isinstance(fetched, FetchedItem)
    assert fetched.title == "OPS-4: Portal login"
    assert fetched.text is not None
    assert "Description for OPS-4" in fetched.text
    assert "Comment by Jamie Admin (2026-12-02T10:00:00.000+0000):" in fetched.text
    assert "The login issue is fixed." in fetched.text
    assert fetched.path == "project:OPS"
    assert route.calls.last.request.url.params["fields"]


@respx.mock
async def test_custom_requested_fields_are_included_in_document_text() -> None:
    settings = JiraConnector.Settings(
        base_url=BASE,
        deployment="cloud",
        projects=["OPS"],
        fields_to_include=["priority"],
        allow_private_network=True,
    )

    jira = JiraConnector(
        settings,
        JiraConnector.Secrets(
            username="aarti@example.com",
            token=SecretStr("test-token"),
        ),  # noqa: S106
        ConnectorContext(Settings()),
    )

    response_issue = issue("OPS-6", "OPS")
    response_issue["fields"]["priority"] = {"name": "High"}

    respx.get(f"{BASE}/rest/api/3/issue/OPS-6").mock(
        return_value=httpx.Response(
            200,
            json=response_issue,
        )
    )

    fetched = await jira.fetch(
        ItemRef(
            "OPS-6",
            path="project:OPS",
            extra={"key": "OPS-6"},
        )
    )

    assert fetched.text is not None
    assert "Priority: High" in fetched.text


@respx.mock
async def test_datacenter_uses_v2_search_and_bearer_auth() -> None:
    settings = JiraConnector.Settings(
        base_url=BASE,
        deployment="datacenter",
        projects=["OPS"],
        allow_private_network=True,
    )

    jira = JiraConnector(
        settings,
        JiraConnector.Secrets(
            token=SecretStr("test-token"),
        ),  # noqa: S106
        ConnectorContext(Settings()),
    )

    route = respx.get(f"{BASE}/rest/api/2/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "issues": [issue("OPS-1", "OPS")],
                "startAt": 0,
                "total": 1,
            },
        )
    )

    refs = [item async for item in jira.list_changes(None)]

    assert [ref.external_id for ref in refs] == ["OPS-1"]

    # The Authorization header must use the configured secret.
    assert route.calls.last.request.headers["Authorization"] == "Bearer test-token"
