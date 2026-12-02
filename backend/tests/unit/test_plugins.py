"""Plugin registry (task 1.4 Check, DESIGN §2.1)."""

from __future__ import annotations

import importlib
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lumen.cli import app
from lumen.config import Settings, load_settings
from lumen.plugins import registry
from lumen.plugins.registry import (
    EMBEDDERS,
    EXTRACTORS,
    PluginError,
    UnknownPluginError,
    extractor_for,
    load_plugins,
    make_embedder,
    plugin_setting_problems,
    register_embedder,
    register_extractor,
)
from lumen.plugins.types import Block, Embedder, Extractor, Finding, Findings

DUMMY_PLUGIN = '''
from lumen.plugins.types import Embedder


class DummyEmbedder(Embedder):
    """Test plugin: a 3-number vector from the text length."""

    @property
    def dimensions(self) -> int:
        return 3

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(t)), 0.0, 0.0] for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return [float(len(text)), 1.0, 0.0]


class NotAPlugin:
    pass
'''


@pytest.fixture(autouse=True)
def clean_registries(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Each test starts from the current registries and leaves them unchanged."""
    for name in list(os.environ):
        if name.upper().startswith("LUMEN_"):
            monkeypatch.delenv(name)
    saved = {r.kind: dict(r.classes) for r in registry.ALL_REGISTRIES}
    yield
    for r in registry.ALL_REGISTRIES:
        r.classes.clear()
        r.classes.update(saved[r.kind])


def install_test_package(root: Path, entry_points: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make a tiny installed package with entry points, the way pip/uv would."""
    (root / "dummy_lumen_plugin.py").write_text(DUMMY_PLUGIN, encoding="utf-8")
    dist = root / "dummy_lumen_plugin-0.1.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: dummy-lumen-plugin\nVersion: 0.1\n", encoding="utf-8"
    )
    (dist / "entry_points.txt").write_text(entry_points, encoding="utf-8")
    monkeypatch.syspath_prepend(str(root))
    importlib.invalidate_caches()


# --- The Check -----------------------------------------------------------------------------


