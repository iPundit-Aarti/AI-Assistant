"""Search link sources (pilot, 2026-12-24): settings checks, building the link, reading a
pasted link, keyword preselection, source ranking, the screened search text and the
name/ID warning. Pure functions: no database, and no request ever reaches the site
(checked with respx)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
import respx
from pydantic import ValidationError

from lumen.config import Settings
from lumen.connectors.base import CannotListAllIds, ConnectorContext, ItemRef, ItemRejected
from lumen.connectors.search_link import SearchLinkConnector
from lumen.plugins.registry import CONNECTORS, load_plugins
from lumen.plugins.types import Finding, Findings
from lumen.searchlinks.config import Encoding, SearchLinkConfig, clean_domain, host_allowed
from lumen.searchlinks.links import (
    LinkRefused,
    build_url,
    encode,
    fully_decode,
    initial_selections,
    is_personal,
    match_score,
    mentions,
    parse_link,
    personal_warning,
    topic_words,
    topical_query,
)
from lumen.searchlinks.offers import Offers
from lumen.searchlinks.store import LinkSource, ranked

HEXAGON = (
    "https://docs.hexagonppm.com/search/all?query=2d+symbols&value-filters="
    "PPMCategory_custom~%2522Connectors+%2526+Integration%2522*PPMProduct~%2522Aspect+Pressure"
    "+Vessel%2522_%2522Attune+APM%2522*Version_APM~%2522Q3+2026%2522&date-filters="
    "ft%253AlastEdition~last_year&content-lang=en-US"
)


def hexagon() -> SearchLinkConfig:
    def options(*values: str) -> list[dict[str, str]]:
        return [{"label": v, "value": v} for v in values]

    return SearchLinkConfig.model_validate(
        {
            "description": "Hexagon product documentation",
            "approved_domains": ["docs.hexagonppm.com"],
            "url_template": "https://docs.hexagonppm.com/search/all?query={query}"
            "&value-filters={value_filters}&date-filters={date_filters}&content-lang={lang}",
            "filters": [
                {
                    "label": "Category",
                    "key": "PPMCategory_custom",
                    "options": options("Connectors & Integration"),
                },
                {
                    "label": "Product",
                    "key": "PPMProduct",
                    "multi": True,
                    "options": options(
                        "Aspect Pressure Vessel", "Attune APM", "Intergraph Smart 3D"
                    ),
                    "keyword_rules": [
                        {"keywords": ["smart 3d", "s3d"], "value": "Intergraph Smart 3D"}
                    ],
                },
                {"label": "Version", "key": "Version_APM", "options": options("Q3 2026")},
                {
                    "label": "Last edited",
                    "key": "ft:lastEdition",
                    "placeholder": "date_filters",
                    "quote_values": False,
                    "options": [{"label": "Last year", "value": "last_year"}],
                },
            ],
            "default_language": "en-US",
        }
    )


SITE = "docs.example.com"
TEMPLATE = (
    f"https://{SITE}/search?q={{query}}&value_filters={{value_filters}}&content-lang={{lang}}"
)
# A link as a double-encoding documentation site writes it (two products, one type).
EXAMPLE = (
    f"https://{SITE}/search?q=pipe+support"
    "&value_filters=Product~%2522Smart+3D%2522_%2522SmartPlant+Review%2522"
    "*DocType~%2522Guide%2522"
    "&content-lang=en-US"
)


def settings(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "description": "Product manuals and release notes for Smart 3D and SmartPlant.",
        "approved_domains": [SITE],
        "url_template": TEMPLATE,
        "filters": [
            {
                "label": "Product",
                "key": "Product",
                "multi": True,
                "options": [
                    {"label": "Smart 3D", "value": "Smart 3D"},
                    {"label": "SmartPlant Review", "value": "SmartPlant Review"},
                    {"label": "Isometrics", "value": "Isometrics"},
                ],
                "keyword_rules": [
                    {"keywords": ["S3D", "smart 3d"], "value": "Smart 3D"},
                    {"keywords": ["SPR"], "value": "SmartPlant Review"},
                ],
            },
            {
                "label": "Document type",
                "key": "DocType",
                "options": [
                    {"label": "Guide", "value": "Guide"},
                    {"label": "Release notes", "value": "Release Notes"},
                ],
                "default": ["Guide"],
            },
        ],
        "default_language": "en-US",
        "languages": ["en-US", "de-DE"],
    }
    base.update(overrides)
    return base


def config(**overrides: Any) -> SearchLinkConfig:
    return SearchLinkConfig.model_validate(settings(**overrides))


class FakeScreener:
    """Finds the word 'Alice' as a PERSON."""

    def screen(self, text: str) -> Findings:
        start = text.find("Alice")
        if start < 0:
            return Findings()
        return Findings(items=(Finding("PERSON", start, start + 5, 0.9),))

    def redact(self, text: str, findings: Findings) -> str:
        for item in sorted(findings.items, key=lambda f: f.start, reverse=True):
            text = text[: item.start] + f"[{item.entity_type}]" + text[item.end :]
        return text


class BrokenScreener(FakeScreener):
    def screen(self, text: str) -> Findings:
        raise RuntimeError("model missing")


@pytest.fixture
def no_network() -> Any:
    """Every outgoing request fails the test; the site's route must never be called."""
    with respx.mock(assert_all_called=False) as router:
        site = router.route(host=SITE)
        yield site
        assert not site.called


