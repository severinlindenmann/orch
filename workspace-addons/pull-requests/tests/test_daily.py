"""The daily summary card on Review (ORCH-4654): once a day after 07:00, off until turned on. Fake GitHub."""

import json
from datetime import UTC, datetime

import pytest
from orch import sandbox, tickets

from orch_pull_requests import cli, daily, health, store

PR = "https://github.com/acme/app/pull/7"


def at(day: int, hour: int, minute: int = 0) -> float:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC).timestamp()


class Hub:
    def __init__(self, merged=3):
        self.merged, self.asked = merged, []

    def __call__(self):
        return self

    def merged_prs(self, repo, base, since):
        self.asked.append((repo, base, since))
        return None if self.merged is None else [{"number": n} for n in range(self.merged)]


@pytest.fixture
def on(ws, monkeypatch):
    """The switch on, UTC as the workspace's zone, and a Health card that says what `on.chips` holds."""
    (ws / ".orch" / "config.toml").write_text('[workspace]\ntz = "UTC"\n', encoding="utf-8")
    daily.set_on(ws, True)
    store.add(ws, PR, None, "agent:x", base="develop")
    chips = [{"label": "Relay: works", "tone": "good"}, {"label": "develop: checks pass", "tone": "good"}]
    view = {"blocks": [{"type": "chips", "items": chips}]}
    monkeypatch.setattr(health, "view", lambda root, now=None: view)
    on.view, on.chips = view, chips
    return on


def cards(ws):
    return [t for t in tickets.list_all(ws) if t["title"].startswith("Daily summary ")]


def answer(ws, tid, text):
    return tickets.answer(ws, tid, "q1", text, "human:anna", "dashboard", person=True)


def test_one_card_after_seven_once_a_day(ws, on):
    hub = Hub()
    assert daily.tend(ws, hub, at(22, 6, 59)) is None
    assert cards(ws) == [] and hub.asked == []
    tid = daily.tend(ws, hub, at(22, 7))
    assert daily.tend(ws, hub, at(22, 7, 1)) is None
    assert daily.tend(ws, hub, at(22, 23, 59)) is None
    assert daily.tend(ws, hub, at(23, 6, 59)) is None
    (t,) = cards(ws)
    assert (t["id"], t["title"], t["status"]) == (tid, "Daily summary 2026-12-22", "waiting")
    assert hub.asked == [("acme/app", "develop", "2026-12-21T07:00:00Z")]


def test_a_computer_that_was_off_at_seven_makes_it_later_the_same_day(ws, on):
    assert daily.tend(ws, Hub(), at(22, 15))


def test_the_hour_is_the_workspaces_own(ws, on):
    f = ws / ".orch" / "config.toml"
    f.write_text(f.read_text(encoding="utf-8").replace('"UTC"', '"Europe/Zurich"'), encoding="utf-8")
    assert daily.tend(ws, Hub(), at(22, 5, 59)) is None  # 06:59 there
    assert daily.tend(ws, Hub(), at(22, 6))


def test_what_the_card_says(ws, on):
    for status in ("open", "ready", "ready", "done", "dropped"):
        t = tickets.create(ws, f"A {status} one", "human:anna")
        if status != "open":
            tickets.set_status(ws, t["id"], status, "human:anna")
    q = tickets.load(ws, daily.tend(ws, Hub(), at(22, 7)))["questions"][0]
    assert q["text"] == "Daily summary 2026-12-22: anything to change?"
    assert q["facts"] == [
        "3 pull requests merged into develop in the last 24 hours",
        "Open tickets: 2 To do, 1 Backlog",
        "Relay: works · develop: checks pass",
    ]
    assert q["options"] == ["All fine", "Something to change"]
    assert (q["recommended"], q["because"]) == ("All fine", "Nothing above needs you")


@pytest.mark.parametrize(
    "chip", [{"label": "Relay: no answer", "tone": "bad"}, {"label": "develop: not known", "tone": "neutral"}]
)
def test_all_fine_is_not_recommended_when_something_is_down_or_not_known(ws, on, chip):
    on.chips[0] = chip
    q = tickets.load(ws, daily.tend(ws, Hub(), at(22, 7)))["questions"][0]
    assert chip["label"] in q["facts"][2]
    assert q["recommended"] is None and "because" not in q


def test_old_health_answers_and_a_silent_github_are_said(ws, on):
    on.view["notice"] = "Not checked for a while."
    q = tickets.load(ws, daily.tend(ws, Hub(None), at(22, 7)))["questions"][0]
    assert "not known" in q["facts"][0] and q["facts"][3] == "Not checked for a while."
    assert q["recommended"] is None


def test_no_gh_and_nothing_ever_in_the_queue(ws, on, monkeypatch):
    def no_gh():
        raise store.Refused("no gh")

    assert daily._merged(ws, no_gh, at(22, 7))[1] is False
    monkeypatch.setattr(store, "read", lambda root: [])
    lines, fine = daily.summary(ws, no_gh, at(22, 7), [])
    assert lines[0] == "Open tickets: none" and fine is True


