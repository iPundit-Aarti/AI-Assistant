"""Deliberately failing test for the task 0.2 check. Removed in the next commit."""


def test_ci_blocks_a_failing_pull_request() -> None:
    """Fails on purpose so CI goes red and the merge is blocked."""
    assert 1 + 1 == 3
