"""Security rules for the admin chat source-import workflow."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from lumen.api import source_import
from lumen.personal.datasets import Dataset
from lumen.source_import import (
    InvalidExclusion,
    apply_csv_exclusions,
    column_risk,
    validate_exclusions,
    visible_columns_for_audience,
)


def test_exclusions_are_validated_against_inspected_schema() -> None:
    plan = validate_exclusions(
        ["department", "salary"],
        ["Finance"],
        {
            "columns": ["salary"],
            "row_conditions": [{"column": "department", "operator": "eq", "value": "Contractors"}],
            "sections": ["Finance"],
        },
    )

    assert plan.columns == ("salary",)
    assert plan.sections == ("Finance",)
    assert plan.row_conditions[0].operator == "eq"


@pytest.mark.parametrize(
    "raw",
    [
        {"columns": ["email_address"]},
        {"row_conditions": [{"column": "department", "operator": "matches", "value": "HR"}]},
        {"sections": ["Hidden section"]},
    ],
)
def test_unknown_columns_sections_and_operators_fail_closed(raw: dict[str, object]) -> None:
    with pytest.raises(InvalidExclusion):
        validate_exclusions(["department"], ["Benefits"], raw)


def test_unknown_exclusion_column_suggests_inspected_column() -> None:
    with pytest.raises(InvalidExclusion, match="department"):
        validate_exclusions(["department"], [], {"columns": ["departmnt"]})


def test_csv_exclusions_remove_columns_and_rows_before_import() -> None:
    plan = validate_exclusions(
        ["name", "department", "salary"],
        [],
        {
            "columns": ["salary"],
            "row_conditions": [{"column": "department", "operator": "eq", "value": "Contractors"}],
            "sections": [],
        },
    )

    imported = apply_csv_exclusions(
        [
            {"name": "Ari", "department": "HR", "salary": "100"},
            {"name": "Bea", "department": "Contractors", "salary": "200"},
        ],
        plan,
    )

    assert imported == [{"name": "Ari", "department": "HR"}]


def test_password_columns_are_blocked_and_salary_columns_flagged() -> None:
    assert column_risk("password_hash") == "blocked"
    assert column_risk("employee_salary") == "review"
    assert column_risk("department") == "none"


def test_personal_columns_are_visible_only_to_selected_audiences() -> None:
    assert visible_columns_for_audience(
        {"role:hr", "user:123"},
        {"role:hr": ["department", "salary"], "everyone": ["name"]},
    ) == {"department", "salary"}


@pytest.mark.asyncio
async def test_personal_import_filters_rows_columns_and_audience_allowlists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    async def capture_import(
        conn: object,
        box: object,
        dataset: object,
        rows: list[dict[str, object]],
        key_column: str,
        *,
        complete: bool,
    ) -> SimpleNamespace:
        captured.update(
            dataset=dataset,
            rows=rows,
            key_column=key_column,
            complete=complete,
        )
        return SimpleNamespace(rows=len(rows), matched=1, unmatched=0, removed=0)

    class Connection:
        async def execute(self, *_: object) -> None:
            return None

    monkeypatch.setattr(source_import, "import_rows", capture_import)
    payload: dict[str, object] = {
        "filename": "people.csv",
        "columns": ["email", "id", "department", "name", "salary"],
        "sections": [],
        "exclusions": {
            "columns": ["salary"],
            "row_conditions": [{"column": "department", "operator": "eq", "value": "Contractors"}],
            "sections": [],
        },
        "dataset": {
            "name": "staff_data",
            "description": "Staff details",
            "owner_match_column": "email",
            "key_column": "id",
            "fields": [
                {
                    "name": "name",
                    "label": "Name",
                    "type": "text",
                    "description": "",
                    "sensitive": False,
                },
                {
                    "name": "salary",
                    "label": "Salary",
                    "type": "text",
                    "description": "",
                    "sensitive": True,
                },
            ],
        },
        "audience_columns": {
            "role:hr": ["name", "salary"],
            "role:finance": ["salary"],
        },
    }

    result = await source_import._import_personal(
        Connection(),
        object(),
        payload,
        b"email,id,department,name,salary\n"
        b"ari@example.test,1,HR,Ari,100\n"
        b"bea@example.test,2,Contractors,Bea,200\n",
    )

    assert result["rows"] == 1
    assert captured["rows"] == [
        {"email": "ari@example.test", "id": "1", "department": "HR", "name": "Ari"}
    ]
    assert captured["key_column"] == "id"
    assert captured["complete"] is True
    dataset = captured["dataset"]
    assert isinstance(dataset, Dataset)
    assert [field.name for field in dataset.fields] == ["name"]
    assert dataset.audience_columns == {"role:hr": ["name"]}
