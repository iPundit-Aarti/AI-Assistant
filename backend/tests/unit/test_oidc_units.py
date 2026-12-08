"""Small parts of OIDC sign-in (task 4.1): reading the group claim, the page to return to,
and the settings rules."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from lumen.auth.oidc import OidcSettingsIn, groups_from_claims, safe_next


def test_groups_come_from_a_list_or_a_single_value() -> None:
    assert groups_from_claims({"groups": ["eng", "all-staff"]}, "groups") == ["all-staff", "eng"]
    assert groups_from_claims({"groups": "eng"}, "groups") == ["eng"]
    assert groups_from_claims({}, "groups") == []
    assert groups_from_claims({"groups": None}, "groups") == []


def test_odd_group_values_are_skipped() -> None:
    claims = {"groups": ["eng", "", "  ", 42, {"x": 1}, "eng", "x" * 300, " ops "]}
    assert groups_from_claims(claims, "groups") == ["eng", "ops"]


def test_a_nested_claim_name_follows_dots() -> None:
    claims = {"realm_access": {"roles": ["eng"]}}
    assert groups_from_claims(claims, "realm_access.roles") == ["eng"]
    assert groups_from_claims({"realm_access": "x"}, "realm_access.roles") == []


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("/portal/sources?x=1", "/portal/sources?x=1"),
        ("", "/portal"),
        (None, "/portal"),
        ("https://evil.test/", "/portal"),
        ("//evil.test", "/portal"),
        ("/\\evil.test", "/portal"),
        ("portal", "/portal"),
        ("/" + "a" * 3000, "/portal"),
    ],
)
def test_only_paths_inside_lumen_are_followed(target: str | None, expected: str) -> None:
    assert safe_next(target) == expected


def base(**changes: object) -> dict[str, object]:
    return {
        "enabled": True,
        "issuer": "https://login.example.com/tenant/v2.0/",
        "client_id": "abc",
        "group_claim": "groups",
        **changes,
    }


def test_settings_need_https_except_on_this_machine() -> None:
    assert OidcSettingsIn.model_validate(base()).issuer == "https://login.example.com/tenant/v2.0"
    assert OidcSettingsIn.model_validate(base(issuer="http://127.0.0.1:9000")).issuer
    assert OidcSettingsIn.model_validate(base(issuer="http://localhost:9000")).issuer
    with pytest.raises(ValidationError):
        OidcSettingsIn.model_validate(base(issuer="http://login.example.com"))
    with pytest.raises(ValidationError):
        OidcSettingsIn.model_validate(base(issuer="ftp://login.example.com"))


def test_turning_on_needs_an_issuer_and_a_client_id() -> None:
    with pytest.raises(ValidationError):
        OidcSettingsIn.model_validate(base(issuer=""))
    with pytest.raises(ValidationError):
        OidcSettingsIn.model_validate(base(client_id=""))
    off = OidcSettingsIn.model_validate(base(enabled=False, issuer="", client_id=""))
    assert off.enabled is False


def test_sign_in_redirects_and_the_flow_cookie_keep_the_base_path() -> None:
    """Lumen under the company portal's `/chatbot` (pilot, 2026-12-08)."""
    from lumen.api.auth_oidc import _flow_cookie_path, _to_login
    from lumen.config import Settings

    prefixed = Settings.model_validate({"server": {"public_url": "https://portal.example/chatbot"}})
    assert prefixed.server.base_path == "/chatbot"
    assert _flow_cookie_path(prefixed) == "/chatbot/api/auth/oidc"
    assert _to_login(prefixed, "oidc_denied").headers["location"] == (
        "/chatbot/login?error=oidc_denied"
    )
    root = Settings.model_validate({"server": {"public_url": "https://lumen.example/"}})
    assert root.server.base_path == ""
    assert _flow_cookie_path(root) == "/api/auth/oidc"
    assert _to_login(root, "oidc_denied").headers["location"] == "/login?error=oidc_denied"
