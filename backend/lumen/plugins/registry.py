"""Plugin registries: a name (used in settings) maps to a class (DESIGN §2.1).

Built-in plugins register with a decorator:

    @register_embedder("sentence_transformers")
    class SentenceTransformersEmbedder(Embedder): ...

Other packages add plugins with entry points, which `load_plugins()` reads at start-up:

    [project.entry-points."lumen.embedders"]
    my_embedder = "my_package.module:MyEmbedder"
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, cast

import structlog

from lumen.config import Settings
from lumen.connectors.base import Connector, ConnectorContext
from lumen.errors import LumenError
from lumen.plugins.types import (
    Block,
    Chunker,
    Embedder,
    Extractor,
    PiiScreener,
    Reranker,
)

# Modules that hold built-in plugins; importing one registers its plugins.
# Embedders (task 1.7) and rerankers (task 1.11) included.
BUILTIN_MODULES: tuple[str, ...] = (
    "lumen.plugins.extractors.docling",
    "lumen.plugins.extractors.plain",
    "lumen.plugins.chunkers.structured",
    "lumen.plugins.pii.presidio",
    "lumen.plugins.embedders.sentence_transformers",
    "lumen.plugins.embedders.ollama",
    "lumen.plugins.embedders.litellm",
    "lumen.plugins.embedders.fake",
    "lumen.plugins.rerankers.none",
    "lumen.plugins.rerankers.sentence_transformers",
    "lumen.plugins.rerankers.litellm",
    "lumen.connectors.upload",
    "lumen.connectors.file_server",
    "lumen.connectors.website",
    "lumen.connectors.sql_database",
    "lumen.connectors.confluence",
    "lumen.connectors.jira",
    "lumen.connectors.sharepoint",
    "lumen.connectors.search_link",
)

log = structlog.get_logger(__name__)


class PluginError(LumenError):
    """A plugin can't be registered or loaded."""

    code = "plugin_error"


class UnknownPluginError(PluginError):
    """The settings name a plugin that isn't registered."""

    code = "unknown_plugin"


class EmbeddingDimensionError(PluginError):
    """The embedding model's vectors don't have `search.embedding_dimensions` numbers."""

    code = "embedding_dimensions"


class ExtractionError(LumenError):
    """A file's text could not be extracted (the document gets status `failed`)."""

    code = "extraction_failed"


class Registry[P]:
    """Name -> class for one kind of plugin."""

    def __init__(self, kind: str, interface: type, entry_point_group: str) -> None:
        self.kind = kind  # "embedder"
        self.interface = interface
        self.entry_point_group = entry_point_group  # "lumen.embedders"
        self.classes: dict[str, type[P]] = {}

    def register[C: type](self, name: str) -> Callable[[C], C]:
        """Class decorator that registers the class under `name`."""

        def wrap(cls: C) -> C:
            self.add(name, cls)
            return cls

        return wrap

    def add(self, name: str, cls: object) -> None:
        """Register `cls` under `name`; fails for a wrong type or a name already taken."""
        if not (isinstance(cls, type) and issubclass(cls, self.interface)):
            raise PluginError(f"{self.kind} {name!r}: {cls!r} is not an {self.interface.__name__}")
        existing = self.classes.get(name)
        if existing is not None and existing is not cls:
            raise PluginError(
                f"{self.kind} {name!r} is already registered "
                f"({existing.__module__}.{existing.__qualname__})"
            )
        self.classes[name] = cast("type[P]", cls)  # checked by issubclass above

    def names(self) -> list[str]:
        """Registered names, sorted."""
        return sorted(self.classes)

    def get(self, name: str, setting: str = "") -> type[P]:
        """The class for `name`; fails with the available names if it isn't registered."""
        if name not in self.classes:
            where = f" in settings ({setting})" if setting else ""
            available = ", ".join(self.names()) or "none registered"
            raise UnknownPluginError(
                f"Unknown {self.kind} {name!r}{where}. Available: {available}."
            )
        return self.classes[name]

    def load_entry_points(self) -> None:
        """Register every plugin that installed packages declare in this registry's group."""
        for point in entry_points(group=self.entry_point_group):
            try:
                cls = point.load()
            except Exception as error:  # any import failure in someone else's package
                raise PluginError(
                    f"{self.kind} {point.name!r} ({point.value}) could not be loaded: "
                    f"{type(error).__name__}"
                ) from error
            try:
                self.add(point.name, cls)
            except PluginError as error:
                raise PluginError(f"entry point {point.name!r} ({point.value}): {error}") from None


EXTRACTORS: Registry[Extractor] = Registry("extractor", Extractor, "lumen.extractors")
CHUNKERS: Registry[Chunker] = Registry("chunker", Chunker, "lumen.chunkers")
EMBEDDERS: Registry[Embedder] = Registry("embedder", Embedder, "lumen.embedders")
RERANKERS: Registry[Reranker] = Registry("reranker", Reranker, "lumen.rerankers")
PII_SCREENERS: Registry[PiiScreener] = Registry("pii_screener", PiiScreener, "lumen.pii_screeners")
CONNECTORS: Registry[Connector] = Registry("connector", Connector, "lumen.connectors")
ALL_REGISTRIES: tuple[Registry[Any], ...] = (
    EXTRACTORS,
    CHUNKERS,
    EMBEDDERS,
    RERANKERS,
    PII_SCREENERS,
    CONNECTORS,
)

