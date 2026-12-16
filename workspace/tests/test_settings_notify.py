"""Settings > Notifications (ORCH-4150): what the phone is told about, quiet hours, only a person changes
them."""

import json
import os
import time
from datetime import UTC, datetime

import pytest

from orch import config, notify, settingrules
from orch.errors import Refused

H = ("--by", "agent:helper")
P = ("--by", "human:owner")


@pytest.fixture
def utc(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.delenv("TZ")
    time.tzset()


def test_every_kind_is_on_and_quiet_hours_are_off_by_default(proj):
    assert all(config.notify_on(proj, k) for k in config.NOTIFY_KINDS)
    assert config.quiet_hours(proj) is None
    assert settingrules._current(proj, "notify.quiet") == "off"
    assert all(settingrules.RULES[k][0] == settingrules.PERSON for k in config.NOTIFY_KEYS)


def test_quiet_hours_values(proj):
    assert config.set_quiet_hours(proj, " 22:00 - 07:00 ") == "22:00-07:00"
    assert config.quiet_hours(proj) == (22 * 60, 7 * 60)
    for bad in ("22:00", "24:00-07:00", "7:00-8:00", "08:00-08:00", "soon"):
        with pytest.raises(Refused):
            config.set_quiet_hours(proj, bad)
    assert config.set_quiet_hours(proj, "off") == "off" and config.quiet_hours(proj) is None


def test_quiet_hours_wrap_past_midnight(proj, utc):
    config.set_quiet_hours(proj, "22:00-07:00")
    at = lambda h, m=0: datetime(2026, 12, 4, h, m, tzinfo=UTC)  # noqa: E731
    assert (
        notify.in_quiet(proj, at(23)) and notify.in_quiet(proj, at(6, 59)) and notify.in_quiet(proj, at(22))
    )
    assert not notify.in_quiet(proj, at(7)) and not notify.in_quiet(proj, at(12))
    config.set_quiet_hours(proj, "12:00-13:00")
    assert notify.in_quiet(proj, at(12, 30)) and not notify.in_quiet(proj, at(13))


def test_may_send_and_summary_words(proj, utc):
    config.set_notify(proj, "questions", False)
    assert notify.may_send(proj, "questions") == notify.SKIP
    config.set_quiet_hours(proj, "22:00-07:00")
    night = datetime(2026, 12, 4, 23, tzinfo=UTC)
    assert notify.may_send(proj, "budget", night) == notify.HOLD
    assert notify.may_send(proj, "logins", night, urgent=True) == notify.SEND
    assert notify.may_send(proj, "other", night) == notify.HOLD
    assert notify.summary_text({}) == ""
    assert notify.summary_text({"budget": 2, "logins": 1}) == (
        "While it was quiet: 2 budget warnings, 1 login warning. Open orch to see them."
    )


def test_only_a_person_changes_notifications(proj, run):
    for key, value in (("notify.budget", "off"), ("notify.quiet", "22:00-07:00")):
        assert run("config", "set", key, value, *H)[0] == 2
    assert config.notify_on(proj, "budget") and config.quiet_hours(proj) is None
    code, out1, _ = run("config", "set", "notify.budget", "off", *P)
    code2, out2, _ = run("config", "set", "notify.quiet", "22:00-07:00", *P)
    assert code == code2 == 0
    assert not config.notify_on(proj, "budget") and config.quiet_hours(proj) == (1320, 420)
    assert "no longer told about a budget nearly used" in out1 and "22:00 to 07:00" in out2
    assert run("config", "get", "notify.quiet", *P)[1].strip().endswith("22:00-07:00")
    assert run("config", "set", "notify.budget", "maybe", *P)[0] == 2
    assert run("config", "set", "notify.budget", "on", *P)[0] == 0
    assert config.notify_on(proj, "budget") and "budget" not in (config.read(proj).get("notify") or {})


def test_summary_waits_for_a_paired_phone(proj, monkeypatch):
    from orch import addons, phone_view, relay

    (proj / ".orch" / "secrets").mkdir(parents=True, exist_ok=True)
    notify.hold(proj, "logins")
    monkeypatch.setattr(addons, "active", lambda root: {})
    assert notify.sync(proj) is None and os.path.exists(notify._path(proj))  # kept for later
    sent = []
    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}})
    monkeypatch.setattr(phone_view, "_paired", lambda root: ["ph_x"])
    monkeypatch.setattr(relay, "scan_outgoing", lambda root, body: None)
    monkeypatch.setattr(
        relay, "_message", lambda root, to, kind, body, **kw: sent.append(body) or {"sent": True}
    )
    assert notify.sync(proj)
    assert sent == [{"text": "While it was quiet: 1 login warning. Open orch to see them."}]
    assert not os.path.exists(notify._path(proj))


