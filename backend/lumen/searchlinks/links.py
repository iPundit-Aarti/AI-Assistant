"""Building and reading search links: pure functions, no I/O, no network.

`build_url` makes the final link from the source's template, the search text and the
chosen filter options (the model never writes URLs). `parse_link` turns a search link an
admin copied from the site into proposed settings. `initial_selections` preselects
options from the question with the source's keyword rules. Never log what these
functions receive or return: it may hold the person's search text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import quote_plus, unquote_plus, urlsplit

from lumen.errors import LumenError
from lumen.searchlinks.config import (
    PLACEHOLDER,
    RESERVED,
    Encoding,
    FilterDef,
    FilterOption,
    SearchLinkConfig,
    host_allowed,
)
from lumen.websearch.live import safe_query  # the same screening as live web search

MAX_QUERY_CHARS = 200
SUGGESTED_WORDS = 8
MAX_DECODE_PASSES = 3
QUERY_NAMES = frozenset(
    {"query", "q", "search", "searchtext", "search_text", "text", "keywords", "keyword", "term"}
)
LANG_NAMES = frozenset({"lang", "language", "content-lang", "contentlang", "locale", "hl"})
_STOPWORDS = frozenset(
    "the and for with what how where when which who does can are you your our from about "
    "this that there have has into find show tell need want please".split()
)
_ID_LIKE = re.compile(r"(?<![\w-])(?=[\w-]*\d{4})[A-Za-z0-9-]{6,}(?![\w-])")
_EMAIL = re.compile(r"\S+@\S+\.\S+")
_FILLER_PHRASES = (
    "tell me about", "tell me", "how to", "how do i", "how can i", "can you", "could you",
    "i want to know", "i want", "i need", "information about", "info about", "details about",
    "what is", "what are", "search for", "look up",
)  # fmt: skip
_FILLER_WORDS = frozenset(
    "give get show find explain describe please info information details detail about "
    "regarding on me the a an some any for of".split()
)
_PERSONAL = re.compile(
    r"(?i)\b(?:my|mine|i|me)\b.{0,40}\b(?:leave|leaves|salary|pay|payslip|record|records|"
    r"balance|bonus|appraisal|attendance)\b|\b(?:salary|salaries|payslip)\b"
)


class LinkRefused(LumenError):
    """The link can't be built or read. The message never holds the link or its text."""

    code = "search_link_refused"
    status = 422


class Screener(Protocol):
    def screen(self, text: str) -> Any: ...

    def redact(self, text: str, findings: Any) -> str: ...


# --- building ----------------------------------------------------------------------------


def encode(text: str, passes: int, safe: str) -> str:
    """URL-encode `passes` times (form encoding, a space becomes `+`); a `+` made by an
    earlier pass is kept, as sites that double-encode expect."""
    out = text
    for number in range(passes):
        out = quote_plus(out, safe=safe + ("+" if number else ""))
    return out


def chosen_values(definition: FilterDef, wanted: Iterable[str] | None) -> list[str]:
    """The wanted values that are options of the filter, in order, without repeats;
    unknown values are ignored. A single-select filter keeps the first."""
    allowed = {option.value for option in definition.options}
    picked: list[str] = []
    for value in wanted or ():
        if value in allowed and value not in picked:
            picked.append(value)
    return picked if definition.multi else picked[:1]


def filter_text(
    definitions: Sequence[FilterDef], selections: Mapping[str, Iterable[str]], enc: Encoding
) -> str:
    """The unencoded text of one placeholder: `key~"a"_"b"*key2~"c"`."""
    groups = []
    for definition in definitions:
        values = chosen_values(definition, selections.get(definition.key))
        if not values:
            continue
        quote = enc.quote if definition.quote_values else ""
        joined = enc.value_separator.join(f"{quote}{value}{quote}" for value in values)
        groups.append(
            f"{definition.key}{enc.key_separator}{joined}" if definition.include_key else joined
        )
    return enc.group_separator.join(groups)


def placeholder_values(
    config: SearchLinkConfig,
    query: str,
    selections: Mapping[str, Iterable[str]],
    lang: str | None = None,
) -> dict[str, str]:
    """Every placeholder's encoded text (empty when nothing was chosen)."""
    enc = config.encoding
    text = " ".join(query.split())[:MAX_QUERY_CHARS]
    language = lang if lang and lang in config.languages else config.default_language
    values = {
        "query": encode(text, enc.query_passes, enc.safe_characters) if text else "",
        "lang": encode(language, 1, "") if language else "",
    }
    for name in dict.fromkeys(definition.placeholder for definition in config.filters):
        group = [d for d in config.filters if d.placeholder == name]
        raw = filter_text(group, selections, enc)
        values[name] = encode(raw, enc.passes, enc.safe_characters) if raw else ""
    return values


