"""Admin source helpers (task 3.1, DESIGN §9.1)."""

from lumen.api.admin_sources import build_tree


def test_folder_tree_stops_after_the_first_two_levels() -> None:
    tree = build_tree(
        [
            "/Finance/Q1/Archive/plan.md",
            "/Finance/Q1/budget.md",
        ],
        {"/Finance/": ["role:finance"]},
    )

    (finance,) = tree.children
    (q1,) = finance.children
    assert tree.documents == 2
    assert finance.documents == 2
    assert finance.access == ["role:finance"]
    assert q1.documents == 2
    assert q1.children == []
