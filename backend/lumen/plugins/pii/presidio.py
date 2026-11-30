"""Personal-data screening with Microsoft Presidio and spaCy (DESIGN §8.4). Security critical.

`screen(text)` finds personal data and decides whether the document is sensitive;
`redact(text, findings)` replaces each finding with a label like `[PERSON]`.
Findings keep only the type, character positions and score, never the values.

Detected: people's names (spaCy), email addresses, phone numbers, credit cards,
IBANs, national ID numbers of the countries in `ingest.pii_id_countries`, dates of
birth, salary amounts, medical words, home addresses, and the custom patterns in
`ingest.pii_custom_patterns`.

Sensitive = a person's name within `NEAR_CHARS` of a salary amount, ID number,
date of birth, bank details, medical word or a custom pattern marked
`sensitive_with_person`. Names alone are sensitive only with
`ingest.pii_names_only_is_sensitive`.
"""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from lumen.config import Settings
from lumen.errors import LumenError
from lumen.plugins.registry import register_pii_screener
from lumen.plugins.types import Finding, Findings, PiiScreener

if TYPE_CHECKING:
    from presidio_analyzer import AnalyzerEngine, RecognizerResult

MIN_SCORE = 0.4  # Presidio scores phone numbers at 0.4
MIN_ID_SCORE = 0.5  # weaker ID matches are noise (for example 10-letter words as PAN numbers)
NEAR_CHARS = 300  # how close a name must be to make a combination
BATCH_SIZE = 64  # lines or sentences per spaCy batch
_UNIT_BREAK = re.compile(r"\n+|(?<=[.!?])\s+(?=[A-Z0-9(\"'])")

# National ID recognizers per country (Presidio class names).
COUNTRY_RECOGNIZERS: dict[str, tuple[str, ...]] = {
    "IN": ("InAadhaarRecognizer", "InPanRecognizer", "InPassportRecognizer", "InVoterRecognizer"),
    "UK": ("UkNinoRecognizer", "UkPassportRecognizer", "NhsRecognizer"),
    "US": ("UsSsnRecognizer", "UsItinRecognizer", "UsPassportRecognizer"),
}
BANK_ENTITIES = {"IBAN_CODE", "CREDIT_CARD"}
LABELS = {
    "EMAIL_ADDRESS": "EMAIL",
    "PHONE_NUMBER": "PHONE",
    "IBAN_CODE": "IBAN",
    "MEDICAL_TERM": "MEDICAL",
}

_AMOUNT = (
    r"(?:(?:[$€£₹]|\b(?:USD|EUR|GBP|INR|Rs\.?)\s?)\d[\d,]*(?:\.\d+)?(?:\s?(?:k|lakhs?|LPA|million))?"
    r"|\b\d{1,2}(?:,\d{2})+,\d{3}\b"  # Indian grouping: 14,50,000
    r"|\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b)"  # 1,450,000
)
_SALARY_WORDS = (
    r"(?:salary|salaries|compensation|pay|wages?|ctc|bonus|remuneration|stipend|annual package)"
)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATE = (
    rf"(?:\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}}|\d{{4}}-\d{{2}}-\d{{2}}"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH},?\s+\d{{4}}|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})"
)
# (entity, pattern, score, group): the group's span is the finding.
BUILT_IN_PATTERNS: list[tuple[str, str, float, int]] = [
    ("SALARY", rf"(?i)\b{_SALARY_WORDS}\b[^\n]{{0,60}}?({_AMOUNT})", 0.8, 1),
    ("SALARY", rf"(?i)({_AMOUNT})[^\n]{{0,40}}?\b{_SALARY_WORDS}\b", 0.8, 1),
    (
        "DATE_OF_BIRTH",
        rf"(?i)\b(?:date of birth|d\.?o\.?b\.?|birth\s?date|born(?:\s+on)?)\b"
        rf"[\s:,-]{{0,5}}({_DATE})",
        0.85,
        1,
    ),
    (
        "MEDICAL_TERM",
        r"(?i)\b(?:diagnos(?:is|ed|es)|prescription|prescribed|medication|disability|disabled"
        r"|pregnan(?:t|cy)|illness|chronic|surgery|chemotherapy|therapy|HIV|cancer|diabet(?:es|ic)"
        r"|depression|anxiety disorder|epilepsy|asthma|medical condition|mental health condition"
        r"|sick note)\b",
        0.7,
        0,
    ),
    (
        "HOME_ADDRESS",
        r"\b\d{1,5}[A-Za-z]?,?\s+(?:[A-Z][a-z]+\s+){1,4}(?:Road|Rd|Street|St|Avenue|Ave|Lane|Ln"
        r"|Drive|Dr|Close|Way|Marg|Nagar|Colony|Crescent|Gardens|Place|Terrace)\b\.?",
        0.6,
        0,
    ),
]
# Table columns whose header names the data in every cell below it.
COLUMN_HEADERS = [
    ("SALARY", re.compile(rf"(?i)\b{_SALARY_WORDS}\b"), re.compile(r"\d[\d,.]*\d|\d")),
    ("DATE_OF_BIRTH", re.compile(r"(?i)\b(?:date of birth|d\.?o\.?b|birth\s?date)\b"),
     re.compile(_DATE, re.IGNORECASE)),
]  # fmt: skip
# Combination names for the built-in sensitive types.
COMBINATIONS = {"SALARY": "SALARY", "DATE_OF_BIRTH": "DATE_OF_BIRTH", "MEDICAL_TERM": "MEDICAL"}


