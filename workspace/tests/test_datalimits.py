"""Limits for orch's own data (datalimits.py, `orch doctor data`, ORCH-5937)."""

import json
import os
import time

import pytest

from orch import cli_record, config, datalimits, record, runs, tickets

DAY = 86400
MB = 1024**2


@pytest.fixture
def ws(proj, run):
    assert run("init")[0] == 0
    return proj


def _log(ws, name, days, size=100):
    p = ws / ".orch" / "run" / "logs" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * size)
    _age(p, days)
    return p


def _age(p, days):
    t = time.time() - days * DAY
    os.utime(p, (t, t))


def test_old_run_logs_go_and_young_ones_stay(ws):
    old = _log(ws, "t_aaaaaa-r_11111111.log", 31)
    resume = _log(ws, "t_aaaaaa-resume.log", 31)
    young = _log(ws, "t_aaaaaa-r_22222222.log", 29)
    other = _log(ws, "notes.log", 400)  # no name orch gives a run log
    doc = datalimits.clean(ws)
    assert not old.exists() and not resume.exists() and young.exists() and other.exists()
    assert doc["parts"]["logs"]["count"] == 2 and doc["failed"] == []


def test_the_log_of_a_claimed_run_is_never_touched(ws):
    p = _log(ws, "t_aaaaaa-r_11111111.log", 100)
    claim = runs.record_path(ws, "t_aaaaaa")
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_text(json.dumps({"ticket": "t_aaaaaa", "run": "r_11111111"}))
    assert datalimits.can_go(ws)["count"] == 0
    datalimits.clean(ws)
    assert p.exists()
    claim.unlink()
    datalimits.clean(ws)
    assert not p.exists()


def test_a_link_in_the_log_folder_is_left_alone(ws, tmp_path):
    outside = tmp_path / "mine.log"
    outside.write_text("mine")
    _age(outside, 100)
    folder = ws / ".orch" / "run" / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(outside, folder / "t_aaaaaa-r_11111111.log")
    except OSError:
        pytest.skip("no links here")
    datalimits.clean(ws)
    assert outside.read_text() == "mine" and (folder / "t_aaaaaa-r_11111111.log").is_symlink()