def build_url(
    config: SearchLinkConfig,
    query: str,
    selections: Mapping[str, Iterable[str]],
    lang: str | None = None,
) -> str:
    """The final link. A query parameter whose placeholders come out empty is left out;
    unknown filters and options are ignored. LinkRefused when the result isn't https on
    an approved domain or is longer than the source allows."""
    values = placeholder_values(config, query, selections, lang)

    def fill(text: str) -> str:
        return PLACEHOLDER.sub(lambda match: values.get(match.group(1), ""), text)

    without_fragment, hash_mark, fragment = config.url_template.strip().partition("#")
    base, _, query_string = without_fragment.partition("?")
    params = []
    for pair in query_string.split("&"):
        if not pair:
            continue
        filled = fill(pair)
        _, equals, value = filled.partition("=")
        if PLACEHOLDER.search(pair) and equals and not value:
            continue
        params.append(filled)
    url = fill(base) + ("?" + "&".join(params) if params else "")
    if hash_mark:
        url += "#" + fill(fragment)
    check_url(url, config)
    return url


def check_url(url: str, config: SearchLinkConfig) -> None:
    """LinkRefused unless the link is https, on an approved domain and short enough."""
    if len(url) > config.max_url_length:
        raise LinkRefused(
            "The link would be too long. Choose fewer filters or a shorter search text.",
            {"max_length": config.max_url_length},
        )
    if any(c.isspace() or ord(c) < 32 for c in url):
        raise LinkRefused("The link holds characters that are not allowed.")
    try:
        parts = urlsplit(url)
    except ValueError:
        raise LinkRefused("The link is not a valid address.") from None
    if parts.scheme != "https":
        raise LinkRefused("Only https links can be opened.")
    if parts.username or parts.password or not parts.hostname:
        raise LinkRefused("The link is not a valid address.")
    if not host_allowed(parts.hostname, config.approved_domains):
        raise LinkRefused("The link's site is not one of the approved domains.")


# --- choosing options from the question ----------------------------------------------------


def mentions(question: str, keyword: str) -> bool:
    """True when the question holds the keyword as whole words, ignoring case and spacing."""
    words = keyword.split()
    if not words:
        return False
    pattern = r"(?<!\w)" + r"\s+".join(re.escape(word) for word in words) + r"(?!\w)"
    return re.search(pattern, question, re.IGNORECASE) is not None


def initial_selections(config: SearchLinkConfig, question: str) -> dict[str, list[str]]:
    """Per filter key: options its keyword rules find in the question (in rule order).
    A filter no rule matches is left out ("Any"). Deterministic; only the rules decide."""
    selections: dict[str, list[str]] = {}
    for definition in config.filters:
        found = [
            rule.value
            for rule in definition.keyword_rules
            if any(mentions(question, keyword) for keyword in rule.keywords)
        ]
        values = chosen_values(definition, found)
        if values:
            selections[definition.key] = values
    return selections


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w{3,}", text.lower()) if w not in _STOPWORDS}


def match_score(question: str, name: str, description: str) -> int:
    """How many words of the question the source's name and description share."""
    return len(_words(question) & _words(f"{name} {description}"))


def topic_words(text: str) -> str:
    """The question without filler: "give 2d symbols info" -> "2d symbols". Rules only."""
    lowered = f" {' '.join(text.split())} "
    for phrase in _FILLER_PHRASES:
        lowered = re.sub(rf"(?i)\s{re.escape(phrase)}\s", " ", lowered)
    words = [w.strip("?!.,:;\"'") for w in lowered.split()]
    return " ".join(w for w in words if w and w.lower() not in _FILLER_WORDS)


def topical_query(text: str, screener: Screener) -> str:
    """A short topic from the question without filler and personal data ('' when nothing
    is left). The screener runs on it; a failing screener gives ''."""
    try:
        cleaned = safe_query(topic_words(text), screener)
    except Exception:  # a screener that can't run suggests nothing (fail closed)
        return ""
    return " ".join((cleaned or "").split()[:SUGGESTED_WORDS])


def is_personal(question: str) -> bool:
    """Questions about the person's own records (leave, salary, records): never offered."""
    return _PERSONAL.search(question) is not None


