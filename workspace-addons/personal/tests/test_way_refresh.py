"""ORCH-4402: a Mail/Messages way in sets how often the page server looks at it (refresh_minutes in way.toml), and
its look is kept as long; 5 minutes when it does not say; less than 5 is raised to 5."""

from __future__ import annotations

import threading

import pytest
from conftest import jrun
from test_inbox import MAILS, calls, make_source


@pytest.fixture(autouse=True)
def fresh_cache():
    from orch_personal import inbox

    inbox.forget_cache()
    yield
    inbox.forget_cache()


@pytest.fixture
def clock(monkeypatch):
    """Move the add-on's clock forward by hand: clock["now"] += 60."""
    import time

    from orch_personal import inbox

    now = {"now": time.time()}
    monkeypatch.setattr(inbox.time, "time", lambda: now["now"])
    return now


def mail_way(ws, slug, minutes=None):
    d = make_source(ws, slug, "mail", MAILS, slug.title())
    if minutes is not None:
        toml = (d / "way.toml").read_text()
        (d / "way.toml").write_text(toml.replace("[actions]", f"refresh_minutes = {minutes}\n[actions]"))
    return d


def turn_on(cli, *slugs):
    assert jrun(cli, "add", "mail")[0] == 0
    for s in slugs:
        assert jrun(cli, "ways", "on", s)[1]["status"] == "works"


def lists(ws, slug):
    return sum(1 for c in calls(ws, slug) if c["action"] == "list")


def new_process():
    from orch_personal import inbox

    with inbox._CACHE_LOCK:
        inbox._CACHE.clear()  # a helper call is a new process: nothing in memory


@pytest.mark.parametrize(
    ("value", "minutes"),
    [
        (None, 5),
        (15, 15),
        (5, 5),
        (2, 5),
        (0, 5),
        (-3, 5),
        (7.5, 7),
        (True, 5),
        ("15", 5),
        (10**9, 24 * 60),
        (float("nan"), 5),
        (float("inf"), 24 * 60),
    ],
)
def test_refresh_minutes_is_5_or_more_and_5_when_missing(value, minutes):
    from orch_personal import ways

    assert ways.refresh_minutes(value) == minutes


@pytest.mark.parametrize(("written", "minutes"), [(None, 5), (15, 15), (2, 5)])
def test_a_way_in_shows_its_refresh_minutes(cli, ws, written, minutes):
    mail_way(ws, "outlook", written)
    turn_on(cli, "outlook")
    from orch_personal import inbox

    (src,) = inbox.sources(ws, "mail")
    assert src["refresh_minutes"] == minutes
    assert inbox.look_every(src) == minutes * 60


def test_a_15_minute_way_in_is_kept_15_minutes(cli, ws, clock):
    mail_way(ws, "outlook", 15)
    turn_on(cli, "outlook")
    jrun(cli, "mail", "need-me")
    assert lists(ws, "outlook") == 1
    clock["now"] += 14 * 60
    new_process()
    jrun(cli, "mail", "need-me")
    assert lists(ws, "outlook") == 1, "still kept after 14 minutes, also in another process"
    clock["now"] += 61
    jrun(cli, "mail", "need-me")
    assert lists(ws, "outlook") == 2, "asked again after 15 minutes"


@pytest.mark.parametrize("written", [None, 2])
def test_without_it_or_under_5_a_look_is_kept_5_minutes(cli, ws, clock, written):
    mail_way(ws, "outlook", written)
    turn_on(cli, "outlook")
    jrun(cli, "mail", "need-me")
    clock["now"] += 4 * 60
    jrun(cli, "mail", "need-me")
    assert lists(ws, "outlook") == 1
    clock["now"] += 61
    jrun(cli, "mail", "need-me")
    assert lists(ws, "outlook") == 2


def test_each_way_in_keeps_its_own_time(cli, ws, clock):
    mail_way(ws, "outlook", 15)
    mail_way(ws, "gmail")
    turn_on(cli, "outlook", "gmail")
    first = jrun(cli, "mail", "list")[1]
    clock["now"] += 6 * 60
    again = jrun(cli, "mail", "list")[1]
    assert (lists(ws, "outlook"), lists(ws, "gmail")) == (1, 2), "only the 5-minute way in was asked again"
    assert len(again["items"]) == len(first["items"]), (
        "the kept answer of the 15-minute way in is still shown"
    )
    clock["now"] += 10 * 60
    jrun(cli, "mail", "list")
    assert (lists(ws, "outlook"), lists(ws, "gmail")) == (2, 3)


