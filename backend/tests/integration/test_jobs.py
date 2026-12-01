"""Job queue and scheduler on a real Postgres (task 1.2 Check, DESIGN §7)."""

from __future__ import annotations

import asyncio
import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest

from lumen.config import Settings
from lumen.db.migrate import migrate
from lumen.jobs import queue, registry, scheduler
from lumen.jobs.worker import WorkerOptions, run_worker

FAST = WorkerOptions(
    poll_seconds=0.05, backoff_seconds=0, stale_after_seconds=1, housekeeping_seconds=0.2
)


@pytest.fixture
def db(fresh_database: str) -> str:
    migrate(fresh_database, "head", role="lumen_migrator")
    return fresh_database


@pytest.fixture
def kind() -> Iterator[str]:
    """A job kind of its own for each test; its handler is removed afterwards."""
    name = f"test_{uuid.uuid4().hex[:8]}"
    yield name
    registry.HANDLERS.pop(name, None)


async def connect(db: str) -> asyncpg.Connection:
    return await asyncpg.connect(db)


async def rows(db: str, sql: str, *args: Any) -> list[asyncpg.Record]:
    conn = await connect(db)
    try:
        return list(await conn.fetch(sql, *args))
    finally:
        await conn.close()


async def run_workers(db: str, count: int, until: Any, limit_seconds: float = 60) -> None:
    """Run `count` workers until `until()` is true (or fail after `limit_seconds`)."""
    stop = asyncio.Event()
    tasks = [
        asyncio.create_task(run_worker(Settings(), stop, options=FAST, dsn=db, worker_id=f"w{i}"))
        for i in range(count)
    ]
    try:
        async with asyncio.timeout(limit_seconds):
            while not await until():
                await asyncio.sleep(0.05)
    finally:
        stop.set()
        await asyncio.gather(*tasks)


async def enqueue_many(db: str, kind: str, payloads: list[dict[str, Any]]) -> None:
    conn = await connect(db)
    try:
        for payload in payloads:
            await queue.enqueue(conn, kind, payload)
    finally:
        await conn.close()


async def count_status(db: str, kind: str, status: str) -> int:
    conn = await connect(db)
    try:
        value: int = await conn.fetchval(
            "SELECT count(*) FROM jobs WHERE kind = $1 AND status = $2", kind, status
        )
        return value
    finally:
        await conn.close()


# --- The Check ------------------------------------------------------------------------------


def test_check_1000_jobs_with_4_workers_each_run_exactly_once(db: str, kind: str) -> None:
    runs: Counter[int] = Counter()

    @registry.job(kind, concurrency=4)
    async def record(payload: dict[str, Any], ctx: Any) -> None:
        runs[payload["n"]] += 1

    async def scenario() -> None:
        await enqueue_many(db, kind, [{"n": n} for n in range(1000)])

        async def all_done() -> bool:
            return await count_status(db, kind, "done") == 1000

        await run_workers(db, 4, all_done, limit_seconds=120)

    asyncio.run(scenario())
    assert len(runs) == 1000
    assert set(runs.values()) == {1}


def test_check_failing_twice_then_succeeding_ends_done_with_3_attempts(db: str, kind: str) -> None:
    calls: list[int] = []

    @registry.job(kind)
    async def flaky(payload: dict[str, Any], ctx: Any) -> None:
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("temporary problem")

    async def scenario() -> None:
        await enqueue_many(db, kind, [{}])

        async def done() -> bool:
            return await count_status(db, kind, "done") == 1

        await run_workers(db, 1, done)

    asyncio.run(scenario())
    (job,) = asyncio.run(rows(db, "SELECT status, attempts FROM jobs WHERE kind = $1", kind))
    assert (job["status"], job["attempts"]) == ("done", 3)


def test_check_always_failing_ends_failed_after_5(db: str, kind: str) -> None:
    @registry.job(kind)
    async def broken(payload: dict[str, Any], ctx: Any) -> None:
        raise ValueError("always wrong")

    async def scenario() -> None:
        await enqueue_many(db, kind, [{}])

        async def failed() -> bool:
            return await count_status(db, kind, "failed") == 1

        await run_workers(db, 1, failed)

    asyncio.run(scenario())
    (job,) = asyncio.run(
        rows(db, "SELECT status, attempts, last_error FROM jobs WHERE kind = $1", kind)
    )
    assert (job["status"], job["attempts"]) == ("failed", 5)
    assert "ValueError: always wrong" in job["last_error"]


def test_check_a_killed_workers_job_runs_again_after_the_lock_timeout(db: str, kind: str) -> None:
    runs: list[int] = []

    @registry.job(kind)
    async def work(payload: dict[str, Any], ctx: Any) -> None:
        runs.append(1)

    async def scenario() -> None:
        await enqueue_many(db, kind, [{}])
        # A worker takes the job and "dies": the row stays `running`, locked by it.
        conn = await connect(db)
        try:
            taken = await queue.take(conn, "dead-worker", [kind])
            assert taken is not None and taken.status == "running"
        finally:
            await conn.close()

        async def done() -> bool:
            return await count_status(db, kind, "done") == 1

        await run_workers(db, 1, done)  # stale_after_seconds=1 in FAST

    asyncio.run(scenario())
    (job,) = asyncio.run(
        rows(db, "SELECT status, attempts, locked_by FROM jobs WHERE kind = $1", kind)
    )
    assert runs == [1]
    assert job["status"] == "done" and job["attempts"] == 2 and job["locked_by"] != "dead-worker"


