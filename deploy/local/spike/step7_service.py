"""Step 7: pgserver's PostgreSQL as a systemd service (DESIGN §21.3).

Decides whether the `small` profile may use embedded Postgres in production.
Runs pgserver's own PostgreSQL binaries as a systemd *user* service; then, for
`--hours`, repeats a cycle: write rows, take a `pg_dump` backup, check it by
restoring it into a scratch database, and restart the service (a clean restart,
or every `--kill-every`th cycle a hard kill that systemd must recover from).
Results are saved after every cycle, so stopping early still leaves a result.

    uv run python step7_service.py setup            # create data folder, install and start
    uv run python step7_service.py run --hours 24   # inside tmux
    uv run python step7_service.py teardown         # stop and remove the service

Linux only. A user service keeps running after you log out only if "lingering"
is on for your user: `sudo loginctl enable-linger $USER` (setup tells you).
"""

from __future__ import annotations

import argparse
import getpass
import os
import shutil
import statistics
import subprocess  # noqa: S404  (runs PostgreSQL and systemctl with fixed arguments)
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import common

UNIT = "lumen-spike-pg.service"
PORT = 5499
STATE = common.WORK_DIR / "pg7"
DATA = STATE / "data"
SOCKET = STATE / "socket"
DUMPS = STATE / "dumps"
UNIT_FILE = Path.home() / ".config" / "systemd" / "user" / UNIT
ROWS_PER_CYCLE = 1000


def bin_dir() -> Path:
    """Folder with pgserver's PostgreSQL programs (postgres, initdb, pg_dump...)."""
    from pgserver._commands import POSTGRES_BIN_PATH  # noqa: PLC0415 (only needed here)

    return Path(POSTGRES_BIN_PATH)


def unit_text(binaries: Path, data: Path, socket: Path, port: int) -> str:
    """The systemd unit: restart on failure, fast shutdown, local socket only."""
    lib = binaries.parent / "lib"
    return f"""[Unit]
Description=Lumen spike: pgserver PostgreSQL (task 0.4 step 7)

[Service]
Type=simple
Environment=LD_LIBRARY_PATH={lib}
ExecStart={binaries / "postgres"} -D {data} -p {port} -k {socket} -c listen_addresses=
Restart=on-failure
RestartSec=2
KillMode=mixed
KillSignal=SIGINT
TimeoutStopSec=60

[Install]
WantedBy=default.target
"""


def action_for_cycle(cycle: int, kill_every: int) -> str:
    """'kill' every `kill_every`th cycle (1-based), otherwise 'restart'."""
    return "kill" if kill_every and cycle % kill_every == 0 else "restart"


def summarize(cycles: list[dict[str, Any]], started: str, hours: float) -> dict[str, Any]:
    """Totals and timings over all cycles so far."""

    def stats(key: str, rows: list[dict[str, Any]]) -> dict[str, float | None]:
        values = sorted(r[key] for r in rows if r.get(key) is not None)
        if not values:
            return {"p50": None, "max": None}
        return {"p50": round(statistics.median(values), 2), "max": round(values[-1], 2)}

    kills = [c for c in cycles if c["action"] == "kill"]
    restarts = [c for c in cycles if c["action"] == "restart"]
    failures = [f"cycle {c['cycle']}: {c['error']}" for c in cycles if c.get("error")]
    return {
        "started": started,
        "hours_planned": hours,
        "cycles": len(cycles),
        "clean_restarts": len(restarts),
        "hard_kills": len(kills),
        "failures": failures,
        "data_lost": any(c.get("rows_after", 0) < c.get("rows_before", 0) for c in cycles),
        "restores_ok": sum(1 for c in cycles if c.get("restore_ok")),
        "restart_seconds": stats("ready_seconds", restarts),
        "recovery_after_kill_seconds": stats("ready_seconds", kills),
        "dump_seconds": stats("dump_seconds", cycles),
        "last_dump_mb": cycles[-1].get("dump_mb") if cycles else None,
        "rows": cycles[-1].get("rows_after") if cycles else 0,
        "verdict": "ok" if cycles and not failures else "problems" if failures else "not run",
    }


