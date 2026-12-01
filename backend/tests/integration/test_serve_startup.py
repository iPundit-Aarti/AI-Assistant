"""The Check for task 0.6, end to end: `lumen init`, `lumen serve`, then /healthz answers
{"status": "ok"} within 15 s. Runs the real command in a separate process."""

from __future__ import annotations

import json
import os
import socket
import subprocess  # noqa: S404  (runs our own command with fixed arguments)
import sys
import time
import urllib.request
from pathlib import Path

import pytest

STARTUP_LIMIT_SECONDS = 15


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def lumen(*args: str, env: dict[str, str]) -> list[str]:
    return [sys.executable, "-m", "lumen.cli", *args]


@pytest.fixture
def clean_env(tmp_path: Path) -> dict[str, str]:
    """Environment of a clean machine: a new home, no LUMEN_ settings, file key store."""
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("LUMEN_")}
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring",
    )
    return env


def test_check_init_then_serve_answers_healthz_within_15_seconds(clean_env: dict[str, str]) -> None:
    init = subprocess.run(  # noqa: S603
        lumen("init", "--skip-models", env=clean_env),
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert init.returncode == 0, init.stdout + init.stderr

    port = free_port()
    env = {**clean_env, "LUMEN_SERVER__PORT": str(port)}
    started = time.monotonic()
    server = subprocess.Popen(  # noqa: S603
        lumen("serve", env=env), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    )
    try:
        body = None
        while time.monotonic() - started < STARTUP_LIMIT_SECONDS:
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/healthz", timeout=1
                ) as response:  # noqa: S310
                    body = json.loads(response.read())
                    break
            except OSError:
                time.sleep(0.25)
        elapsed = time.monotonic() - started
        assert body == {"status": "ok"}, f"no answer within {STARTUP_LIMIT_SECONDS} s"
        print(f"healthz answered after {elapsed:.1f} s")
    finally:
        server.terminate()
        server.wait(timeout=30)
