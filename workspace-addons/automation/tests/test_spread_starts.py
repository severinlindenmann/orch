"""ORCH-6811: every script planned for the same minute started in the same second (:00 and :30 of each hour). The loop
starts them one after another, and every planned time still gets its run."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest
from conftest import add_ticket

from orch_automation import fixcheck, loop, spread
from orch_automation.loop import Scheduler
from orch_automation.runner import load_state, update_state

START = datetime(2026, 11, 4, 8, 58, 56, tzinfo=UTC)
CREATED = "2026-11-04T08:58:50Z"
GROUP = {"reviewer": "*/15 * * * *", "keeper": "*/30 * * * *", "expert": "0 */3 * * *", "tend": "*/5 * * * *"}


@pytest.fixture
def loop_from(ws, monkeypatch):
    """Runs the loop on a clock of its own from START; returns [(seconds after START, ticket, script)]."""

    class Clock(datetime):
        t = START

        @classmethod
        def now(cls, tz=None):
            return cls.t.astimezone(tz) if tz else cls.t

    started = []
    monkeypatch.setattr(loop, "datetime", Clock)
    monkeypatch.setattr(loop.time, "monotonic", lambda: (Clock.t - START).total_seconds())

    def script(root, t, name, member=False):
        started.append(((Clock.t - START).total_seconds(), t["id"], name))
        return {"result": "started"}

    monkeypatch.setattr(loop, "start_script", script)

    def run(minutes):
        def sleep(secs):
            Clock.t += timedelta(seconds=secs)
            if Clock.t >= START + timedelta(minutes=minutes):
                raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            Scheduler(ws).run_forever(sleep=sleep)
        return started

    return run


def repeat(ws, tid, cron, **auto):
    ext = {"recurring": True, "cron": cron, "tz": "UTC", **auto}
    add_ticket(ws, tid, status="ready", created_at=CREATED, ext={"automation": ext})


def half_hour_jobs(ws):
    """The repeats of the workspace the overload was seen in."""
    repeat(ws, "t_group001", "*/5 * * * *", group=GROUP)
    repeat(ws, "t_unblock1", "*/10 * * * *", script="unblock")
    repeat(ws, "t_live0001", "0 * * * *", script="live")


def test_the_jobs_of_the_half_hour_start_spread_out(ws, loop_from):
    half_hour_jobs(ws)
    at = [s for s, _, _ in loop_from(66)]
    gaps = [b - a for a, b in pairwise(at)]
    assert min(gaps) >= spread.GAP, gaps


def test_nothing_runs_less_often(ws, loop_from):
    half_hour_jobs(ws)
    runs = loop_from(66)  # 08:58:56 to 10:04:56
    assert Counter(n for _, _, n in runs) == {
        "tend": 13, "unblock": 7, "reviewer": 5, "keeper": 3, "expert": 1, "live": 2,
    }  # fmt: skip
    for secs, _, name in runs:  # and none starts long after its planned time
        cron = {**GROUP, "unblock": "*/10 * * * *", "live": "0 * * * *"}[name]
        now = START + timedelta(seconds=secs)
        assert (now - loop.last_due(cron, now)).total_seconds() <= spread.MOST + 60, (name, now)


def test_a_repeat_alone_starts_at_its_planned_time(ws, loop_from):
    repeat(ws, "t_alone001", "*/30 * * * *", script="keeper")
    assert [int(s) for s, _, _ in loop_from(34)] == [64, 64 + 1800]


def test_repeats_of_every_minute_never_wait_for_each_other(ws, loop_from):
    for i in range(3):
        repeat(ws, f"t_minute0{i}", "* * * * *", script=f"s{i}")
    assert Counter(n for _, _, n in loop_from(5)) == {"s0": 5, "s1": 5, "s2": 5}


def test_a_single_pass_starts_all_that_is_due(ws, monkeypatch):
    # `orch automation run --once` has no next pass that would start the rest
    started = []
    monkeypatch.setattr(
        loop, "start_script", lambda r, t, n, member=False: started.append(n) or {"result": "started"}
    )
    for i in range(3):
        repeat(ws, f"t_once000{i}", "*/30 * * * *", script=f"s{i}")
    Scheduler(ws).tick(START + timedelta(minutes=2))
    assert sorted(started) == ["s0", "s1", "s2"]


def test_a_loop_that_looks_rarely_makes_nothing_wait(ws, loop_from):
    # the next look, 10 minutes later, would find the next planned time: the waiting run would be lost
    (ws / ".orch" / "config.toml").open("a").write("\n[automation]\ninterval = 600\n")
    for i in range(3):
        repeat(ws, f"t_rare000{i}", "*/10 * * * *", script=f"s{i}")
    assert Counter(n for _, _, n in loop_from(32)) == {"s0": 4, "s1": 4, "s2": 4}


def test_a_group_with_scripts_still_waiting_does_not_end_its_look(ws, loop_from):
    repeat(ws, "t_group001", "*/30 * * * *", group=dict.fromkeys("abc", "*/30 * * * *"))
    runs = loop_from(8)
    assert [n for _, _, n in runs] == ["a", "b", "c"]
    assert set(load_state(ws)["t_group001"]["group_runs"]) == {"a", "b", "c"}


def test_a_script_that_failed_never_holds_back_the_ones_still_waiting(ws, loop_from, monkeypatch):
    # its card stops the repeat while it is open; b and c were due before it opened
    repeat(ws, "t_group001", "*/15 * * * *", group=dict.fromkeys("abc", "*/15 * * * *"))
    monkeypatch.setattr(
        fixcheck, "waits_for_answer", lambda root, t: "group_runs" in load_state(ws).get(t["id"], {})
    )
    assert [n for _, _, n in loop_from(34)] == ["a", "b", "c"]  # and nothing at 09:15 and 09:30


def test_a_fast_script_runs_once_per_look_at_its_group(ws, loop_from):
    repeat(ws, "t_group001", "0 * * * *", group={"a": "* * * * *", "b": "*/30 * * * *", "c": "*/30 * * * *"})
    assert [n for _, _, n in loop_from(20)] == ["a", "b", "c"]


def test_a_repeat_of_every_5_minutes_goes_first_and_never_waits(ws, loop_from):
    repeat(ws, "t_ahalf001", "*/30 * * * *", script="keeper")
    repeat(ws, "t_btend001", "*/5 * * * *", script="tend")
    assert [(int(s), n) for s, _, n in loop_from(7)] == [(64, "tend"), (124, "keeper"), (364, "tend")]


def test_what_a_former_group_left_waiting_never_starts_a_script_whose_card_is_open(
    ws, loop_from, monkeypatch
):
    repeat(ws, "t_wasgroup", "*/5 * * * *", script="keeper")
    update_state(ws, "t_wasgroup", group_left=["b"])
    monkeypatch.setattr(fixcheck, "waits_for_answer", lambda root, t: True)
    assert loop_from(12) == []
