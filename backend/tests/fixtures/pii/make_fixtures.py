"""Write the personal-data screening fixtures (task 1.8). Everything here is FAKE.

Names are made up, ID numbers only have valid check digits so the recognizers
accept them, emails use the reserved `example.com` domain.

    cd backend
    uv run python tests/fixtures/pii/make_fixtures.py
"""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook

HERE = Path(__file__).parent

# Verhoeff tables (the Aadhaar check digit).
_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6], [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4], [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]  # fmt: skip
_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2], [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]  # fmt: skip
_INV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def fake_aadhaar(first_eleven: str) -> str:
    """Eleven digits plus a Verhoeff check digit, spaced like a printed Aadhaar."""
    check = 0
    for i, digit in enumerate(reversed(first_eleven)):
        check = _D[check][_P[(i + 1) % 8][int(digit)]]
    number = first_eleven + str(_INV[check])
    return f"{number[:4]} {number[4:8]} {number[8:]}"


def make_salaries(path: Path) -> None:
    """A salary sheet: names next to amounts."""
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Payroll 2026"
    sheet.append(["Employee", "Department", "Annual salary (INR)"])
    for row in [
        ["Priya Testperson", "Finance", "1,450,000"],
        ["Oliver Exampleton", "Engineering", "2,100,000"],
        ["Meera Sampleton", "Sales", "1,275,500"],
    ]:
        sheet.append(row)
    book.save(path)


NATIONAL_IDS = f"""Employee identity records (verification team)

Priya Testperson: Aadhaar {fake_aadhaar("23456789012")}, PAN ABCPT1234K.
Oliver Exampleton: National Insurance number JG 10 37 59 A, NHS number 943 476 5919.
"""

MEETING_NOTES = """Project sync, Monday

Attendees: Priya Testperson, Oliver Exampleton, Meera Sampleton.

Priya walked through the release plan. Oliver will update the test suite before
Thursday. Meera asked for a demo for the sales team next week.

Actions: Oliver to share the test report; Priya to book the demo room.
"""


def main() -> None:
    """Write every fixture next to this script."""
    make_salaries(HERE / "salaries.xlsx")
    (HERE / "national_ids.txt").write_text(NATIONAL_IDS, encoding="utf-8")
    (HERE / "meeting_notes.txt").write_text(MEETING_NOTES, encoding="utf-8")
    for path in sorted(HERE.glob("*.*")):
        if path.suffix != ".py":
            print(path.name)


if __name__ == "__main__":
    main()
