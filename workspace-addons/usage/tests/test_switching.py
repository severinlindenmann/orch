"""Early switching with a faked account switcher and a fake clock. No test may reach the real switcher: every test
names a fake (or a missing one) through ORCH_USAGE_SWITCHER."""

import json
import os
import time
from datetime import UTC, datetime, timedelta

import pytest
from conftest import jrun, switcher_data

from orch_usage import cli as usage_cli
from orch_usage import evenpace, page, service, store, switching
from orch_usage.readers import SubscriptionUse

T0 = datetime(2026, 11, 16, 18, 0, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def never_the_real_switcher(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCH_USAGE_SWITCHER", str(tmp_path / "no-switcher-here"))


@pytest.fixture(autouse=True)
def the_order_is_the_persons(monkeypatch):
    """These tests are about limits and switching in a set order; the order by itself: test_pace_order.py."""
    monkeypatch.setattr(evenpace, "is_on", lambda root: False)


def seed(cli):
    """The owner's rules by label: first 95 % / 5 h and 100 % / week, then TEAMCO 92 / 70, then second 92 / 100."""
    assert jrun(cli, "list")[0] == 0
    for args in (
        ("limit", "first", "95%", "--period", "5h"),
        ("limit", "first", "100%", "--period", "week"),
        ("limit", "TEAMCO", "92", "--period", "5h"),
        ("limit", "TEAMCO", "70", "--period", "week"),
        ("limit", "second", "92%", "--period", "5h"),
        ("limit", "second", "100%", "--period", "week"),
        ("order", "TEAMCO", "2"),
    ):
        code, out = jrun(cli, *args, "--by", "human:owner")
        assert code == 0, out


def usage_rows(ws, since=None):
    return [h for h in store.history(ws)[::-1] if h["who"] == "usage" and h["what"] != "account found"]


def at(seconds):
    return T0 + timedelta(seconds=seconds)


# ---------------------------------------------------------------- show only


def test_switching_is_off_until_turned_on_and_only_says_what_it_would_do(cli, switcher, ws):
    seed(cli)  # first is active with 5 hours at 97 %: over its 95 % limit
    r = switching.look(ws, at(0))
    assert r["did"] == "would switch" and (r["active"], r["target"]) == ("first", "TEAMCO")
    switching.look(ws, at(30))  # the same choice is written once, not every 30 seconds
    assert switcher.changes() == [] and switcher.active() == 1
    rows = usage_rows(ws)
    assert [(h["what"], h["before"], h["after"]) for h in rows] == [
        ("would switch to TEAMCO", "first", "TEAMCO")
    ]
    assert "5 hours 97%, stops at 95%" in rows[0]["why"]


def test_without_the_switcher_it_shows_and_warns_only(cli, ws):
    code, d = jrun(cli, "run", "--once")
    assert code == 0 and d["switcher"] is False and d["did"] == "nothing"
    code, out, _ = cli("run", "--once")
    assert "does not switch" in out
    code, d = jrun(cli, "switching", "on", "--by", "human:owner")
    assert code == 0 and d["switching"] is True and "does not switch" in d["next"]
    code, d = jrun(cli, "status")
    assert code == 1 and d["switcher"] is False and d["running"] is False


def test_switching_on_and_off_is_in_the_history(cli, ws):
    assert jrun(cli, "switching", "on", "--by", "human:owner")[1]["changed"] is True
    assert jrun(cli, "switching", "on", "--by", "human:owner")[1]["changed"] is False
    assert jrun(cli, "switching", "off", "--by", "human:owner")[1]["changed"] is True
    rows = store.history(ws)
    assert [(h["what"], h["who"]) for h in rows] == [
        ("switching turned off", "human:owner"),
        ("switching turned on", "human:owner"),
    ]
    code, out, _ = cli("history")
    assert code == 0 and "Switching turned on" in out


# ---------------------------------------------------------------- switching


def test_moves_to_the_first_account_under_its_limits(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    r = switching.look(ws, at(0))
    assert r["did"] == "switched" and switcher.active() == 3  # TEAMCO is slot 3, second in the owner's order
    assert switcher.changes() == ["enable 3", "switch 3"]
    h = usage_rows(ws)[-1]
    assert (h["what"], h["before"], h["after"], h["label"]) == (
        "switched to TEAMCO",
        "first",
        "TEAMCO",
        "TEAMCO",
    )
    assert switching.look(ws, at(30))["did"] == "stay"
    assert switcher.changes() == ["enable 3", "switch 3"]


def test_switches_early_when_the_limit_would_come_within_ten_minutes(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.use(first=(80.0, 50.0))
    assert switching.look(ws, at(0))["did"] == "stay"  # one sample: no pace yet, 80 % is under 95 %
    switcher.use(first=(81.0, 50.0))
    assert switching.look(ws, at(150))["did"] == "stay"  # under five minutes apart: still no pace
    switcher.use(first=(90.0, 50.0))
    r = switching.look(ws, at(300))  # 2 % a minute: 90 + 20 reaches 95 within 10 minutes
    assert r["did"] == "switched" and r["pace"]["5h"] == pytest.approx(2.0)
    assert switcher.active() == 3
    assert "reached in under 10 min" in usage_rows(ws)[-1]["why"]


def test_one_refresh_jump_is_not_read_as_a_burst(cli, switcher, ws):
    """The switcher refreshes now and then: a jump seen over a short look must not switch (ORCH-93 finding 8)."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.use(first=(60.0, 50.0))
    switching.look(ws, at(0))
    switcher.use(first=(75.0, 50.0))  # one refresh: 15 % appears at once
    for s in (30, 60, 120, 240):
        assert switching.look(ws, at(s))["did"] == "stay"
    assert switcher.changes() == []


def test_the_reason_names_the_account_that_was_left(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.use(first=(97.0, 50.0))
    assert switching.look(ws, at(0))["did"] == "switched"
    row = usage_rows(ws)[-1]
    assert row["after"] == "TEAMCO" and row["why"].startswith("first: 5 hours 97%")


def test_slow_pace_stays(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    for i, pct in enumerate((80.0, 80.5, 81.0)):  # 1 % a minute: 81 + 10 stays under 95
        switcher.use(first=(pct, 50.0))
        assert switching.look(ws, at(30 * i))["did"] == "stay"
    assert switcher.changes() == []


def test_an_account_left_early_is_not_taken_back_until_its_use_drops(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.use(first=(80.0, 50.0))
    switching.look(ws, at(0))
    switcher.use(first=(90.0, 50.0))
    assert switching.look(ws, at(300))["did"] == "switched"  # 2 % a minute
    for s in (
        330,
        360,
        450,
        600,
    ):  # on TEAMCO: its use looks flat for a few minutes (the switcher reads now and
        assert (
            switching.look(ws, at(s))["did"] == "stay"
        )  # then), first still 84 %: the remembered pace counts
    assert switcher.active() == 3
    switcher.use(first=(0.0, 51.0))  # first's 5 hours started again
    switcher.reset_5h(1)
    r = switching.look(ws, at(630))
    assert r["did"] == "switched" and switcher.active() == 1
    assert [h["after"] for h in usage_rows(ws)] == ["TEAMCO", "first"]


def leave_first_early(cli, switcher, ws):
    """first works from 80 to 90 % of its 5 hours (stop 95) and is left at 300 s; TEAMCO reports no 5 hours."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.use(first=(80.0, 50.0))
    switching.look(ws, at(0))
    switcher.use(first=(90.0, 50.0))
    assert switching.look(ws, at(300))["did"] == "switched" and switcher.active() == 3


def helper_start(ws, t):
    from orch_usage import routing

    r = {"ticket": "t_aaaaaa", "ext": {}, "agent": "main-tool", "agents": ["main-tool"], "chosen": {}}
    return routing.decide(ws, r, at=t)


@pytest.mark.parametrize("starts", [False, True], ids=["loop-alone", "with-helper-starts"])
@pytest.mark.parametrize("window", [True, False], ids=["other-has-5-hours", "other-has-only-a-week"])
def test_an_account_left_near_its_stop_is_taken_back_when_its_window_starts_again(
    cli, switcher, ws, window, starts, monkeypatch
):
    """ORCH-4830: 22 Dec, the login went back 30 minutes later with nothing changed, by a helper start."""
    leave_first_early(cli, switcher, ws)
    if not window:
        real = switching.cswap.read

        def only_a_week(*a, **kw):
            found = real(*a, **kw)
            for f in found:
                if f.label == "TEAMCO":
                    f.windows.pop("5h", None)
            return found

        monkeypatch.setattr(switching.cswap, "read", only_a_week)
    for s in range(330, 300 + 45 * 60, 30):  # its use stays flat, long after the pace is forgotten
        assert switching.look(ws, at(s))["did"] == "stay", s
        if starts and s % 300 == 0:
            assert helper_start(ws, at(s + 5))["account"] == "TEAMCO", s
    assert switcher.changes() == ["enable 3", "switch 3"]
    switcher.use(first=(0.0, 51.0))  # first's 5 hours started again
    switcher.reset_5h(1, "2026-11-17T04:00:00+00:00")
    switching.look(ws, at(3030))
    if starts:  # the loop keeps the account a start just ran on (ORCH-3841); the next start goes by the order
        assert helper_start(ws, at(3035))["account"] == "first"
    assert switcher.active() == 1


@pytest.mark.parametrize("how", ["time passed", "use dropped", "new stop"])
def test_what_frees_an_account_left_near_its_stop(how):
    from orch_usage.readers import Window

    a = _acc("main", 1)
    a["rule"]["limits"] = [{"value": 95, "unit": "%", "period": "5h"}]
    reset = "2026-11-16T20:00:00+00:00"

    def use(pct, active):
        w = {"5h": Window(pct, reset)}
        return SubscriptionUse(key=a["source"]["key"], label="main", slot=1, active=active, windows=w)

    memory = {}
    switching.note_left(memory, switching.judge(a, use(90.0, True), {"5h": 1.0}, 10), T0)

    def back(pct=90.0, t=T0):
        return switching.judge(a, use(pct, False), {}, 10, left=switching.live_left(memory, t))

    kept = back(91.0)  # a helper still at work there: more use, not less
    assert kept.under and kept.left and not kept.good and "left near its stop" in kept.why
    if how == "time passed":
        assert back(t=T0 + timedelta(hours=2)).good
    elif how == "use dropped":
        assert back(3.0).good
    else:
        a["rule"]["limits"][0]["value"] = 100
        assert back().good


def test_an_account_left_near_its_stop_still_takes_a_start_when_no_other_has_room(cli, switcher, ws):
    from orch_usage import asking

    leave_first_early(cli, switcher, ws)
    t = at(300 + 40 * 60)
    switcher.use(first=(90.0, 50.0), second=(93.0, 40.0), third=(95.0, 50.0))
    assert asking.ask(ws, "helpers", at=t) == {"go": True, "account": "first"}
    assert helper_start(ws, t)["account"] == "first" and switcher.active() == 1


def test_after_the_loops_own_switch_the_kept_look_names_the_new_account(cli, switcher, ws):
    """ORCH-4830: a helper start seconds later read the old account as in use and switched a second time."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    assert switching.look(ws, at(0))["did"] == "switched"
    assert [f.label for f in switching.last_found(ws, at(5)) if f.active] == ["TEAMCO"]
    assert helper_start(ws, at(5))["account"] == "TEAMCO"
    assert switcher.changes() == ["enable 3", "switch 3"]


def test_weekly_limit_counts_too_and_an_account_turned_off_is_skipped(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    jrun(cli, "off", "second", "--by", "human:owner")
    switcher.use(first=(97.0, 80.0), third=(10.0, 70.0))  # first over 5 hours, TEAMCO at its 70 % week
    r = switching.look(ws, at(0))
    assert r["all_at_limit"] is True and switcher.changes() == []  # second is off: nowhere to go


def test_every_account_at_its_limit_warns_once_and_stays(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.use(first=(97.0, 80.0), second=(93.0, 40.0), third=(95.0, 50.0))
    r = switching.look(ws, at(0))
    assert r["all_at_limit"] is True and r["did"] == "stay" and switcher.changes() == []
    switching.look(ws, at(30))
    warn = [h for h in usage_rows(ws) if h["what"].startswith("warning")]
    assert len(warn) == 1 and "first: 5 hours 97%" in warn[0]["after"] and "@" not in json.dumps(warn)
    switcher.use(first=(97.0, 80.0), second=(10.0, 40.0), third=(95.0, 50.0))  # second has room again
    assert switching.look(ws, at(60))["did"] == "switched" and switcher.active() == 2
    switcher.use(first=(97.0, 80.0), second=(99.0, 40.0), third=(95.0, 50.0))
    switching.look(ws, at(90))  # all at a limit again: a second warning
    assert len([h for h in usage_rows(ws) if h["what"].startswith("warning")]) == 2


def _warn_ids(ws, t):
    return [r["id"] for r in switching.needs_rows(ws, at(t)) if r["kind"].startswith("usage:all-at-limit")]


def test_every_account_at_its_limit_reaches_the_person_once_as_one_row(cli, switcher, ws):
    """ORCH-644: one row in `orch usage needs` with a stable id while it lasts, not one per look."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.use(first=(97.0, 80.0), second=(93.0, 40.0), third=(95.0, 50.0))
    switching.look(ws, at(0))
    first = _warn_ids(ws, 0)
    assert first == [f"usage:all-at-limit:{switching._iso(at(0))}"]
    for n in range(1, 6):  # five more looks: the same one row
        switching.look(ws, at(30 * n))
        assert _warn_ids(ws, 30 * n) == first
    (row,) = [r for r in switching.needs_rows(ws, at(150)) if r["id"] == first[0]]
    assert row["source"] == "usage" and row["ticket"] is None and row["tone"] == "bad"
    # the title is not said again in the text, and the hint has no brackets inside brackets
    assert not row["text"].lower().startswith("every account is")
    assert "(" not in row["cli"]
    assert (
        row["actions"][0]["verb"] == "seen" and row["actions"][0]["target"] == f"all-at-limit:{row['since']}"
    )
    # a look that stopped long ago is not shown: it may be out of date (the command reads the clock: T0 is old)
    assert _warn_ids(ws, 150 + 60 * switching.FRESH_MINUTES) == []


def test_a_warning_comes_back_only_after_it_cleared_and_started_again(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    full = {"first": (97.0, 80.0), "second": (93.0, 40.0), "third": (95.0, 50.0)}
    room = {"first": (97.0, 80.0), "second": (10.0, 40.0), "third": (95.0, 50.0)}
    switcher.use(**full)
    switching.look(ws, at(0))
    first = _warn_ids(ws, 0)
    switcher.use(active=switcher.active(), **room)  # a flicker: room for one look, then full again
    switching.look(ws, at(30))
    assert _warn_ids(ws, 30) == []  # gone while it is gone
    switcher.use(active=switcher.active(), **full)
    switching.look(ws, at(60))
    assert _warn_ids(ws, 60) == first  # back within 10 minutes: the same warning, not a new card
    switcher.use(active=switcher.active(), **room)
    switching.look(ws, at(90))
    switching.look(ws, at(90 + 60 * switching.CLEAR_MINUTES))  # gone for 10 minutes: cleared
    switcher.use(active=switcher.active(), **full)
    t = 120 + 60 * switching.CLEAR_MINUTES
    switching.look(ws, at(t))
    again = _warn_ids(ws, t)
    assert again and again != first  # it came back: a new row the person is told about once more


def test_a_warning_gone_ten_minutes_starts_anew_even_without_a_look_between():
    t = T0
    a = switching._episodes({}, {"all-at-limit": {}}, t)
    b = switching._episodes(a, {}, t + timedelta(seconds=30))
    assert b["all-at-limit"]["since"] == a["all-at-limit"]["since"] and b["all-at-limit"]["cleared"]
    later = t + timedelta(seconds=30, minutes=switching.CLEAR_MINUTES)
    c = switching._episodes(b, {"all-at-limit": {}}, later)
    assert c["all-at-limit"] == {"since": switching._iso(later)}
    d = switching._episodes(b, {"all-at-limit": {}}, later - timedelta(seconds=1))
    assert d["all-at-limit"] == {"since": a["all-at-limit"]["since"]}  # back in time: the same warning


def test_a_failure_that_moves_to_another_account_is_the_same_warning():
    a = switching._episodes({}, {"switch-failed": {"to": "a_111111", "label": "A"}}, T0)
    b = switching._episodes(
        a, {"switch-failed": {"to": "a_222222", "label": "B"}}, T0 + timedelta(minutes=11)
    )
    assert b["switch-failed"] == {"to": "a_222222", "label": "B", "since": a["switch-failed"]["since"]}


def test_a_failed_switch_alone_is_not_every_account_at_its_limit(cli, switcher, ws):
    """The accounts a switch failed to are left out of the choice, but they still have room under their limits."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.failing()
    switching.look(ws, at(0))
    kinds = [r["kind"] for r in switching.needs_rows(ws, at(0))]
    assert kinds == ["usage:switch-failed"]
    assert not any("Every account" in w for w in jrun(cli, "list")[1]["warnings"])


def test_got_it_hides_a_warning_until_it_comes_back(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.use(first=(97.0, 80.0), second=(93.0, 40.0), third=(95.0, 50.0))
    switching.look(ws, at(0))
    (row,) = [r for r in switching.needs_rows(ws, at(0)) if r["kind"] == "usage:all-at-limit"]
    assert jrun(cli, "act", "seen", "all-at-limit:2020-01-01T00:00:00Z", "--by", "human:owner")[0] != 0
    code, out = jrun(cli, "act", "seen", row["actions"][0]["target"], "--by", "human:owner")
    assert code == 0 and out["changed"] is True, out
    switching.look(ws, at(30))
    assert _warn_ids(ws, 30) == []
    assert any(h["what"].startswith("warning seen") for h in store.history(ws))
    assert jrun(cli, "act", "seen", "bogus:x", "--by", "human:owner")[0] != 0


def test_a_failed_switch_reaches_the_person_once_and_clears_after_a_switch(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.failing()
    switching.look(ws, at(0))
    switching.look(ws, at(30))
    rows = [r for r in switching.needs_rows(ws, at(30)) if r["kind"] == "usage:switch-failed"]
    assert len(rows) == 1 and "TEAMCO" in rows[0]["title"] and rows[0]["tone"] == "warn"
    assert rows[0]["id"] == f"usage:switch-failed:{switching._iso(at(0))}"
    switching.look(ws, at(601))  # tried again, failed again: still the same one row
    assert [r["id"] for r in switching.needs_rows(ws, at(601)) if r["kind"] == "usage:switch-failed"] == [
        rows[0]["id"]
    ]
    switcher.failing(False)
    switching.look(ws, at(1300))
    assert [r for r in switching.needs_rows(ws, at(1300)) if r["kind"] == "usage:switch-failed"] == []


def test_near_every_limit_it_still_leaves_an_account_that_is_over(cli, switcher, ws):
    """No account is safe for 10 minutes, but the active one is over its limit and another still has room."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.use(first=(90.0, 50.0), second=(91.0, 40.0), third=(91.0, 50.0))
    switching.look(ws, at(0))
    switcher.use(first=(96.0, 50.0), second=(91.0, 40.0), third=(91.0, 50.0))
    r = switching.look(ws, at(300))  # 1.2 % a minute: nobody lasts 10 minutes; first is over 95 %
    assert r["all_at_limit"] is True and r["did"] == "switched" and switcher.active() == 3


def test_a_failed_switch_is_written_and_tried_again_after_ten_minutes(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.failing()
    assert switching.look(ws, at(0))["did"] == "switch failed"
    assert switching.look(ws, at(30))["did"] == "waiting to try again"
    assert next(h["what"] for h in usage_rows(ws)) == "could not switch to TEAMCO"
    switcher.failing(False)
    assert switching.look(ws, at(601))["did"] == "switched"


def test_a_failed_switch_tries_the_next_good_account_at_once(cli, switcher, ws):
    """ORCH-620: it waited ten minutes on the same account; now the next account in order is tried in the same look."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    first = switcher.active()
    tried = []

    def switch(slot):
        tried.append(slot)
        return len(tried) > 1 and switching._switch(slot)  # the first account it tries never works

    r = switching.look(ws, at(0), switch=switch)
    assert r["did"] == "switched" and len(tried) == 2 and tried[0] != tried[1]
    assert switcher.active() == tried[1] != first
    assert next(h["what"] for h in usage_rows(ws)) == "could not switch to TEAMCO"


def test_a_failed_switch_and_a_full_house_show_in_list_and_status(cli, switcher, ws):
    """ORCH-620: both warnings stayed in the history; now list and status say them too."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.failing()
    switching.look(ws, at(0))
    _, out = jrun(cli, "list")
    assert any("Could not switch to TEAMCO" in w for w in out["warnings"])


LIMIT_WORDS = ("very account is full", "very account is at", "accounts are full")


def _says_full(text) -> bool:
    return any(w in (text if isinstance(text, str) else json.dumps(text)) for w in LIMIT_WORDS)


def test_a_failed_switch_never_says_that_every_account_is_full(cli, switcher, ws):
    """ORCH-4917: first is over its limit, the two others have room, but no switch works."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.use(first=(100.0, 50.0), second=(5.0, 20.0), third=(42.0, 61.0))
    switcher.failing()
    r = switching.look(ws, at(0))
    assert r["did"] == "switch failed" and r["failed"] == ["TEAMCO", "second"]
    r = switching.look(ws, at(30))  # both are left out now: still not "every account is full"
    assert r["did"] == "waiting to try again" and r["all_at_limit"] is False
    assert usage_cli._look_text(r) == "Waiting to try TEAMCO and second again."
    memory = switching._read(switching.memory_path(ws))
    assert (
        memory["all_at_limit"] is False and memory["last"]["why"] == "could not switch to TEAMCO and second"
    )
    assert page.build(usage_cli.gather(ws), ws).get("all_at_limit", False) is False
    check = "Check that the account switcher works and that TEAMCO and second are still signed in."
    for cmd in ("status", "list"):
        _, out, _ = cli(cmd)
        assert "Warning: Could not switch to TEAMCO" in out and check in out and not _says_full(out)
    rows = usage_rows(ws)
    assert [h["what"] for h in rows] == ["could not switch to TEAMCO", "could not switch to second"]
    assert rows[0]["why"] == (
        "first: 5 hours 100%, stops at 95%. Check that the account switcher works and that TEAMCO is still signed in."
    )
    assert not _says_full(rows) and not _says_full(switching.needs_rows(ws, at(30)))


def test_a_failed_switch_while_the_account_in_use_still_has_room(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    accounts = store.load(ws)["accounts"]
    found = switching.cswap.read()
    ids = {a["label"]: a["id"] for a in accounts}
    active = next(f for f in found if f.active)
    active.windows["5h"].pct = 94.0  # under its 95 %, but the pace reaches it
    ch = switching.choose(accounts, found, {"5h": 1.0}, 10, frozenset({ids["TEAMCO"], ids["second"]}))
    assert ch.target is ch.active and ch.all_at_limit is False
    assert ch.why == "could not switch to TEAMCO and second; staying"


def test_a_full_house_is_still_said_after_a_failed_switch(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.failing()
    switching.look(ws, at(0))
    switcher.use(first=(97.0, 80.0), second=(93.0, 40.0), third=(95.0, 50.0))
    assert switching.look(ws, at(30))["all_at_limit"] is True
    assert switching._read(switching.memory_path(ws))["all_at_limit"] is True
    assert _warn_ids(ws, 30) != []


def test_numbers_that_cannot_be_read_end_the_full_warning(cli, switcher, ws, monkeypatch):
    """ORCH-4917: the warning of an older look is no fact any more once the switcher's answer cannot be read."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.use(first=(97.0, 80.0), second=(93.0, 40.0), third=(95.0, 50.0))
    switching.look(ws, at(0))
    assert _says_full(cli("status")[1]) and _warn_ids(ws, 0)
    read = switching.cswap.read

    def broken(*a, **k):
        raise switching.cswap.ReaderError("The account switcher's answer could not be read.")

    monkeypatch.setattr(switching.cswap, "read", broken)
    assert not _says_full(cli("list")[1])  # also before the loop looks again
    assert switching.look(ws, at(30))["did"] == "nothing"
    status = cli("status")[1]
    assert not _says_full(status) and "nothing (The account switcher's answer could not be read.)" in status
    model = page.build(usage_cli.gather(ws), ws)
    assert not model.get("all_at_limit") and not _says_full([model["status"], model["warnings"]])
    assert _warn_ids(ws, 30) == []
    monkeypatch.setattr(switching.cswap, "read", read)
    switching.look(ws, at(60))  # read again and still full: the same warning, not a second history line
    assert _warn_ids(ws, 60) == [f"usage:all-at-limit:{switching._iso(at(0))}"]
    assert len([h for h in usage_rows(ws) if h["what"].startswith("warning")]) == 1
    assert "nothing" not in cli("status")[1]


def test_no_account_yet_is_not_a_full_house(cli, switcher, ws):
    """ORCH-5289: a new workspace knows no account; nothing is full, so Home and the history say nothing."""
    ch = switching.choose([], [], {}, 10)
    assert ch.target is None and ch.all_at_limit is False
    switcher.no_accounts()
    r = switching.look(ws, at(0))
    assert r["did"] == "stay" and r["all_at_limit"] is False
    assert _warn_ids(ws, 0) == [] and usage_rows(ws) == []
    for words in ("list", "status"):
        assert not _says_full(cli(words)[1])
    out = cli("run", "--once")[1]
    assert "No account is in use." in out and "None" not in out and not _says_full(out)


def test_a_full_warning_goes_when_no_account_is_left(cli, switcher, ws):
    """ORCH-5289: a warning an older look left ends at the next look; accounts that are full are still said."""
    seed(cli)
    switcher.use(first=(97.0, 80.0), second=(93.0, 40.0), third=(95.0, 50.0))
    assert switching.look(ws, at(0))["all_at_limit"] is True and _warn_ids(ws, 0)
    switcher.no_accounts()
    switching.look(ws, at(30))
    assert _warn_ids(ws, 30) == [] and not _says_full(cli("list")[1])


def test_a_could_not_switch_line_goes_once_the_account_is_in_use(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switcher.failing()
    switching.look(ws, at(0))
    assert "Could not switch to TEAMCO" in cli("status")[1]
    switcher.use(active=3)  # the person switched by hand
    switching.look(ws, at(30))
    out = cli("status")[1]
    assert "Could not switch to TEAMCO" not in out and "that TEAMCO" not in out
    assert store.find(store.load(ws)["accounts"], "TEAMCO")["id"] not in (
        switching._read(switching.memory_path(ws)).get("failed") or {}
    )


def test_a_second_switcher_is_noted_tried_once_more_then_usage_stops_and_asks(cli, switcher, ws):
    """ORCH-591 / ORCH-612: another program switched back after every Usage switch (12 switches in 20 minutes).
    Usage writes the outside switch, switches away once more, then stops and asks once which rule should win."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    assert switching.look(ws, at(0))["did"] == "switched"
    assert switching.needs_rows(ws) == []
    switcher.use(active=1)  # the other program switches back to the first account
    assert switching.look(ws, at(120))["did"] == "switched"  # the one more try
    switcher.use(active=1)  # and again
    for n in range(2, 10):  # every later look stays: no fight
        assert switching.look(ws, at(120 * n))["did"] == "held"
    assert switcher.active() == 1
    assert [c for c in switcher.changes() if c.startswith("switch")] == ["switch 3", "switch 3"]
    assert [h["what"] for h in usage_rows(ws)] == [
        "switched to TEAMCO",
        "another program switched to first",
        "switched to TEAMCO",
        "stopped switching: another program keeps switching back to first",
    ]
    rows = switching.needs_rows(ws)
    assert len(rows) == 1  # asked once, not once per look
    r = rows[0]
    assert r["source"] == "usage" and r["tone"] == "needs-you" and "Which rule should win?" in r["text"]
    assert [(x["verb"], x["target"]) for x in r["actions"]] == [("switching", "on"), ("switching", "off")]
    code, out = jrun(cli, "needs")
    assert code == 0 and out == rows


def test_answer_usage_wins_switches_again_and_asks_again_only_after_a_new_fight(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switching.look(ws, at(0))
    for n in (1, 2):
        switcher.use(active=1)
        switching.look(ws, at(120 * n))
    assert switching.held(ws)
    code, out = jrun(cli, "act", "switching", "on", "--by", "human:owner")  # the button "Usage's rules win"
    assert code == 0 and out["changed"] is True
    assert switching.needs_rows(ws) == []
    assert switching.look(ws, at(400))["did"] == "switched"
    assert "switching again: Usage's rules win" in [h["what"] for h in store.history(ws)]
    switcher.use(active=1)  # the other program still runs: one more try, then ask again
    assert switching.look(ws, at(500))["did"] == "switched"
    switcher.use(active=1)
    assert switching.look(ws, at(600))["did"] == "held"
    assert len(switching.needs_rows(ws)) == 1


def test_answer_the_other_program_wins_turns_switching_off(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switching.look(ws, at(0))
    for n in (1, 2):
        switcher.use(active=1)
        switching.look(ws, at(120 * n))
    code, _ = jrun(cli, "act", "switching", "off", "--by", "human:owner")
    assert code == 0
    assert switching.needs_rows(ws) == []
    assert switching.look(ws, at(400))["did"] == "would switch"
    assert switcher.active() == 1


def test_a_held_account_is_let_go_when_there_is_nothing_to_fight_about(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switching.look(ws, at(0))
    for n in (1, 2):
        switcher.use(active=1)
        switching.look(ws, at(120 * n))
    assert switching.held(ws)
    switcher.use(active=1, first=(10, 10))  # first's use dropped (a reset): staying is right
    assert switching.look(ws, at(400))["did"] == "stay"
    assert switching.needs_rows(ws) == []


def test_without_a_second_switcher_nothing_is_noted(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    assert switching.look(ws, at(0))["did"] == "switched"
    for n in range(1, 5):
        assert switching.look(ws, at(60 * n))["did"] == "stay"
    assert [h["what"] for h in usage_rows(ws)] == ["switched to TEAMCO"]


def test_a_switch_that_did_not_change_the_account_in_use_is_not_written_as_done(
    cli, switcher, ws, monkeypatch
):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    monkeypatch.setattr(switching, "_stuck", lambda key, read=None: False)
    assert switching.look(ws, at(0))["did"] == "switch failed"
    assert next(h["what"] for h in usage_rows(ws)) == "could not switch to TEAMCO"


def test_a_rule_that_ended_falls_back_before_choosing(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    jrun(cli, "limit", "first", "99%", "--period", "5h", "--end", "2099-01-01", "--by", "human:owner")
    assert switching.look(ws, at(0))["did"] == "stay"  # 97 % is under the temporary 99 %
    # 3 Jan UTC: past the end of 1 Jan in every zone (2 Jan 00:00 UTC is still before it west of UTC, #2723)
    assert switching.look(ws, datetime(2099, 1, 3, tzinfo=UTC))["did"] == "switched"  # back to 95 %


def test_nothing_secret_is_written(cli, switcher, ws):
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    switching.look(ws, at(0))
    d = store.usage_dir(ws)
    text = "".join(p.read_text() for p in d.iterdir() if p.is_file())
    assert "@" not in text and "example.test" not in text


# ---------------------------------------------------------------- the loop


def test_the_switching_loop_is_a_background_part_orch_start_keeps_running():
    """ORCH-3281: the subscription guard is this loop. orch starts (and the doctor watches) only an add-on's
    background part; without `background = true` the guard would never be scheduled again."""
    import tomllib
    from pathlib import Path

    import orch_usage

    m = tomllib.loads((Path(orch_usage.__file__).parent / "orch-addon.toml").read_text(encoding="utf-8"))
    assert m["background"] is True and m["run"] == "orch_usage"


def test_loop_looks_every_30_seconds_and_stops_when_usage_is_turned_off(cli, switcher, ws):
    seed(cli)
    clock = iter(at(30 * i) for i in range(100))
    slept, on = [], iter([True, True, True, False])
    switching.run_forever(
        ws, clock=lambda: next(clock), sleep=slept.append, log=lambda m: None, active=lambda r: next(on)
    )
    assert slept == [30, 30, 30]
    assert (
        json.loads((store.usage_dir(ws) / "switching.json").read_text())["last"]["at"]
        == "2026-11-16T18:01:00Z"
    )


def test_loop_reads_its_pace_from_config_and_survives_a_bad_look(cli, ws, monkeypatch):
    (ws / ".orch/config.toml").write_text("[usage]\nevery_seconds = 45\nahead_minutes = 20\n")
    assert switching.config(ws) == {"every_seconds": 45, "ahead_minutes": 20}

    def boom(root, at):
        raise OSError("disk")

    monkeypatch.setattr(switching, "look", boom)
    logs, slept, on = [], [], iter([True, True, False])
    switching.run_forever(
        ws, clock=lambda: T0, sleep=slept.append, log=logs.append, active=lambda r: next(on)
    )
    assert slept == [45, 45] and logs[:2] == [
        "This workspace switches the accounts.",
        "skipped: OSError: disk",
    ]


def _ended(pid: int) -> bool:
    """The process is gone; our own child is reaped first (a zombie still answers a signal-0 probe)."""
    if os.name != "nt":
        try:
            if os.waitpid(pid, os.WNOHANG)[0] == pid:
                return True
        except ChildProcessError:
            pass  # not our child, or reaped already
    return not service.alive(pid)


def test_start_status_stop(ws, cli):
    pid = service.start(ws)
    try:
        assert service.running_pid(ws) == pid
        assert service.start(ws) == pid  # no second one
        code, d = jrun(cli, "status")
        assert code == 0 and d["running"] is True and d["pid"] == pid
    finally:
        assert service.stop(ws) == "stopped"
        # stop sends SIGTERM and drops the record at once: wait for the process itself to end, or the
        # session guard finds it still exiting on a slow runner (ORCH-4136)
        end = time.monotonic() + 15
        while not _ended(pid) and time.monotonic() < end:
            time.sleep(0.1)
    assert _ended(pid)
    assert jrun(cli, "status")[0] == 1
    assert service.stop(ws) == "not running"


def _acc(label, order, h5=92, week=100):
    return {
        "id": f"a_{label}",
        "label": label,
        "type": "subscription",
        "on": True,
        "order": order,
        "source": {"reader": "cswap", "key": f"k_{label}"},
        "rule": {
            "limits": [
                {"value": h5, "unit": "%", "period": "5h"},
                {"value": week, "unit": "%", "period": "week"},
            ],
            "for": [],
            "ends": None,
        },
    }


def test_a_window_the_switcher_does_not_report_is_not_a_reached_limit():
    """Real switcher after a reset (ORCH-93 finding 9): no fiveHour block at all, week read fine."""
    from orch_usage.readers import Window

    use = SubscriptionUse(key="k_main", label="main", slot=2, active=True, windows={"week": Window(13.0)})
    c = switching.judge(_acc("main", 1), use, {}, 30)
    assert c.under and c.good, c.why
    ch = switching.choose([_acc("main", 1)], [use], {}, 30)
    assert ch.target is not None and ch.target.account["label"] == "main"
    assert not ch.all_at_limit


def test_a_window_reported_without_a_number_still_counts_as_reached():
    from orch_usage.readers import Window

    use = SubscriptionUse(
        key="k_main", label="main", slot=2, windows={"5h": Window(None), "week": Window(13.0)}
    )
    c = switching.judge(_acc("main", 1), use, {}, 30)
    assert not c.under and c.why == "5 hours use unknown"


def test_an_account_turned_off_in_the_switcher_is_never_a_target():
    from orch_usage.readers import Window

    off = SubscriptionUse(
        key="k_off", label="off", slot=3, disabled=True, windows={"5h": Window(0.0), "week": Window(10.0)}
    )
    main = SubscriptionUse(
        key="k_main", label="main", slot=2, active=True, windows={"5h": Window(96.0), "week": Window(50.0)}
    )
    ch = switching.choose([_acc("off", 1), _acc("main", 2)], [off, main], {}, 30)
    assert ch.target is None or ch.target.account["label"] != "off"
    assert switching.judge(_acc("off", 1), off, {}, 30).why == "turned off in the account switcher"


def test_reader_keeps_the_switchers_disabled_flag():

    from orch_usage.readers import cswap

    data = switcher_data()
    data["accounts"][1]["disabled"] = True
    assert [r.disabled for r in cswap.parse(data)] == [False, True, False]


def _weekly_only(label, order):
    a = _acc(label, order)
    a["rule"]["limits"] = [{"value": 98, "unit": "%", "period": "week"}]
    return a


def test_an_account_with_only_a_weekly_limit_switches_early_at_90_percent_of_its_5_hours():
    """ORCH-642 (report r-1118-1812-ws): ALTYCA had only a weekly limit and was left only AT 100 % of its 5 hours,
    after every helper had stopped on it."""
    from orch_usage.readers import Window

    accs = [_weekly_only("altyca", 1), _weekly_only("lindenmann", 2)]
    first = SubscriptionUse(key="k_altyca", label="altyca", slot=1, active=True,
                            windows={"5h": Window(91.0), "week": Window(40.0)})  # fmt: skip
    other = SubscriptionUse(key="k_lindenmann", label="lindenmann", slot=2,
                            windows={"5h": Window(10.0), "week": Window(20.0)})  # fmt: skip
    c = switching.judge(accs[0], first, {}, 10)
    assert c.under and not c.good and c.why == "5 hours 91%, stops at 90%"
    ch = switching.choose(accs, [first, other], {}, 10)
    assert ch.target.account["label"] == "lindenmann" and not ch.all_at_limit
    # alone it is kept: past the early switch is not full
    ch = switching.choose(accs[:1], [first], {}, 10)
    assert ch.target.account["label"] == "altyca"
    assert switching.judge(accs[0], SubscriptionUse(key="k_altyca", label="altyca", slot=1,
                           windows={"5h": Window(100.0)}), {}, 10).under is False  # fmt: skip


def test_a_5_hour_limit_of_the_account_wins_over_the_default():
    from orch_usage.readers import Window

    a = _acc("main", 1, h5=95)
    use = SubscriptionUse(
        key="k_main", label="main", slot=1, windows={"5h": Window(93.0), "week": Window(1.0)}
    )
    assert switching.judge(a, use, {}, 10).good


def test_a_look_with_a_failing_switcher_says_it_did_not_answer(cli, fake_switcher, ws):
    fake_switcher.answer("not json")
    code, d = jrun(cli, "run", "--once")
    assert code == 0 and d["switcher"] is True and d["did"] == "nothing"
    code, out, _ = cli("run", "--once")
    assert "not installed" not in out and "looks again" in out


def test_an_outside_change_usage_stays_on_ends_that_fight(cli, switcher, ws):
    """ORCH-612 review: a fight count left behind made the next, new fight stop without the one more try."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    assert switching.look(ws, at(0))["did"] == "switched"
    mem = switching._read(switching.memory_path(ws))
    mem["outside"] = {"to": mem["mine"]["to"], "at": switching._iso(at(0)), "count": 1}
    switching._write(switching.memory_path(ws), mem)
    assert switching.look(ws, at(60))["did"] == "stay"  # Usage is happy on this account
    assert "outside" not in switching._read(switching.memory_path(ws))


# ---------------------------------------------------------------- budget for orch's dispatcher (ORCH-507)


def test_each_look_writes_the_budget_of_the_accounts_that_are_on(cli, switcher, ws):
    seed(cli)
    assert jrun(cli, "off", "second", "--by", "human:owner")[0] == 0
    switching.look(ws, at(0))
    b = json.loads(switching.budget_path(ws).read_text())
    assert b["schema"] == "orch.budget/1" and b["at"] == "2026-11-16T18:00:00Z"
    rows = sorted(b["accounts"], key=lambda r: r["week_cap"])
    # TEAMCO (week limit 70 %) and first (100 %); second is off and left out. Only numbers and times.
    assert [(r["week_used"], r["week_cap"], r["short_used"], r["short_cap"]) for r in rows] == [
        (44.0, 70.0, 23.0, 92.0),
        (80.0, 100.0, 97.0, 95.0),
    ]
    assert all(r["week_resets_at"].startswith("2026-11-18T19:59:59") for r in rows)
    # ORCH-2878: the 5-hour reset too, so orch's held starts go on by themselves at that reset
    assert all(isinstance(r.get("short_resets_at"), str) for r in rows)
    assert "example.test" not in switching.budget_path(ws).read_text()
    # ORCH-4211: the row of the account helpers use now says so; the dispatcher paces only that one
    assert [r["active"] for r in rows] == [False, True]


def test_state_files_go_through_the_shared_helper(ws, monkeypatch):
    """ORCH-3851 A: Usage's small state files read a byte order mark and other letters on every OS, and a write
    waits out a Windows reader holding the file (a fake: os.replace refuses twice) and leaves no temp file."""
    import os

    from orch import procs

    p = switching.memory_path(ws)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"last": {"who": "Íris"}}, ensure_ascii=False).encode())
    assert switching._read(p) == {"last": {"who": "Íris"}}

    monkeypatch.setattr(procs, "_FILE_BUSY", True)
    real, calls = os.replace, []

    def busy(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError(13, "in use")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", busy)
    switching._write(p, {"last": {"who": "Ánna"}})
    assert len(calls) == 3 and switching._read(p) == {"last": {"who": "Ánna"}}
    assert not [x for x in p.parent.iterdir() if x.name.startswith(".tmp-")]


def _start_switch_during_the_look(ws, monkeypatch, label, where):
    """Run a before-start switch (routing._switch_for) once inside the next look: after its read of the switcher and
    before its read of the memory ("zone"), or after both reads and before its write ("forecast")."""
    from orch_usage import routing
    from orch_usage.readers import cswap

    owner, name = (switching.when, "zone") if where == "zone" else (switching, "_forecast")
    real = getattr(owner, name)
    done = []

    def hook(root, *rest):
        if not done:
            a = next(x for x in store.load(ws)["accounts"] if x["label"] == label)
            use = next(f for f in cswap.read() if f.key == a["source"]["key"])
            sub = switching.Candidate(account=a, use=use, under=True, good=True)
            done.append(routing._switch_for(ws, a, "code", sub, "TEAMCO", T0, switching._switch))
        return real(root, *rest)

    monkeypatch.setattr(owner, name, hook)
    return done


@pytest.mark.parametrize("where", ["zone", "forecast"])
def test_a_start_switch_during_a_look_is_kept_and_never_read_as_another_program(
    cli, switcher, ws, monkeypatch, where
):
    """ORCH-3842: a look read the memory (mine = TEAMCO), a helper start switched to second in between, and the look
    wrote mine = TEAMCO back. The next look then saw second in use and wrote 'another program switched to second';
    twice within an hour and Usage stopped switching."""
    seed(cli)
    jrun(cli, "switching", "on", "--by", "human:owner")
    assert switching.look(ws, at(0))["did"] == "switched"  # first -> TEAMCO
    assert switching.look(ws, at(30))["did"] == "stay"
    done = _start_switch_during_the_look(ws, monkeypatch, "second", where)
    switching.look(ws, at(60))  # began with TEAMCO in use
    assert done == ["Switched to second for code."] and switcher.active() == 2
    mem = json.loads(switching.memory_path(ws).read_text())
    assert mem["mine"]["to"] == next(a["id"] for a in store.load(ws)["accounts"] if a["label"] == "second")
    for n in range(3, 8):
        switching.look(ws, at(30 * n))
    whats = [h["what"] for h in store.history(ws)]
    assert not [w for w in whats if w.startswith(("another program", "stopped switching"))]
    assert switching.held(ws) is None


def test_a_damaged_add_on_list_is_not_read_as_turned_off(tmp_path):
    (tmp_path / ".orch").mkdir()
    (tmp_path / ".orch" / "addons.json").write_text('{"active": {"usa')
    assert switching.addon_on(tmp_path) is None
