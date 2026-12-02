"""Sign-in pieces that need no database (task 2.1): passwords, tokens, the login limiter
and the cookie rule."""

from __future__ import annotations

import hashlib

from lumen.auth.limits import LoginLimiter
from lumen.auth.passwords import hash_password, verify_password
from lumen.auth.sessions import cookie_is_secure, hash_token, new_token
from lumen.config import Settings


def test_passwords_are_hashed_with_argon2id_and_verified() -> None:
    stored = hash_password("correct horse battery staple")
    assert stored.startswith("$argon2id$")
    assert verify_password(stored, "correct horse battery staple")
    assert not verify_password(stored, "Correct horse battery staple")
    assert not verify_password(None, "anything")  # accounts without a local password
    assert not verify_password("not a hash", "anything")


def test_tokens_are_long_random_and_stored_hashed() -> None:
    first, second = new_token(), new_token()
    assert first != second and len(first) >= 43  # 256 bits, URL-safe base64
    assert hash_token(first) == hashlib.sha256(first.encode()).hexdigest()


def test_secure_cookies_except_plain_http_on_this_machine() -> None:
    def secure(url: str) -> bool:
        return cookie_is_secure(Settings.model_validate({"server": {"public_url": url}}))

    assert not secure("http://127.0.0.1:8600")
    assert not secure("http://localhost:8600")
    assert secure("https://lumen.example.com")
    assert secure("http://lumen.example.com")  # plain http elsewhere: still Secure (§19.1)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_five_failures_a_minute_block_the_address_and_the_account() -> None:
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    for _ in range(4):
        limiter.failed("10.0.0.1", "a@example.com")
    assert limiter.blocked_for("10.0.0.1", "a@example.com") == 0
    limiter.failed("10.0.0.1", "a@example.com")
    assert limiter.blocked_for("10.0.0.1", "a@example.com") == 60
    assert limiter.blocked_for("10.0.0.9", "A@Example.com") == 60  # same account elsewhere
    assert limiter.blocked_for("10.0.0.1", "b@example.com") == 60  # same address
    assert limiter.blocked_for("10.0.0.9", "b@example.com") == 0
    clock.now += 30
    assert limiter.blocked_for("10.0.0.1", "a@example.com") == 30
    clock.now += 31
    assert limiter.blocked_for("10.0.0.1", "a@example.com") == 0  # a minute later: free


def test_a_successful_sign_in_clears_the_accounts_failures() -> None:
    limiter = LoginLimiter(clock=Clock())
    for _ in range(4):
        limiter.failed("10.0.0.1", "a@example.com")
    limiter.succeeded("a@example.com")
    limiter.failed("10.0.0.2", "a@example.com")
    assert limiter.blocked_for("10.0.0.2", "a@example.com") == 0
