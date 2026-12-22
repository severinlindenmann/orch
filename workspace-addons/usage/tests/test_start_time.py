"""ORCH-3870: the answer before a start uses the loop's last look, fits inside the core's time, and does not use
numbers the switcher fetched long ago."""

import json
from datetime import UTC, datetime, timedelta

from conftest import jrun, switcher_data
from test_routing import req

from orch_usage import routing, switching
from orch_usage.readers import cswap


def _lists(switcher) -> int:
    return sum(1 for c in switcher.calls() if c.startswith("list"))


def test_a_start_after_a_fresh_look_runs_no_switcher(cli, switcher, ws):
    jrun(cli, "list")
    jrun(cli, "switching", "on")
    now = datetime.now(UTC)
    switching.look(ws, at=now)
    before = len(switcher.calls())
    ans = routing.decide(ws, req(), at=now + timedelta(seconds=20))
    assert ans["go"] is True
    assert len(switcher.calls()) == before  # no `cswap list`, no switch: the loop's look was used


def test_a_start_without_a_fresh_look_reads_the_switcher_once(cli, switcher, ws):
    jrun(cli, "list")
    jrun(cli, "switching", "on")
    now = datetime.now(UTC)
    switching.look(ws, at=now - timedelta(seconds=switching.FOUND_FRESH_SECONDS + 30))
    before = _lists(switcher)
    routing.decide(ws, req(), at=now)
    assert _lists(switcher) == before + 1


def test_a_start_switch_marks_its_account_in_the_kept_look(cli, switcher, ws):
    jrun(cli, "list")
    jrun(cli, "switching", "on")
    now = datetime.now(UTC)
    switching.look(ws, at=now)  # the loop is on second (first is at 97 %)
    assert switcher.active() == 2
    jrun(cli, "for", "first", "helpers")
    jrun(cli, "for", "second", "helpers")
    jrun(cli, "for", "TEAMCO", "reviews")
    from test_routing import CREW

    ans = routing.decide(ws, req(CREW("reviewer")), at=now + timedelta(seconds=5))
    assert ans["say"] == "Switched to TEAMCO for Reviews." and switcher.active() == 3
    kept = switching.last_found(ws, now + timedelta(seconds=10))
    assert [f.slot for f in kept if f.active] == [3]  # the next start does not think second is still in use


def test_the_kept_look_holds_no_address(cli, switcher, ws):
    jrun(cli, "list")
    switching.look(ws, at=datetime.now(UTC))
    text = switching.memory_path(ws).read_text(encoding="utf-8")
    assert "@example.test" not in text and json.loads(text)["found"]["accounts"]


def test_a_look_from_the_future_or_unreadable_is_not_used(cli, switcher, ws):
    jrun(cli, "list")
    now = datetime.now(UTC)
    switching.look(ws, at=now + timedelta(minutes=5))
    assert switching.last_found(ws, now) is None
    m = switching._read(switching.memory_path(ws))
    m["found"] = {"at": "nope", "accounts": []}
    switching._write(switching.memory_path(ws), m)
    assert switching.last_found(ws, now) is None


# ---------------------------------------------------------------- time


def test_every_wait_before_a_start_fits_inside_the_core_s_time():
    from orch import startask

    worst_switch = routing.LOCK_SECONDS + 3 * routing.SWITCH_SECONDS  # lock, enable, switch, the proving read
    assert routing.READ_SECONDS + worst_switch > routing.START_SECONDS  # so the clock has to cut it ...
    assert (
        routing.START_SECONDS + 3 <= startask.TIMEOUT
    )  # ... and the whole answer still ends before the core's
    assert routing.READ_SECONDS < cswap.TIMEOUT and routing.LOCK_SECONDS < switching.LOCK_WAIT


def test_no_switcher_call_is_made_once_the_answer_s_time_is_used_up(switcher):
    called = []
    assert switching._switch(2, timeout=3, left=lambda: 0.4) is False
    assert switcher.calls() == [] and not called