# --- Settings --------------------------------------------------------------------------------


def test_valid_settings_clean_the_domains() -> None:
    saved = config(approved_domains=["https://Docs.Example.com/x", "docs.example.com"])
    assert saved.approved_domains == [SITE]
    assert clean_domain("  EXAMPLE.org. ") == "example.org"


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"url_template": f"http://{SITE}/search?q={{query}}"}, "https"),
        ({"url_template": "https://other.example.net/search?q={query}"}, "approved"),
        ({"url_template": "https://{query}.example.com/search"}, "host"),
        ({"url_template": f"https://user:pw@{SITE}/search?q={{query}}"}, "host"),
        ({"url_template": "javascript:alert(1)//x"}, "https"),
        ({"approved_domains": ["not a domain"]}, "domain"),
        ({"approved_domains": []}, "approved_domains"),
        ({"default_language": "en US"}, "letters"),
        ({"surprise": 1}, "surprise"),
    ],
)
def test_settings_are_refused(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        config(**overrides)


def test_filter_settings_are_checked() -> None:
    product = settings()["filters"][0]
    with pytest.raises(ValidationError, match="same key"):
        config(filters=[product, product])
    with pytest.raises(ValidationError, match="not one of its options"):
        config(filters=[{**product, "default": ["Nope"]}])
    with pytest.raises(ValidationError, match="not one of its options"):
        config(filters=[{**product, "keyword_rules": [{"keywords": ["x"], "value": "Nope"}]}])
    with pytest.raises(ValidationError, match="only one default"):
        config(filters=[{**product, "multi": False, "default": ["Smart 3D", "Isometrics"]}])
    with pytest.raises(ValidationError, match="can't fill"):
        config(filters=[{**product, "placeholder": "query"}])
    with pytest.raises(ValidationError, match="keyword"):
        config(filters=[{**product, "keyword_rules": [{"keywords": [" "], "value": "Smart 3D"}]}])


def test_percent_and_separators_are_never_safe() -> None:
    for unsafe in ("%", "&", "#", "?", "=", " "):
        with pytest.raises(ValidationError):
            Encoding(safe_characters=unsafe)


def test_subdomains_are_allowed_lookalikes_are_not() -> None:
    assert host_allowed("help.docs.example.com", [SITE])
    assert host_allowed("DOCS.EXAMPLE.COM.", [SITE])
    assert not host_allowed("evildocs.example.com", [SITE])
    assert not host_allowed("docs.example.com.evil.net", [SITE])


# --- Building the link -----------------------------------------------------------------------


def test_build_url_gives_the_site_link_exactly(no_network: Any) -> None:
    url = build_url(
        config(),
        "pipe support",
        {"Product": ["Smart 3D", "SmartPlant Review"], "DocType": ["Guide"]},
    )
    assert url == EXAMPLE


def test_filters_are_encoded_twice_and_the_query_once() -> None:
    assert encode('a~"b c"', 1, "*~") == "a~%22b+c%22"
    assert encode('a~"b c"', 2, "*~") == "a~%2522b+c%2522"
    assert fully_decode("a~%2522b+c%2522") == ('a~"b c"', 2)


def test_empty_placeholders_leave_their_parameter_out() -> None:
    assert build_url(config(), "pipe support", {}) == (
        f"https://{SITE}/search?q=pipe+support&content-lang=en-US"
    )
    assert build_url(config(default_language=""), "", {}) == f"https://{SITE}/search"


def test_language_must_be_one_of_the_sources() -> None:
    assert build_url(config(), "x", {}, lang="de-DE").endswith("content-lang=de-DE")
    assert build_url(config(), "x", {}, lang="xx-XX").endswith("content-lang=en-US")


def test_unknown_filters_and_options_are_ignored() -> None:
    url = build_url(
        config(),
        "x",
        {"Product": ["Nope", "Isometrics"], "Evil": ["x"], "DocType": ["Guide", "Release Notes"]},
    )
    assert "Nope" not in url and "Evil" not in url
    assert "Isometrics" in url
    assert "Release" not in url  # single-select keeps the first


def test_search_text_cannot_break_out_of_its_parameter() -> None:
    url = build_url(config(), "a&content-lang=xx#frag https://evil.net", {})
    assert url.count("&") == 1
    assert "#" not in url
    assert url.startswith(f"https://{SITE}/search?q=a%26content-lang%3Dxx%23frag+https%3A%2F%2F")


def test_too_long_links_are_refused_without_their_text() -> None:
    secret = "confidential-project-name " * 7
    with pytest.raises(LinkRefused) as refused:
        build_url(config(max_url_length=200), secret, {})
    assert "confidential" not in str(refused.value)


def test_long_search_text_is_cut() -> None:
    url = build_url(config(max_url_length=8000), "word " * 500, {})
    assert url.count("word") == 200 // 5


# --- Keyword rules, ranking, the suggested text, the warning ---------------------------------


def test_keyword_rules_preselect_options_else_any() -> None:
    saved = config()
    assert initial_selections(saved, "How do I place a pipe support in S3D and spr?") == {
        "Product": ["Smart 3D", "SmartPlant Review"],
    }
    assert initial_selections(saved, "pipe supports in Smart   3D") == {"Product": ["Smart 3D"]}
    assert initial_selections(saved, "S3Dx pipe support") == {}  # every filter "Any"


def test_mentions_whole_words_only() -> None:
    assert mentions("what is S3D?", "s3d")
    assert not mentions("whats3d", "s3d")
    assert not mentions("anything", "  ")


def test_sources_ranked_by_description() -> None:
    manuals = LinkSource(id=uuid.uuid4(), name="Manuals", config=config())
    other = LinkSource(
        id=uuid.uuid4(),
        name="Another site",
        config=config(description="Holiday calendars and travel rules."),
    )
    question = "release notes for SmartPlant"
    assert match_score(question, manuals.name, manuals.config.description) > 0
    assert [s.name for s in ranked([other, manuals], question)] == ["Manuals", "Another site"]
    assert [s.name for s in ranked([manuals, other], "nothing in common")] == [
        "Another site",
        "Manuals",
    ]


def test_suggested_text_has_no_personal_data() -> None:
    assert topical_query("pipe support rules for Alice", FakeScreener()) == "pipe support rules"
    assert topical_query("one two three four five six seven eight nine", FakeScreener()) == (
        "one two three four five six seven eight"
    )
    assert topical_query("pipe support", BrokenScreener()) == ""


def test_warning_for_names_emails_and_ids() -> None:
    assert personal_warning("pipe support", FakeScreener()) is None
    assert personal_warning("", None) is None
    assert "personal data" in (personal_warning("Alice pipe", FakeScreener()) or "")
    assert "email" in (personal_warning("alice@example.com", FakeScreener()) or "")
    assert "ID" in (personal_warning("ticket EMP-20441", FakeScreener()) or "")
    assert "couldn't check" in (personal_warning("pipe", None) or "")
    assert "couldn't check" in (personal_warning("pipe", BrokenScreener()) or "")


# --- Reading a pasted link -------------------------------------------------------------------


def test_parse_link_proposes_the_template_and_filters(no_network: Any) -> None:
    proposal = parse_link(EXAMPLE)

    assert proposal.url_template == TEMPLATE
    assert proposal.approved_domains == [SITE]
    assert proposal.example_query == "pipe support"
    assert proposal.default_language == "en-US"
    assert (proposal.encoding.passes, proposal.encoding.query_passes) == (2, 1)
    assert proposal.found == {
        "Product": ["Smart 3D", "SmartPlant Review"],
        "DocType": ["Guide"],
    }
    product = proposal.filters[0]
    assert product.multi and product.quote_values and product.placeholder == "value_filters"
    assert proposal.notes == []


def test_parsed_settings_rebuild_the_pasted_link() -> None:
    proposal = parse_link(EXAMPLE)
    rebuilt = SearchLinkConfig(
        description="Manuals",
        approved_domains=proposal.approved_domains,
        url_template=proposal.url_template,
        encoding=proposal.encoding,
        filters=proposal.filters,
        default_language=proposal.default_language,
    )
    assert build_url(rebuilt, proposal.example_query, proposal.found) == EXAMPLE


def test_parse_link_without_search_text_adds_query_with_a_note() -> None:
    proposal = parse_link(f"https://{SITE}/search?page=2")
    assert proposal.url_template == f"https://{SITE}/search?query={{query}}&page=2"
    assert proposal.notes


@pytest.mark.parametrize(
    "url",
    [f"http://{SITE}/search?q=x", "ftp://example.com/x", f"https://user:pw@{SITE}/s", "no link"],
)
def test_parse_link_refuses_anything_but_https(url: str) -> None:
    with pytest.raises(LinkRefused):
        parse_link(url)


# --- The connector ---------------------------------------------------------------------------


def test_connector_is_registered_and_stores_settings_only(no_network: Any) -> None:
    load_plugins()
    assert CONNECTORS.get("search_link", "type") is SearchLinkConnector
    connector = SearchLinkConnector(
        SearchLinkConnector.Settings.model_validate(settings()),
        SearchLinkConnector.Secrets(),
        ConnectorContext(Settings()),
    )

    async def scenario() -> None:
        assert (await connector.test()).ok
        assert [item async for item in connector.list_changes(None)] == []
        with pytest.raises(CannotListAllIds):
            [item async for item in connector.list_all_ids()]
        with pytest.raises(ItemRejected):
            await connector.fetch(ItemRef("x"))

    asyncio.run(scenario())
    assert connector.new_cursor() == {}
    assert SearchLinkConnector.lists_all_ids is False


# --- Search a website too: the Hexagon link, the topic, "Any", personal questions, cards ----


def test_hexagon_link_is_built_exactly(no_network: Any) -> None:
    selections = {
        "PPMProduct": ["Aspect Pressure Vessel", "Attune APM"],
        "PPMCategory_custom": ["Connectors & Integration"],
        "Version_APM": ["Q3 2026"],
        "ft:lastEdition": ["last_year"],
    }
    assert build_url(hexagon(), "2d symbols", selections) == HEXAGON


def test_any_omits_the_filter_parameters() -> None:
    assert build_url(hexagon(), "2d symbols", {"PPMProduct": ["Any"], "Version_APM": []}) == (
        "https://docs.hexagonppm.com/search/all?query=2d+symbols&content-lang=en-US"
    )


def test_keyword_rule_preselects_smart_3d_and_can_be_reset() -> None:
    question = "how to place equipment in Smart 3D"
    assert initial_selections(hexagon(), question) == {"PPMProduct": ["Intergraph Smart 3D"]}
    reset = build_url(hexagon(), "place equipment", {"PPMProduct": []})  # back to "Any"
    assert "value-filters" not in reset


def test_hexagon_host_and_scheme_are_enforced() -> None:
    saved = hexagon()
    with pytest.raises(ValidationError):
        SearchLinkConfig.model_validate(
            {**saved.model_dump(), "url_template": "http://docs.hexagonppm.com/s?q={query}"}
        )
    with pytest.raises(ValidationError):
        SearchLinkConfig.model_validate(
            {**saved.model_dump(), "url_template": "https://evil.example.net/s?q={query}"}
        )


@pytest.mark.parametrize(
    ("question", "topic"),
    [
        ("give 2d symbols info", "2d symbols"),
        ("Tell me about pipe supports?", "pipe supports"),
        ("how to create isometric drawings", "create isometric drawings"),
    ],
)
def test_topic_from_the_question(question: str, topic: str) -> None:
    assert topic_words(question) == topic
    assert topical_query(question, FakeScreener()) == topic


def test_personal_questions_are_recognised() -> None:
    assert is_personal("How many leaves do I have left in my balance?")
    assert is_personal("what is my salary")
    assert is_personal("show my attendance records")
    assert not is_personal("give 2d symbols info")


def test_cards_belong_to_one_person_and_conversation_and_expire() -> None:
    now = [0.0]
    offers = Offers(clock=lambda: now[0])
    user, other, conversation = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    offer = offers.create(user, conversation, "give 2d symbols", "2d symbols", [], prominent=True)

    assert offers.get(offer.id, user, conversation) is offer
    assert offers.get(offer.id, other, conversation) is None
    assert offers.get(offer.id, user, uuid.uuid4()) is None
    assert offers.get("unknown", user, conversation) is None
    now[0] += 31 * 60
    assert offers.get(offer.id, user, conversation) is None


def test_two_dismissals_turn_offers_off() -> None:
    offers = Offers()
    user, conversation = uuid.uuid4(), uuid.uuid4()
    first = offers.create(user, conversation, "q one", "", [], prominent=False)
    assert offers.dismiss(first) is False
    assert offers.get(first.id, user, conversation) is None
    assert offers.was_dismissed(conversation, "Q  one")
    second = offers.create(user, conversation, "q two", "", [], prominent=False)
    assert offers.dismiss(second) is True


def test_template_with_encoded_braces_is_filled() -> None:
    """A template copied from the address bar (%7Bquery%7D) works like {query}."""
    config = SearchLinkConfig.model_validate(
        {
            "description": "Hexagon product documentation",
            "approved_domains": ["docs.hexagonppm.com"],
            "url_template": "https://docs.hexagonppm.com/search/all?query=%7Bquery%7D"
            "&content-lang=en-US",
        }
    )
    assert config.url_template.endswith("query={query}&content-lang=en-US")
    assert build_url(config, "BSC training", {}) == (
        "https://docs.hexagonppm.com/search/all?query=BSC+training&content-lang=en-US"
    )
