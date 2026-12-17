"""Task 11.2 Check, DESIGN §19.1 "Personal data hidden in normal documents": screening
(§8.4) with hold-for-review by default.

The screening comes from task 1.10 and the source policy from task 3.4; their tests are
run here too."""

# The fixtures are imported and used as arguments; the imported tests run here as well.
# ruff: noqa: F401, F811

from __future__ import annotations

from pathlib import Path

import pytest

from lumen.api.admin_sources import (
    ConfirmationRequired,
    SourceIn,
    SourceUpdate,
    _check_policy,
)

from ..integration.test_admin_api import admin, env, test_source_input_is_checked
from ..integration.test_process import setup, test_check_salary_sheet_is_held_with_no_chunks

MIGRATION = Path(__file__).parents[2] / "lumen" / "_migrations" / "versions" / "0001_core_schema.py"


def test_a_new_source_holds_personal_data_for_review_by_default() -> None:
    assert SourceIn(type="upload", name="HR folder").pii_policy == "review"
    # Sources made outside the portal (CLI, config) get the same default from the database.
    assert "pii_policy text NOT NULL DEFAULT 'review'" in MIGRATION.read_text(encoding="utf-8")


def test_changing_a_source_leaves_its_policy_alone_unless_asked() -> None:
    assert SourceUpdate(name="Renamed").pii_policy is None


def test_turning_screening_off_needs_confirmation() -> None:
    with pytest.raises(ConfirmationRequired):
        _check_policy("allow", False)
    _check_policy("allow", True)
    for policy in ("review", "redact", None):
        _check_policy(policy, False)  # the safer choices need no confirmation


def test_an_unknown_policy_is_refused() -> None:
    with pytest.raises(ValueError):
        SourceIn.model_validate({"type": "upload", "name": "HR folder", "pii_policy": "skip"})
