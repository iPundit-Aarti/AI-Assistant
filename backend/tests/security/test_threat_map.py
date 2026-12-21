"""Task 11.2 Check: `backend/tests/security/` has a test for each row of DESIGN §19.1.

This is the map from each threat row to the file that tests it."""

from __future__ import annotations

import importlib
from pathlib import Path

HERE = Path(__file__).parent

THREATS = {
    "A user sees documents or records they shouldn't": "test_access_control.py",
    "Personal data hidden in normal documents": "test_personal_data.py",
    "Instructions hidden in documents or tool results": "test_injected_instructions.py",
    "Stolen widget token": "test_widget_tokens.py",
    "Leaked secrets": "test_secrets.py",
    "Harmful uploads": "test_uploads.py",
    "Server-side request forgery": "test_ssrf.py",
    "Admin misuse": "test_admin_misuse.py",
    "Session theft": "test_sessions.py",
    "Brute-force login": "test_brute_force.py",
}


def test_every_threat_row_has_a_test_file_with_tests() -> None:
    assert len(THREATS) == 10  # the rows of DESIGN §19.1
    for threat, name in THREATS.items():
        assert (HERE / name).is_file(), f"{threat}: {name} is missing"
        module = importlib.import_module(f"{__package__}.{name.removesuffix('.py')}")
        tests = [item for item in vars(module) if item.startswith("test_")]
        assert tests, f"{threat}: {name} has no tests"
