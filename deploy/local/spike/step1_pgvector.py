"""Step 1: embedded Postgres (pgserver) + pgvector with a halfvec(1024) HNSW index.

Inserts random vectors with random `access` arrays and times the filtered vector
query from DESIGN §10.2. Also measures recall against an exact (no index) search.

    uv run python step1_pgvector.py            # 200k rows (task 0.4)
    uv run python step1_pgvector.py --rows 20000 --queries 20   # quick try
"""

from __future__ import annotations

import argparse
import asyncio
import random
import shutil
import statistics
import time

import asyncpg
import pgserver

import common

DIMS = 1024
ROLES = 50  # principals are role:r0 .. role:r49
BATCH = 20_000


def random_vector(rng: random.Random) -> str:
    """A random 1024-dimension vector in pgvector's text format."""
    return "[" + ",".join(f"{rng.uniform(-0.5, 0.5):.4f}" for _ in range(DIMS)) + "]"


def random_principals(rng: random.Random, count: int) -> list[str]:
    """`count` random distinct principals, like a user's roles."""
    return [f"role:r{i}" for i in rng.sample(range(ROLES), count)]


async def load_rows(conn: asyncpg.Connection, rows: int, vec_type: str) -> float:
    """Create the table and insert random rows in SQL; return seconds taken.

    vec_type is "halfvec" (DESIGN §5.2, pgvector >= 0.7) or "vector" (older pgvector).
    """
    await conn.execute("DROP TABLE IF EXISTS chunks")
    await conn.execute(
        f"CREATE TABLE chunks (id bigint PRIMARY KEY, access text[] NOT NULL, "
        f"embedding {vec_type}({DIMS}) NOT NULL)"
    )
    start = time.perf_counter()
    for first in range(1, rows + 1, BATCH):
        last = min(first + BATCH - 1, rows)
        # Each row: 1-3 random roles, and a random vector. "0*i" keeps the
        # subqueries correlated so every row gets new random values.
        await conn.execute(
            f"""
            INSERT INTO chunks
            SELECT i,
                   ARRAY(SELECT DISTINCT 'role:r' || floor(random() * {ROLES})::int
                         FROM generate_series(1, 1 + (i % 3) + 0 * i)),
                   ARRAY(SELECT random()::real - 0.5
                         FROM generate_series(1, {DIMS} + 0 * i))::vector::{vec_type}
            FROM generate_series({first}, {last}) AS i
            """
        )
        print(f"  inserted {last:,} / {rows:,} rows")
    return round(time.perf_counter() - start, 1)


async def build_indexes(conn: asyncpg.Connection, vec_type: str) -> dict[str, float]:
    """Build the HNSW and GIN indexes; return seconds for each."""
    await conn.execute("SET maintenance_work_mem = '1GB'")
    start = time.perf_counter()
    await conn.execute(
        "CREATE INDEX chunks_embedding_hnsw ON chunks "
        f"USING hnsw (embedding {vec_type}_cosine_ops) WITH (m = 16, ef_construction = 64)"
    )
    hnsw = round(time.perf_counter() - start, 1)
    start = time.perf_counter()
    await conn.execute("CREATE INDEX chunks_access_gin ON chunks USING gin (access)")
    gin = round(time.perf_counter() - start, 1)
    await conn.execute("ANALYZE chunks")
    return {"hnsw_build_seconds": hnsw, "gin_build_seconds": gin}


LIMIT = 40
QUERY_TEMPLATE = """
SELECT id FROM chunks
WHERE access && $2::text[]
ORDER BY embedding <=> $1::{vec_type}
LIMIT 40
"""
QUERY = QUERY_TEMPLATE.format(vec_type="halfvec")  # set in run() to match the table


async def time_queries(
    conn: asyncpg.Connection, rng: random.Random, queries: int, roles_per_user: int
) -> dict[str, float]:
    """Run the filtered query `queries` times; return latency statistics in ms.

    Also counts how many of the 40 requested rows come back: without pgvector's
    iterative scan, a selective access filter can return fewer (missed results).
    """
    timings, returned = [], []
    for _ in range(queries):
        vector, principals = random_vector(rng), random_principals(rng, roles_per_user)
        start = time.perf_counter()
        async with conn.transaction():
            await set_search_options(conn)
            rows = await conn.fetch(QUERY, vector, principals)
        timings.append((time.perf_counter() - start) * 1000)
        returned.append(len(rows))
    timings.sort()
    return {
        "roles_per_user": roles_per_user,
        "queries": queries,
        "p50_ms": round(statistics.median(timings), 1),
        "p95_ms": round(timings[int(len(timings) * 0.95) - 1], 1),
        "mean_ms": round(statistics.mean(timings), 1),
        "rows_returned_avg": round(statistics.mean(returned), 1),
        "queries_short_of_40": sum(n < LIMIT for n in returned),
    }


def version_at_least(version: str, minimum: tuple[int, int]) -> bool:
    """True if a "major.minor.patch" version string is at least `minimum`."""
    major, minor = (int(part) for part in version.split(".")[:2])
    return (major, minor) >= minimum


