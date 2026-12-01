"""Secrets on this machine: the master key and the database password (task 0.6).

Kept in the OS key store (Windows Credential Manager, macOS Keychain, Linux Secret
Service) under the service name "lumen". Without a usable key store, they go into
files under `security.secrets_path`, readable only by this user, and
`security.key_provider` is set to "file". Other key providers (systemd credentials,
cloud key vaults) come with task 11.1. Security critical: never log secret values.
"""

from __future__ import annotations

import base64
import os
import secrets as random
import stat
from pathlib import Path

import keyring
from keyring.errors import KeyringError

from lumen.config import Settings

SERVICE = "lumen"
MASTER_KEY = "master-key"
DATABASE_PASSWORD = "database-password"  # noqa: S105 (a name, not a password)


def new_master_key() -> str:
    """32 random bytes, URL-safe base64 (44 characters)."""
    return base64.urlsafe_b64encode(random.token_bytes(32)).decode("ascii")


def keyring_works() -> bool:
    """True if the OS key store can be read on this machine."""
    try:
        keyring.get_password(SERVICE, MASTER_KEY)
    except KeyringError:
        return False
    return True


def _write_private_file(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    try:  # on Windows only the read-only flag can be changed; the user folder protects it
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def save_secret(name: str, value: str, secrets_path: Path, *, use_keyring: bool) -> str:
    """Store a secret; return where it went: "keyring" or "file"."""
    if use_keyring:
        try:
            keyring.set_password(SERVICE, name, value)
            return "keyring"
        except KeyringError:
            pass
    _write_private_file(secrets_path / name, value)
    return "file"


def read_secret(name: str, settings: Settings) -> str | None:
    """A secret from the key store chosen in the settings, or None if it isn't there."""
    return load_secret(name, settings.security.key_provider, settings.security.secrets_path)


def load_secret(name: str, provider: str, secrets_path: Path) -> str | None:
    """A secret from `provider` ("keyring" or "file"), or None if it isn't there."""
    if provider == "keyring":
        try:
            value = keyring.get_password(SERVICE, name)
        except KeyringError:
            value = None
        if value:
            return value
    if provider in ("keyring", "file"):
        path = secrets_path / name
        if path.is_file():
            return path.read_text(encoding="utf-8").strip() or None
    return None
