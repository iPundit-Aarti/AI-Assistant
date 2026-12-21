"""Task 11.2 Check, DESIGN §19.1 "A user sees documents or records they shouldn't": three
locks (§6): the SQL filter in every search, row-level security in Postgres, and an app
check on the results. The full access leak suite (`tests/access_leak`) runs in every build;
this file runs the tests for each lock on its own.

The controls come from tasks 1.7, 4.3 and 5.5; their tests are run here too."""

# The fixtures are imported and used as arguments; the imported tests run here as well.
# ruff: noqa: F401, F811

from __future__ import annotations

import pytest

from lumen.access.filters import AccessViolation, check_visible, visible_chunks

from ..integration.test_admin_api import admin, env
from ..integration.test_personal_tools import (
    clean_state,
    hr_data,
    test_check_asking_about_someone_else_is_refused_and_their_value_appears_nowhere,
)
from ..integration.test_rls import (
    data,
    db,
    test_check_a_search_without_its_sql_filter_is_still_caught_by_rls,
    test_check_lumen_app_without_settings_sees_nothing,
)
from ..unit.test_search_units import (
    test_admin_search_can_include_indexed_chunks_without_access_principals,
    test_bad_principals_and_column_names_are_refused,
    test_check_visible_raises_for_a_chunk_the_person_may_not_see,
    test_no_principals_match_nothing,
    test_visible_chunks_writes_the_overlap_condition,
)

# --- The app check ----------------------------------------------------------------------------


def test_one_result_the_person_may_not_see_stops_the_whole_answer() -> None:
    allowed = ["everyone", "role:hr"]
    check_visible([["role:hr"], ["everyone", "role:finance"]], allowed)  # one in common: fine
    with pytest.raises(AccessViolation):
        check_visible([["everyone"], ["role:hr"], ["role:finance"]], allowed)


def test_a_result_with_no_access_list_is_never_visible() -> None:
    with pytest.raises(AccessViolation):
        check_visible([[]], ["everyone"])


def test_a_person_with_no_principals_sees_no_result() -> None:
    with pytest.raises(AccessViolation):
        check_visible([["everyone"]], [])


# --- The SQL filter ---------------------------------------------------------------------------


def test_a_persons_search_always_carries_their_principals() -> None:
    """Only admin search (`admin=True`, on the `lumen_admin` login) may leave the list out;
    a person's search always passes it, even when it is empty."""
    for principals in (["everyone"], ["everyone", "role:hr"], []):
        visible = visible_chunks(principals)
        assert visible.param == sorted(set(principals))
        assert "IS NULL" not in visible.sql("c.access", 1)