def test_all_fine_closes_the_ticket(ws, on):
    tid = daily.tend(ws, Hub(), at(22, 7))
    answer(ws, tid, "All fine")
    daily.tend(ws, Hub(), at(22, 8))
    assert tickets.load(ws, tid)["status"] == "done"


def test_with_the_sandbox_on_an_answer_a_helper_wrote_settles_nothing(ws, on):
    """ORCH-6679: a limited helper writes ticket files; only an answer orch recorded counts."""
    sandbox.set_value(ws, "sandbox.mode", "on", True)
    tid = daily.tend(ws, Hub(), at(22, 7))
    t = tickets.load(ws, tid)
    t["questions"][0].update(answer="All fine", answered_by="human:anna", via="dashboard")
    tickets.save(ws, t)
    daily.tend(ws, Hub(), at(22, 8))
    assert tickets.load(ws, tid)["status"] != "done"


def test_a_watcher_a_helper_started_is_not_that_helper(ws, monkeypatch):
    """As the helper it would send the answered card to Review instead of closing it."""
    from orch import procs

    from orch_pull_requests import service

    got = {}

    def started(root, argv, **kw):
        got.update(kw)
        raise RuntimeError("not started in a test")

    monkeypatch.setattr(service, "still_on", lambda root: True)
    monkeypatch.setattr(procs, "service_start", started)
    monkeypatch.setenv("ORCH_AGENT", "someone")
    monkeypatch.setenv("KEPT", "1")
    with pytest.raises(RuntimeError):
        service.start(ws)
    assert "ORCH_AGENT" not in got["env"] and got["env"]["KEPT"] == "1"


def test_something_to_change_is_left_for_a_helper(ws, on):
    from orch import dispatcher

    tid = daily.tend(ws, Hub(), at(22, 7))
    answer(ws, tid, "Something to change")
    # answered, not seen yet by the watcher (the same minute after All fine): nothing starts a helper
    assert dispatcher.why_not(ws, tickets.load(ws, tid)) == "a person holds it"
    daily.tend(ws, Hub(), at(22, 8))
    t = tickets.load(ws, tid)
    assert t["status"] == "ready" and dispatcher.why_not(ws, t) is None
    daily.tend(ws, Hub(), at(23, 7))  # the next card does not take it away
    assert tickets.load(ws, tid)["status"] == "ready"


def test_a_card_nobody_answered_is_replaced_by_the_next(ws, on):
    first = daily.tend(ws, Hub(), at(22, 7))
    second = daily.tend(ws, Hub(), at(23, 7))
    assert (
        "Open tickets: none" in tickets.load(ws, second)["questions"][0]["facts"]
    )  # not the old card itself
    old = tickets.load(ws, first)
    assert old["status"] == "dropped" and old["superseded_by"]
    assert [t["id"] for t in cards(ws) if t["status"] == "waiting"] == [second]


def test_a_card_of_the_day_that_exists_already_counts(ws, on):
    """Made on another computer, or by the script this replaces."""
    t = tickets.create(ws, "Daily summary 2026-12-22", "human:anna")
    tickets.ask(ws, t["id"], "Anything?", ["Yes", "No"], None, "human:anna")
    assert daily.tend(ws, Hub(), at(22, 7)) is None
    assert len(cards(ws)) == 1
    assert daily.tend(ws, Hub(), at(23, 7))
    assert tickets.load(ws, t["id"])["status"] == "waiting"  # not orch's own card: left alone


