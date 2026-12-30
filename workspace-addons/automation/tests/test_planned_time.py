"""ORCH-6702: the loop looked once a minute counted from its own last look, whatever the clock said, so a repeat
planned for 08:42:00 started at 08:42:56 when the looks fell on :56 (AUTO-1 in the test of release 116)."""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import add_ticket, calls

from orch_automation import loop
from orch_automation.loop import Scheduler

START = datetime(2026, 11, 4, 8, 40, 56, tzinfo=UTC)


@pytest.fixture
def clock(ws, monkeypatch):
    """The loop on a clock of its own: `run(minutes, at={seconds: do})` returns when each script run started."""

    class Clock(datetime):
        t = START

        @classmethod
        def now(cls, tz=None):
            return cls.t.astimezone(tz) if tz else cls.t

    started, looks = [], []
    monkeypatch.setattr(loop, "datetime", Clock)
    monkeypatch.setattr(loop.time, "monotonic", lambda: (Clock.t - START).total_seconds())

    def script(root, t, name, member=False):
        started.append((Clock.t - START).total_seconds())
        return {"result": "started"}

    monkeypatch.setattr(loop, "start_script", script)

    def run(minutes, at=None):
        todo = sorted((at or {}).items())
        s = Scheduler(ws)

        def sleep(secs):
            assert secs > 0, "no rest between two looks"
            looks.append(secs)
            end = Clock.t + timedelta(seconds=secs)
            while todo and START + timedelta(seconds=todo[0][0]) <= end:
                todo.pop(0)[1]()
            Clock.t = end
            if Clock.t >= START + timedelta(minutes=minutes):
                raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            s.run_forever(sleep=sleep)
        return started

    run.looks = looks
    return run


def repeat(ws, cron, created="2026-11-04T08:41:04Z", **auto):
    ext = {"recurring": True, "cron": cron, "tz": "UTC", "script": "helper-tend", **auto}
    add_ticket(ws, "t_role0001", status="ready", created_at=created, ext={"automation": ext})


def test_a_repeat_made_by_hand_starts_at_its_planned_time_not_a_look_later(ws, clock):
    # made 8 s after a look, first planned 64 s after it; the next looks were at 60 s (too early) and 120 s
    started = clock(4, {8: lambda: repeat(ws, "* * * * *")})
    assert [int(s) for s in started] == [64, 124, 184], started


def test_the_looks_stay_about_one_a_minute_and_orchs_own_passes_are_asked_at_each(ws, clock):
    repeat(ws, "* * * * *", created="2026-11-04T08:40:30Z")
    clock(10)
    assert len(clock.looks) <= 12, clock.looks
    asked = [c for c in calls(ws) if c["args"][:2] == ["run", "own-passes"]]
    assert len(asked) >= 10  # a look brought forward never makes the next question to core a minute late


def test_a_repeat_that_is_off_or_plans_nothing_brings_no_look_forward(ws, clock):
    repeat(ws, "* * * * *", paused=True)
    clock(3)
    assert set(clock.looks) == {60}


def test_one_repeat_that_cannot_be_read_never_stops_the_others(ws, clock):
    repeat(ws, "* * * * *", created="2026-11-04T08:41:04Z")
    bad = {"recurring": True, "cron": "* * * * *", "tz": ["not", "a", "zone"], "script": "helper-tend"}
    add_ticket(ws, "t_bad00001", status="ready", ext={"automation": bad})
    assert [int(s) for s in clock(3)] == [64, 124]
    assert [c for c in calls(ws) if c["args"][:2] == ["run", "own-passes"]]  # the rest of the pass still runs
