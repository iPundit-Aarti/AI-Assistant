"""Plugin interfaces and the plain data classes they exchange (DESIGN §2.1).

Each swappable part is one small interface. An implementation subclasses it,
registers itself by name (see `registry.py`) and is chosen in the settings.
Every plugin is created with the loaded settings: `Plugin(settings)`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Literal

from lumen.config import Settings

BlockType = Literal["heading", "paragraph", "table", "list", "code"]


@dataclass(frozen=True)
class Block:
    """One piece of extracted text, in document order (DESIGN §8.3)."""

    type: BlockType
    text: str  # tables as Markdown
    level: int | None = None  # heading level, 1 = top
    page: int | None = None  # 1-based page number, if the format has pages


@dataclass(frozen=True)
class Chunk:
    """A piece of a document that is searched and shown as a source (DESIGN §5.2, §8.5)."""

    position: int  # order inside the document
    text: str  # chunk text only; title and heading are added when embedding
    token_count: int
    heading: str | None = None  # heading path, like "Travel policy > Hotels > Limits"
    page: int | None = None


def embedding_text(title: str, chunk: Chunk) -> str:
    """The text sent for embedding: title, heading path, then the chunk (DESIGN §8.5)."""
    return f"{title}\n{chunk.heading or ''}\n\n{chunk.text}"


@dataclass(frozen=True)
class Finding:
    """Where personal data was found. Positions only, never the value itself."""

    entity_type: str  # "PERSON", "PHONE_NUMBER", "EMP_ID", ...
    start: int  # character offsets in the screened text
    end: int
    score: float


@dataclass(frozen=True)
class Findings:
    """The result of screening one text for personal data (DESIGN §8.4)."""

    items: tuple[Finding, ...] = ()
    sensitive_combinations: tuple[str, ...] = ()  # like "PERSON + SALARY"

    def counts(self) -> dict[str, int]:
        """Number of findings per entity type."""
        return dict(Counter(f.entity_type for f in self.items))

    @property
    def sensitive(self) -> bool:
        """True if the text holds a sensitive combination (it is held for review)."""
        return bool(self.sensitive_combinations)


@dataclass(frozen=True)
class ReviewPreview:
    """A capped preview of held document text; encrypted before it is stored."""

    text: str
    truncated: bool


class Plugin:
    """Common constructor: every plugin gets the loaded settings."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings


class Extractor(Plugin, ABC):
    """Turns a file into blocks. Chosen by file type: the first that can handle it."""

    is_fallback: ClassVar[bool] = False  # fallbacks are tried after all others

    @abstractmethod
    def can_handle(self, mime: str) -> bool:
        """True if this extractor reads files of this MIME type."""

    @abstractmethod
    def extract(self, path: Path) -> list[Block]:
        """The file's text as blocks, in document order."""


class Chunker(Plugin, ABC):
    """Splits a document's blocks into chunks. Chosen by `ingest.chunker`."""

    @abstractmethod
    def split(self, blocks: list[Block], title: str) -> list[Chunk]:
        """The chunks of one document, numbered from 0."""


class Embedder(Plugin, ABC):
    """Turns texts into vectors. Chosen by `search.embedder`."""

    @property
    @abstractmethod
    def dimensions(self) -> int:
        """Length of every vector this embedder returns."""

    @abstractmethod
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """One vector per document text."""

    @abstractmethod
    def embed_query(self, text: str) -> list[float]:
        """The vector of a search question (may add the query instruction)."""


class Reranker(Plugin, ABC):
    """Scores passages against a question. Chosen by `search.reranker`."""

    reorders: ClassVar[bool] = True  # False for `none`: the search order is kept

    @abstractmethod
    def rerank(self, query: str, passages: list[str]) -> list[float]:
        """One relevance score 0-1 per passage, in the same order."""


class PiiScreener(Plugin, ABC):
    """Finds and redacts personal data. Chosen by `ingest.pii_screener`."""

    @abstractmethod
    def screen(self, text: str) -> Findings:
        """Where personal data is in the text."""

    @abstractmethod
    def redact(self, text: str, findings: Findings) -> str:
        """The text with each finding replaced by a label like `[PERSON]`."""
