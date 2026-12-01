"""Shared test set-up."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import keyring
import pytest
import structlog
from keyring.backend import KeyringBackend
from keyring.errors import NoKeyringError


@pytest.fixture(autouse=True)
def reset_logging() -> Iterator[None]:
    """Undo `configure_logging` after each test, so no test logs into another's buffer."""
    yield
    structlog.reset_defaults()


class MemoryKeyring(KeyringBackend):
    """An in-memory OS key store, so tests never touch the real one."""

    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


class BrokenKeyring(MemoryKeyring):
    """A machine without a usable key store (for example a headless Linux server)."""

    def get_password(self, service: str, username: str) -> str | None:
        raise NoKeyringError("no key store on this machine")

    def set_password(self, service: str, username: str, password: str) -> None:
        raise NoKeyringError("no key store on this machine")


@pytest.fixture(autouse=True)
def memory_keyring() -> Iterator[MemoryKeyring]:
    """Every test gets an empty in-memory key store."""
    previous = keyring.get_keyring()
    store = MemoryKeyring()
    keyring.set_keyring(store)
    yield store
    keyring.set_keyring(previous)


@pytest.fixture
def broken_keyring(memory_keyring: MemoryKeyring) -> BrokenKeyring:
    store = BrokenKeyring()
    keyring.set_keyring(store)
    return store


@pytest.fixture
def lumen_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake home folder with no ~/.lumen yet and no LUMEN_ variables."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for name in list(os.environ):
        if name.upper().startswith("LUMEN_"):
            monkeypatch.delenv(name)
    return home
