"""AES-256-GCM encryption with per-purpose data keys (task 1.3 Check, DESIGN §19.3)."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lumen.cli import app
from lumen.config import Settings
from lumen.crypto import box
from lumen.crypto.box import Box, CryptoError, MasterKeyMissing
from lumen.ingest.process import seal_review_preview
from lumen.plugins.types import ReviewPreview

KEYS = {purpose: os.urandom(32) for purpose in box.PURPOSES}


# --- The Check: round trip, tampering --------------------------------------------------------


@pytest.mark.parametrize("purpose", box.PURPOSES)
def test_check_encrypt_then_decrypt_round_trip(purpose: str) -> None:
    sealed = Box(KEYS).encrypt(purpose, b"Confluence API token")
    assert b"Confluence API token" not in sealed
    assert Box(KEYS).decrypt(purpose, sealed) == b"Confluence API token"


def test_check_tampered_ciphertext_is_an_error() -> None:
    sealed = bytearray(Box(KEYS).encrypt("secrets", b"password"))
    sealed[-1] ^= 0x01  # change one bit
    with pytest.raises(CryptoError, match="could not decrypt"):
        Box(KEYS).decrypt("secrets", bytes(sealed))


def test_data_for_one_purpose_cannot_be_read_as_another() -> None:
    sealed = Box(KEYS).encrypt("files", b"original")
    with pytest.raises(CryptoError):
        Box(KEYS).decrypt("secrets", sealed)


def test_same_text_encrypts_differently_each_time() -> None:
    first, second = Box(KEYS).encrypt("secrets", b"x"), Box(KEYS).encrypt("secrets", b"x")
    assert first != second  # a fresh random nonce every time


def test_held_review_preview_is_encrypted_as_text_and_truncation_metadata() -> None:
    encryption = Box(KEYS)
    preview = ReviewPreview("Name,Salary\nAlice,85000", truncated=True)
    sealed = seal_review_preview(encryption, preview)

    assert sealed is not None
    assert b"Alice" not in sealed
    assert json.loads(encryption.decrypt("files", sealed)) == {
        "text": preview.text,
        "truncated": True,
    }


def test_unknown_purpose_and_bad_data_are_refused() -> None:
    with pytest.raises(CryptoError, match="purpose"):
        Box(KEYS).encrypt("anything", b"x")
    with pytest.raises(CryptoError):
        Box(KEYS).decrypt("secrets", b"not lumen data")


def test_data_keys_are_wrapped_by_the_master_key() -> None:
    master = os.urandom(32)
    wrapped = box.wrap(master, "secrets", KEYS["secrets"])
    assert KEYS["secrets"] not in base64.b64decode(wrapped)
    assert box.unwrap(master, "secrets", wrapped) == KEYS["secrets"]
    with pytest.raises(CryptoError):
        box.unwrap(os.urandom(32), "secrets", wrapped)  # another master key
    with pytest.raises(CryptoError):
        box.unwrap(master, "files", wrapped)  # wrapped for another purpose


# --- The Check: missing master key -> refuse to start ----------------------------------------


def test_master_key_is_read_from_the_key_store(memory_keyring) -> None:  # type: ignore[no-untyped-def]
    key = base64.urlsafe_b64encode(os.urandom(32)).decode()
    memory_keyring.set_password("lumen", "master-key", key)
    assert box.master_key(Settings()) == base64.urlsafe_b64decode(key)


def test_missing_master_key_has_a_clear_message(lumen_home: Path) -> None:
    with pytest.raises(MasterKeyMissing) as error:
        box.master_key(Settings())
    assert "lumen init" in str(error.value)


def test_a_damaged_master_key_is_refused(memory_keyring) -> None:  # type: ignore[no-untyped-def]
    memory_keyring.set_password("lumen", "master-key", "too-short")
    with pytest.raises(MasterKeyMissing, match="not a valid master key"):
        box.master_key(Settings())


@pytest.mark.parametrize("command", ["serve", "worker"])
def test_check_app_refuses_to_start_without_a_master_key(lumen_home: Path, command: str) -> None:
    config = lumen_home / "lumen.yaml"
    config.write_text("server:\n  port: 1\n", encoding="utf-8")
    result = CliRunner().invoke(app, ["--config", str(config), command])
    assert result.exit_code == 2
    assert "master key" in result.output and "lumen init" in result.output
