"""The `lumen` command (task 0.5 Check: `lumen --help` lists the commands)."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from lumen.cli import app

COMMANDS = [
    "init",
    "serve",
    "worker",
    "migrate",
    "doctor",
    "ingest",
    "sources",
    "documents",
    "search",
    "keys",
    "backup",
    "restore",
    "create-admin",
]

runner = CliRunner()


def test_help_lists_every_command() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in COMMANDS:
        assert command in result.output


def test_commands_are_placeholders_for_now(tmp_path: Path) -> None:
    config_file = tmp_path / "lumen.yaml"
    config_file.write_text("", encoding="utf-8")
    result = runner.invoke(app, ["--config", str(config_file), "search"])
    assert result.exit_code == 1
    assert "not built yet" in result.output


def test_bad_config_shows_field_but_not_value(tmp_path: Path) -> None:
    config_file = tmp_path / "lumen.yaml"
    config_file.write_text("server:\n  port: sk-secret-value\n", encoding="utf-8")
    result = runner.invoke(app, ["--config", str(config_file), "serve"])
    assert result.exit_code == 2
    assert "server.port" in result.output
    assert "sk-secret-value" not in result.output


def test_missing_config_file(tmp_path: Path) -> None:
    result = runner.invoke(app, ["--config", str(tmp_path / "nope.yaml"), "serve"])
    assert result.exit_code == 2
    assert "not found" in result.output
