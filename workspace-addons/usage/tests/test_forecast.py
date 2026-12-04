"""How long each kind of work lasts at today's pace, the warning before it runs out, and what a change would do
(ORCH-3065). Fake clock and a fake switcher only: no test reaches a real account."""

import re
from datetime import UTC, datetime, timedelta

import pytest
from conftest import jrun

from orch_usage import forecast, left, page, sentence, store, switching
from orch_usage.readers import SubscriptionUse, Window

T0 = datetime(2026, 11, 16, 18, 0, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def never_the_real_switcher(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCH_USAGE_SWITCHER", str(tmp_path / "no-switcher-here"))


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def sub(aid, label, order, limits=(), kinds=(), on=True):
    return {
        "id": aid,
        "label": label,
        "type": "subscription",
        "provider": "anthropic",
        "order": order,
        "on": on,
        "source": {"reader": "cswap", "key": "k" + aid},
        "rule": {"limits": [dict(x) for x in limits], "for": list(kinds)},
    }


def credit(aid, label, order, kinds=(), left_usd=None, set_at=T0):
    a = {
        "id": aid,
        "label": label,
        "type": "api-key",
        "provider": "anthropic",
        "order": order,
        "on": True,
        "source": {"reader": "none"},
        "rule": {"limits": [], "for": list(kinds)},
    }
    if left_usd is not None:
        a["left"] = {"value": left_usd, "at": iso(set_at)}
    return a


def use(h5=None, week=None, r5=T0 + timedelta(hours=3), rw=T0 + timedelta(days=3)):
    out = {}
    if h5 is not None:
        out["5h"] = {"pct": h5, "resets_at": iso(r5)}
    if week is not None:
        out["week"] = {"pct": week, "resets_at": iso(rw)}
    return out


def measured(per5=0.0, perw=0.0, hours=10):
    """The loop's memory after `hours` of looks that measured this pace (percent per hour)."""
    buckets = {}
    for i in range(hours):
        h = forecast._hour(T0 - timedelta(hours=i))
        buckets[h] = {"5h": per5, "week": perw}
    return {"today": {"since": iso(T0 - timedelta(hours=hours)), "last": {}, "hours": buckets}}


def kind(fc, k):
    return next(r for r in fc["kinds"] if r["kind"] == k)


# ---------------------------------------------------------------- today's pace


def test_the_pace_is_what_every_subscription_used_over_the_last_hours():
    mem = {}

    def look(t, a, b, active="a"):
        found = [
            SubscriptionUse("ka", "A", 1, active == "a", {"week": Window(a, "2026-11-19T00:00:00Z")}),
            SubscriptionUse("kb", "B", 2, active == "b", {"week": Window(b, "2026-11-19T00:00:00Z")}),
        ]
        forecast.track(mem, found, t)

    look(T0, 10.0, 20.0)
    look(T0 + timedelta(hours=1), 14.0, 20.0)
    look(T0 + timedelta(hours=2), 16.0, 22.0, active="b")  # a switch: both count
    p = forecast.sub_pace(mem, {}, T0 + timedelta(hours=2))
    assert not p.from_week and p.hours == 2.0
    assert p.per_hour["week"] == pytest.approx(4.0)  # 4 + 2 + 2 over 2 hours


def test_a_window_that_started_again_counts_its_new_use_from_zero():
    mem = {}
    w = lambda pct, r: [SubscriptionUse("ka", "A", 1, True, {"5h": Window(pct, r)})]
    forecast.track(mem, w(80.0, "2026-11-16T19:00:00Z"), T0)
    forecast.track(mem, w(5.0, "2026-11-17T00:00:00Z"), T0 + timedelta(hours=1, minutes=30))
    p = forecast.sub_pace(mem, {}, T0 + timedelta(hours=1, minutes=30))
    assert p.per_hour["5h"] == pytest.approx(5.0 / 1.5)


def test_under_an_hour_of_looks_the_pace_comes_from_this_weeks_use_so_far():
    # the week started 4 days ago (it resets in 3): 48 % used is 0.5 % an hour
    p = forecast.sub_pace({}, {"a": use(week=48.0)}, T0)
    assert p.from_week and p.per_hour["week"] == pytest.approx(48.0 / 96)
    assert forecast.pace_words(p) == "at this week's pace so far"
    assert forecast.pace_words(forecast.Pace({"week": 1}, 1.0)) == "at the pace of the last 1 hour"
    assert forecast.pace_words(forecast.Pace({"week": 1}, 12.0)) == "at the pace of the last 12 hours"


# ---------------------------------------------------------------- how long a kind of work lasts


def test_one_subscription_lasts_until_its_week_limit_at_todays_pace():
    accounts = [sub("a", "Personal", 1, limits=[{"period": "week", "value": 90.0, "unit": "%"}])]
    fc = forecast.compute(None, accounts, {"a": use(week=70.0)}, measured(perw=4.0), T0)
    lead = kind(fc, "lead")
    assert lead["state"] == "soon" and lead["hours"] == pytest.approx(5.0, abs=0.02)  # 20 % at 4 % an hour
    assert lead["words"].startswith("lasts until today 23:")
    assert lead["back"] == iso(T0 + timedelta(days=3))  # the week starts again at its reset


def test_the_five_hour_window_runs_out_first_and_the_work_is_back_at_its_reset():
    """Owner q2: warn early enough before a 5-hour limit, not only the week."""
    accounts = [sub("a", "Personal", 1)]
    u = {"a": use(h5=80.0, week=10.0, r5=T0 + timedelta(hours=4))}
    fc = forecast.compute(None, accounts, u, measured(per5=10.0, perw=1.0), T0)
    lead = kind(fc, "lead")
    assert lead["hours"] == pytest.approx(2.0, abs=0.02)
    assert lead["back"] == iso(T0 + timedelta(hours=4))
    assert lead["state"] == "soon"


def test_the_next_subscription_in_order_carries_the_work_on():
    one = [sub("a", "A", 1)]
    two = [sub("a", "A", 1), sub("b", "B", 2)]
    u = {"a": use(week=60.0), "b": use(week=20.0)}
    mem = measured(perw=5.0)
    assert kind(forecast.compute(None, one, u, mem, T0), "code")["hours"] == pytest.approx(8.0, abs=0.02)
    assert kind(forecast.compute(None, two, u, mem, T0), "code")["hours"] == pytest.approx(24.0, abs=0.02)


def test_a_kind_on_its_own_api_credit_lasts_by_its_own_spend(tmp_path):
    root = tmp_path / "ws"
    (root / ".orch").mkdir(parents=True)
    a = credit("c", "Claude API", 2, kinds=["reviews"], left_usd=30.0, set_at=T0 - timedelta(days=2))
    for i in range(12):  # $1 an hour over the last 12 hours: $24 a day = $1 an hour over the day
        left.record(root, a, 2.0, "agent:test", at=iso(T0 - timedelta(hours=i, minutes=30)))
    accounts = [sub("a", "Personal", 1, kinds=["lead"]), a]
    fc = forecast.compute(root, accounts, {"a": use(week=10.0)}, measured(perw=1.0), T0)
    reviews = kind(fc, "reviews")
    assert reviews["accounts"] == ["Claude API"]
    assert reviews["hours"] == pytest.approx(6.0, abs=0.02)  # $30 set - $24 spent since = $6 at $1 an hour
    # a kind no account is set for starts on the subscriptions, as helper starts do
    assert kind(fc, "builds")["none_set"] and kind(fc, "builds")["accounts"] == ["Personal"]


def test_nothing_used_today_says_so_and_an_unread_account_is_not_guessed():
    accounts = [sub("a", "Personal", 1)]
    fc = forecast.compute(None, accounts, {"a": use(week=10.0)}, measured(), T0)
    assert kind(fc, "lead")["words"] == "not used today"
    fc = forecast.compute(None, accounts, {}, measured(perw=2.0), T0)
    assert kind(fc, "lead")["words"] == "use not read yet"


def test_a_kind_with_no_room_now_waits_until_the_reset():
    accounts = [sub("a", "Personal", 1, limits=[{"period": "week", "value": 50.0, "unit": "%"}])]
    fc = forecast.compute(None, accounts, {"a": use(week=55.0)}, measured(perw=1.0), T0)
    lead = kind(fc, "lead")
    assert lead["state"] == "out" and lead["words"] == "waits until Thu 18:00"


def test_an_account_switched_off_does_not_count():
    accounts = [sub("a", "A", 1), sub("b", "B", 2, on=False)]
    u = {"a": use(week=60.0), "b": use(week=0.0)}
    fc = forecast.compute(None, accounts, u, measured(perw=5.0), T0)
    assert kind(fc, "lead")["accounts"] == ["A"] and kind(fc, "lead")["hours"] == pytest.approx(8.0, abs=0.02)


# ---------------------------------------------------------------- words


@pytest.mark.parametrize(
    ("hours", "said"),
    [
        (0.4, "about 20 minutes"),
        (1.1, "about 1 hour"),
        (2.0, "about 2 hours"),
        (30, "about 30 hours"),
        (49, "about 2 days"),
        (23.6, "about 24 hours"),
    ],
)
def test_spans_are_said_with_the_right_singular_and_plural(hours, said):
    assert forecast.span_words(hours) == said


def test_a_change_says_what_it_moves_and_shares_one_sentence_for_kinds_that_move_alike():
    accounts = [sub("a", "Personal", 1)]
    lower = [sub("a", "Personal", 1, limits=[{"period": "week", "value": 80.0, "unit": "%"}])]
    u = {"a": use(week=60.0)}
    mem = measured(perw=1.0)
    before = forecast.compute(None, accounts, u, mem, T0)
    after = forecast.compute(None, lower, u, mem, T0)
    (line,) = forecast.change_lines(before, after)
    assert line.startswith("Lead, Code, Reviews, Builds, Scripts and Helpers last until ")
    assert line.endswith(" instead of Wed 10:00.")
    assert forecast.change_lines(before, before) == []


# ---------------------------------------------------------------- the warning


def _fc_with(hours_left, measured_pace=True):
    at = T0
    rows = [
        {
            "kind": k,
            "word": store.KIND_WORDS[k],
            "state": "ok",
            "until": iso(at + timedelta(hours=hours_left)) if k == "lead" else None,
            "back": None,
            "hours": hours_left if k == "lead" else None,
            "words": "",
        }
        for k in store.KINDS
    ]
    return {"at": iso(at), "pace": {"from_week": not measured_pace}, "kinds": rows}


def test_the_warning_names_a_kind_only_inside_the_mark_and_clears_only_well_past_it():
    assert forecast.running_out(_fc_with(5.0), [], 6.0) == ["lead"]
    assert forecast.running_out(_fc_with(7.0), [], 6.0) == []
    # named already: it stays named until it lasts half as long again (no warning per flicker)
    assert forecast.running_out(_fc_with(7.0), ["lead"], 6.0) == ["lead"]
    assert forecast.running_out(_fc_with(9.5), ["lead"], 6.0) == []
    # a pace not measured yet (under an hour of looks) is shown, never warned about
    assert forecast.running_out(_fc_with(2.0, measured_pace=False), [], 6.0) == []


def test_the_warning_says_how_long_the_work_lasts_in_plain_words():
    title, text = forecast.warning_text(_fc_with(1.0), ["lead"], UTC)
    assert title == "Usage: Lead runs out soon"
    assert text.startswith("At today's pace Lead lasts about 1 hour, until today 19:00.")
    _, text = forecast.warning_text(_fc_with(3.0), ["lead"], UTC)
    assert "about 3 hours" in text


def _warn(ws, t):
    return [r for r in switching.needs_rows(ws, t) if r["kind"] == "usage:runs-out"]


def test_the_loop_warns_once_on_home_and_the_phone_and_keeps_it_while_it_lasts(
    cli, switcher, ws, monkeypatch
):
    assert jrun(cli, "list")[0] == 0
    monkeypatch.setattr(switching, "FORECAST_SECONDS", 0)
    # every subscription's week climbs 3 % an hour: the first is at 80, the others at 78 and 44 of 100 %
    looks = []
    for i in range(13):  # one look every 10 minutes for two hours: 3 % an hour, 9 % left over all three
        t = T0 + timedelta(minutes=10 * i)
        w = 0.5 * i
        switcher.use(first=(10.0, 90.0 + w), second=(10.0, 97.0), third=(10.0, 98.0))
        switching.look(ws, t)
        looks.append(t)
    rows = _warn(ws, looks[-1])
    assert len(rows) == 1
    (row,) = rows
    assert row["tone"] == "warn" and row["phone"] is True and row["ticket"] is None
    assert row["title"].startswith("Usage: ") and "lasts about" in row["text"]
    first = row["id"]
    # the next looks keep the same warning (one row, the same id): the phone and Home hear about it once
    t = looks[-1] + timedelta(minutes=10)
    switcher.use(first=(10.0, 96.5), second=(10.0, 97.0), third=(10.0, 98.0))
    switching.look(ws, t)
    assert [r["id"] for r in _warn(ws, t)] == [first]


def test_the_warning_clears_only_when_the_work_lasts_well_past_the_mark_again(cli, switcher, ws, monkeypatch):
    assert jrun(cli, "list")[0] == 0
    monkeypatch.setattr(switching, "FORECAST_SECONDS", 0)
    for i in range(13):
        switcher.use(first=(10.0, 90.0 + 0.5 * i), second=(10.0, 97.0), third=(10.0, 98.0))
        switching.look(ws, T0 + timedelta(minutes=10 * i))
    assert _warn(ws, T0 + timedelta(minutes=120))
    # the use drops after a weekly reset: the work lasts long again
    switcher.use(first=(10.0, 1.0), second=(10.0, 1.0), third=(10.0, 1.0))
    t = T0 + timedelta(minutes=130)
    switching.look(ws, t)
    assert _warn(ws, t) == []


# ---------------------------------------------------------------- the rule card and the page


def test_the_rule_card_says_what_the_change_means_for_how_long_the_work_lasts(cli, switcher, ws, monkeypatch):
    assert jrun(cli, "list")[0] == 0
    switcher.use(first=(10.0, 60.0), second=(10.0, 99.5), third=(10.0, 99.5))
    mem_path = switching.memory_path(ws)
    switching._write(mem_path, measured(perw=1.0))
    monkeypatch.setattr(forecast, "datetime", _Clock)
    monkeypatch.setattr(sentence, "datetime", _Clock)
    view = sentence.preview(ws, [("limit", "first:week:80%")])
    assert re.fullmatch(
        r"Lead, Code, Reviews, Builds, Scripts and Helpers last until tomorrow \d\d:00 instead of "
        r"Wed \d\d:00\.",
        view["lasts"],
    ), view["lasts"]
    facts = sentence._facts(view["now"], view["after"], view["lasts"])
    assert facts[-1].startswith("Then: ") and len(facts) <= 4
    # two accounts: the card keeps every account's change and the line on what it means
    two = sentence._facts(
        ["A: 98% per week.", "B: 90% per week."], ["A: 80% per week.", "B: 70% per week."], "x"
    )
    assert len(two) <= 4 and two[-1] == "Then: x"


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return T0 if tz is None else T0.astimezone(tz)


def test_the_page_shows_each_kind_of_work_with_how_long_it_lasts(cli, switcher, ws):
    from orch_usage.cli import gather

    assert jrun(cli, "list")[0] == 0
    m = page.build(gather(ws), ws)
    fc = m["forecast"]
    assert [r["word"] for r in fc["kinds"]] == ["Lead", "Code", "Reviews", "Builds", "Scripts", "Helpers"]
    assert all(r["words"] for r in fc["kinds"])
    assert fc["pace"]["words"]


def test_a_change_on_the_page_is_shown_before_it_is_saved(cli, switcher, ws):
    assert jrun(cli, "list")[0] == 0
    a = store.find(store.load(ws)["accounts"], "first")
    before = store.load(ws)
    r = forecast.what_if(ws, "limit", f"{a['id']}:week:20%")
    assert r["text"].endswith(".")
    assert store.load(ws) == before  # nothing was written
    with pytest.raises(store.Refused):
        forecast.what_if(ws, "remove", a["id"])  # only rule changes are tried


def test_a_credit_that_ends_soon_ends_in_the_forecast_too():
    a = credit("c", "Claude API", 1, left_usd=100.0)
    a["credit_ends"] = iso(T0 + timedelta(hours=1))
    ends = forecast._Credit("c", 1.0, 100.0, [], T0 + timedelta(hours=1))
    fc = forecast.compute(None, [a], {}, measured(), T0, credits={"c": ends})
    assert kind(fc, "lead")["hours"] == pytest.approx(1.0, abs=0.02)


# ---------------------------------------------------------------- review of PR 4005 (ORCH-3066)


def test_a_temporary_rule_ends_in_the_forecast_and_the_rule_before_comes_back():
    """F3: 18 % used, 20 % until 13:00 (in 1 hour), 100 % before: the work does not run out at 20 %."""
    a = sub("a", "Personal", 1, limits=[{"period": "week", "value": 20.0, "unit": "%"}])
    a["rule"]["ends"] = iso(T0 + timedelta(hours=1))
    a["prev"] = {"limits": [{"period": "week", "value": 100.0, "unit": "%"}], "for": [], "ends": None}
    fc = forecast.compute(None, [a], {"a": use(week=18.0)}, measured(perw=1.0), T0)
    lead = kind(fc, "lead")
    # without the end: 2 % at 1 % an hour = 2 hours; with it, the 100 % rule from 1 hour on: 82 % at 1 % an hour
    assert lead["hours"] == pytest.approx(72.0, abs=0.02) or lead["until"] is None
    assert lead["state"] != "soon"
    # a short temporary limit that is reached before its end still runs out, and is back at its end
    tight = sub("a", "Personal", 1, limits=[{"period": "week", "value": 19.0, "unit": "%"}])
    tight["rule"]["ends"] = iso(T0 + timedelta(hours=3))
    tight["prev"] = a["prev"]
    lead = kind(forecast.compute(None, [tight], {"a": use(week=18.0)}, measured(perw=1.0), T0), "lead")
    assert lead["hours"] == pytest.approx(1.0, abs=0.02) and lead["back"] == iso(T0 + timedelta(hours=3))


def test_a_credit_rule_before_counts_only_the_spend_after_its_month_starts_again():
    """F3 for a credit: $40 of $50 spent, the month starts again in 1 hour, a higher limit until 3 hours.
    At $5 an hour the $50 rule comes back with only the $10 since the new month: 8 more hours, not out at once."""
    a = credit("c", "Claude API", 1)
    month = T0 + timedelta(hours=1)
    c = forecast._Credit(
        "c", 5.0, None, [[1000.0, 40.0, month]], None, (T0 + timedelta(hours=3), [[50.0, 40.0, month]])
    )
    lead = kind(forecast.compute(None, [a], {}, measured(), T0, credits={"c": c}), "lead")
    assert lead["hours"] == pytest.approx(11.0, abs=0.02)
    assert c.swap[1] == [[50.0, 40.0, month]]  # the forecast plays on a copy


def test_got_it_works_on_the_runs_out_warning_through_the_page_and_the_command(
    cli, switcher, ws, monkeypatch
):
    """F2: the runs-out row's Got it is accepted by `act seen` and by `orch usage seen runs-out`."""
    from orch_usage import acts

    assert acts.argv_for(ws, "seen", "runs-out:2026-11-16T18:00:00Z", None)[:2] == ["seen", "runs-out"]
    assert jrun(cli, "list")[0] == 0
    monkeypatch.setattr(switching, "FORECAST_SECONDS", 0)
    for i in range(13):
        switcher.use(first=(10.0, 90.0 + 0.5 * i), second=(10.0, 97.0), third=(10.0, 98.0))
        switching.look(ws, T0 + timedelta(minutes=10 * i))
    t = T0 + timedelta(minutes=120)
    (row,) = _warn(ws, t)
    code, out = jrun(cli, "act", "seen", row["actions"][0]["target"], "--by", "human:owner")
    assert code == 0 and out["changed"] is True, out
    assert _warn(ws, t) == []
    assert jrun(cli, "seen", "runs-out", "--by", "human:owner")[0] == 0  # the command knows it too
