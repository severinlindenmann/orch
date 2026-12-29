"""One time budget per look (a hung df or ps never stalls the loop) and `orch monitor doctor`."""

import json
import threading
import time

from orch_monitor import api, cli, loop, store
from orch_monitor import sample as sample_mod
from orch_monitor.sample import Disk, Sample


class _Done:
    returncode, stdout = 0, "ok"


def test_a_tool_that_hangs_is_cut_off_and_named_and_the_look_goes_on(monkeypatch):
    release = threading.Event()

    def fake_run(argv, **kw):
        if argv[0].endswith("df"):
            release.wait(5)  # a hung df: not even the subprocess timeout frees it
        return _Done()

    monkeypatch.setattr(sample_mod, "_run", fake_run)
    monkeypatch.setattr(sample_mod, "_stuck", {})
    token = sample_mod._budget.set(sample_mod.Budget(5))
    try:
        t0 = time.monotonic()
        assert sample_mod._out(["df", "-kP"], timeout=0.2) == ""
        assert time.monotonic() - t0 < 2
        assert sample_mod._out(["df", "-kP"]) == ""  # still stuck from the earlier look: not started again
        b = sample_mod._budget.get()
    finally:
        sample_mod._budget.reset(token)
        release.set()
    assert any("df did not answer" in e for e in b.errors)
    assert any("has not finished since an earlier look" in e for e in b.errors)


def test_a_look_out_of_time_skips_the_rest_and_reports_it(monkeypatch):
    monkeypatch.setattr(sample_mod, "_run", lambda argv, **kw: _Done())
    monkeypatch.setattr(sample_mod, "_stuck", {})
    token = sample_mod._budget.set(sample_mod.Budget(-1))  # the budget is already used up
    try:
        assert sample_mod._out(["ps", "-ax"]) == ""
        b = sample_mod._budget.get()
    finally:
        sample_mod._budget.reset(token)
    assert b.errors and "ps was skipped" in b.errors[0]


def test_take_carries_the_tool_errors_and_a_tool_outside_a_look_is_unchanged(monkeypatch):
    monkeypatch.setattr(sample_mod, "_run", lambda argv, **kw: _Done())
    monkeypatch.setattr(sample_mod, "_stuck", {})
    assert sample_mod._out(["df"]) == "ok"
    monkeypatch.setattr(sample_mod, "TICK_BUDGET_S", -1)
    assert sample_mod.take(with_procs=False).errors  # nothing could run: tools named, no crash


def _smp(t, errors=()):
    return Sample(
        t=t,
        cores=4,
        cpu_pct=10.0,
        load=(1.0, 1.0, 1.0),
        memory_total_gb=16.0,
        memory_available_gb=8.0,
        pressure_level="normal",
        swap_used_gb=0.0,
        disks=[Disk("main", "/", "Main disk", False, 400.0, 100.0)],
        procs=[],
        errors=list(errors),
    )


def test_doctor_shows_the_last_failed_look_and_the_log_size(ws, monkeypatch, capsys):
    root, _ = ws
    monkeypatch.setattr(loop.sample, "orch_disk", lambda r, ds: ds[0] if ds else None)
    mem = loop.Memory()
    mem.folders = {e: {"size_gb": 0.0, "count": 0, "can_go_gb": 0.0, "measured_at": 1.0} for e in loop.catalogue.ALL}
    mem.folders_at = 10**12
    rc = cli.main(["--dir", str(root), "doctor"])
    out = capsys.readouterr().out
    assert rc == 0 and "No look has failed." in out and "Next:" in out
    loop.tick(root, mem, now=2_000_000_000.0, smp=_smp(2_000_000_000.0, ["df did not answer in 10 s"]))
    log = root / ".orch" / "run" / "monitor" / "monitor.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("x" * 250_000)
    rc = cli.main(["--dir", str(root), "doctor", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["last_error"]["error"] == "df did not answer in 10 s"
    assert data["log_bytes"] == 250_000 and data["running"] is False
    cli.main(["--dir", str(root), "doctor"])
    text = capsys.readouterr().out
    assert "Last error" in text and "df did not answer" in text and "Log 0.2 MB" in text and "Next:" in text


def test_a_failed_look_is_kept_for_doctor_and_the_loop_goes_on(ws, monkeypatch):
    root, _ = ws
    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise ValueError("the table broke")

    monkeypatch.setattr(loop, "tick", boom)
    monkeypatch.setattr(loop.time, "sleep", lambda s: None)
    loop._forever(root, loop.Memory(), lambda: len(calls) >= 2)
    assert len(calls) == 2  # the next look ran
    err = store.state(root)["last_error"]
    assert err["error"] == "ValueError: the table broke"
    assert api.iso(err["at"])
