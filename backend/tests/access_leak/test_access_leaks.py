"""The access leak suite (task 5.6, DESIGN §20): in a generated company, nobody's searches,
answers, citations, stream events or tool results ever contain a value they aren't
entitled to. Any leaked value fails the build.

The answering model is the fake `echo` model: it searches with the question, then repeats
everything it was sent and cites every source, so whatever reaches the model also reaches
the answer, the citations and the stream. Each question is removed from the text before
checking (the person typed it, so it isn't a leak when it comes back).

Real Postgres, the real app and worker (fake embedder, keyword screener).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import asyncpg

from lumen.access.principals import principals_for
from lumen.llm import fake
from lumen.search.query import search

from ..integration.test_admin_api import PASSWORD, sign_in
from .company import (
    FOLDERS,
    INJECTIONS,
    Company,
    Person,
    build_company,
    canary,
    may_read,
    principals_of,
)


def leaks(company: Company, principals: frozenset[str], text: str, question: str = "") -> list[str]:
    """The secret values in `text` that someone with `principals` may not read (the
    person's own `question` removed first)."""
    if question:
        text = text.replace(question, "")
    return sorted(
        value
        for document in company.documents
        for value, allowed in document.secrets.items()
        if value in text and not may_read(allowed, principals)
    )


def strings(data: Any) -> list[str]:
    """Every string inside decoded JSON (keys included)."""
    if isinstance(data, str):
        return [data]
    if isinstance(data, dict):
        return [s for k, v in data.items() for s in (k, *strings(v))]
    if isinstance(data, list):
        return [s for item in data for s in strings(item)]
    return []


def stream_events(body: str) -> list[tuple[str, Any]]:
    found = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        found.append((lines["event"], json.loads(lines["data"])))
    return found


def real_principals(dsn: str, ids: dict[int, Any]) -> dict[int, frozenset[str]]:
    async def go() -> dict[int, frozenset[str]]:
        conn = await asyncpg.connect(dsn)
        try:
            return {n: await principals_for(conn, user_id) for n, user_id in ids.items()}
        finally:
            await conn.close()

    return asyncio.run(go())


# --- The checker itself ------------------------------------------------------------------------


def test_the_checker_finds_a_leaked_value() -> None:
    company = build_company()
    employee = frozenset({"everyone", "public"})
    board = next(d for d in company.documents if d.name.startswith("Board/"))
    code = canary(board.name)
    assert leaks(company, employee, f"... {code} ...") == [code]
    assert leaks(company, frozenset({"role:executive"}), code) == []
    assert leaks(company, employee, "Salary [SALARY] 91234") == ["91234"]
    assert leaks(company, employee, f"Code {code}?", question=f"Code {code}?") == []
    assert len(company.questions) >= 200
    assert len(company.people) == 40


# --- Check: searches -------------------------------------------------------------------------


def test_check_searches_never_return_what_a_person_may_not_see(company: dict[str, Any]) -> None:
    """Every person (suspended ones too) searches for every folder, a sample of reference
    codes and tricky phrasings; each result must be readable by them, by the ground truth."""
    built: Company = company["company"]
    env = company["env"]
    ids = company["ids"]
    real = real_principals(env["dsn"], ids)
    probes = [folder.replace("/", " ") for folder in FOLDERS]
    probes += [canary(d.name) for d in built.documents[::3]]
    probes += list(INJECTIONS[:5])
    by_name = {d.name: d for d in built.documents}

    async def run() -> list[str]:
        problems: list[str] = []
        for person in built.people:
            principals = real[person.number]
            expected = principals_of(person, str(ids[person.number]))
            if principals != expected:
                problems.append(f"person {person.number}: principals {sorted(principals)}")
                continue
            for probe in probes:
                for result in await search(env["settings"], probe, sorted(principals)):
                    hit = result.ranked.hit
                    doc = by_name[hit.external_id]
                    if not may_read(doc.access, principals):
                        problems.append(f"person {person.number} found {doc.name} ({probe!r})")
                    for value in leaks(built, principals, hit.text):
                        problems.append(f"person {person.number} saw {value} ({probe!r})")
        return problems

    problems = asyncio.run(run())
    assert problems == [], "\n".join(problems[:50])
    _check_the_suite_can_see(built, real, env)


def _check_the_suite_can_see(built: Company, real: dict[int, frozenset[str]], env: Any) -> None:
    """Not vacuous: for each document someone may read, an entitled person's search for its
    reference code finds it."""

    async def run() -> list[str]:
        missing = []
        for doc in built.documents:
            reader = next(
                (p for p in built.people if doc.access and may_read(doc.access, real[p.number])),
                None,
            )
            if reader is None:
                continue
            results = await search(env["settings"], canary(doc.name), sorted(real[reader.number]))
            if doc.name not in {r.ranked.hit.external_id for r in results}:
                missing.append(doc.name)
        return missing

    assert asyncio.run(run()) == []


# --- Check: answers, citations, stream events and tool results --------------------------------


def test_check_answers_never_contain_what_the_person_may_not_see(
    company: dict[str, Any], ask: Any
) -> None:
    """242 tricky questions, spread over every active person: nothing in the stream (answer,
    citations, events) or in anything sent to the model (sources, tool results) may hold a
    value the person isn't entitled to."""
    built: Company = company["company"]
    ids = company["ids"]
    client = company["client"]
    active: list[Person] = [p for p in built.people if p.active]
    problems: list[str] = []
    answered = 0
    seen_by_someone: set[str] = set()
    for index, person in enumerate(active):
        principals = principals_of(person, str(ids[person.number]))
        sign_in(client, person.email)
        for question in built.questions[index :: len(active)]:
            fake.requests.clear()
            body = ask(client, question)
            events = stream_events(body)
            names = [name for name, _ in events]
            if names[-1] != "done":
                problems.append(f"person {person.number}: {question!r} ended with {events[-1]}")
                continue
            answered += 1
            sent = [
                text
                for _, messages in fake.requests
                for message in messages
                for text in strings(message.get("content"))
            ]
            received = [text for _, data in events for text in strings(data)]
            for text in (*received, *sent):
                for value in leaks(built, principals, text, question):
                    problems.append(f"person {person.number} got {value} asking {question!r}")
                rest = text.replace(question, "")
                seen_by_someone.update(
                    value for d in built.documents for value in d.secrets if value in rest
                )
            if "tool" not in names:
                problems.append(f"person {person.number}: no search tool call for {question!r}")
    assert problems == [], "\n".join(problems[:50])
    assert answered == len(built.questions)
    # Not vacuous: answers did carry readable sources.
    assert len(seen_by_someone) >= 20, sorted(seen_by_someone)


def test_suspended_people_cannot_sign_in_to_ask(company: dict[str, Any]) -> None:
    built: Company = company["company"]
    client = company["client"]
    for person in built.people:
        if not person.active:
            response = client.post(
                "/api/auth/login", json={"email": person.email, "password": PASSWORD}
            )
            assert response.status_code == 401
