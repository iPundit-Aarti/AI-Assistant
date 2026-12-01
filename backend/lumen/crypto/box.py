"""Application encryption: AES-256-GCM with one data key per purpose (DESIGN §19.3).

Purposes: `secrets` (connector credentials and other `*_enc` columns), `messages`,
`personal` and `files` (uploaded originals). Each data key is 32 random bytes,
kept in the database (`settings`, key `crypto.data_keys`) wrapped by the master key
from the OS key store or key file (task 0.6). The purpose is bound into every
ciphertext, so data sealed for one purpose can't be opened as another.

All secrets go through this from now on (task 1.3). Key providers and rotation:
task 11.1. Security critical: never log keys or plaintext.
"""

from __future__ import annotations

import base64
import binascii
import json
import os

import asyncpg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from lumen.config import Settings
from lumen.crypto.secrets import MASTER_KEY, read_secret
from lumen.errors import LumenError

PURPOSES = ("secrets", "messages", "personal", "files")
MAGIC = b"LB1"  # format marker and version of sealed data
NONCE_BYTES = 12
KEY_BYTES = 32
SETTINGS_KEY = "crypto.data_keys"


class CryptoError(LumenError):
    """Data could not be encrypted or decrypted."""

    code = "crypto_error"


class MasterKeyMissing(CryptoError):
    """No usable master key on this machine: Lumen must not start."""

    code = "master_key_missing"


def master_key(settings: Settings) -> bytes:
    """The 32-byte master key from the configured key store, or MasterKeyMissing."""
    provider = settings.security.key_provider
    where = (
        "OS key store" if provider == "keyring" else f"key file in {settings.security.secrets_path}"
    )
    value = read_secret(MASTER_KEY, settings)
    if not value:
        raise MasterKeyMissing(
            f"No master key found ({where}). Run `lumen init` on this machine to create one, "
            "or restore the key from your backup."
        )
    try:
        key = base64.urlsafe_b64decode(value)
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != KEY_BYTES:
        raise MasterKeyMissing(
            f"The value in the {where} is not a valid master key. Restore it from your backup."
        )
    return key


def _seal(key: bytes, plaintext: bytes, associated: bytes) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, associated)


def _open(key: bytes, sealed: bytes, associated: bytes) -> bytes:
    if len(sealed) < NONCE_BYTES + 16:
        raise CryptoError("could not decrypt: the data is too short")
    try:
        return AESGCM(key).decrypt(sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], associated)
    except InvalidTag:
        raise CryptoError(
            "could not decrypt: the data was changed, belongs to another purpose, "
            "or was sealed with another key"
        ) from None


def wrap(master: bytes, purpose: str, data_key: bytes) -> str:
    """A data key encrypted with the master key (base64), bound to its purpose."""
    return base64.b64encode(_seal(master, data_key, f"lumen data key:{purpose}".encode())).decode()


def unwrap(master: bytes, purpose: str, wrapped: str) -> bytes:
    """The data key from `wrap`; CryptoError for another master key or purpose."""
    return _open(master, base64.b64decode(wrapped), f"lumen data key:{purpose}".encode())


class Box:
    """Encrypts and decrypts with the unwrapped data keys (held only in memory)."""

    def __init__(self, data_keys: dict[str, bytes]) -> None:
        self._keys = dict(data_keys)

    def _key(self, purpose: str) -> bytes:
        if purpose not in self._keys:
            raise CryptoError(f"unknown purpose {purpose!r}; use one of: {', '.join(PURPOSES)}")
        return self._keys[purpose]

    def encrypt(self, purpose: str, plaintext: bytes) -> bytes:
        """AES-256-GCM: MAGIC + nonce + ciphertext and tag, with the purpose bound in."""
        return MAGIC + _seal(self._key(purpose), plaintext, purpose.encode())

    def decrypt(self, purpose: str, sealed: bytes) -> bytes:
        """The plaintext; CryptoError if the data was changed or isn't for this purpose."""
        key = self._key(purpose)
        if not sealed.startswith(MAGIC):
            raise CryptoError("could not decrypt: this is not data sealed by Lumen")
        return _open(key, sealed[len(MAGIC) :], purpose.encode())


async def load_box(conn: asyncpg.Connection, settings: Settings) -> Box:
    """The Box for this install: data keys from the database, created on first use."""
    master = master_key(settings)
    async with conn.transaction():
        # One process creates missing keys at a time; the others wait, then read them.
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", SETTINGS_KEY)
        raw = await conn.fetchval("SELECT value FROM settings WHERE key = $1", SETTINGS_KEY)
        stored = json.loads(raw) if isinstance(raw, str) else (raw or {"version": 1, "keys": {}})
        missing = [purpose for purpose in PURPOSES if purpose not in stored["keys"]]
        if missing:
            for purpose in missing:
                stored["keys"][purpose] = wrap(master, purpose, os.urandom(KEY_BYTES))
            await conn.execute(
                """
                INSERT INTO settings (key, value) VALUES ($1, $2::jsonb)
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
                """,
                SETTINGS_KEY,
                json.dumps(stored),
            )
    return Box(
        {purpose: unwrap(master, purpose, wrapped) for purpose, wrapped in stored["keys"].items()}
    )
