"""Personal-data screening with Presidio (task 1.8 Check, DESIGN §8.4).

All fixture data is fake (tests/fixtures/pii/make_fixtures.py). These tests load
spaCy's en_core_web_lg (about 1 GB of memory), so they are marked `models`.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from lumen.config import IngestSettings, Settings
from lumen.plugins import registry
from lumen.plugins.extractors.plain import PlainExtractor
from lumen.plugins.pii.presidio import PresidioScreener
from lumen.plugins.types import Finding, Findings

pytestmark = pytest.mark.models

PII = Path(__file__).parent.parent / "fixtures" / "pii"
NAMES = ["Priya Testperson", "Oliver Exampleton", "Meera Sampleton"]


def settings(**ingest: object) -> Settings:
    return Settings.model_validate({"ingest": ingest})


@pytest.fixture(scope="module")
def screener() -> PresidioScreener:
    return PresidioScreener(Settings())


def text_of(name: str) -> str:
    """A fixture's text as the pipeline sees it: extracted blocks joined by blank lines."""
    blocks = PlainExtractor(Settings()).extract(PII / name)
    return "\n\n".join(block.text for block in blocks)


# --- The Check -----------------------------------------------------------------------------


def test_check_salary_sheet_with_names_is_sensitive(screener: PresidioScreener) -> None:
    findings = screener.screen(text_of("salaries.xlsx"))
    assert findings.sensitive
    assert "PERSON + SALARY" in findings.sensitive_combinations
    assert findings.counts()["SALARY"] == 3


def test_check_national_id_numbers_are_sensitive(screener: PresidioScreener) -> None:
    findings = screener.screen(text_of("national_ids.txt"))
    assert findings.sensitive
    assert "PERSON + ID_NUMBER" in findings.sensitive_combinations
    counts = findings.counts()
    assert counts["IN_AADHAAR"] == 1
    assert counts["IN_PAN"] == 1
    assert counts["UK_NINO"] == 1
    assert counts["UK_NHS"] == 1


def test_check_meeting_notes_with_names_only_are_not_sensitive(screener: PresidioScreener) -> None:
    findings = screener.screen(text_of("meeting_notes.txt"))
    assert findings.counts().get("PERSON", 0) >= 3
    assert not findings.sensitive


def test_names_only_can_be_made_sensitive() -> None:
    strict = PresidioScreener(settings(pii_names_only_is_sensitive=True))
    findings = strict.screen(text_of("meeting_notes.txt"))
    assert findings.sensitive_combinations == ("PERSON",)


def test_check_redact_replaces_names(screener: PresidioScreener) -> None:
    for name in ("salaries.xlsx", "national_ids.txt", "meeting_notes.txt"):
        text = text_of(name)
        redacted = screener.redact(text, screener.screen(text))
        assert "[PERSON]" in redacted
        for person in NAMES:
            assert person not in redacted
            assert person.split()[1] not in redacted  # surnames alone too


# --- Findings never hold the values ---------------------------------------------------------


def test_findings_hold_positions_not_values(screener: PresidioScreener) -> None:
    text = text_of("national_ids.txt")
    findings = screener.screen(text)
    assert {f.name for f in dataclasses.fields(Finding)} == {"entity_type", "start", "end", "score"}
    stored = json.dumps(dataclasses.asdict(findings))
    for secret in [*NAMES, "2345 6789 0124", "ABCPT1234K", "JG 10 37 59 A"]:
        assert secret not in stored
    for finding in findings.items:
        assert 0 <= finding.start < finding.end <= len(text)


# --- Other detectors and combinations -------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "combination"),
    [
        ("Priya Testperson was born on 14 March 1990.", "PERSON + DATE_OF_BIRTH"),
        ("Oliver Exampleton, date of birth: 02/11/1985.", "PERSON + DATE_OF_BIRTH"),
        ("Pay Meera Sampleton to IBAN GB82 WEST 1234 5698 7654 32.", "PERSON + BANK"),
        ("Priya Testperson was diagnosed with diabetes last year.", "PERSON + MEDICAL"),
        ("Oliver Exampleton's compensation is now EUR 85,000 a year.", "PERSON + SALARY"),
    ],
)
def test_sensitive_combinations(screener: PresidioScreener, text: str, combination: str) -> None:
    assert combination in screener.screen(text).sensitive_combinations