class ScreeningSettingsError(LumenError, ValueError):
    """The personal-data settings are wrong (for example an unknown country)."""

    code = "pii_settings"


def _regex_recognizer(entity: str, pattern: str, score: float, group: int) -> Any:
    """A Presidio recognizer for one regular expression; the finding is `group`'s span."""
    from presidio_analyzer import EntityRecognizer, RecognizerResult  # noqa: PLC0415

    compiled = re.compile(pattern)

    class RegexRecognizer(EntityRecognizer):
        def load(self) -> None:
            pass

        def analyze(
            self, text: str, entities: list[str], nlp_artifacts: object = None
        ) -> list[RecognizerResult]:
            return [
                RecognizerResult(entity, m.start(group), m.end(group), score)
                for m in compiled.finditer(text)
                if m.group(group)
            ]

    return RegexRecognizer(supported_entities=[entity], name=f"lumen_{entity.lower()}")


@lru_cache(maxsize=1)
def _nlp_engine() -> Any:
    """spaCy en_core_web_lg, loaded once per process (about 1 GB)."""
    from presidio_analyzer.nlp_engine import NlpEngineProvider  # noqa: PLC0415

    logging.getLogger("presidio-analyzer").setLevel(logging.ERROR)
    configuration = {
        "nlp_engine_name": "spacy",
        "models": [{"lang_code": "en", "model_name": "en_core_web_lg"}],
    }
    return NlpEngineProvider(nlp_configuration=configuration).create_engine()


@lru_cache(maxsize=4)
def _analyzer(
    countries: tuple[str, ...], custom: tuple[tuple[str, str, float], ...]
) -> tuple[AnalyzerEngine, frozenset[str], frozenset[str]]:
    """Presidio set up for English: (analyzer, all entity types, ID entity types)."""
    import presidio_analyzer.predefined_recognizers as predefined  # noqa: PLC0415
    from presidio_analyzer import AnalyzerEngine, RecognizerRegistry  # noqa: PLC0415

    registry = RecognizerRegistry(supported_languages=["en"])
    for name in ("SpacyRecognizer", "EmailRecognizer", "PhoneRecognizer",
                 "CreditCardRecognizer", "IbanRecognizer"):  # fmt: skip
        registry.add_recognizer(getattr(predefined, name)())
    id_entities: set[str] = set()
    for country in countries:
        for name in COUNTRY_RECOGNIZERS[country]:
            recognizer = getattr(predefined, name)()
            registry.add_recognizer(recognizer)
            id_entities.update(recognizer.supported_entities)
    for entity, pattern, score, group in BUILT_IN_PATTERNS:
        registry.add_recognizer(_regex_recognizer(entity, pattern, score, group))
    for entity, pattern, score in custom:
        registry.add_recognizer(_regex_recognizer(entity, pattern, score, 0))
    entities = {
        "PERSON", "EMAIL_ADDRESS", "PHONE_NUMBER", *BANK_ENTITIES, *id_entities,
        *(p[0] for p in BUILT_IN_PATTERNS), *(c[0] for c in custom),
    }  # fmt: skip
    analyzer = AnalyzerEngine(
        registry=registry, nlp_engine=_nlp_engine(), supported_languages=["en"]
    )
    return analyzer, frozenset(entities), frozenset(id_entities)


def units(text: str) -> list[tuple[int, str]]:
    """(offset, text) of each line or sentence. spaCy sees one at a time, so a name can't
    be glued to the sentence before it (it read "PAN ABCPT1234K. Oliver X" as a company)."""
    found, start = [], 0
    for match in _UNIT_BREAK.finditer(text):
        if text[start : match.start()].strip():
            found.append((start, text[start : match.start()]))
        start = match.end()
    if text[start:].strip():
        found.append((start, text[start:]))
    return found


def repeated_names(text: str, people: list[Finding]) -> list[Finding]:
    """Other places where an already found name appears again (spaCy can miss some)."""
    extra = []
    for name in {text[f.start : f.end] for f in people}:
        if len(name) < 3 or not name[0].isupper():
            continue
        for match in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", text):
            extra.append(Finding("PERSON", match.start(), match.end(), 0.6))
    return extra


