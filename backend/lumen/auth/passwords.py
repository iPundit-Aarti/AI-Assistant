"""Local account passwords: argon2id (DESIGN §19.1, §19.2). Security critical."""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LENGTH = 12

_hasher = PasswordHasher()  # argon2id with the library's current recommended cost
# Checked when the email is unknown, so a wrong email takes as long as a wrong password.
_DUMMY_HASH = _hasher.hash("not a real password: evens out sign-in timing")


def hash_password(password: str) -> str:
    """An argon2id hash (`$argon2id$...`) to store in `users.password_hash`."""
    return _hasher.hash(password)


def verify_password(stored: str | None, password: str) -> bool:
    """True if `password` matches the stored hash. Accounts without a local password
    (sign-in through the login provider) never match."""
    try:
        return _hasher.verify(stored or _DUMMY_HASH, password) and stored is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored: str) -> bool:
    """True if the hash was made with older settings and should be replaced at sign-in."""
    return _hasher.check_needs_rehash(stored)


def check_new_password(password: str) -> None:
    """Raise ValueError if a new password is too short."""
    if len(password) < MIN_LENGTH:
        raise ValueError(f"The password must have at least {MIN_LENGTH} characters.")
