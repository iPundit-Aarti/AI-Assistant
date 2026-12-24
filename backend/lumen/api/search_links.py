"""Search a website too (pilot, 2026-12-24).

The person's browser opens the link; Lumen never sends a request to the site. After an
answer the chat gets a `search_elsewhere` event with a card ID (`searchlinks.offers`),
tied to the person and the conversation. Every step below needs that card:

- `GET  /api/search-links`: the Search link sources the person may use.
- `POST /api/search-links/offers/{offer_id}/card`: one site's topic and filter step
  (options preselected by the site's keyword rules, everything else "Any").
- `POST /api/search-links/offers/{offer_id}/link`: the link, built by the server from the
  site's template; refused when the topic looks like personal data. Rate-limited.
- `POST /api/search-links/offers/{offer_id}/opened`: the person opened it (audit only).
- `POST /api/search-links/offers/{offer_id}/dismiss`: "No thanks"; the second one in a
  conversation turns offers off there.
- `POST /api/search-links/shortcut`: typed "yes", "search online", "search on <site>".
- `POST /api/search-links/parse`: admins, "Paste a copied search link".

Topic text, options and links travel in request bodies only and are never logged,
audited or stored. The audit log holds the source ID, the event, the person and the time.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Annotated, Any

import asyncpg
import structlog
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from lumen import audit
from lumen.access.principals import principals_for
from lumen.api.deps import (
    NotFound,
    SignedIn,
    db_connection,
    require_admin,
    require_user,
    settings_of,
)
from lumen.auth.limits import RateLimit, take
from lumen.chat.store import get_conversation
from lumen.errors import LumenError
from lumen.plugins.registry import make_pii_screener
from lumen.searchlinks import store
from lumen.searchlinks.config import Encoding, FilterDef
from lumen.searchlinks.links import (
    build_url,
    initial_selections,
    parse_link,
    personal_warning,
)
from lumen.searchlinks.offers import OFFERS, Offer

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/api/search-links", tags=["search links"])

User = Annotated[SignedIn, Depends(require_user)]
Admin = Annotated[SignedIn, Depends(require_admin)]
Conn = Annotated[asyncpg.Connection, Depends(db_connection)]

LINKS_PER_MINUTE = RateLimit(20, 60)
YES = frozenset(
    {"yes", "y", "yes please", "sure", "search online", "search a website", "search website"}
)
SEARCH_ON = re.compile(r"search (?:on|in) (.{1,200})")


class CardExpired(NotFound):
    code = "search_card_expired"


class PersonalTopic(LumenError):
    """The topic looks like a name, an ID or other personal data (or can't be checked)."""

    code = "search_link_personal_data"
    status = 422


class TooManyLinks(LumenError):
    code = "search_link_rate_limited"
    status = 429

    def __init__(self, seconds: int) -> None:
        super().__init__(f"Too many links. Please wait {seconds} seconds.")


class LinkSourceOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str


class OfferOut(BaseModel):
    """The same fields as the chat's `search_elsewhere` event."""

    offer_id: str
    prominent: bool
    query: str
    warning: str | None
    sources: list[LinkSourceOut]


class OptionOut(BaseModel):
    label: str
    value: str


class FilterOut(BaseModel):
    key: str
    label: str
    multi: bool
    options: list[OptionOut]
    selected: list[str]  # preselected by keyword rules; empty means "Any"


class OfferRef(BaseModel):
    conversation_id: uuid.UUID
    source_id: uuid.UUID


class CardOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    filters: list[FilterOut]
    languages: list[str]
    language: str
    query: str
    warning: str | None
    notice: str


class LinkIn(OfferRef):
    query: str = Field(default="", max_length=500)
    selections: dict[str, list[str]] = Field(default={}, max_length=50)
    lang: str | None = Field(default=None, max_length=20)


class LinkOut(BaseModel):
    url: str


class DismissIn(BaseModel):
    conversation_id: uuid.UUID


class DismissOut(BaseModel):
    offers_off: bool  # no more cards in this conversation


class ShortcutIn(BaseModel):
    conversation_id: uuid.UUID
    text: str = Field(min_length=1, max_length=300)
    offer_id: str | None = Field(default=None, max_length=100)


class ShortcutOut(BaseModel):
    offer: OfferOut | None  # None: not a shortcut here; send the text as a question
    source_id: uuid.UUID | None = None  # go straight to this site


class ParseIn(BaseModel):
    url: str = Field(min_length=10, max_length=8000)


class ParseOut(BaseModel):
    url_template: str
    approved_domains: list[str]
    encoding: Encoding
    filters: list[FilterDef]
    default_language: str
    example_query: str
    found: dict[str, list[str]]  # filter key -> values found in the pasted link
    notes: list[str]


def _offer(offer_id: str, user: SignedIn, conversation_id: uuid.UUID) -> Offer:
    offer = OFFERS.get(offer_id, user.id, conversation_id)
    if offer is None:  # unknown, expired, dismissed or someone else's: the same answer
        raise CardExpired("This card has expired. Ask your question again.")
    return offer


async def _source(
    conn: asyncpg.Connection, user: SignedIn, offer: Offer, source_id: uuid.UUID
) -> store.LinkSource:
    """The site, if it was on the card and the person may still use it (checked again)."""
    source = (
        await store.usable_source(conn, await principals_for(conn, user.id), source_id)
        if source_id in offer.source_ids
        else None
    )
    if source is None:
        raise NotFound("Search link source not found.")
    return source


async def _screener(request: Request) -> Any:
    """The personal-data screener, or None when it can't run (fail closed)."""
    try:
        return await asyncio.to_thread(make_pii_screener, settings_of(request))
    except Exception:
        log.warning("search_link_screen_failed")
        return None


async def _offer_out(conn: asyncpg.Connection, user: SignedIn, offer: Offer) -> OfferOut:
    sources = await store.usable_sources(conn, await principals_for(conn, user.id))
    by_id = {s.id: s for s in sources}
    usable = [by_id[i] for i in offer.source_ids if i in by_id]
    return OfferOut(
        offer_id=offer.id,
        prominent=offer.prominent,
        query=offer.topic,
        warning=None,
        sources=[
            LinkSourceOut(id=s.id, name=s.name, description=s.config.description) for s in usable
        ],
    )


@router.get("")
async def list_link_sources(user: User, conn: Conn) -> list[LinkSourceOut]:
    """The Search link sources the person may use, by name."""
    sources = await store.usable_sources(conn, await principals_for(conn, user.id))
    return [LinkSourceOut(id=s.id, name=s.name, description=s.config.description) for s in sources]


@router.post("/parse")
async def parse_pasted_link(body: ParseIn, _: Admin) -> ParseOut:
    """Propose settings from a search link copied from the site, for the admin to edit
    and confirm. Only the pasted text is read: the site is never contacted."""
    proposal = parse_link(body.url)
    return ParseOut(
        url_template=proposal.url_template,
        approved_domains=proposal.approved_domains,
        encoding=proposal.encoding,
        filters=proposal.filters,
        default_language=proposal.default_language,
        example_query=proposal.example_query,
        found=proposal.found,
        notes=proposal.notes,
    )


@router.post("/shortcut")
async def shortcut(body: ShortcutIn, user: User, conn: Conn) -> ShortcutOut:
    """Typed "yes" / "search online" (only while a card is open) or "search on <site>"
    (a site the person may use, by name). Anything else: `offer` is None."""
    await get_conversation(conn, body.conversation_id, user.id)  # 404 if not theirs
    text = " ".join(body.text.lower().split()).strip(" .!?")
    offer = OFFERS.get(body.offer_id, user.id, body.conversation_id) if body.offer_id else None
    if text in YES:
        return ShortcutOut(offer=await _offer_out(conn, user, offer) if offer else None)
    match = SEARCH_ON.fullmatch(text)
    if match is None:
        return ShortcutOut(offer=None)
    name = match.group(1).strip()
    sources = await store.usable_sources(conn, await principals_for(conn, user.id))
    source = next((s for s in sources if s.name.lower() == name), None)
    if source is None:
        return ShortcutOut(offer=None)
    if offer is None or source.id not in offer.source_ids:
        offer = OFFERS.create(
            user.id,
            body.conversation_id,
            offer.question if offer else "",
            offer.topic if offer else "",
            [source.id],
            prominent=True,
        )
        await audit.write(conn, user.id, "search_link.offered", target=f"source:{source.id}")
    return ShortcutOut(offer=await _offer_out(conn, user, offer), source_id=source.id)


@router.post("/offers/{offer_id}/card")
async def search_card(
    offer_id: str, body: OfferRef, request: Request, user: User, conn: Conn
) -> CardOut:
    """One site's topic and filter step: only its own filters, options preselected from
    the question by its keyword rules (else "Any"), the suggested topic and a warning
    when it looks like personal data."""
    offer = _offer(offer_id, user, body.conversation_id)
    source = await _source(conn, user, offer, body.source_id)
    config = source.config
    warning = (
        await asyncio.to_thread(personal_warning, offer.topic, await _screener(request))
        if offer.topic
        else None
    )
    selected = initial_selections(config, offer.question)
    return CardOut(
        id=source.id,
        name=source.name,
        description=config.description,
        filters=[
            FilterOut(
                key=f.key,
                label=f.label,
                multi=f.multi,
                options=[OptionOut(label=o.label, value=o.value) for o in f.options],
                selected=selected.get(f.key, []),
            )
            for f in config.filters
        ],
        languages=config.languages,
        language=config.default_language,
        query=offer.topic,
        warning=warning,
        notice=f"This text will be sent to {source.name} when the link opens.",
    )


@router.post("/offers/{offer_id}/link")
async def search_link(
    offer_id: str, body: LinkIn, request: Request, user: User, conn: Conn
) -> LinkOut:
    """The link for the chosen options and topic, built by the server from the site's
    template only (https, approved domains, a length cap, unknown options ignored).
    Refused when the topic looks like personal data or can't be checked."""
    offer = _offer(offer_id, user, body.conversation_id)
    source = await _source(conn, user, offer, body.source_id)
    wait = take([LINKS_PER_MINUTE], f"user:{user.id}")
    if wait:
        raise TooManyLinks(wait)
    if body.query.strip():
        warning = await asyncio.to_thread(personal_warning, body.query, await _screener(request))
        if warning is not None:
            raise PersonalTopic(warning)
    url = build_url(source.config, body.query, body.selections, body.lang)
    await audit.write(conn, user.id, "search_link.built", target=f"source:{source.id}")
    return LinkOut(url=url)


@router.post("/offers/{offer_id}/opened", status_code=204)
async def link_opened(offer_id: str, body: OfferRef, user: User, conn: Conn) -> Response:
    """Record that the person opened a link of this site (no text, options or link)."""
    offer = _offer(offer_id, user, body.conversation_id)
    source = await _source(conn, user, offer, body.source_id)
    await audit.write(conn, user.id, "search_link.opened", target=f"source:{source.id}")
    return Response(status_code=204)


@router.post("/offers/{offer_id}/dismiss")
async def dismiss(offer_id: str, body: DismissIn, user: User, conn: Conn) -> DismissOut:
    """The person said "No thanks": the card closes and isn't offered again
    for this question; after the second time,
    no more cards in this conversation (the only thing saved)."""
    offer = _offer(offer_id, user, body.conversation_id)
    off = OFFERS.dismiss(offer)
    if off:
        await conn.execute(
            "UPDATE conversations SET search_offers_off = true WHERE id = $1 AND user_id = $2",
            body.conversation_id,
            user.id,
        )
    await audit.write(conn, user.id, "search_link.dismissed")
    return DismissOut(offers_off=off)