# --- helpers that talk to systemd and PostgreSQL --------------------------------------------


def run(command: list[str], **kwargs: Any) -> str:
    """Run a command; return stdout; raise with stderr if it fails."""
    result = subprocess.run(command, capture_output=True, text=True, check=False, **kwargs)  # noqa: S603
    if result.returncode != 0:
        raise RuntimeError(f"{Path(command[0]).name} failed: {result.stderr.strip()[:300]}")
    return result.stdout


def systemctl(*args: str) -> str:
    """systemctl --user ..."""
    return run(["systemctl", "--user", *args])


def sql(statement: str, database: str = "postgres") -> str:
    """Run one SQL statement through pgserver's psql; return the bare result."""
    command = [str(bin_dir() / "psql"), "-h", str(SOCKET), "-p", str(PORT), "-U", "postgres"]
    return run([*command, "-d", database, "-tAqc", statement]).strip()


def wait_ready(timeout: float = 120) -> float:
    """Seconds until PostgreSQL accepts connections; raises after `timeout`."""
    start = time.perf_counter()
    isready = [str(bin_dir() / "pg_isready"), "-h", str(SOCKET), "-p", str(PORT), "-U", "postgres"]
    while time.perf_counter() - start < timeout:
        if subprocess.run(isready, capture_output=True, check=False).returncode == 0:  # noqa: S603
            return round(time.perf_counter() - start, 2)
        time.sleep(0.2)
    raise RuntimeError(f"PostgreSQL not ready after {timeout:g} s")


def row_count() -> int:
    """Rows in the test table."""
    return int(sql("SELECT count(*) FROM spike_rows"))


# --- commands -------------------------------------------------------------------------------


def setup() -> None:
    """Create the data folder, install the unit, start it, create the test table."""
    if not sys.platform.startswith("linux"):
        raise SystemExit("Step 7 needs Linux with systemd.")
    SOCKET.mkdir(parents=True, exist_ok=True)
    DUMPS.mkdir(parents=True, exist_ok=True)
    if not (DATA / "PG_VERSION").exists():
        DATA.mkdir(parents=True, exist_ok=True)
        run([str(bin_dir() / "initdb"), "-D", str(DATA), "-U", "postgres", "--auth=trust",
             "--encoding=utf8"])  # fmt: skip
        print(f"Created data folder {DATA}")
    UNIT_FILE.parent.mkdir(parents=True, exist_ok=True)
    UNIT_FILE.write_text(unit_text(bin_dir(), DATA, SOCKET, PORT), encoding="utf-8")
    systemctl("daemon-reload")
    systemctl("enable", "--now", UNIT)
    print(f"Service {UNIT} started; ready in {wait_ready()} s")
    sql("CREATE EXTENSION IF NOT EXISTS vector")
    sql("CREATE TABLE IF NOT EXISTS spike_rows (id bigserial PRIMARY KEY, "
        "at timestamptz NOT NULL DEFAULT now(), embedding vector(3) NOT NULL)")  # fmt: skip
    print(f"pgvector {sql("SELECT extversion FROM pg_extension WHERE extname = 'vector'")}; "
          f"{row_count()} rows")  # fmt: skip
    linger = run(["loginctl", "show-user", getpass.getuser(), "-p", "Linger"]).strip()
    if linger != "Linger=yes":
        print("\nNOTE: lingering is off, so the service stops when you log out.")
        print("      Turn it on with:  sudo loginctl enable-linger $USER")
        print("      (or keep an SSH session with tmux open for the whole run)")


