"""Task 11.2 Check, DESIGN §19.1 "Stolen widget token": 5-minute tokens, single use,
origin check, roles never taken from tokens.

New in 11.2: widget sign-ins are rate limited (`security.widget_sign_ins_per_minute`), per
person for host tokens and per address for anonymous visitors. The token checks come from
task 7.2; their tests are run here too."""

# The fixtures are imported and used as arguments; the imported tests run here as well.
# ruff: noqa: F401, F811

from __future__ import annotations

import secrets
import time
import uuid
from pathlib import Path
from typing import Any

import jwt
import pytest

from lumen.app import create_app
from lumen.auth.limits import RateLimit
from lumen.auth.widgets import Widget, WidgetSignInRefused, read_host_token
from lumen.config import Settings

from ..integration.test_admin_api import env, sign_in
from ..integration.test_widget_session import (
    host_token,
    signed_out,
    start,
    test_check_expired_tokens_are_refused,
    test_check_groups_in_the_token_grant_nothing,
    test_check_reused_tokens_are_refused,
    test_check_wrong_origin_is_refused,
    test_check_wrong_signature_is_refused,
    test_tokens_must_be_short_lived,
    widget,
)

# Made fresh on every run, so no signing secret is kept in the code.
SECRET = secrets.token_urlsafe(32)


def unit_widget() -> Widget:
    return Widget(
        id=uuid.uuid4(),
        allowed_origins=("https://intranet.example.com",),
        allow_anonymous=False,
        auto_create_users=True,
        signing_secret_enc=b"",
    )


def token_for(widget: Widget, **claims: Any) -> str:
    payload = {
        "iss": str(widget.id),
        "sub": "user@example.com",
        "exp": int(time.time()) + 240,
        "jti": uuid.uuid4().hex,
        **claims,
    }
    return jwt.encode(payload, SECRET, algorithm="HS256")


# --- Token checks, without a database ----------------------------------------------------------


def test_roles_and_groups_in_a_host_token_are_never_read() -> None:
    widget = unit_widget()
    claims = read_host_token(token_for(widget, roles=["admin"], groups=["hr"]), widget, SECRET)
    assert claims.email == "user@example.com"
    assert not hasattr(claims, "roles") and not hasattr(claims, "groups")


def test_a_token_valid_for_more_than_5_minutes_is_refused() -> None:
    widget = unit_widget()
    with pytest.raises(WidgetSignInRefused):
        read_host_token(token_for(widget, exp=int(time.time()) + 3600), widget, SECRET)


def test_a_token_for_another_widget_is_refused() -> None:
    widget = unit_widget()
    with pytest.raises(WidgetSignInRefused):
        read_host_token(token_for(unit_widget()), widget, SECRET)


def test_a_token_signed_with_none_is_refused() -> None:
    widget = unit_widget()
    unsigned = jwt.encode(
        {"iss": str(widget.id), "sub": "a@example.com", "exp": int(time.time()) + 60, "jti": "x"},
        key=None,
        algorithm="none",
    )
    with pytest.raises(WidgetSignInRefused):
        read_host_token(unsigned, widget, SECRET)


# --- Sign-in rate limit (new) ------------------------------------------------------------------


def test_one_person_can_sign_in_only_so_often(env: dict[str, Any], widget: dict[str, Any]) -> None:
    client = env["client"]
    client.app.state.widget_sign_in_limits = [RateLimit(2, 60)]
    for _ in range(2):
        assert start(client, widget, host_token(widget)).status_code == 201
    refused = start(client, widget, host_token(widget))
    assert refused.status_code == 429
    assert refused.json()["code"] == "too_many_sign_ins"
    assert int(refused.headers["retry-after"]) > 0
    # Another employee behind the same bridge (same address) still signs in.
    other = start(client, widget, host_token(widget, sub="admin@example.com"))
    assert other.status_code == 201, other.text


def test_the_limit_is_counted_only_for_valid_tokens(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    client = env["client"]
    client.app.state.widget_sign_in_limits = [RateLimit(1, 60)]
    forged = host_token(widget, secret=secrets.token_urlsafe(32))
    bad = start(client, widget, forged)
    assert bad.status_code == 401  # refused for the token, not counted against the person
    assert start(client, widget, host_token(widget)).status_code == 201


def test_anonymous_visitors_are_limited_per_address(
    env: dict[str, Any], widget: dict[str, Any]
) -> None:
    client = env["client"]
    admin = sign_in(client, "admin@example.com")
    allowed = admin.patch(f"/api/admin/widgets/{widget['id']}", json={"allow_anonymous": True})
    assert allowed.status_code == 200, allowed.text
    signed_out(client)
    client.app.state.widget_sign_in_limits = [RateLimit(2, 60)]
    assert start(client, widget, None).status_code == 201
    assert start(client, widget, None).status_code == 201
    refused = start(client, widget, None)
    assert refused.status_code == 429
    assert refused.json()["code"] == "too_many_sign_ins"


def test_the_app_uses_the_sign_in_limit_from_the_settings(lumen_home: Path) -> None:
    app = create_app(Settings(), start_worker=False)
    assert [(lim.limit, lim.window_seconds) for lim in app.state.widget_sign_in_limits] == [
        (60, 60)
    ]