def test_questions_stay_off_the_phone_until_allowed_again(proj, monkeypatch):
    """Owner (q4): while questions are off or it is quiet hours a question is not sent; once allowed, every
    held question still open goes out as itself (not in the summary), and cards wait in sync_cards."""
    from orch import addons, phone_view, relay, tickets

    (proj / ".orch" / "secrets").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}})
    monkeypatch.setattr(phone_view, "_paired", lambda root: ["ph_x"])
    sent = []
    monkeypatch.setattr(
        relay, "send_question", lambda root, t, q, *a, **k: sent.append(q["id"]) or {"sent": True}
    )
    t = {"id": "t_1", "questions": [{"id": "q1", "answer": None}, {"id": "q2", "answer": "Yes"}]}
    monkeypatch.setattr(tickets, "load", lambda root, tid: t)
    config.set_notify(proj, "questions", False)
    assert not notify.questions_allowed(proj)
    assert phone_view.sync_cards(proj) == []
    notify.hold_question(proj, "t_1", "q1")
    notify.hold_question(proj, "t_1", "q2")
    notify.hold_question(proj, "t_1", "q1")
    assert notify.sync(proj) is None and sent == []  # still off
    config.set_notify(proj, "questions", True)
    assert notify.sync(proj) is None  # no summary for questions
    assert sent == ["q1"]  # the answered one is not sent
    assert not os.path.exists(notify._path(proj))


def test_orch_ask_keeps_a_question_off_the_phone_in_quiet_hours(proj, run, monkeypatch):
    from orch import cli_clients, onesend

    monkeypatch.setattr(onesend, "relay_ready", lambda root: True)
    monkeypatch.setattr(notify, "in_quiet", lambda root, now=None: True)
    sent = []
    monkeypatch.setattr(
        cli_clients, "send_phone_question", lambda root, tid, q, *a, **k: sent.append(q["id"])
    )
    code, out, _ = run("ticket", "new", "Plan the trip", "--json", *P)
    tid = json.loads(out)["id"]
    code, _, err = run(
        "ask", tid, "Train or car?", "--option", "Train", "--option", "Car", "--by", "agent:helper"
    )
    assert code == 0, err
    assert sent == []
    assert notify._held(proj)["questions"] == [[tid, "q1"]]


def test_a_held_question_whose_send_fails_stays_for_the_next_pass(proj, monkeypatch):
    from orch import addons, phone_view, relay, tickets

    (proj / ".orch" / "secrets").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}})
    monkeypatch.setattr(phone_view, "_paired", lambda root: ["ph_x"])
    monkeypatch.setattr(relay, "log_send_failure", lambda *a: None)
    monkeypatch.setattr(
        tickets, "load", lambda root, tid: {"id": tid, "questions": [{"id": "q1", "answer": None}]}
    )
    tries = []

    def send(root, t, q, *a, **k):
        tries.append(q["id"])
        if len(tries) == 1:
            raise OSError("the relay is not reachable")
        return {"sent": True}

    monkeypatch.setattr(relay, "send_question", send)
    notify.hold_question(proj, "t_1", "q1")
    notify.sync(proj)
    assert notify._held(proj)["questions"] == [["t_1", "q1"]]  # kept
    notify.sync(proj)
    assert tries == ["q1", "q1"] and not os.path.exists(notify._path(proj))


def test_the_summary_keeps_what_was_held_while_it_was_sent(proj, monkeypatch):
    from orch import addons, phone_view, relay

    (proj / ".orch" / "secrets").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}})
    monkeypatch.setattr(phone_view, "_paired", lambda root: ["ph_x"])
    monkeypatch.setattr(relay, "scan_outgoing", lambda root, body: None)
    sent = []

    def message(root, to, kind, body, **kw):
        sent.append((kw["mid"], body["text"]))
        notify.hold(proj, "budget")  # arrives while the summary goes out
        return {"sent": True}

    monkeypatch.setattr(relay, "_message", message)
    notify.hold(proj, "logins")
    notify.hold(proj, "logins")
    assert notify.sync(proj)
    assert sent[0][1] == "While it was quiet: 2 login warnings. Open orch to see them."
    assert notify._held(proj)["kinds"] == {"budget": 1}  # the late one waits for the next summary
    notify.sync(proj)
    assert (
        sent[1][1] == "While it was quiet: 1 budget warning. Open orch to see them."
        and sent[1][0] != sent[0][0]
    )
