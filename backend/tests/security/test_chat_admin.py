"""Source management from the chat through the portal (pilot change 2026-12-23): an
administrator signed in through the portal (a widget session) may manage sources from
the chat; nobody else may, and the admin portal stays web-only."""

from __future__ import annotations

import uuid

import pytest

from lumen.api.deps import AdminOnly, require_admin, require_chat_admin
from lumen.api.source_import import Admin
from lumen.auth.sessions import SignedIn


def person(*, is_admin: bool, kind: str = "widget", anonymous: bool = False) -> SignedIn:
    return SignedIn(
        id=uuid.uuid4(),
        email="someone@example.com",
        display_name=None,
        is_admin=is_admin,
        session_id="hash",
        csrf_token="csrf",  # noqa: S106 (test value, not a password)
        kind=kind,
        anonymous=anonymous,
    )


async def test_an_admin_in_the_portal_or_the_web_app_may_manage_sources() -> None:
    for kind in ("web", "widget"):
        user = person(is_admin=True, kind=kind)
        assert await require_chat_admin(user) is user


@pytest.mark.parametrize(
    "user",
    [
        person(is_admin=False, kind="widget"),
        person(is_admin=False, kind="web"),
        person(is_admin=True, kind="widget", anonymous=True),
        person(is_admin=True, kind="other"),
    ],
)
async def test_everyone_else_is_refused(user: SignedIn) -> None:
    with pytest.raises(AdminOnly):
        await require_chat_admin(user)


async def test_the_admin_portal_still_refuses_widget_sessions() -> None:
    with pytest.raises(AdminOnly):
        await require_admin(person(is_admin=True, kind="widget"))


def test_the_chat_source_routes_use_the_chat_admin_check() -> None:
    assert Admin.__metadata__[0].dependency is require_chat_admin
