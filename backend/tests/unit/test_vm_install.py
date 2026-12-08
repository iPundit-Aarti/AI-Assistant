"""Task 2.9: what the VM install needs from the code, and the installer files themselves.

The real Check (fresh Ubuntu 24.04 VM, reboot, upgrade) is done by a person on a VM;
these tests cover the parts that can be checked anywhere.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from lumen.db import migrate

ROOT = Path(__file__).resolve().parents[3]
VM = ROOT / "deploy" / "vm"
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import build_release  # noqa: E402

SHELL_FILES = ["install.sh", "lumen-upgrade", "lumen"]
needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="runs the installer with bash (Linux and macOS)",
)


# --- migrations ship inside the wheel ------------------------------------------------


def test_migrations_come_from_the_source_folder_in_a_checkout() -> None:
    assert migrate.migrations_folder() == ROOT / "backend" / "migrations"


def test_migrations_come_from_the_package_when_installed_from_a_wheel(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    packaged = tmp_path / "_migrations"
    packaged.mkdir()
    (packaged / "env.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(migrate, "SOURCE_MIGRATIONS", tmp_path / "not-there")
    monkeypatch.setattr(migrate, "PACKAGED_MIGRATIONS", packaged)
    assert migrate.migrations_folder() == packaged


def test_missing_migrations_say_so(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(migrate, "SOURCE_MIGRATIONS", tmp_path / "a")
    monkeypatch.setattr(migrate, "PACKAGED_MIGRATIONS", tmp_path / "b")
    with pytest.raises(FileNotFoundError, match="migrations"):
        migrate.migrations_folder()


# --- `lumen serve --no-worker` for the separate lumen-api service --------------------


@pytest.mark.parametrize(("flag", "expected"), [([], True), (["--no-worker"], False)])
def test_serve_can_leave_the_worker_to_its_own_service(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, flag: list[str], expected: bool
) -> None:
    import uvicorn

    import lumen.app
    import lumen.cli
    import lumen.plugins.registry

    seen: dict[str, Any] = {}

    def fake_create_app(settings: object, *, start_worker: bool = True) -> str:
        seen["start_worker"] = start_worker
        return "app"

    monkeypatch.setattr(lumen.cli, "_require_master_key", lambda settings: None)
    monkeypatch.setattr(lumen.plugins.registry, "load_plugins", lambda: None)
    monkeypatch.setattr(lumen.plugins.registry, "plugin_setting_problems", lambda s: [])
    monkeypatch.setattr(lumen.app, "create_app", fake_create_app)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: seen.update(app=app))
    config_file = tmp_path / "lumen.yaml"
    config_file.write_text("", encoding="utf-8")

    result = CliRunner().invoke(lumen.cli.app, ["--config", str(config_file), "serve", *flag])

    assert result.exit_code == 0, result.output
    assert seen == {"start_worker": expected, "app": "app"}


# --- scripts/build_release.py --------------------------------------------------------


def test_copy_migrations_leaves_out_compiled_files(tmp_path: Path) -> None:
    source = tmp_path / "migrations"
    (source / "versions" / "__pycache__").mkdir(parents=True)
    (source / "env.py").write_text("# env", encoding="utf-8")
    (source / "script.py.mako").write_text("# mako", encoding="utf-8")
    (source / "versions" / "0001_core.py").write_text("# 1", encoding="utf-8")
    (source / "versions" / "__pycache__" / "0001_core.cpython-312.pyc").write_bytes(b"x")
    target = tmp_path / "lumen" / "_migrations"
    target.mkdir(parents=True)
    (target / "stale.py").write_text("# old copy", encoding="utf-8")

    build_release.copy_migrations(source, target)

    files = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
    assert files == ["env.py", "script.py.mako", "versions/0001_core.py"]


def _wheel(path: Path, names: list[str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name in names:
            archive.writestr(name, "x")
    return path


def test_a_complete_wheel_has_no_problems(tmp_path: Path) -> None:
    wheel = _wheel(
        tmp_path / "lumen-0.1.0-py3-none-any.whl",
        [
            "lumen/cli.py",
            "lumen/web/index.html",
            "lumen/web/assets/app.js",
            "lumen/_migrations/env.py",
            "lumen/_migrations/script.py.mako",
            "lumen/_migrations/versions/0001_core_schema.py",
        ],
    )
    assert build_release.wheel_problems(wheel) == []


def test_a_wheel_without_web_app_or_migrations_is_refused(tmp_path: Path) -> None:
    wheel = _wheel(tmp_path / "lumen-0.1.0-py3-none-any.whl", ["lumen/cli.py"])
    problems = " ".join(build_release.wheel_problems(wheel))
    assert "lumen/web/index.html" in problems
    assert "lumen/_migrations/env.py" in problems
    assert "migration" in problems


# --- the installer files -------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [*SHELL_FILES, "lumen-api.service", "lumen-worker.service", "Caddyfile.template"],
)
def test_installer_files_use_unix_line_endings(name: str) -> None:
    assert b"\r\n" not in (VM / name).read_bytes()


@pytest.mark.parametrize("name", SHELL_FILES)
def test_shell_files_start_with_bash_and_stop_on_errors(name: str) -> None:
    text = (VM / name).read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text


def test_init_as_postgres_never_searches_etc_lumen() -> None:
    """Found on iep-ai: postgres may not look inside /etc/lumen (root:lumen 0750), and
    `lumen` searches there for a config before running init unless --config is given."""
    script = (VM / "install.sh").read_text(encoding="utf-8")
    assert '"$VENV/bin/lumen" --config "$start_config" init' in script


def test_api_unit_runs_the_web_server_without_the_worker() -> None:
    unit = (VM / "lumen-api.service").read_text(encoding="utf-8")
    assert "ExecStart=/opt/lumen/venv/bin/lumen serve --no-worker" in unit
    _assert_common_unit(unit)


def test_worker_unit_runs_only_the_worker() -> None:
    unit = (VM / "lumen-worker.service").read_text(encoding="utf-8")
    assert "ExecStart=/opt/lumen/venv/bin/lumen worker" in unit
    _assert_common_unit(unit)


def _assert_common_unit(unit: str) -> None:
    for line in [
        "User=lumen",
        "Environment=LUMEN_CONFIG=/etc/lumen/lumen.yaml",
        "Restart=on-failure",
        "After=network-online.target postgresql.service",
        "WantedBy=multi-user.target",
    ]:
        assert line in unit


def _run_installer(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 (our own script, fixed arguments)
        ["bash", str(VM / "install.sh"), *args],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@needs_bash
@pytest.mark.parametrize("name", SHELL_FILES)
def test_shell_files_have_valid_syntax(name: str) -> None:
    result = subprocess.run(  # noqa: S603
        ["bash", "-n", str(VM / name)],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@needs_bash
def test_installer_help() -> None:
    result = _run_installer("--help")
    assert result.returncode == 0
    for option in ["--wheel", "--domain", "--profile", "--bind", "--tls-cert", "--admin-email"]:
        assert option in result.stdout


@needs_bash
@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--domain", "lumen.company.local"], "--wheel"),
        (["--wheel", "x.whl"], "--domain"),
        (["--wheel", "x.whl", "--domain", "d", "--profile", "huge"], "--profile"),
        (["--wheel", "x.whl", "--domain", "d", "--tls-cert", "c.pem"], "--tls-key"),
        (["--bogus"], "--bogus"),
    ],
)
def test_installer_refuses_wrong_options(args: list[str], message: str) -> None:
    result = _run_installer(*args)
    assert result.returncode == 2
    assert message in result.stderr


@needs_bash
def test_caddyfile_with_caddys_internal_certificate_on_one_address() -> None:
    result = _run_installer(
        "--print-caddyfile", "--domain", "lumen.company.local", "--bind", "192.168.1.170"
    )
    assert result.returncode == 0, result.stderr
    text = result.stdout
    assert "lumen.company.local {" in text
    assert "bind 192.168.1.170" in text
    assert "tls internal" in text
    assert "encode zstd gzip" in text
    assert "reverse_proxy 127.0.0.1:8600" in text
    assert "{{" not in text


@needs_bash
def test_caddyfile_with_the_companys_certificate_on_every_address() -> None:
    result = _run_installer(
        "--print-caddyfile",
        "--domain",
        "lumen.company.local",
        "--tls-cert",
        "/root/lumen.crt",
        "--tls-key",
        "/root/lumen.key",
    )
    assert result.returncode == 0, result.stderr
    assert "tls /etc/caddy/lumen/cert.pem /etc/caddy/lumen/key.pem" in result.stdout
    assert "bind" not in result.stdout
    assert "{{" not in result.stdout


@needs_bash
def test_caddyfile_also_accepts_lumen_under_a_portal_path() -> None:
    """Pilot 2026-12-08: the company portal publishes Lumen under `/chatbot`. Caddy removes
    the path when the portal's proxy passes it on, and addresses without it still work."""
    result = _run_installer(
        "--print-caddyfile", "--domain", "chatbot.example.com", "--path-prefix", "/chatbot/"
    )
    assert result.returncode == 0, result.stderr
    assert "uri strip_prefix /chatbot\n" in result.stdout
    assert result.stdout.index("uri strip_prefix") < result.stdout.index("reverse_proxy")
    assert "{{" not in result.stdout

    without = _run_installer("--print-caddyfile", "--domain", "chatbot.example.com")
    assert "strip_prefix" not in without.stdout


@needs_bash
@pytest.mark.parametrize("prefix", ["chatbot", "/chat bot", "/a/../b;", "//x"])
def test_installer_refuses_a_wrong_path_prefix(prefix: str) -> None:
    result = _run_installer(
        "--print-caddyfile", "--domain", "chatbot.example.com", "--path-prefix", prefix
    )
    assert result.returncode == 2
    assert "--path-prefix must be a path like /chatbot" in result.stderr