def test_a_switch_gets_only_the_time_left(monkeypatch, switcher):
    seen = []

    class P:
        returncode = 0

    def run(cmd, **kw):
        seen.append(kw["timeout"])
        return P()

    monkeypatch.setattr(switching.subprocess, "run", run)
    assert switching._switch(2, timeout=3, left=lambda: 1.5) is True
    assert seen == [1.5, 1.5]


def test_a_start_with_no_time_left_reads_nothing_and_goes(cli, switcher, ws):
    jrun(cli, "list")
    jrun(cli, "limit", "first", "95%", "--period", "5h")
    jrun(cli, "switching", "on")
    before = len(switcher.calls())
    t = [0.0]
    clock = routing._Clock(total=routing.START_SECONDS, now=lambda: t[0])
    t[0] = routing.START_SECONDS  # all of it used (a slow computer)
    ans = routing.decide(ws, req(), clock=clock)
    assert ans["go"] is True and "say" not in ans  # use unknown: never blocks, never switches
    assert len(switcher.calls()) == before


def test_a_start_does_not_wait_for_the_loop_s_switch(cli, fake_switcher, ws, monkeypatch):
    """The loop holds the computer's switch lock: a start gives up after LOCK_SECONDS, not the loop's 90 s."""
    from orch_usage import computer, store

    jrun(cli, "list")
    jrun(cli, "limit", "first", "95%", "--period", "5h")
    jrun(cli, "switching", "on")
    waits = []
    real = computer.held

    def held(p, wait=10.0, busy=""):
        if p.name == "switch.lock":
            waits.append(wait)
            raise store.Refused(busy)
        return real(p, wait=wait, busy=busy)

    monkeypatch.setattr(computer, "held", held)
    ans = routing.decide(ws, req(), switch=lambda slot: True)
    assert ans["say"] == "Could not switch to second; the account in use stays."
    assert waits and max(waits) <= routing.LOCK_SECONDS


# ---------------------------------------------------------------- old numbers