def table_column_findings(text: str) -> list[Finding]:
    """Cells under a "Salary" or "Date of birth" header in Markdown tables."""
    findings: list[Finding] = []
    offset = 0
    columns: dict[int, tuple[str, re.Pattern[str]]] = {}
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("|"):
            columns = {}
        elif index + 1 < len(lines) and re.match(r"^\|?\s*:?-{3,}", lines[index + 1].strip()):
            cells = stripped.strip("|").split("|")
            columns = {
                n: (entity, value)
                for n, cell in enumerate(cells)
                for entity, header, value in COLUMN_HEADERS
                if header.search(cell)
            }
        elif columns and not re.match(r"^\|?\s*:?-{3,}", stripped):
            position = line.index("|") + 1
            for n, cell in enumerate(stripped.strip("|").split("|")):
                if n in columns and (match := columns[n][1].search(cell)):
                    start = offset + position + match.start()
                    findings.append(Finding(columns[n][0], start, start + len(match.group()), 0.8))
                position += len(cell) + 1
        offset += len(line)
    return findings


def _without_overlaps(findings: list[Finding]) -> list[Finding]:
    """Where findings overlap, keep the one with the higher score (then the longer one)."""
    kept: list[Finding] = []
    for finding in sorted(findings, key=lambda f: (-f.score, -(f.end - f.start), f.start)):
        if all(finding.end <= k.start or finding.start >= k.end for k in kept):
            kept.append(finding)
    return sorted(kept, key=lambda f: (f.start, f.end))


def _near(a: Finding, b: Finding) -> bool:
    return max(a.start, b.start) - min(a.end, b.end) <= NEAR_CHARS


@register_pii_screener("presidio")
class PresidioScreener(PiiScreener):
    """English personal-data screening (DESIGN §8.4)."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        ingest = settings.ingest
        unknown = [c for c in ingest.pii_id_countries if c not in COUNTRY_RECOGNIZERS]
        if unknown:
            raise ScreeningSettingsError(
                f"ingest.pii_id_countries: unknown {', '.join(unknown)}; "
                f"supported: {', '.join(COUNTRY_RECOGNIZERS)}"
            )
        self.countries = tuple(dict.fromkeys(ingest.pii_id_countries))
        self.custom = tuple((p.name, p.regex, p.score) for p in ingest.pii_custom_patterns)
        self.custom_sensitive = {
            p.name for p in ingest.pii_custom_patterns if p.sensitive_with_person
        }

    def screen(self, text: str) -> Findings:
        """Where personal data is, and which sensitive combinations the text holds."""
        from presidio_analyzer import BatchAnalyzerEngine  # noqa: PLC0415

        analyzer, entities, id_entities = _analyzer(self.countries, self.custom)
        pieces = units(text)
        results = BatchAnalyzerEngine(analyzer).analyze_iterator(
            texts=[piece for _, piece in pieces],
            language="en",
            batch_size=BATCH_SIZE,
            entities=sorted(entities),
            score_threshold=MIN_SCORE,
        )
        found: list[Finding] = []
        for (offset, _), piece_results in zip(pieces, results, strict=True):
            for result in piece_results:
                minimum = MIN_ID_SCORE if result.entity_type in id_entities else MIN_SCORE
                if result.score >= minimum:
                    found.append(
                        Finding(result.entity_type, offset + result.start, offset + result.end,
                                round(float(result.score), 3))
                    )  # fmt: skip
        found += table_column_findings(text)
        found += repeated_names(text, [f for f in found if f.entity_type == "PERSON"])
        items = _without_overlaps(found)
        return Findings(
            items=tuple(items), sensitive_combinations=self._combinations(items, id_entities)
        )

    def _combinations(self, items: list[Finding], id_entities: frozenset[str]) -> tuple[str, ...]:
        people = [f for f in items if f.entity_type == "PERSON"]
        combinations: set[str] = set()
        if people and self.settings.ingest.pii_names_only_is_sensitive:
            combinations.add("PERSON")
        for finding in items:
            kind = finding.entity_type
            if kind in id_entities:
                name = "ID_NUMBER"
            elif kind in BANK_ENTITIES:
                name = "BANK"
            elif kind in COMBINATIONS:
                name = COMBINATIONS[kind]
            elif kind in self.custom_sensitive:
                name = kind
            else:
                continue
            if any(_near(finding, person) for person in people):
                combinations.add(f"PERSON + {name}")
        return tuple(sorted(combinations))

    def redact(self, text: str, findings: Findings) -> str:
        """The text with every finding replaced by its label, like `[PERSON]`."""
        parts: list[str] = []
        position = covered_until = 0
        for finding in sorted(findings.items, key=lambda f: (f.start, -f.end)):
            if finding.start >= covered_until:
                parts.append(text[position : finding.start])
                parts.append(f"[{LABELS.get(finding.entity_type, finding.entity_type)}]")
                covered_until = finding.end
            else:  # overlaps the previous one: widen it
                covered_until = max(covered_until, finding.end)
            position = covered_until
        parts.append(text[position:])
        return "".join(parts)