async def uses_vector_index(conn: asyncpg.Connection, rng: random.Random, roles: int) -> bool:
    """True if the planner uses the HNSW index for this filter (else exact scan)."""
    async with conn.transaction():
        await set_search_options(conn)
        plan = await conn.fetch(
            "EXPLAIN " + QUERY, random_vector(rng), random_principals(rng, roles)
        )
    return any("chunks_embedding_hnsw" in row[0] for row in plan)


async def set_search_options(conn: asyncpg.Connection) -> None:
    """The SET LOCAL lines from DESIGN §10.2 (iterative_scan needs pgvector >= 0.8)."""
    await conn.execute("SET LOCAL hnsw.ef_search = 100")
    try:
        async with conn.transaction():  # savepoint, so a failure doesn't end the transaction
            await conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
    except asyncpg.PostgresError:
        pass


async def recall(conn: asyncpg.Connection, rng: random.Random, samples: int) -> float:
    """Share of the exact top 40 that the index query also returns."""
    found = total = 0
    for _ in range(samples):
        vector, principals = random_vector(rng), random_principals(rng, 3)
        async with conn.transaction():
            await set_search_options(conn)
            approx = {r["id"] for r in await conn.fetch(QUERY, vector, principals)}
        async with conn.transaction():
            await conn.execute("SET LOCAL enable_indexscan = off")
            await conn.execute("SET LOCAL enable_bitmapscan = off")
            exact = {r["id"] for r in await conn.fetch(QUERY, vector, principals)}
        found += len(approx & exact)
        total += len(exact)
    return round(found / total, 3) if total else 0.0


async def run(rows: int, queries: int, recall_samples: int) -> dict[str, object]:
    """Start pgserver, load data, build indexes, time queries."""
    data_dir = common.WORK_DIR / "pgdata"
    shutil.rmtree(data_dir, ignore_errors=True)
    data_dir.mkdir(parents=True)

    with common.timer() as start_time:
        server = pgserver.get_server(data_dir, cleanup_mode="stop")
    server.psql("CREATE EXTENSION IF NOT EXISTS vector;")
    conn = await asyncpg.connect(server.get_uri())
    try:
        versions = await conn.fetchrow(
            "SELECT version() AS postgres, "
            "(SELECT extversion FROM pg_extension WHERE extname = 'vector') AS pgvector"
        )
        # Postgres silently accepts unknown dotted settings as placeholders, so
        # trying `SET hnsw.iterative_scan` proves nothing: decide by version.
        iterative_scan = version_at_least(versions["pgvector"], (0, 8))

        halfvec = bool(await conn.fetchval("SELECT to_regtype('halfvec') IS NOT NULL"))
        vec_type = "halfvec" if halfvec else "vector"
        global QUERY  # noqa: PLW0603 (one query text per run, matching the table)
        QUERY = QUERY_TEMPLATE.format(vec_type=vec_type)

        print(f"Postgres: {versions['postgres']}\npgvector: {versions['pgvector']}")
        print(f"halfvec: {halfvec}; iterative scan: {iterative_scan}; using {vec_type}({DIMS})")
        load_seconds = await load_rows(conn, rows, vec_type)
        index_seconds = await build_indexes(conn, vec_type)
        sizes = await conn.fetchrow(
            "SELECT pg_size_pretty(pg_table_size('chunks')) AS table_size, "
            "pg_size_pretty(pg_relation_size('chunks_embedding_hnsw')) AS hnsw_size"
        )
        rng = random.Random(42)
        await time_queries(conn, rng, 5, 3)  # warm-up
        latency = []
        for roles in (1, 3, 10):
            stats = await time_queries(conn, rng, queries, roles)
            stats["uses_hnsw_index"] = await uses_vector_index(conn, rng, roles)
            latency.append(stats)
        recall_40 = await recall(conn, rng, recall_samples)
    finally:
        await conn.close()

    return {
        "postgres_version": versions["postgres"],
        "pgvector_version": versions["pgvector"],
        "halfvec_supported": halfvec,
        "vector_type_used": f"{vec_type}({DIMS})",
        "iterative_scan_supported": iterative_scan,
        "pgserver_start_seconds": start_time["seconds"],
        "rows": rows,
        "insert_seconds": load_seconds,
        **index_seconds,
        "table_size": sizes["table_size"],
        "hnsw_index_size": sizes["hnsw_size"],
        "query_latency": latency,
        "recall_at_40_vs_exact": recall_40,
        "recall_samples": recall_samples,
        "peak_memory_mb_client": common.peak_memory_mb(),
    }


def main() -> None:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rows", type=int, default=200_000)
    parser.add_argument("--queries", type=int, default=100)
    parser.add_argument("--recall-samples", type=int, default=10)
    args = parser.parse_args()
    result = asyncio.run(run(args.rows, args.queries, args.recall_samples))
    common.save_result("step1_pgvector", result)


if __name__ == "__main__":
    main()
