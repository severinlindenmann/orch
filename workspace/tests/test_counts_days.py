"""Old runs folded into daily counts, and the end of a run in its record (counts_days.py, #6658)."""

import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_cli_record import example
from test_fakeorch import check, validator

from orch import addons, counts_days, datalimits, hider, record, runs, tickets
from orch.record import RecordWriter

DAY = 86400
# at noon: the minutes _at adds stay on one day, whenever the tests start
OLD = (datetime.now(UTC) - timedelta(days=120)).replace(hour=12, minute=0, second=0, microsecond=0)


def _at(minute, days=0):
    return (OLD + timedelta(days=days, minutes=minute)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _file(ws, run):
    return ws / ".orch" / "record" / "runs" / f"{run}.jsonl"


def _used(name, **changes):
    return {"kind": "skill", "name": name, "action": None, "source": "workspace", "version": None} | changes


def _write(ws, run, tid, days=0, sees=None, **changes):
    """One run: a tool call that went well, one that failed, a skill twice, and a file that is as old."""
    w = RecordWriter(ws, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"}))
    base = {"run": run, "ticket": tid} | changes
    if sees:
        start = {"state": "starting", "sees": sees}
        w.append(example("valid-run-state-say", **base, at=_at(0, days), id=f"{run}:1", data=start))
    version = "sha256:" + "a" * 64
    ok, bad = {"ok": True, "error": None, "ms": 5}, {"ok": False, "error": "boom", "ms": 5}
    w.append(example(**base, id="c1", at=_at(1, days), outcome=ok))
    w.append(example(**base, id="c2", at=_at(2, days), outcome=bad), detail={"input": {}, "output": "x"})
    for n in (3, 4, 5):
        w.append(
            example(**base, id=f"c{n}", at=_at(n, days), used=_used("plan", version=version), outcome=ok)
        )
    _age(ws, run, 119)


def _age(ws, run, days):
    t = time.time() - days * DAY
    os.utime(_file(ws, run), (t, t))


@pytest.fixture
def ws(proj, run):
    assert run("init")[0] == 0
    return proj


def _ticket(ws, status, **more):
    t = tickets.create(ws, status, "human:owner")
    path = ws / ".orch" / "tickets" / f"{t['id']}.json"
    path.write_text(json.dumps(json.loads(path.read_text(encoding="utf-8")) | {"status": status} | more))
    return t["id"]


def _counts(run, *argv):
    out = json.loads(run("record", "counts", *argv, "--json")[1])
    for changing in ("generated_at", "inventory", "started"):  # started: the claims there are now
        out.pop(changing)
    return out


def test_the_counts_are_the_same_once_old_runs_are_folded(ws, run):
    closed, other = _ticket(ws, "done"), _ticket(ws, "dropped")
    _write(ws, "r_aaaaa1", closed, sees=["skill", "tool"])
    _write(ws, "r_aaaaa2", closed)
    _write(ws, "r_aaaaa3", other, days=1, coverage="partial")
    _write(ws, "r_aaaaa4", "t_gone0001", days=2)
    asks = (
        ["--days", "365"],
        ["--days", "365", "--ticket", closed],
        ["--days", "365", "--kind", "skill"],
        ["--from", _at(0, 1)[:10], "--to", _at(0, 1)[:10]],
        ["--days", "30"],
    )
    before = [_counts(run, *a) for a in asks]
    assert before[0]["runs"] == 4 and before[1]["runs"] == 2 and before[3]["runs"] == 1

    dry = datalimits.dry_run(ws)
    assert dry["record"]["folded"]["runs"] == 4 and _file(ws, "r_aaaaa1").exists()
    assert "activity of old runs on closed tickets: 4 runs" in datalimits.dry_run_text(dry)
    doc = datalimits.clean(ws)
    assert doc["failed"] == [] and doc["parts"]["record"]["count"] == 4
    assert record.list_runs(ws).value == []

    assert [_counts(run, *a) for a in asks] == before
    days = sorted((ws / ".orch" / "record" / "counts").glob("*.json"))
    assert len(days) == 3
    for p in days:
        check(validator("counts", "day_file"), json.loads(p.read_text(encoding="utf-8")), p.name)
    datalimits.clean(ws)  # nothing left to do, nothing counted twice
    assert [_counts(run, *a) for a in asks] == before


def test_a_run_is_never_counted_twice(ws, run):
    """A clean-up stopped between the fold and the removal leaves both: the run file wins, and the next pass
    folds the run again over itself."""
    _write(ws, "r_aaaaa1", _ticket(ws, "done"))
    before = _counts(run, "--days", "365")
    kept = _file(ws, "r_aaaaa1").read_bytes()
    datalimits.clean(ws)
    _file(ws, "r_aaaaa1").write_bytes(kept)
    os.chmod(_file(ws, "r_aaaaa1"), 0o600)
    _age(ws, "r_aaaaa1", 119)
    assert _counts(run, "--days", "365") == before
    datalimits.clean(ws)
    assert not _file(ws, "r_aaaaa1").exists() and _counts(run, "--days", "365") == before


def test_what_something_still_reads_keeps_its_run_file(ws, monkeypatch):
    shipped = json.loads((Path(addons.__file__).parent / "shipped_addons.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(addons, "bundled_manifests", lambda: shipped)  # conftest leaves them out
    reader = next(n for n, m in shipped.items() if m["reads_record"])
    not_reader = next(n for n, m in shipped.items() if not m["reads_record"])
    _write(ws, "r_aaaaa1", _ticket(ws, "active"))
    _write(ws, "r_aaaaa2", _ticket(ws, "review"))
    _write(ws, "r_aaaaa3", _ticket(ws, "done", ext={reader: {"role": "crew"}}))  # that add-on is off here
    _write(ws, "r_aaaaa4", _ticket(ws, "done"))
    w = RecordWriter(ws, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"}))
    done = _ticket(ws, "done")
    w.append(example("valid-key-use", run="r_aaaaa5", ticket=done, at=_at(1)))
    _age(ws, "r_aaaaa5", 119)
    _write(ws, "r_aaaaa6", done)
    with open(_file(ws, "r_aaaaa6"), "a", encoding="utf-8") as f:
        f.write("not a line of orch\n")
    _age(ws, "r_aaaaa6", 119)
    unreadable = _ticket(ws, "done")
    (ws / ".orch" / "tickets" / f"{unreadable}.json").write_text("{")
    _write(ws, "r_aaaaa7", unreadable)
    _write(ws, "r_aaaaa8", done, days=60)  # not old enough, whatever the time of its file says
    _write(ws, "r_aaaaa9", _ticket(ws, "done", ext={not_reader: {}}))
    claimed = _ticket(ws, "done")
    _write(ws, "r_aaaab1", claimed)
    claim = runs.record_path(ws, claimed)
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_text(json.dumps({"ticket": claimed, "run": "r_aaaab1"}))
    datalimits.clean(ws)
    gone = {"r_aaaaa4", "r_aaaaa9"}
    assert set(record.list_runs(ws).value) == {f"r_aaaaa{n}" for n in range(1, 10)} - gone | {"r_aaaab1"}


def test_a_day_that_cannot_be_read_keeps_the_run_file_and_is_said(ws, run):
    _write(ws, "r_aaaaa1", _ticket(ws, "done"))
    folder = ws / ".orch" / "record" / "counts"
    folder.mkdir(mode=0o700)
    (folder / f"{_at(0)[:10]}.json").write_text('{"schema": "orch.counts-day/1"}')
    os.chmod(folder / f"{_at(0)[:10]}.json", 0o600)
    datalimits.clean(ws)
    assert _file(ws, "r_aaaaa1").exists()
    out = _counts(run, "--days", "365")
    assert out["runs"] == 1 and out["complete"] is False and out["unavailable"][0]["run"] is None


def test_equal_uses_are_one_line_with_their_number(ws):
    model = {
        "run": "r_aaaaa1",
        "ticket": "t_aaaaaa",
        "sees": ["skill"],
        "partial": False,
        "uses": [_used("plan") | {"result": "ok", "at": _at(n)} for n in (3, 1, 2)],
    }
    counts_days.fold(ws, model, _at(0))
    counts_days.fold(ws, model, _at(0))
    models, failed = counts_days.read(ws, "2000-01-01", "2100-01-01", [], None)
    assert failed == [] and len(models) == 1
    assert sorted(u["at"] for u in models[0]["uses"]) == [_at(1), _at(3), _at(3)]
    doc = json.loads(Path(ws / ".orch/record/counts" / f"{_at(0)[:10]}.json").read_text(encoding="utf-8"))
    assert len(doc["runs"][0]["used"]) == 1 and doc["items"][0]["uses"] == 3


# ------------------------------------------------------------------------------ the end of a run


@pytest.mark.parametrize(
    ("how", "state"), [({}, "done"), ({"failed": True}, "failed"), ({"stopped": True}, "stopped")]
)
def test_a_run_that_ends_says_so_in_its_record(ws, how, state):
    tid = _ticket(ws, "todo")
    rec = runs.claim(ws, tid, "agent:claude", "claude", pid=os.getpid())
    _write(ws, rec["run"], tid)
    assert record._ended(record.read_run(ws, rec["run"]).value) is None
    assert runs.release(ws, tid, rec["run"], **how)["released"]
    last = record.read_run(ws, rec["run"]).value[-1]
    assert last["kind"] == "run.state" and last["data"] == {"state": state} and last["via"] == "core"
    assert record._ended([last]) == last["at"]


def test_a_run_that_recorded_nothing_gets_no_record_and_a_broken_one_still_ends(ws, monkeypatch):
    tid = _ticket(ws, "todo")
    rec = runs.claim(ws, tid, "agent:claude", "claude", pid=os.getpid())
    assert runs.release(ws, tid, rec["run"])["released"] and not _file(ws, rec["run"]).exists()
    rec = runs.claim(ws, tid, "agent:claude", "claude", pid=os.getpid())
    _write(ws, rec["run"], tid)

    def broken(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(RecordWriter, "append", broken)
    assert runs.release(ws, tid, rec["run"])["released"] and runs.read(ws, tid) is None


def test_the_end_line_changes_no_count(ws, run):
    tid = _ticket(ws, "todo")
    rec = runs.claim(ws, tid, "agent:claude", "claude", pid=os.getpid())
    _write(ws, rec["run"], tid)
    before = _counts(run, "--days", "365")
    runs.release(ws, tid, rec["run"])
    after = _counts(run, "--days", "365")
    assert after == before
