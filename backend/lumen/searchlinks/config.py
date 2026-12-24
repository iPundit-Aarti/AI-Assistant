"""The settings of a Search link source (stored in `connectors.config`).

Plain Pydantic models with no I/O: the connector uses them as its settings form, the
builder (`links.py`) reads them. Every check here is about the settings themselves;
nothing ever contacts the site.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")
RESERVED = frozenset({"query", "lang"})  # filled from the search text and the language
MAX_TEMPLATE = 2000
_DOMAIN = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_LANGUAGE = re.compile(r"^[A-Za-z0-9_-]{0,20}$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Encoding(_Strict):
    """How selected filter values become text in the link.

    A group is `key~"value"_"value"`; groups are joined with `*`. The joined text is
    URL-encoded `passes` times (form encoding: a space becomes `+`); a `+` made by an
    earlier pass is kept. `safe_characters` are never encoded.
    """

    group_separator: str = Field(default="*", min_length=1, max_length=3)
    value_separator: str = Field(default="_", min_length=1, max_length=3)
    key_separator: str = Field(default="~", min_length=1, max_length=3)
    quote: str = Field(default='"', max_length=1, description="Empty: values are not quoted.")
    passes: int = Field(default=2, ge=1, le=3, title="URL-encoding passes for filters")
    query_passes: int = Field(default=1, ge=1, le=3, title="URL-encoding passes for the query")
    safe_characters: str = Field(default="*~", max_length=10)

    @field_validator("safe_characters")
    @classmethod
    def _no_percent(cls, value: str) -> str:
        if any(c in value for c in "%&#?= "):
            raise ValueError("% & # ? = and spaces must always be encoded")
        return value


class FilterOption(_Strict):
    label: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=200)


class KeywordRule(_Strict):
    """When the question mentions one of `keywords` (case-insensitive, whole words),
    the option `value` is preselected."""

    keywords: list[str] = Field(min_length=1, max_length=20)
    value: str = Field(min_length=1, max_length=200)

    @field_validator("keywords")
    @classmethod
    def _clean(cls, value: list[str]) -> list[str]:
        cleaned = [" ".join(k.split()) for k in value if k.strip()]
        if not cleaned:
            raise ValueError("at least one keyword is needed")
        return cleaned


class FilterDef(_Strict):
    label: str = Field(min_length=1, max_length=200)
    key: str = Field(min_length=1, max_length=200)
    placeholder: str = Field(
        default="value_filters",
        pattern=r"^[a-z][a-z0-9_]*$",
        description="The template placeholder this filter fills, like value_filters.",
    )
    multi: bool = Field(default=False, title="Several options may be chosen")
    quote_values: bool = True
    include_key: bool = Field(default=True, description="Off: only the values are written.")
    options: list[FilterOption] = Field(min_length=1, max_length=200)
    default: list[str] = Field(default=[], max_length=50)
    keyword_rules: list[KeywordRule] = Field(default=[], max_length=100)

    @model_validator(mode="after")
    def _known_values(self) -> FilterDef:
        if self.placeholder in RESERVED:
            raise ValueError(f"a filter can't fill {{{self.placeholder}}}")
        values = {option.value for option in self.options}
        unknown = [v for v in self.default if v not in values]
        unknown += [rule.value for rule in self.keyword_rules if rule.value not in values]
        if unknown:
            raise ValueError(f"{self.label}: {unknown[0]!r} is not one of its options")
        if not self.multi and len(self.default) > 1:
            raise ValueError(f"{self.label}: only one default for a single-select filter")
        return self


def clean_domain(value: str) -> str:
    """`https://Docs.Example.com/x` -> `docs.example.com`; ValueError if not a host name."""
    text = value.strip().lower()
    host = urlsplit(text if "://" in text else f"//{text}").hostname or ""
    host = host.rstrip(".")
    if not _DOMAIN.fullmatch(host):
        raise ValueError(f"{value!r} is not a domain like docs.example.com")
    return host


def host_allowed(host: str, domains: list[str]) -> bool:
    """True when `host` is one of `domains` or a subdomain of one."""
    host = host.lower().rstrip(".")
    return any(host == d or host.endswith(f".{d}") for d in domains)


class SearchLinkConfig(_Strict):
    """Everything a Search link source stores. Its name and audience are the source's
    own `name` and `default_access`."""

    description: str = Field(
        min_length=1,
        max_length=1000,
        description="What people can find there; used to pick this source for a question.",
    )
    approved_domains: list[str] = Field(min_length=1, max_length=10)
    url_template: str = Field(
        min_length=10,
        max_length=MAX_TEMPLATE,
        description="https link with {query}, {value_filters}, {date_filters}, {lang}.",
    )
    encoding: Encoding = Encoding()
    filters: list[FilterDef] = Field(default=[], max_length=20)
    default_language: str = Field(default="", max_length=20)
    languages: list[str] = Field(default=[], max_length=50)
    max_url_length: int = Field(default=2048, ge=200, le=8000)

    @field_validator("url_template")
    @classmethod
    def _decode_braces(cls, value: str) -> str:
        """A template copied from the address bar has its braces encoded (%7Bquery%7D)."""
        return re.sub(r"%7[bB]", "{", re.sub(r"%7[dD]", "}", value))

    @field_validator("approved_domains")
    @classmethod
    def _domains(cls, value: list[str]) -> list[str]:
        return sorted({clean_domain(v) for v in value})

    @field_validator("default_language")
    @classmethod
    def _language(cls, value: str) -> str:
        if not _LANGUAGE.fullmatch(value):
            raise ValueError("letters, digits, - and _ only")
        return value

    @field_validator("languages")
    @classmethod
    def _languages(cls, value: list[str]) -> list[str]:
        for language in value:
            if not language or not _LANGUAGE.fullmatch(language):
                raise ValueError(f"{language!r}: letters, digits, - and _ only")
        return value

    @model_validator(mode="after")
    def _template(self) -> SearchLinkConfig:
        parts = urlsplit(PLACEHOLDER.sub("x", self.url_template.strip()))
        if parts.scheme != "https":
            raise ValueError("the URL template must start with https://")
        if parts.username or parts.password or "{" in (parts.hostname or "") or not parts.hostname:
            raise ValueError("the URL template needs a plain host name")
        if "{" in urlsplit(self.url_template).netloc:
            raise ValueError("placeholders can't be in the host name")
        if not host_allowed(parts.hostname, self.approved_domains):
            raise ValueError(f"{parts.hostname} is not one of the approved domains")
        keys = [f.key for f in self.filters]
        if len(keys) != len(set(keys)):
            raise ValueError("two filters have the same key")
        return self
