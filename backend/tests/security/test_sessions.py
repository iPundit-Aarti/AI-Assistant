"""Task 11.2 Check, DESIGN §19.1 "Session theft": `HttpOnly; Secure; SameSite=Lax` cookies,
8 h maximum, 30 min idle timeout, CSRF token on changes. Widget sessions are a separate
kind that never reaches the admin portal; `test_cors.py` covers which sites may call.

The controls come from tasks 2.1 and 7.2; their tests are run here too."""

# The fixtures are imported and used as arguments; the imported tests run here as well.
# ruff: noqa: F401, F811

from __future__ import annotations

import uuid

from lumen.auth.sessions import CSRF_HEADER, SignedIn, csrf_matches
from lumen.config import SecuritySettings

from ..integration.test_admin_api import env
from ..integration.test_auth import (
    client,
    dsn,
    test_a_suspended_users_session_stops_working,
    test_check_idle_sessions_expire,
    test_check_missing_csrf_header_is_refused,
    test_cookie_is_secure_when_lumen_runs_on_https,
    test_logout_ends_the_session,
    test_sessions_end_after_8_hours_even_when_used,
    test_signing_in_sets_a_safe_cookie_and_me_shows_the_user,
)
from ..integration.test_widget_session import (
    test_an_admins_widget_session_never_reaches_the_portal,
    test_widget_sessions_and_web_sessions_are_not_interchangeable,
    widget,
)
from ..unit.test_auth_units import (
    test_secure_cookies_except_plain_http_on_this_machine,
    test_tokens_are_long_random_and_stored_hashed,
)


def signed_in(csrf_token: str) -> SignedIn:
    return SignedIn(
        id=uuid.uuid4(),
        email="person@example.com",
        display_name=None,
        is_admin=False,
        session_id="hash",
        csrf_token=csrf_token,
    )


def test_the_csrf_header_must_be_this_sessions_token() -> None:
    person = signed_in("token-of-this-session")
    assert csrf_matches(person, "token-of-this-session")
    for header in (None, "", "token-of-another-session", "token-of-this-session "):
        assert not csrf_matches(person, header)
    assert CSRF_HEADER == "X-CSRF-Token"  # a header browsers never add by themselves


def test_session_lengths_default_to_the_design() -> None:
    fields = SecuritySettings.model_fields
    assert fields["session_hours"].default == 8
    assert fields["idle_minutes"].default == 30
