"""Task 11.2 Check, DESIGN §19.1 "Brute-force login": at most 5 tries a minute per address
and per account; argon2id password hashing.

The controls come from task 2.1; their tests are run here too."""

# The fixtures are imported and used as arguments; the imported tests run here as well.
# ruff: noqa: F401, F811

from __future__ import annotations

from lumen.auth.limits import MAX_FAILURES, WINDOW_SECONDS, LoginLimiter
from lumen.auth.passwords import hash_password, verify_password

from ..integration.test_auth import (
    client,
    dsn,
    test_check_lock_out_after_5_tries_a_minute,
    test_check_wrong_password_is_refused_without_saying_which_part,
    test_lock_out_is_per_account_too,
)
from ..unit.test_auth_units import (
    Clock,
    test_a_successful_sign_in_clears_the_accounts_failures,
    test_five_failures_a_minute_block_the_address_and_the_account,
    test_passwords_are_hashed_with_argon2id_and_verified,
)


def test_the_limits_are_the_designs() -> None:
    assert (MAX_FAILURES, WINDOW_SECONDS) == (5, 60.0)


def test_spreading_tries_over_many_addresses_still_locks_the_account() -> None:
    limiter = LoginLimiter(clock=Clock())
    for n in range(MAX_FAILURES):
        limiter.failed(f"10.0.0.{n}", "target@example.com")
    assert limiter.blocked_for("10.0.0.99", "target@example.com") > 0
    assert limiter.blocked_for("10.0.0.99", "TARGET@example.com ") > 0  # same account


def test_spreading_tries_over_many_accounts_still_locks_the_address() -> None:
    limiter = LoginLimiter(clock=Clock())
    for n in range(MAX_FAILURES):
        limiter.failed("10.0.0.1", f"person{n}@example.com")
    assert limiter.blocked_for("10.0.0.1", "someone.new@example.com") > 0
    assert limiter.blocked_for("10.0.0.2", "someone.new@example.com") == 0


def test_slow_tries_are_never_blocked() -> None:
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    for _ in range(3 * MAX_FAILURES):
        limiter.failed("10.0.0.1", "slow@example.com")
        assert limiter.blocked_for("10.0.0.1", "slow@example.com") == 0
        clock.now += WINDOW_SECONDS / (MAX_FAILURES - 1)


def test_the_same_password_never_gives_the_same_hash() -> None:
    first, second = hash_password("correct horse battery"), hash_password("correct horse battery")
    assert first != second  # salted: a stolen table can't be matched against a list
    assert first.startswith("$argon2id$") and second.startswith("$argon2id$")
    assert verify_password(first, "correct horse battery")
    assert verify_password(second, "correct horse battery")