def test_numbers_fetched_long_ago_never_hold_a_start(cli, fake_switcher, ws):
    old = (datetime.now(UTC) - timedelta(minutes=switching.STALE_MINUTES + 5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = switcher_data(first=(97.0, 80.0), second=(95.0, 78.0), third=(96.0, 44.0))
    for a in data["accounts"]:
        a["usageFetchedAt"] = old
    fake_switcher.answer(data)
    jrun(cli, "list")
    for acc in ("first", "second", "TEAMCO"):
        jrun(cli, "limit", acc, "90%", "--period", "5h")
    assert routing.decide(ws, req())["go"] is True  # fresh numbers this full would make it wait


def test_stale_reads_the_switcher_s_own_time():
    from orch_usage.readers import SubscriptionUse

    now = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    u = SubscriptionUse(key="c_x", label="x", slot=1)
    assert switching.stale(u, now) is False  # no time: not stale
    u.fetched_at = "2026-12-14T11:00:00.5+00:00"
    assert switching.stale(u, now) is True
    u.fetched_at = "2026-12-14T11:45:00Z"
    assert switching.stale(u, now) is False
    u.fetched_at = "yesterday"
    assert switching.stale(u, now) is False


# ---------------------------------------------------------------- logs rotate


def test_the_history_moves_to_one_older_file_and_still_reads(ws, monkeypatch):
    from orch_usage import computer, store

    monkeypatch.setattr(computer, "HISTORY_MAX_BYTES", 2000)
    for i in range(60):
        store._append_history(
            ws, [{"at": f"2026-12-14T10:{i:02d}:00Z", "who": "agent:usage", "what": f"row {i}"}]
        )
    p = store.usage_dir(ws) / "history.jsonl"
    old = computer.older(p)
    assert old.exists() and old.stat().st_size > 2000 >= p.stat().st_size - 200
    rows = store.history(ws, limit=500)
    assert rows[0]["what"] == "row 59"  # newest first, from both files
    assert len(rows) == len({r["what"] for r in rows}) and len(rows) > 20
    assert len(list(p.parent.glob("history*.jsonl"))) == 2  # never more than one older file


def test_the_spend_log_folds_old_lines_and_keeps_every_total(cli, ws, monkeypatch):
    from orch_usage import left, store

    jrun(cli, "add", "Credit", "--provider", "anthropic", "--name", "credit-1", "--by", "human:owner")
    a = store.find(store.load(ws)["accounts"], "Credit")
    now = datetime.now(UTC)
    old_times = [now - timedelta(days=left.FOLD_DAYS + d) for d in (30, 20, 10)]
    for t in old_times:
        left.record(ws, a, 2.0, "agent:x", at=store.utc_text(t))
    left.record(ws, a, 1.5, "agent:x", at=store.utc_text(now - timedelta(days=3)))
    monkeypatch.setattr(left, "LOG_MAX_BYTES", 10)
    left.record(ws, a, 0.5, "agent:y", at=store.utc_text(now - timedelta(days=1)))  # this one folds
    lines = left.log_path(ws).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3 and json.loads(lines[0])["folded"] == 3
    assert json.loads(lines[-1])["who"] == "agent:y"  # recent lines stay as written
    for since, total in (
        (None, 8.0),
        (old_times[0] - timedelta(days=1), 8.0),  # before every folded line: exact
        (now - timedelta(days=100), 2.0),  # after them: exact
    ):
        assert left.reported(ws, a["id"], since)[0] == total
    assert left.fold(ws) == 0  # nothing old left
    left.record(
        ws, a, 1.0, "agent:x", at=store.utc_text(old_times[0])
    )  # one more old line: not enough to fold
    assert left.fold(ws) == 0
    left.record(ws, a, 1.0, "agent:x", at=store.utc_text(old_times[1]))
    left.fold(ws)
    first = json.loads(left.log_path(ws).read_text(encoding="utf-8").splitlines()[0])
    assert first["folded"] == 5 and first["usd"] == 8.0  # earlier folds counted in, not reset


def test_an_account_with_old_numbers_is_passed_over_for_one_with_fresh_ones(cli, fake_switcher, ws):
    old = (datetime.now(UTC) - timedelta(minutes=switching.STALE_MINUTES + 5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = switcher_data(active=1, first=(97.0, 80.0), second=(0.0, 10.0), third=(0.0, 10.0))
    data["accounts"][1]["usageFetchedAt"] = old  # second: in order before TEAMCO, but its numbers are old
    fake_switcher.answer(data)
    jrun(cli, "list")
    jrun(cli, "limit", "first", "90%", "--period", "5h")
    ans = routing.decide(ws, req(), switch=lambda slot: False)
    assert ans["say"] == "Could not switch to TEAMCO; the account in use stays." and ans["account"] == "first"


def test_a_switch_is_made_only_with_time_left_to_prove_it(cli, fake_switcher, ws, monkeypatch):
    jrun(cli, "list")
    jrun(cli, "limit", "first", "95%", "--period", "5h")
    jrun(cli, "switching", "on")
    made = []
    real = switching.subprocess.run

    def run(cmd, **kw):
        if cmd[1:2] in (["enable"], ["switch"]):
            made.append(cmd)
        return real(cmd, **kw)

    monkeypatch.setattr(switching.subprocess, "run", run)
    t = [0.0]
    clock = routing._Clock(total=routing.START_SECONDS, now=lambda: t[0])
    t[0] = routing.START_SECONDS - routing.PROOF_SECONDS - 0.5  # 2 s left: under 1 s once the proof is kept
    ans = routing.decide(ws, req(), clock=clock)
    assert made == [] and ans["say"] == "Could not switch to second; the account in use stays."
