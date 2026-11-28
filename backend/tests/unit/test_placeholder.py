"""Placeholder test: proves the package and its module folders import."""

import importlib

import pytest

MODULES = [
    "access",
    "api",
    "audit",
    "auth",
    "chat",
    "connectors",
    "crypto",
    "db",
    "handover",
    "ingest",
    "jobs",
    "llm",
    "memory",
    "pii",
    "plugins",
    "search",
    "tools",
    "_vendor",
]


@pytest.mark.parametrize("name", MODULES)
def test_module_imports(name: str) -> None:
    """Every module folder from DESIGN §4 is an importable package."""
    module = importlib.import_module(f"lumen.{name}")
    assert module.__name__ == f"lumen.{name}"