def test_check_duplicate_unique_key_while_queued_gives_one_job(db: str, kind: str) -> None:
    async def scenario() -> list[int | None]:
        conn = await connect(db)
        try:
            first = await queue.enqueue(conn, kind, {"doc": 1}, unique_key="process_document:1")
            second = await queue.enqueue(conn, kind, {"doc": 1}, unique_key="process_document:1")
            return [first, second]
        finally:
            await conn.close()

    first, second = asyncio.run(scenario())
    assert first is not None and second is None
    assert len(asyncio.run(rows(db, "SELECT id FROM jobs WHERE kind = $1", kind))) == 1


# --- More behaviour -------------------------------------------------------------------------


def test_unique_key_can_be_used_again_once_the_job_is_done(db: str) -> None:
    async def scenario() -> int | None:
        conn = await connect(db)
        try:
            job_id = await queue.enqueue(conn, "x", {}, unique_key="k")
            await conn.execute("UPDATE jobs SET status = 'done' WHERE id = $1", job_id)
            return await queue.enqueue(conn, "x", {}, unique_key="k")
        finally:
            await conn.close()

    assert asyncio.run(scenario()) is not None


def test_higher_priority_runs_first(db: str) -> None:
    async def scenario() -> list[str]:
        conn = await connect(db)
        try:
            await queue.enqueue(conn, "x", {"name": "low"})
            await queue.enqueue(conn, "x", {"name": "high"}, priority=10)
            order = []
            for _ in range(2):
                job = await queue.take(conn, "w", ["x"])
                assert job is not None
                order.append(job.payload["name"])
            return order
        finally:
            await conn.close()

    assert asyncio.run(scenario()) == ["high", "low"]


def test_jobs_without_a_handler_are_left_alone(db: str, kind: str) -> None:
    @registry.job(kind)
    async def mine(payload: dict[str, Any], ctx: Any) -> None:
        return None

    async def scenario() -> None:
        await enqueue_many(db, "nobody_handles_this", [{}])
        await enqueue_many(db, kind, [{}])

        async def done() -> bool:
            return await count_status(db, kind, "done") == 1

        await run_workers(db, 1, done)

    asyncio.run(scenario())
    assert asyncio.run(count_status(db, "nobody_handles_this", "queued")) == 1


def test_scheduler_enqueues_due_schedules_once_and_moves_next_run(db: str) -> None:
    async def scenario() -> tuple[int, datetime]:
        conn = await connect(db)
        try:
            await conn.execute(
                "INSERT INTO schedules (name, cron, kind, payload, next_run_at) "
                "VALUES ('cleanup', '*/5 * * * *', 'cleanup', '{}', now() - interval '1 minute')"
            )
            other = await connect(db)
            try:  # two workers tick at the same moment: the advisory lock lets one through
                await asyncio.gather(scheduler.tick(conn), scheduler.tick(other))
            finally:
                await other.close()
            jobs = await conn.fetchval("SELECT count(*) FROM jobs WHERE kind = 'cleanup'")
            next_run = await conn.fetchval(
                "SELECT next_run_at FROM schedules WHERE name = 'cleanup'"
            )
            return jobs, next_run
        finally:
            await conn.close()

    jobs, next_run = asyncio.run(scenario())
    assert jobs == 1
    assert next_run > datetime.now(UTC)
    assert next_run.minute % 5 == 0


def test_cleanup_deletes_old_done_and_failed_jobs(db: str) -> None:
    async def scenario() -> list[str]:
        conn = await connect(db)
        try:
            await conn.execute(
                "INSERT INTO jobs (kind, payload, status, finished_at) VALUES "
                "('a', '{}', 'done', now() - interval '8 days'),"
                "('b', '{}', 'done', now() - interval '1 day'),"
                "('c', '{}', 'failed', now() - interval '31 days'),"
                "('d', '{}', 'failed', now() - interval '10 days')"
            )
            await queue.clean_up(conn)
            return [r["kind"] for r in await conn.fetch("SELECT kind FROM jobs ORDER BY kind")]
        finally:
            await conn.close()

    assert asyncio.run(scenario()) == ["b", "d"]


def test_notify_wakes_a_worker_before_the_poll(db: str, kind: str) -> None:
    started: list[datetime] = []

    @registry.job(kind)
    async def note(payload: dict[str, Any], ctx: Any) -> None:
        started.append(datetime.now(UTC))

    async def scenario() -> timedelta:
        stop = asyncio.Event()
        slow_poll = WorkerOptions(poll_seconds=30, backoff_seconds=0, housekeeping_seconds=30)
        task = asyncio.create_task(run_worker(Settings(), stop, options=slow_poll, dsn=db))
        await asyncio.sleep(1.0)  # let it start listening
        sent = datetime.now(UTC)
        await enqueue_many(db, kind, [{}])
        try:
            async with asyncio.timeout(10):
                while not started:
                    await asyncio.sleep(0.02)
        finally:
            stop.set()
            await task
        return started[0] - sent

    assert asyncio.run(scenario()) < timedelta(seconds=5)


def test_worker_without_a_database_keeps_trying_and_stops_cleanly() -> None:
    async def scenario() -> None:
        stop = asyncio.Event()
        task = asyncio.create_task(
            run_worker(Settings(), stop, options=FAST, dsn="postgresql://nobody@127.0.0.1:1/none")
        )
        await asyncio.sleep(0.5)
        stop.set()
        async with asyncio.timeout(10):
            await task

    asyncio.run(scenario())