register_extractor = EXTRACTORS.register
register_chunker = CHUNKERS.register
register_embedder = EMBEDDERS.register
register_reranker = RERANKERS.register
register_pii_screener = PII_SCREENERS.register
register_connector = CONNECTORS.register


def load_plugins() -> None:
    """Import the built-in plugins and load entry-point plugins. Safe to call again."""
    for module in BUILTIN_MODULES:
        importlib.import_module(module)
    for registry in ALL_REGISTRIES:
        registry.load_entry_points()


def _chosen(settings: Settings) -> list[tuple[Registry[Any], str, str]]:
    """(registry, setting path, chosen name) for every plugin chosen by a setting."""
    return [
        (CHUNKERS, "ingest.chunker", settings.ingest.chunker),
        (EMBEDDERS, "search.embedder", settings.search.embedder),
        (RERANKERS, "search.reranker", settings.search.reranker),
        (PII_SCREENERS, "ingest.pii_screener", settings.ingest.pii_screener),
    ]


def plugin_setting_problems(settings: Settings) -> list[str]:
    """One message per setting that names an unregistered plugin (empty if all are fine)."""
    problems = []
    for registry, setting, name in _chosen(settings):
        try:
            registry.get(name, setting)
        except UnknownPluginError as error:
            problems.append(str(error))
    return problems


def check_plugin_settings(settings: Settings) -> None:
    """Start-up check: raise UnknownPluginError if any setting names an unknown plugin."""
    if problems := plugin_setting_problems(settings):
        raise UnknownPluginError(" ".join(problems))


def make_chunker(settings: Settings) -> Chunker:
    """The chunker chosen by `ingest.chunker`."""
    return CHUNKERS.get(settings.ingest.chunker, "ingest.chunker")(settings)


def make_embedder(settings: Settings) -> Embedder:
    """The embedder chosen by `search.embedder`."""
    return EMBEDDERS.get(settings.search.embedder, "search.embedder")(settings)


def start_embedder(settings: Settings) -> Embedder:
    """The embedder, checked at start-up: its vectors must have exactly
    `search.embedding_dimensions` numbers (the database column is fixed, DESIGN §5.2)."""
    load_plugins()
    embedder = make_embedder(settings)
    actual, expected = embedder.dimensions, settings.search.embedding_dimensions
    if actual != expected:
        search = settings.search
        raise EmbeddingDimensionError(
            f"The embedding model {search.embedding_model!r} ({search.embedder}) returns "
            f"{actual} numbers per text, but search.embedding_dimensions is {expected}. "
            f"Choose a model with {expected} dimensions, or a hosted model that accepts "
            f"dimensions={expected}."
        )
    return embedder


def make_reranker(settings: Settings) -> Reranker:
    """The reranker chosen by `search.reranker`."""
    return RERANKERS.get(settings.search.reranker, "search.reranker")(settings)


def make_pii_screener(settings: Settings) -> PiiScreener:
    """The personal-data screener chosen by `ingest.pii_screener`."""
    return PII_SCREENERS.get(settings.ingest.pii_screener, "ingest.pii_screener")(settings)


def extractor_for(mime: str, settings: Settings) -> Extractor:
    """The first extractor that handles `mime` (fallbacks last), in registration order."""
    ordered = sorted(EXTRACTORS.classes.values(), key=lambda cls: cls.is_fallback)
    for cls in ordered:
        extractor = cls(settings)
        if extractor.can_handle(mime):
            return extractor
    raise UnknownPluginError(
        f"No extractor handles {mime!r}. Registered: {', '.join(EXTRACTORS.names()) or 'none'}."
    )


def make_connector(
    type_: str, config: dict[str, Any], secrets: dict[str, Any], ctx: ConnectorContext
) -> Connector:
    """The connector for a source's `type`, with its settings and secrets checked."""
    cls = CONNECTORS.get(type_, "connectors.type")
    return cls(cls.Settings.model_validate(config), cls.Secrets.model_validate(secrets), ctx)


def describe_plugins() -> list[str]:
    """One line per kind of plugin with its registered names, for `lumen doctor`."""
    return [
        f"{registry.kind}s: {', '.join(registry.names()) or '(none)'}"
        for registry in ALL_REGISTRIES
    ]


def extract_with_fallback(path: Path, mime: str, settings: Settings) -> list[Block]:
    """Extract with the first extractor that handles `mime`; if it fails, try the next
    (fallbacks last). Raises ExtractionError naming every extractor that failed."""
    ordered = sorted(EXTRACTORS.classes.items(), key=lambda item: item[1].is_fallback)
    failures = []
    for name, cls in ordered:
        extractor = cls(settings)
        if not extractor.can_handle(mime):
            continue
        try:
            return extractor.extract(path)
        except Exception as error:  # any parser bug must not stop the fallback
            # Only the error type: messages can quote the file's content or name.
            log.warning("extractor_failed", extractor=name, error=type(error).__name__)
            reason = str(error) if isinstance(error, ExtractionError) else type(error).__name__
            failures.append(f"{name}: {reason}")
    if not failures:
        raise ExtractionError(f"No extractor handles {mime!r}.")
    raise ExtractionError("Every extractor failed. " + "; ".join(failures))
