"""Logic of steps 6 and 7 that runs anywhere (no systemd, no models)."""

from __future__ import annotations

from pathlib import Path

import step6_profile
import step7_service


def test_unit_restarts_on_failure_and_listens_on_socket_only() -> None:
    text = step7_service.unit_text(Path("/opt/pg/bin"), Path("/d"), Path("/s"), 5499)
    assert "Restart=on-failure" in text
    assert (
        "ExecStart=/opt/pg/bin/postgres -D /d -p 5499 -k /s -c listen_addresses="
        in text.replace("\\", "/")
    )
    assert "LD_LIBRARY_PATH=/opt/pg/lib" in text.replace("\\", "/")
    assert "WantedBy=default.target" in text


def test_every_third_cycle_is_a_hard_kill() -> None:
    actions = [step7_service.action_for_cycle(n, 3) for n in range(1, 7)]
    assert actions == ["restart", "restart", "kill", "restart", "restart", "kill"]
    assert step7_service.action_for_cycle(3, 0) == "restart"


def test_summary_counts_and_detects_data_loss() -> None:
    cycles = [
        {"cycle": 1, "action": "restart", "rows_before": 10, "rows_after": 10,
         "ready_seconds": 0.5, "dump_seconds": 0.2, "dump_mb": 0.1, "restore_ok": True},
        {"cycle": 2, "action": "kill", "rows_before": 20, "rows_after": 20,
         "ready_seconds": 3.0, "dump_seconds": 0.3, "dump_mb": 0.2, "restore_ok": True},
    ]  # fmt: skip
    summary = step7_service.summarize(cycles, "2026-11-30T00:00:00Z", 24)
    assert summary["cycles"] == 2
    assert summary["clean_restarts"] == 1
    assert summary["hard_kills"] == 1
    assert summary["restores_ok"] == 2
    assert summary["recovery_after_kill_seconds"] == {"p50": 3.0, "max": 3.0}
    assert summary["data_lost"] is False
    assert summary["verdict"] == "ok"

    cycles.append({"cycle": 3, "action": "restart", "rows_before": 30, "rows_after": 25})
    assert step7_service.summarize(cycles, "x", 24)["data_lost"] is True
    cycles.append({"cycle": 4, "action": "kill", "error": "RuntimeError: not ready"})
    summary = step7_service.summarize(cycles, "x", 24)
    assert summary["verdict"] == "problems"
    assert summary["failures"] == ["cycle 4: RuntimeError: not ready"]


def test_memory_sampler_sees_this_process() -> None:
    sampler = step6_profile.MemorySampler()
    sampler.sample_once()
    assert sampler.peak_total_mb > 10
    assert sampler.min_available_mb > 0
    assert len(sampler.peak_by_pid) >= 1


def test_default_embedder_falls_back_to_design_default(monkeypatch, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(step6_profile.common, "RESULTS_DIR", tmp_path)
    assert step6_profile.default_embedder() == "microsoft/harrier-oss-v1-0.6b"
