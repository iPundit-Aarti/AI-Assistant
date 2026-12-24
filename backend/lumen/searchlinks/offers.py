"""Open "Search a website" cards (pilot, 2026-12-24), kept in the API process's memory
only (`lumen serve` runs one API process), never in the database.

A card's ID is random and tied to one person and one conversation; it expires after
`TTL_SECONDS`. The question is held only so the card can preselect filters and suggest a
topic, and goes when the card expires. Dismissals are counted per conversation here; the
second one sets the conversation's `search_offers_off` boolean (the only thing saved).
"""

from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

TTL_SECONDS = 30 * 60
MAX_DISMISSALS = 2


@dataclass
class Offer:
    id: str
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    question: str
    topic: str
    prominent: bool
    source_ids: list[uuid.UUID]
    expires_at: float
    dismissed: bool = field(default=False)


def _key(conversation_id: uuid.UUID, question: str) -> str:
    text = " ".join(question.lower().split())
    return f"{conversation_id}:{hashlib.sha256(text.encode()).hexdigest()}"


class Offers:
    """The open cards, per process."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._offers: dict[str, Offer] = {}
        self._dismissals: dict[uuid.UUID, int] = {}
        self._dismissed_questions: dict[str, float] = {}

    def _purge(self) -> None:
        now = self._clock()
        for offer_id in [k for k, o in self._offers.items() if o.expires_at <= now]:
            del self._offers[offer_id]
        for key in [k for k, t in self._dismissed_questions.items() if t <= now]:
            del self._dismissed_questions[key]

    def create(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        question: str,
        topic: str,
        source_ids: list[uuid.UUID],
        *,
        prominent: bool,
    ) -> Offer:
        """A new card for this person and conversation."""
        self._purge()
        offer = Offer(
            id=secrets.token_urlsafe(18),
            user_id=user_id,
            conversation_id=conversation_id,
            question=question,
            topic=topic,
            prominent=prominent,
            source_ids=source_ids,
            expires_at=self._clock() + TTL_SECONDS,
        )
        self._offers[offer.id] = offer
        return offer

    def get(self, offer_id: str, user_id: uuid.UUID, conversation_id: uuid.UUID) -> Offer | None:
        """The card, or None when it is unknown, expired, dismissed or someone else's."""
        offer = self._offers.get(offer_id)
        if (
            offer is None
            or offer.expires_at <= self._clock()
            or offer.dismissed
            or offer.user_id != user_id
            or offer.conversation_id != conversation_id
        ):
            return None
        return offer

    def was_dismissed(self, conversation_id: uuid.UUID, question: str) -> bool:
        """The person already said "No thanks" to a card for this question."""
        self._purge()
        return _key(conversation_id, question) in self._dismissed_questions

    def dismiss(self, offer: Offer) -> bool:
        """Close the card; True when this was the conversation's second dismissal."""
        offer.dismissed = True
        self._dismissed_questions[_key(offer.conversation_id, offer.question)] = (
            self._clock() + 24 * 3600
        )
        count = self._dismissals.get(offer.conversation_id, 0) + 1
        self._dismissals[offer.conversation_id] = count
        return count >= MAX_DISMISSALS

    def clear(self) -> None:
        """Forget everything (tests)."""
        self._offers.clear()
        self._dismissals.clear()
        self._dismissed_questions.clear()


OFFERS = Offers()