def test_looking_now_asks_every_way_in(cli, ws, clock):
    from orch_personal import inbox

    mail_way(ws, "outlook", 15)
    turn_on(cli, "outlook")
    jrun(cli, "mail", "need-me")
    srcs = inbox.sources(ws, "mail")
    inbox.look(ws, "mail", srcs, fresh=True)
    assert lists(ws, "outlook") == 2, "the person's Look now does not wait 15 minutes"


class Beats(threading.Event):
    """The loop's stop event: records each wait and lets the test move the clock between beats."""

    def __init__(self, clock, beats):
        super().__init__()
        self.clock, self.beats, self.waits = clock, beats, []

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if len(self.waits) >= self.beats:
            self.set()
        else:
            self.clock["now"] += timeout + 2  # the look itself takes a moment
        return self.is_set()


def run_loop(ws, clock, beats):
    from orch_personal import inbox

    stop = Beats(clock, beats)
    inbox.refresh_loop(ws, stop).join(10)
    return stop.waits


def test_the_page_server_looks_at_a_15_minute_way_in_every_15_minutes(cli, ws, clock):
    mail_way(ws, "outlook", 15)
    turn_on(cli, "outlook")
    waits = run_loop(ws, clock, 4)
    assert waits == [900.0] * 4
    assert lists(ws, "outlook") == 4, "once per beat, never stretched to two beats"


def test_the_page_server_wakes_for_the_shortest_way_in(cli, ws, clock):
    mail_way(ws, "outlook", 15)
    mail_way(ws, "gmail")
    turn_on(cli, "outlook", "gmail")
    waits = run_loop(ws, clock, 6)
    assert max(waits) == 300.0 and min(waits) > 290, "about every 5 minutes, waking when the next is due"
    assert lists(ws, "gmail") == 6
    assert lists(ws, "outlook") == 2, "the 15-minute way in only on every third beat"


def test_the_page_server_keeps_5_minutes_when_no_way_in_says(cli, ws, clock):
    mail_way(ws, "outlook")
    turn_on(cli, "outlook")
    assert run_loop(ws, clock, 2) == [300.0, 300.0]
    assert lists(ws, "outlook") == 2


def test_ways_in_whose_times_do_not_divide_each_keep_their_own(cli, ws, clock):
    """Review point: a 7- and a 10-minute way in; the loop wakes when the first is due, so the 10-minute one is
    not stretched to 14."""
    mail_way(ws, "outlook", 10)
    mail_way(ws, "gmail", 7)
    turn_on(cli, "outlook", "gmail")
    run_loop(ws, clock, 6)
    assert lists(ws, "outlook") == 3, "at 0, 10 and 20 minutes"
    assert lists(ws, "gmail") == 4, "at 0, 7, 14 and 21 minutes"


def test_a_look_thrown_away_elsewhere_is_not_served_from_memory(cli, ws, clock):
    from orch_personal import inbox

    mail_way(ws, "outlook", 15)
    turn_on(cli, "outlook")
    jrun(cli, "mail", "need-me")
    for part in inbox.PARTS:  # what forget_cache does in another process: only the file goes
        inbox._look_file(ws, part).unlink(missing_ok=True)
    jrun(cli, "mail", "need-me")
    assert lists(ws, "outlook") == 2


def test_a_way_in_turned_off_is_not_shown_from_its_kept_look(cli, ws, clock):
    mail_way(ws, "outlook", 15)
    turn_on(cli, "outlook")
    assert jrun(cli, "mail", "list")[1]["items"]
    assert jrun(cli, "ways", "off", "outlook")[0] == 0
    assert not jrun(cli, "mail", "list")[1]["items"]


def test_checked_is_when_the_oldest_answer_was_asked(cli, ws, clock):
    import time

    mail_way(ws, "outlook", 15)
    mail_way(ws, "gmail")
    turn_on(cli, "outlook", "gmail")
    first = clock["now"]
    jrun(cli, "mail", "list")
    clock["now"] += 6 * 60
    out = jrun(cli, "mail", "list")[1]
    assert out["checked"] == time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(first))