def one_cycle(cycle: int, kill_every: int) -> dict[str, Any]:
    """Write rows, back up, check the backup, then restart or kill the service."""
    action = action_for_cycle(cycle, kill_every)
    result: dict[str, Any] = {"cycle": cycle, "action": action, "at": datetime.now(UTC).isoformat()}
    try:
        sql(f"INSERT INTO spike_rows (embedding) SELECT ARRAY[random(), random(), random()]"
            f"::vector FROM generate_series(1, {ROWS_PER_CYCLE})")  # fmt: skip
        result["rows_before"] = row_count()

        dump = DUMPS / f"cycle-{cycle:04d}.dump"
        start = time.perf_counter()
        run([str(bin_dir() / "pg_dump"), "-h", str(SOCKET), "-p", str(PORT), "-U", "postgres",
             "-Fc", "-f", str(dump), "postgres"])  # fmt: skip
        result["dump_seconds"] = round(time.perf_counter() - start, 2)
        result["dump_mb"] = round(dump.stat().st_size / 1024 / 1024, 2)

        sql("DROP DATABASE IF EXISTS restore_check")
        sql("CREATE DATABASE restore_check")
        run([str(bin_dir() / "pg_restore"), "-h", str(SOCKET), "-p", str(PORT), "-U", "postgres",
             "-d", "restore_check", str(dump)])  # fmt: skip
        restored = int(sql("SELECT count(*) FROM spike_rows", database="restore_check"))
        result["restore_ok"] = restored == result["rows_before"]
        sql("DROP DATABASE restore_check")
        for old in sorted(DUMPS.glob("cycle-*.dump"))[:-3]:  # keep the last three backups
            old.unlink()

        if action == "kill":
            systemctl("kill", "--signal=SIGKILL", "--kill-whom=main", UNIT)
            time.sleep(1)  # let systemd notice before checking
        else:
            systemctl("restart", UNIT)
        result["ready_seconds"] = wait_ready()
        result["rows_after"] = row_count()
        result["service_restarts_so_far"] = int(
            systemctl("show", UNIT, "-p", "NRestarts", "--value").strip() or 0
        )
    except Exception as error:  # record and carry on: the point is to find failures
        result["error"] = f"{type(error).__name__}: {error}"
        print(f"cycle {cycle}: {result['error']}", flush=True)
    return result


def run_cycles(hours: float, interval_minutes: float, kill_every: int) -> None:
    """Repeat cycles until `hours` have passed; save the summary after each one."""
    started = datetime.now(UTC).isoformat()
    deadline = time.monotonic() + hours * 3600
    cycles: list[dict[str, Any]] = []
    cycle = 0
    while time.monotonic() < deadline:
        cycle += 1
        cycles.append(one_cycle(cycle, kill_every))
        print({k: v for k, v in cycles[-1].items() if k != "at"}, flush=True)
        common.save_result(
            "step7_service",
            {
                **summarize(cycles, started, hours),
                "postgres": sql("SHOW server_version"),
                "unit": unit_text(bin_dir(), DATA, SOCKET, PORT),
                "cycle_log": cycles[-50:],
            },
        )
        time.sleep(max(0.0, min(interval_minutes * 60, deadline - time.monotonic())))


def teardown(delete_data: bool) -> None:
    """Stop and remove the service; optionally delete the data folder."""
    try:
        systemctl("disable", "--now", UNIT)
    except RuntimeError as error:
        print(error)
    UNIT_FILE.unlink(missing_ok=True)
    systemctl("daemon-reload")
    if delete_data:
        shutil.rmtree(STATE, ignore_errors=True)
    print("Service removed" + (" and data deleted" if delete_data else ""))


def main() -> None:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup")
    running = commands.add_parser("run")
    running.add_argument("--hours", type=float, default=24)
    running.add_argument("--interval-minutes", type=float, default=10)
    running.add_argument("--kill-every", type=int, default=3, help="hard kill every Nth cycle")
    removing = commands.add_parser("teardown")
    removing.add_argument("--delete-data", action="store_true")
    args = parser.parse_args()
    os.environ.setdefault("PGCONNECT_TIMEOUT", "10")
    if args.command == "setup":
        setup()
    elif args.command == "run":
        run_cycles(args.hours, args.interval_minutes, args.kill_every)
    else:
        teardown(args.delete_data)


if __name__ == "__main__":
    main()
