"""Checking the answer (task 5.2, DESIGN §10.5): citation clean-up and confidence.

Confidence (0-1) = 0.5 × top source score + 0.3 × share of sentences with a citation
+ 0.2 × (1 if the model didn't say it lacks information). The top source score is the
best rerank score; with reranking off (the default, ADR 0001 D2) it is the best RRF score
divided by the highest possible one (rank 1 in both searches), decided 2026-12-04.
Answers that needed no search get 1.
"""

from __future__ import annotations

import re

from lumen.chat.prompt import Source
from lumen.search.hybrid import RRF_K

LOW_CONFIDENCE = 0.35  # below this: "This answer may be incomplete" and the handover trigger
BEST_RRF = 2 / (RRF_K + 1)

_CITATION = re.compile(r"\s*\[(\d+)\]")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
_HAS_CITATION = re.compile(r"\[\d+\]")
_LACKS_INFORMATION = [
    re.compile(pattern)
    for pattern in (
        r"\b(?:i|we)\s+(?:do not|don't|cannot|can't|could not|couldn't|did not|didn't"
        r"|am unable to|was unable to|am not able to)\s+(?:have|find|see|locate)\b",
        r"\b(?:sources?|documents?|context|information provided)\s+(?:do not|don't|does not"
        r"|doesn't|did not|didn't)\s+(?:contain|include|mention|cover|say|have)\b",
        r"\bno (?:relevant |specific )?information\b",
        r"\b(?:isn't|is not|aren't|are not|wasn't|was not)\s+(?:mentioned|covered|included)\b",
    )
]


def clean_citations(text: str, valid: set[int]) -> tuple[str, list[int]]:
    """Remove citation numbers that match no source; return the text and the numbers
    cited, in order of first use."""
    used: list[int] = []

    def keep(match: re.Match[str]) -> str:
        number = int(match.group(1))
        if number not in valid:
            return ""
        if number not in used:
            used.append(number)
        return match.group(0)

    return _CITATION.sub(keep, text), used


def says_it_lacks_information(text: str) -> bool:
    """True if the answer says the sources don't have what was asked."""
    normal = text.replace("’", "'").lower()
    return any(pattern.search(normal) for pattern in _LACKS_INFORMATION)


def _sentences(text: str) -> list[str]:
    return [part for part in _SENTENCE_END.split(text.strip()) if part.strip()]


def top_source_score(sources: list[Source]) -> float:
    """The best rerank score, or the best RRF score scaled to 0-1; 0 without sources."""
    if not sources:
        return 0.0
    reranked = [s.rerank_score for s in sources if s.rerank_score is not None]
    if reranked:
        return max(0.0, min(1.0, max(reranked)))
    return min(1.0, max(s.rrf_score for s in sources) / BEST_RRF)


def confidence(text: str, sources: list[Source], *, searched: bool) -> float:
    """How likely the answer is complete and supported (§10.5)."""
    if not searched:
        return 1.0
    sentences = _sentences(text)
    cited = sum(1 for sentence in sentences if _HAS_CITATION.search(sentence))
    share = cited / len(sentences) if sentences else 0.0
    answered = 0.0 if says_it_lacks_information(text) else 1.0
    return 0.5 * top_source_score(sources) + 0.3 * share + 0.2 * answered
