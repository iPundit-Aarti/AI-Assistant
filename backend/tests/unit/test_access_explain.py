"""The "Why can these people see it?" explanation (task 4.4, DESIGN §6.3): the steps of
the access decision, in order, and which one decided. The step that decides must always
give exactly what `choose_access` stores."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from lumen.access.decide import Rule, choose_access
from lumen.access.explain import deciding_step, decision_steps, describe_principal

PRINCIPALS = st.lists(
    st.sampled_from(["everyone", "role:finance", "role:hr", "group:eng", "public"]),
    max_size=3,
)
PATHS = st.sampled_from([None, "", "/HR/a.md", "/HR/Policies/b.md", "/Finance/c.md", "/x.md"])
RULES = st.lists(
    st.builds(
        Rule,
        st.sampled_from(["", "/HR/", "/HR/Policies/", "/Finance/", "space:FIN"]),
        PRINCIPALS.map(tuple),
    ),
    max_size=4,
    unique_by=lambda rule: rule.path_prefix,
)


def steps_for(**kwargs: object) -> list:
    defaults: dict[str, object] = {
        "override": None,
        "access_mode": "portal_roles",
        "source_access": None,
        "rules": [],
        "default_access": ["everyone"],
        "path": "/a.md",
    }
    return decision_steps(**{**defaults, **kwargs})  # type: ignore[arg-type]


@given(
    override=st.none() | PRINCIPALS,
    access_mode=st.sampled_from(["portal_roles", "source_permissions"]),
    source_access=st.none() | PRINCIPALS,
    rules=RULES,
    default_access=PRINCIPALS,
    path=PATHS,
)
def test_the_deciding_step_always_gives_what_is_stored(
    override: list[str] | None,
    access_mode: str,
    source_access: list[str] | None,
    rules: list[Rule],
    default_access: list[str],
    path: str | None,
) -> None:
    args = {
        "override": override,
        "access_mode": access_mode,
        "source_access": source_access,
        "rules": rules,
        "default_access": default_access,
        "path": path,
    }
    steps = decision_steps(**args)  # type: ignore[arg-type]
    step = deciding_step(steps)
    assert list(step.access or ()) == choose_access(**args)  # type: ignore[arg-type]
    assert [s.name for s in steps] == ["override", "source_permissions", "rule", "default"]
    assert sum(s.used for s in steps) == 1
    # Steps after the deciding one were never reached.
    after = steps[[s.name for s in steps].index(step.name) + 1 :]
    assert not any(s.used for s in after)


def test_an_override_wins_over_everything() -> None:
    steps = steps_for(
        override=["role:hr", "role:hr"],
        rules=[Rule("/", ("role:finance",))],
        path="/a.md",
    )
    step = deciding_step(steps)
    assert step.name == "override" and step.access == ("role:hr",)
    rule = steps[2]
    assert rule.applies and not rule.used and rule.rule_prefix == "/"


def test_unreadable_source_permissions_mean_nobody() -> None:
    steps = steps_for(access_mode="source_permissions", source_access=None)
    step = deciding_step(steps)
    assert step.name == "source_permissions" and step.access == ()


def test_portal_rules_skip_the_source_permissions_step() -> None:
    steps = steps_for(rules=[Rule("/HR/", ("role:hr",))], path="/HR/a.md")
    assert not steps[1].applies
    assert deciding_step(steps).name == "rule"


def test_the_longest_matching_rule_decides() -> None:
    rules = [
        Rule("", ("everyone",)),
        Rule("/HR/", ("role:hr",)),
        Rule("/HR/Policies/", ("role:managers",)),
    ]
    step = deciding_step(steps_for(rules=rules, path="/HR/Policies/leave.md"))
    assert step.name == "rule"
    assert step.rule_prefix == "/HR/Policies/" and step.access == ("role:managers",)


def test_without_a_matching_rule_the_default_decides() -> None:
    steps = steps_for(rules=[Rule("/HR/", ("role:hr",))], path="/Finance/a.md")
    step = deciding_step(steps)
    assert step.name == "default" and step.access == ("everyone",)
    assert not steps[2].applies and steps[2].rule_prefix is None


def test_principals_are_described_in_plain_words() -> None:
    assert describe_principal("everyone") == ("everyone", "everyone")
    assert describe_principal("public") == ("public", "public")
    assert describe_principal("role:finance") == ("role", "finance")
    assert describe_principal("group:eng") == ("group", "eng")
    assert describe_principal("src:0190a000-0000-7000-8000-000000000001:hr-team") == (
        "source",
        "0190a000-0000-7000-8000-000000000001:hr-team",
    )
    assert describe_principal("user:0190a000-0000-7000-8000-000000000002") == (
        "user",
        "0190a000-0000-7000-8000-000000000002",
    )
    assert describe_principal("weird") == ("unknown", "weird")