def test_sensitive_item_far_from_any_name_is_not_a_combination(
    screener: PresidioScreener,
) -> None:
    text = (
        "Priya Testperson wrote this guide.\n\n"
        + "General advice. " * 60
        + ("\n\nStandard salary bands start at INR 600,000.")
    )
    findings = screener.screen(text)
    assert findings.counts().get("SALARY") == 1
    assert not findings.sensitive


def test_email_phone_and_labels(screener: PresidioScreener) -> None:
    text = "Contact Meera Sampleton at meera.sampleton@example.com or +44 20 7946 0958."
    findings = screener.screen(text)
    assert {"PERSON", "EMAIL_ADDRESS", "PHONE_NUMBER"} <= set(findings.counts())
    redacted = screener.redact(text, findings)
    assert redacted == "Contact [PERSON] at [EMAIL] or [PHONE]."


def test_id_countries_come_from_settings() -> None:
    text = "Account holder Oliver Exampleton, SSN 536-90-4399."  # fake but well-formed
    india_uk = PresidioScreener(Settings()).screen(text)
    assert "US_SSN" not in india_uk.counts()
    with_us = PresidioScreener(settings(pii_id_countries=["IN", "UK", "US"])).screen(text)
    assert with_us.counts().get("US_SSN") == 1
    assert "PERSON + ID_NUMBER" in with_us.sensitive_combinations


def test_unknown_country_fails_clearly() -> None:
    with pytest.raises(ValueError, match="XX.*IN, UK, US"):
        PresidioScreener(settings(pii_id_countries=["XX"]))


def test_custom_pattern_from_settings() -> None:
    custom = PresidioScreener(
        settings(pii_custom_patterns=[{"name": "EMP_ID", "regex": r"\bEMP-\d{6}\b"}])
    )
    text = "Employee Priya Testperson has badge EMP-204518."
    findings = custom.screen(text)
    assert findings.counts().get("EMP_ID") == 1
    assert "PERSON + EMP_ID" in findings.sensitive_combinations
    assert custom.redact(text, findings) == "Employee [PERSON] has badge [EMP_ID]."


def test_bad_custom_pattern_is_a_settings_error() -> None:
    with pytest.raises(ValidationError):
        IngestSettings.model_validate({"pii_custom_patterns": [{"name": "X", "regex": "(("}]})
    with pytest.raises(ValidationError):
        IngestSettings.model_validate({"pii_custom_patterns": [{"name": "lower", "regex": "x"}]})


def test_redact_handles_overlaps_and_empty_findings(screener: PresidioScreener) -> None:
    text = "abcdefghij"
    overlapping = Findings(
        items=(Finding("PERSON", 0, 6, 0.9), Finding("EMAIL_ADDRESS", 3, 8, 0.8))
    )
    assert screener.redact(text, overlapping) == "[PERSON]ij"
    assert screener.redact(text, Findings()) == text


def test_long_text_keeps_correct_positions(screener: PresidioScreener) -> None:
    text = ("Filler line without data.\n" * 2000) + "Reach Priya Testperson at priya@example.com."
    findings = screener.screen(text)
    emails = [f for f in findings.items if f.entity_type == "EMAIL_ADDRESS"]
    assert [text[f.start : f.end] for f in emails] == ["priya@example.com"]


def test_a_name_found_once_is_found_everywhere(screener: PresidioScreener) -> None:
    text = "Priya Testperson joined in May.\n\nApproved by Priya Testperson: yes."
    findings = screener.screen(text)
    found = [text[f.start : f.end] for f in findings.items if f.entity_type == "PERSON"]
    assert found.count("Priya Testperson") == 2


def test_name_after_an_id_on_the_same_line_is_found(screener: PresidioScreener) -> None:
    text = "PAN ABCPT1234K. Oliver Exampleton: National Insurance number JG 10 37 59 A."
    assert "Oliver Exampleton" not in screener.redact(text, screener.screen(text))


def test_registered_and_chosen_by_settings() -> None:
    registry.load_plugins()
    assert isinstance(registry.make_pii_screener(Settings()), PresidioScreener)