def personal_warning(query: str, screener: Screener | None) -> str | None:
    """A warning when the search text looks like a name, an email or an ID number."""
    if not query.strip():
        return None
    if _EMAIL.search(query) or _ID_LIKE.search(query):
        return "This looks like an email address or an ID number. Remove it unless you mean it."
    if screener is None:
        return "Lumen couldn't check this text for personal data."
    try:
        findings = screener.screen(query)
    except Exception:
        return "Lumen couldn't check this text for personal data."
    if getattr(findings, "items", ()):
        return (
            "This looks like a person's name or other personal data. Remove it unless you mean it."
        )
    return None


# --- reading a pasted link ----------------------------------------------------------------


@dataclass
class Proposal:
    """Settings proposed from a pasted link, for the admin to edit and confirm."""

    url_template: str
    approved_domains: list[str]
    encoding: Encoding
    filters: list[FilterDef]
    default_language: str
    example_query: str
    found: dict[str, list[str]] = field(default_factory=dict)  # filter key -> values
    notes: list[str] = field(default_factory=list)


def fully_decode(raw: str) -> tuple[str, int]:
    """Decode form-encoding until nothing changes (at most 3 times): (text, passes)."""
    text, passes = raw, 0
    for _ in range(MAX_DECODE_PASSES):
        decoded = unquote_plus(text)
        if decoded == text:
            break
        text, passes = decoded, passes + 1
    return text, passes


def parse_groups(text: str, enc: Encoding) -> list[tuple[str, list[str], bool]]:
    """`key~"a"_"b"*key2~c` -> [(key, [a, b], quoted), (key2, [c], False)]."""
    groups = []
    for group in text.split(enc.group_separator):
        key, separator, rest = group.partition(enc.key_separator)
        if not separator or not key.strip() or not rest:
            continue
        if enc.quote and rest.startswith(enc.quote):
            q = re.escape(enc.quote)
            values = re.findall(f"{q}(.*?){q}", rest)
            groups.append((key, values, True))
        else:
            groups.append((key, [rest], False))
    return [g for g in groups if g[1]]


def _looks_like_filters(text: str, enc: Encoding) -> bool:
    first = text.split(enc.group_separator, 1)[0]
    key, separator, rest = first.partition(enc.key_separator)
    return bool(separator and rest and key and not any(c.isspace() for c in key))


def _placeholder_for(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "filters"
    if not slug[0].isalpha():
        slug = f"f_{slug}"
    return f"{slug}_filters" if slug in RESERVED else slug


def parse_link(url: str, enc: Encoding | None = None) -> Proposal:
    """Propose settings from a copied search link. Only reads the text given: the site is
    never contacted. LinkRefused for anything but an https link."""
    enc = enc or Encoding()
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        raise LinkRefused("That is not a valid link.") from None
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise LinkRefused("Paste a full https link copied from the site's search page.")
    params: list[str] = []
    filters: list[FilterDef] = []
    found: dict[str, list[str]] = {}
    example_query, language, notes = "", "", []
    filter_passes: list[int] = []
    query_passes = 1
    has_query = False
    for pair in parts.query.split("&"):
        if not pair:
            continue
        name, _, raw = pair.partition("=")
        decoded, passes = fully_decode(raw)
        lowered = name.lower()
        if lowered in QUERY_NAMES and not has_query:
            params.append(f"{name}={{query}}")
            example_query, has_query = decoded, True
            query_passes = max(1, passes)
        elif lowered in LANG_NAMES and not language:
            params.append(f"{name}={{lang}}")
            language = decoded
        elif _looks_like_filters(decoded, enc):
            placeholder = _placeholder_for(name)
            params.append(f"{name}={{{placeholder}}}")
            filter_passes.append(max(1, passes))
            for key, values, quoted in parse_groups(decoded, enc):
                found[key] = values
                filters.append(
                    FilterDef(
                        label=key,
                        key=key,
                        placeholder=placeholder,
                        multi=len(values) > 1,
                        quote_values=quoted,
                        options=[FilterOption(label=v, value=v) for v in values],
                    )
                )
        else:
            params.append(pair)
    if not has_query:
        params.insert(0, "query={query}")
        notes.append(
            "No search text was found in the link; 'query' was added. Check the site's name for it."
        )
    template = f"https://{parts.netloc}{parts.path}" + ("?" + "&".join(params))
    if parts.fragment:
        template += f"#{parts.fragment}"
    encoding = enc.model_copy(
        update={"passes": max(filter_passes, default=enc.passes), "query_passes": query_passes}
    )
    return Proposal(
        url_template=template,
        approved_domains=[parts.hostname.lower()],
        encoding=encoding,
        filters=filters,
        default_language=language,
        example_query=example_query,
        found=found,
        notes=notes,
    )