def test_a_log_too_big_keeps_its_start_and_its_end(ws):
    config.set_data_limit(ws, "data.run_log_mb", "10")
    p = ws / ".orch" / "run" / "logs" / "t_aaaaaa-r_11111111.log"
    p.parent.mkdir(parents=True, exist_ok=True)
    line = ("ü" * 60 + "\n").encode()
    p.write_bytes(b"first line\n" + line * (12 * MB // len(line)) + b"last line\n")
    _age(p, 2)
    before = p.stat().st_mtime
    doc = datalimits.clean(ws)
    data = p.read_bytes()
    assert len(data) <= 10 * MB and doc["parts"]["logs"]["freed_mb"] > 1
    text = data.decode("utf-8")  # cut between lines: never inside a letter
    assert text.startswith("first line\n") and text.endswith("last line\n") and "[orch cut " in text
    assert abs(p.stat().st_mtime - before) < 2  # its age stays, so it still goes after run_days
    assert datalimits.can_go(ws)["count"] == 0  # and it is not cut again every day


def test_a_log_written_to_just_now_is_left_alone(ws):
    config.set_data_limit(ws, "data.run_log_mb", "10")
    p = _log(ws, "t_aaaaaa-r_11111111.log", 0, 11 * MB)
    datalimits.clean(ws)
    assert p.stat().st_size == 11 * MB


def test_left_over_temp_files_of_the_ticket_index_go_after_a_day(ws):
    run = ws / ".orch" / "run"
    old, young = (run / f"ticket-index.json.{n}.tmp" for n in ("0a1b2c3d", "11111111"))
    other = run / "a.tmp"
    for p in (old, young, other):
        p.write_text("{}")
    _age(old, 2)
    _age(other, 2)
    datalimits.clean(ws)
    assert not old.exists() and young.exists() and other.exists()


def test_one_part_that_fails_never_stops_the_others(ws, monkeypatch):
    p = _log(ws, "t_aaaaaa-r_11111111.log", 100)

    def broken(root, now):
        raise OSError("no")

    monkeypatch.setitem(datalimits.PARTS, "leftovers", ("left-over temp files", broken))
    doc = datalimits.clean(ws)
    assert not p.exists() and doc["failed"] == [{"part": "leftovers", "why": "OSError"}]
    assert "Could not clean: left-over temp files" in datalimits.clean_text(doc)


def test_the_daily_pass_asks_the_record_for_its_old_details_and_runs(ws, monkeypatch):
    seen, hows = {}, []
    for status in ("active", "waiting", "dropped"):
        t = tickets.create(ws, status, "human:owner")
        path = ws / ".orch" / "tickets" / f"{t['id']}.json"
        path.write_text(json.dumps(json.loads(path.read_text(encoding="utf-8")) | {"status": status}))
    held = {t["id"] for t in tickets.list_all(ws) if t["status"] != "dropped"}

    def fake(root, now, keep, most, fold, details_only=False, live=frozenset(), **how):
        seen.update(keep=keep, most=most, details_only=details_only, live=live)
        assert callable(how.pop("may_go"))
        hows.append(how)
        return {"delete_detail": ["r_1"], "freed_mb": 2.0, "files": 7, "delete_run": ["r_1"], "runs_mb": 1.0}

    (ws / ".orch" / "record" / "detail").mkdir(parents=True)
    monkeypatch.setattr(record, "apply_retention", fake)
    config.set_insights(ws, "insights.keep_days", 30)
    claim = runs.record_path(ws, "t_aaaaaa")
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_text(json.dumps({"ticket": "t_aaaaaa", "run": "r_11111111"}))
    doc = datalimits.clean(ws)
    assert seen == {"keep": 30, "most": 2048, "details_only": True, "live": {"r_11111111"}}
    assert doc["parts"]["record"] == {"count": 1, "freed_mb": 3.0}
    assert hows == [{"held": held}] and len(held) == 2  # worked on, and waiting
    first = min(held)  # its claimed run is its newest one: no older one stays for it
    runs.record_path(ws, first).write_text(json.dumps({"ticket": first, "run": "r_22222222"}))
    datalimits.clean(ws)
    assert hows.pop() == {"held": held - {first}} and "r_22222222" in seen["live"]
    assert cli_record.prune_details(ws, "2026-12-25T00:00:00Z")["freed_mb"] == 2.0
    datalimits.clean(ws, now=time.time() + 2 * DAY, only_due=True)
    assert callable(hows[-1]["rest"])  # the background pass leaves the computer room


def test_the_background_pass_rests_as_long_as_it_works(monkeypatch):
    clock, slept = [0.0], []
    monkeypatch.setattr(datalimits.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(datalimits.time, "sleep", slept.append)
    rest = datalimits._rester()
    for _ in range(3):
        clock[0] += 0.1
        rest()
    assert slept == [pytest.approx(0.2)]


def test_a_dry_run_says_how_many_and_how_much_and_removes_nothing(ws, run, monkeypatch):
    log = _log(ws, "t_aaaaaa-r_11111111.log", 100, 3 * MB)
    asked = []

    def fake(*a, dry_run=False, **how):
        asked.append(dry_run)
        return {"delete_detail": ["r_1", "r_2"], "freed_mb": 5.5, "files": 7, "delete_run": [], "runs_mb": 0}

    (ws / ".orch" / "record" / "detail").mkdir(parents=True)
    monkeypatch.setattr(record, "apply_retention", fake)
    code, out, _ = run("doctor", "data", "--clean", "--dry-run")
    assert code == 0 and "Nothing was removed." in out
    assert "temp files: 1 (3.0 MB)" in out and "details of old runs: 2 runs, 7 files (5.5 MB)" in out
    assert asked == [True] and log.exists() and datalimits.last(ws) is None


def test_once_a_day_and_one_at_a_time(ws, monkeypatch):
    assert datalimits.due(ws)
    assert datalimits.clean(ws, only_due=True) is not None
    assert not datalimits.due(ws) and datalimits.clean(ws, only_due=True) == {"skipped": True}
    assert datalimits.due(ws, now=time.time() + DAY + 1)
    started = []
    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK")

    def start(root, argv, **kw):
        started.append(argv)
        return True

    monkeypatch.setattr(datalimits.procs, "background_start", start)
    later = time.time() + DAY + 60
    assert datalimits.soon(ws, now=later) and not datalimits.soon(ws, now=later + 5)
    assert len(started) == 1 and started[0][-4:] == ["data", "--clean", "--due", "--json"]


def test_big_files_of_old_closed_tickets_are_listed_and_stay(ws, monkeypatch):
    monkeypatch.setattr(datalimits, "BIG_FILE", 1000)
    t = tickets.create(ws, "Old work", "human:owner")
    d = ws / ".orch" / "tickets" / t["id"] / "artifacts"
    d.mkdir(parents=True, exist_ok=True)
    (d / "film.mp4").write_bytes(b"x" * 5000)
    later = time.time() + 91 * DAY
    assert datalimits.show(ws, now=later)["big_files"] == []  # still open
    tickets.set_status(ws, t["id"], "dropped", "human:owner")
    assert datalimits.show(ws)["big_files"] == []  # closed today
    rows = datalimits.show(ws, now=later)["big_files"]
    assert [r["path"].rsplit("/", 1)[-1] for r in rows] == ["film.mp4"]
    datalimits.clean(ws, now=later)
    assert (d / "film.mp4").exists()


def test_the_command_and_the_settings(ws, run):
    _log(ws, "t_aaaaaa-r_11111111.log", 100, 3 * MB)
    code, out, _ = run("doctor", "data")
    assert code == 0 and "Can go now: 1 old or too big logs" in out and "Tickets and their files stay." in out
    assert run("config", "get", "data.run_days")[1].strip() == "30"
    assert run("config", "set", "data.run_days", "31")[0] == 2
    assert run("config", "set", "data.run_days", "7")[0] == 0 and config.data_limit(ws, "data.run_days") == 7
    code, out, _ = run("doctor", "data", "--clean", "--json")
    assert code == 0 and json.loads(out)["parts"]["logs"] == {"count": 1, "freed_mb": 3.0}
    code, out, _ = run("doctor", "data", "--clean", "--due", "--json")
    assert code == 0 and json.loads(out) == {"skipped": True}


def test_a_number_not_on_the_list_is_snapped_down(ws):
    config.set_key(ws, "data", "run_days", 100)
    assert config.data_limit(ws, "data.run_days") == 90
    config.set_key(ws, "data", "run_days", 1)
    assert config.data_limit(ws, "data.run_days") == 7
