"""Reading personal dataset files (task 4.5, DESIGN §5.3): CSV and XLSX rows, and errors
that name columns and rows, never values."""

from __future__ import annotations

import io
import uuid
from datetime import date

import pytest
from openpyxl import Workbook

from lumen.personal.datasets import (
    Dataset,
    DatasetError,
    Field,
    UnsupportedDatasetFile,
    _keys,
    check_columns,
    owner_hash,
    read_table,
)

DATASET = Dataset(
    id=uuid.uuid4(),
    name="leave",
    description="Leave balances.",
    connector_id=None,
    owner_match_column="email",
    key_column="id",
    fields=(Field("days", "Days", "number", "Days left"),),
    admin_roles=(),
)


def test_csv_with_excel_bom_semicolons_and_blank_cells() -> None:
    rows = read_table("leave.csv", "﻿id;email;days\n1; a@x.com ;12\n2;b@x.com;\n".encode())
    assert rows == [
        {"id": "1", "email": "a@x.com", "days": "12"},
        {"id": "2", "email": "b@x.com", "days": None},
    ]


def test_xlsx_first_sheet_with_numbers_and_dates() -> None:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["id", "email", "days", "since"])
    sheet.append([1, "a@x.com", 12.5, date(2026, 1, 31)])
    sheet.append([None, None, None, None])  # blank lines are skipped
    out = io.BytesIO()
    book.save(out)
    (row,) = read_table("leave.XLSX", out.getvalue())
    assert row == {"id": 1, "email": "a@x.com", "days": 12.5, "since": "2026-01-31T00:00:00"}


def test_unreadable_files() -> None:
    with pytest.raises(UnsupportedDatasetFile):
        read_table("leave.pdf", b"%PDF")
    with pytest.raises(DatasetError, match="empty"):
        read_table("leave.csv", b"  ")
    with pytest.raises(DatasetError, match="no rows"):
        read_table("leave.csv", b"id,email,days\n")
    with pytest.raises(DatasetError, match="XLSX"):
        read_table("leave.xlsx", b"not a workbook")
    with pytest.raises(DatasetError, match="UTF-8"):
        read_table("leave.csv", "id,name\n1,Jos\xe9\n".encode("latin-1"))


def test_errors_name_columns_and_rows_never_values() -> None:
    rows = [{"id": "S-SECRET-1", "email": "a@x.com", "days": "1"}]
    with pytest.raises(DatasetError, match="no column named days, extra") as missing:
        check_columns(
            Dataset(
                **{
                    **DATASET.__dict__,
                    "fields": (*DATASET.fields, Field("extra", "E", "text", "E")),
                }
            ),
            "id",
            [{"id": "1", "email": "a@x.com"}],
        )
    assert "a@x.com" not in str(missing.value)
    with pytest.raises(DatasetError, match="Rows 1 and 2") as duplicate:
        _keys([*rows, *rows], "id")
    assert "SECRET" not in str(duplicate.value)
    with pytest.raises(DatasetError, match="Row 2 has no value"):
        _keys([rows[0], {"id": "  "}], "id")


def test_owner_hash_ignores_case_and_spaces_and_hides_the_email() -> None:
    assert owner_hash(" Asha@Example.com ") == owner_hash("asha@example.com")
    assert "asha" not in owner_hash("asha@example.com")
    assert len(owner_hash("asha@example.com")) == 64