def test_a_round_that_broke_off_goes_on_with_the_same_ticket(ws, on, monkeypatch):
    real = tickets.ask
    monkeypatch.setattr(tickets, "ask", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        daily.tend(ws, Hub(), at(22, 7))
    monkeypatch.setattr(tickets, "ask", real)
    assert daily.tend(ws, Hub(), at(22, 7, 1)) == cards(ws)[0]["id"]
    assert len(cards(ws)) == 1


def test_a_card_orch_made_and_did_not_note_is_still_closed(ws, on, monkeypatch):
    """Stopped between the question and its own file, or made by orch on another computer."""
    old = daily.tend(ws, Hub(), at(21, 7))
    real = daily._write
    monkeypatch.setattr(daily, "_write", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        daily.tend(ws, Hub(), at(22, 7))
    monkeypatch.setattr(daily, "_write", real)
    assert daily.tend(ws, Hub(), at(22, 7, 1)) is None  # nothing new
    tid = next(t["id"] for t in cards(ws) if t["title"].endswith("-22"))
    assert tickets.load(ws, old)["status"] == "dropped"
    answer(ws, tid, "All fine")
    daily.tend(ws, Hub(), at(22, 8))
    assert tickets.load(ws, tid)["status"] == "done"


def test_a_failing_part_never_holds_up_the_card(ws, on, monkeypatch, capsys):
    first = daily.tend(ws, Hub(), at(21, 7))
    answer(ws, first, "All fine")
    real = tickets.set_status
    monkeypatch.setattr(tickets, "set_status", lambda *a, **k: 1 / 0)
    monkeypatch.setattr(health, "view", lambda *a: 1 / 0)
    hub = Hub()
    monkeypatch.setattr(hub, "merged_prs", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):  # closing the old one fails too, after the new card is there
        daily.tend(ws, hub, at(22, 7))
    monkeypatch.setattr(tickets, "set_status", real)
    assert "ZeroDivisionError" in capsys.readouterr().out
    assert daily.tend(ws, hub, at(22, 7, 1)) is None
    q = next(t for t in cards(ws) if t["title"].endswith("-22"))["questions"][0]
    assert "not known" in q["facts"][0] and q["facts"][-1] == "Health: not known."
    assert q["recommended"] is None


def test_the_reviewer_never_answers_it(ws, on):
    from orch import reviewer

    t = tickets.load(ws, daily.tend(ws, Hub(), at(22, 7)))
    ok, why = reviewer.routine(ws, t, t["questions"][0], at(30, 7))
    assert ok is False and "add-on" in why


def test_off_until_turned_on(ws, capsys):
    (ws / ".orch" / "config.toml").write_text('[workspace]\ntz = "UTC"\n', encoding="utf-8")
    assert daily.tend(ws, Hub(), at(22, 7)) is None and cards(ws) == []
    assert cli.main(["daily-summary"]) == 0
    assert capsys.readouterr().out == "Daily summary: off.\n"
    assert cli.main(["daily-summary", "on", "--json", "--by", "human:anna"]) == 0
    assert json.loads(capsys.readouterr().out) == {"on": True}
    assert daily.tend(ws, Hub(), at(22, 7))
    assert cli.main(["daily-summary", "off"]) == 0
    assert daily.tend(ws, Hub(), at(23, 7)) is None


def test_an_open_card_is_still_closed_after_turning_it_off(ws, on):
    tid = daily.tend(ws, Hub(), at(22, 7))
    daily.set_on(ws, False)
    answer(ws, tid, "All fine")
    daily.tend(ws, Hub(), at(22, 8))
    assert tickets.load(ws, tid)["status"] == "done"


def test_the_watcher_round_makes_it_after_the_health_checks(ws, monkeypatch):
    from orch_pull_requests import poll

    done = []
    monkeypatch.setattr(poll, "once", lambda root: {"refreshed": [], "errors": {}})
    monkeypatch.setattr(cli, "_watch_round", lambda root: None)
    monkeypatch.setattr(daily, "tend", lambda root, gh: done.append("daily"))
    monkeypatch.setattr(health, "tend", lambda root, gh: done.append("health"))
    cli._round(ws)
    monkeypatch.setattr(health, "tend", lambda root, gh: 1 / 0)  # a failure of one never skips the other
    cli._round(ws)
    assert done == ["health", "daily", "daily"]


def test_the_managers_task_says_the_days_numbers_and_makes_no_card(ws, on):
    """ORCH-4698: on Tells me the Manager names them; the card stays with the switch."""
    daily.set_on(ws, False)
    assert daily.today(ws, Hub(), at(22, 6, 59)) == []
    rows = daily.today(ws, Hub(), at(22, 7))
    assert rows[0] == ("2026-12-22:0", "3 pull requests merged into develop in the last 24 hours")
    assert daily.tend(ws, Hub(), at(22, 7)) is None and cards(ws) == []


def test_the_card_goes_on_the_managers_record(ws, on, monkeypatch):
    from orch import managerparts

    said = []
    monkeypatch.setattr(
        managerparts, "did", lambda root, task, text, tid=None, why="": said.append((task, tid))
    )
    tid = daily.tend(ws, Hub(), at(22, 7))
    daily.tend(ws, Hub(), at(22, 8))
    assert said == [("pull-requests-daily", tid)]


def test_a_helper_does_not_turn_it_on(ws, on, monkeypatch, capsys):
    """Its switch is then what the Manager may do alone."""
    from orch import managerservice

    daily.set_on(ws, False)
    monkeypatch.setattr(cli, "_root", lambda *_: ws)
    for on_now in (False, True):
        monkeypatch.setattr(managerservice, "is_on", lambda root, v=on_now: v)
        with monkeypatch.context() as m:
            m.setattr(tickets, "agent_tool", lambda: "claude")
            assert cli.main(["daily-summary", "on", "--by", "human:anna"]) != 0 and not daily.is_on(ws)
        with monkeypatch.context() as m:  # its tool may be one orch does not know
            m.setattr(tickets, "agent_tool", lambda: None)
            m.setenv("ORCH_RUN", "r_1")
            assert cli.main(["daily-summary", "on", "--by", "human:anna"]) != 0 and not daily.is_on(ws)