def test_check_entry_point_embedder_selected_by_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dummy embedder from a test entry point is chosen by name in the settings."""
    install_test_package(
        tmp_path, "[lumen.embedders]\ndummy = dummy_lumen_plugin:DummyEmbedder\n", monkeypatch
    )
    load_plugins()
    config_file = tmp_path / "lumen.yaml"
    config_file.write_text("search:\n  embedder: dummy\n", encoding="utf-8")

    embedder = make_embedder(load_settings(config_file))

    assert type(embedder).__name__ == "DummyEmbedder"
    assert embedder.dimensions == 3
    assert embedder.embed_documents(["abcd"]) == [[4.0, 0.0, 0.0]]
    assert embedder.embed_query("ab") == [2.0, 1.0, 0.0]


def test_check_unknown_name_lists_available_names() -> None:
    """An unknown name in settings gives a clear error that lists what is available."""

    @register_embedder("fake_a")
    class A(FakeEmbedder): ...

    @register_embedder("fake_b")
    class B(FakeEmbedder): ...

    settings = Settings.model_validate({"search": {"embedder": "nope"}})
    with pytest.raises(UnknownPluginError) as error:
        make_embedder(settings)
    message = str(error.value)
    assert "search.embedder" in message
    assert "'nope'" in message
    assert "fake_a, fake_b" in message


# --- Registry details -----------------------------------------------------------------------


class FakeEmbedder(Embedder):
    @property
    def dimensions(self) -> int:
        return 1

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0] for _ in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0]


def test_decorator_registers_and_settings_reach_the_plugin() -> None:
    @register_embedder("test_embedder")
    class Fake(FakeEmbedder): ...

    settings = Settings.model_validate({"search": {"embedder": "test_embedder"}})
    embedder = make_embedder(settings)
    assert isinstance(embedder, Fake)
    assert embedder.settings is settings
    assert EMBEDDERS.get("test_embedder") is Fake


def test_same_name_for_another_class_fails() -> None:
    @register_embedder("test_embedder")
    class First(FakeEmbedder): ...

    with pytest.raises(PluginError, match="already registered"):

        @register_embedder("test_embedder")
        class Second(FakeEmbedder): ...


def test_registering_the_same_class_twice_is_fine() -> None:
    class Fake(FakeEmbedder): ...

    register_embedder("test_embedder")(Fake)
    register_embedder("test_embedder")(Fake)
    assert EMBEDDERS.get("test_embedder") is Fake


def test_wrong_interface_fails() -> None:
    with pytest.raises(PluginError, match="not an Embedder"):
        register_embedder("bad")(int)  # type: ignore[type-var]


def test_entry_point_that_is_not_a_plugin_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_test_package(
        tmp_path, "[lumen.embedders]\nbad = dummy_lumen_plugin:NotAPlugin\n", monkeypatch
    )
    with pytest.raises(PluginError, match="bad.*dummy_lumen_plugin:NotAPlugin"):
        load_plugins()


def test_entry_point_that_cannot_load_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_test_package(tmp_path, "[lumen.embedders]\nbroken = no_such_module:X\n", monkeypatch)
    with pytest.raises(PluginError, match="broken.*could not be loaded"):
        load_plugins()


def test_load_plugins_twice_is_fine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_test_package(
        tmp_path, "[lumen.embedders]\ndummy = dummy_lumen_plugin:DummyEmbedder\n", monkeypatch
    )
    load_plugins()
    load_plugins()
    assert "dummy" in EMBEDDERS.names()


class FakeExtractor(Extractor):
    def extract(self, path: Path) -> list[Block]:
        return [Block(type="paragraph", text=type(self).__name__)]


def test_extractor_for_takes_first_match_and_fallback_last() -> None:
    EXTRACTORS.classes.clear()  # only the two below (restored after the test)

    @register_extractor("plain_fake")
    class Plain(FakeExtractor):
        is_fallback = True

        def can_handle(self, mime: str) -> bool:
            return True

    @register_extractor("pdf_fake")
    class Pdf(FakeExtractor):
        def can_handle(self, mime: str) -> bool:
            return mime == "application/pdf"

    settings = Settings()
    assert isinstance(extractor_for("application/pdf", settings), Pdf)
    assert isinstance(extractor_for("text/plain", settings), Plain)


def test_extractor_for_with_no_match_fails() -> None:
    EXTRACTORS.classes.clear()
    with pytest.raises(UnknownPluginError, match="image/x-unknown"):
        extractor_for("image/x-unknown", Settings())


def test_setting_problems_name_each_unregistered_plugin() -> None:
    @register_embedder("test_embedder")
    class Fake(FakeEmbedder): ...

    settings = Settings.model_validate(
        {"search": {"embedder": "test_embedder", "reranker": "missing_reranker"}}
    )
    problems = plugin_setting_problems(settings)
    assert not any("search.embedder" in p for p in problems)
    assert any("search.reranker" in p and "'missing_reranker'" in p for p in problems)


def test_findings_hold_positions_not_values() -> None:
    findings = Findings(
        items=(
            Finding("PERSON", 0, 4, 0.9),
            Finding("PHONE_NUMBER", 10, 22, 0.8),
            Finding("PERSON", 30, 35, 0.7),
        ),
        sensitive_combinations=("PERSON + SALARY",),
    )
    assert findings.counts() == {"PERSON": 2, "PHONE_NUMBER": 1}
    assert findings.sensitive
    assert not Findings().sensitive


# --- lumen doctor ---------------------------------------------------------------------------


def test_doctor_lists_registered_plugins(tmp_path: Path) -> None:
    @register_embedder("test_embedder")
    class Fake(FakeEmbedder): ...

    config_file = tmp_path / "lumen.yaml"
    config_file.write_text(
        "search:\n  embedder: test_embedder\n  reranker: no_such_reranker\n", encoding="utf-8"
    )
    result = CliRunner().invoke(app, ["--config", str(config_file), "doctor"])
    assert "test_embedder" in result.output
    # A setting naming an unregistered plugin is named (independent of which built-in
    # plugins earlier tests left registered).
    assert "Unknown reranker 'no_such_reranker' in settings (search.reranker)" in result.output
    assert result.exit_code == 1
