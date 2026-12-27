"""ORCH-4932: every way a claim goes is the same end: the ticket's record of the run gets its end, the files
made for the run go, and the end hook fires once, after the run lock is free."""

import os
import time
from pathlib import Path

import pytest

from orch import runhooks, runs, runs_live, tickets

GONE = 424242
H = 3600


def _iso(ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago))


def _release(proj, tid, rec):
    assert runs.release(proj, tid, rec["run"])["released"]


def _replaced(proj, tid, rec):
    runs._write(proj, {**rec, "pid": GONE})
    assert runs.claim(proj, tid, "agent:next", "generic", pid=os.getpid())["run"] != rec["run"]


def _taken_over(proj, tid, rec):
    quiet = {k: v for k, v in rec.items() if k != "pid"}
    runs._write(proj, {**quiet, "renewed_at": _iso(H)})
    assert runs.claim(proj, tid, "agent:next", "generic", pid=os.getpid(), take_over=True)


def _start_timed_out(proj, tid, rec):
    runs._write(proj, {**rec, "started_at": _iso(H)})
    assert runs.check_start_timeout(proj, tid)


def _hand_claim_freed(proj, tid, rec):
    quiet = {k: v for k, v in rec.items() if k != "pid"}
    runs._write(proj, {**quiet, "hand": True, "renewed_at": _iso(25 * H)})
    assert runs.stale_hand_claim(proj, tid)


def _dead_record_cleared(proj, tid, rec):
    runs._write(proj, {**rec, "pid": GONE, "started_at": _iso(49 * H), "renewed_at": _iso(48 * H)})
    assert runs.clear_dead(proj, tid, "orch")


# how it ends -> how long ago the ticket must say it ended
WAYS = {
    _release: 0,
    _replaced: 2 * H,
    _taken_over: H,
    _start_timed_out: 0,
    _hand_claim_freed: 0,
    _dead_record_cleared: 48 * H,
}


@pytest.fixture
def ends(proj, monkeypatch):
    """What the end hook heard, and whether the run lock was free then."""
    real = runs._running
    monkeypatch.setattr(runs, "_running", lambda pid, st: False if pid == GONE else real(pid, st))
    monkeypatch.setattr(runs, "kill_tree", lambda *a, **k: None)  # the wrapper is this test process
    monkeypatch.setattr(runs, "_retry_start", lambda *a, **k: False)
    monkeypatch.setattr(runs, "load_factor", lambda: 1.0)
    monkeypatch.setattr(runs_live, "start_waiting", lambda *a, **k: None)
    heard = []

    def hook(root, tid, run, by):
        heard.append((run, (runs.run_dir(root) / "tickets" / f"{tid}.lock").exists()))

    runhooks.register("run_end", hook)
    yield heard
    runhooks.unregister("run_end", hook)


@pytest.mark.parametrize("way", WAYS, ids=lambda w: w.__name__.strip("_"))
def test_every_way_a_run_ends_is_the_same_end(proj, new_ticket, ends, way):
    tid = new_ticket()
    rec = runs.claim(proj, tid, "agent:t", "generic", pid=os.getpid())
    rec["renewed_at"] = rec["started_at"] = _iso(2 * H)
    entry = {"id": rec["run"], "agent": "generic", "started": _iso(60 * H)}
    tickets.apply_op(proj, tid, lambda t: t.update(runs=[entry]), by="agent:t")
    files = [runs.run_dir(proj) / f"{kind}-{rec['run']}.json" for kind in ("env", "hooks", "mcp")]
    files.append(runs.run_dir(proj) / f"prompt-{rec['run']}.txt")
    for f in files:
        f.write_text("{}", encoding="utf-8")

    way(proj, tid, rec)

    [entry] = [r for r in tickets.load(proj, tid)["runs"] if r["id"] == rec["run"]]
    assert abs(runs._parse(entry["ended"]) - (time.time() - WAYS[way])) < 30
    assert entry["minutes"] >= 0
    assert not any(f.exists() for f in files)
    assert ends == [(rec["run"], False)]
    now = runs.read(proj, tid)
    assert now is None or now["run"] != rec["run"]


def test_a_refused_prepare_leaves_the_dead_record_as_it_was(proj, new_ticket, ends):
    tid = new_ticket()
    rec = runs.claim(proj, tid, "agent:t", "generic", pid=os.getpid())
    runs._write(proj, {**rec, "pid": GONE})
    with pytest.raises(runs.Refused):  # the ticket is Working: nothing to prepare
        runs.claim(proj, tid, "agent:t", "generic", prepare=True)
    assert runs.read(proj, tid)["run"] == rec["run"] and ends == []


def test_a_replaced_claim_is_never_gone_in_between(proj, new_ticket, ends, monkeypatch):
    """The new claim is written over the old one: a page or the dispatcher that looks at that moment still
    sees the ticket held. When the new one cannot be written, the old one stands; the next claim ends it."""
    tid = new_ticket()
    rec = runs.claim(proj, tid, "agent:t", "generic", pid=os.getpid())
    quiet = {k: v for k, v in rec.items() if k != "pid"}
    runs._write(proj, {**quiet, "renewed_at": _iso(H)})
    monkeypatch.setattr(runs, "_delete", lambda root, t: pytest.fail("the claim was taken away first"))
    real = runs._write

    def full_disk(root, r):
        raise OSError("no space left")

    monkeypatch.setattr(runs, "_write", full_disk)
    with pytest.raises(OSError):
        runs.claim(proj, tid, "agent:next", "generic", pid=os.getpid(), take_over=True)
    assert runs.read(proj, tid)["run"] == rec["run"] and ends == []
    monkeypatch.setattr(runs, "_write", real)
    new = runs.claim(proj, tid, "agent:next", "generic", pid=os.getpid(), take_over=True)
    assert runs.read(proj, tid)["run"] == new["run"] and ends == [(rec["run"], False)]


def test_a_run_never_ends_before_it_started(proj, new_ticket):
    tid = new_ticket()
    start = _iso(60)
    entry = {"id": "r_abcd1234", "agent": "generic", "started": start}
    tickets.apply_op(proj, tid, lambda t: t.update(runs=[entry]), by="agent:t")
    tickets.run_ended(proj, tid, "r_abcd1234", _iso(65))
    r = tickets.load(proj, tid)["runs"][0]
    assert r["ended"] == start and r["minutes"] == 0


def test_only_the_end_path_ends_a_run():
    """No second way: outside _end_locked and _say_ended nothing writes the end, drops the claim or fires."""
    src = Path(runs.__file__).read_text(encoding="utf-8")
    assert src.count("tickets.run_ended(") == 1
    assert src.count("_release_locked(root, ") == 1
    assert src.count('fire("run_end"') == 1
