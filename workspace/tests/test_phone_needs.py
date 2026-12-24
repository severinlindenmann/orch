"""An add-on's Home row marked for the phone reaches it once (ORCH-3065): sent the first time its id is
seen, quiet while it lasts, again only as a new row; nothing while the relay is off, no phone is paired or the
saved answer is old."""

import json
import os
import time
from datetime import UTC, datetime, timedelta

import pytest

from orch import addons, needs, phone_needs, phone_view, relay

NOW = datetime(2026, 12, 4, 15, 0, 0, tzinfo=UTC)


def row(rid="usage:runs-out:2026-12-04T14:00:00Z", phone=True, **kw):
    r = {
        "notify": "budget",
        "id": rid,
        "source": "usage",
        "kind": "usage:runs-out",
        "ticket": None,
        "title": "Usage: Lead runs out soon",
        "text": "At today's pace Lead lasts about 3 hours, until today 18:00.",
        "tone": "warn",
        "since": "2026-12-04T14:00:00Z",
        **kw,
    }
    if phone is not None:
        r["phone"] = phone
    return r


@pytest.fixture
def wired(tmp_path, monkeypatch):
    box = {"relay_on": True, "phones": ["ph_iphone0001"], "sent": [], "logged": [], "refreshed": []}
    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}} if box["relay_on"] else {})
    monkeypatch.setattr(addons, "active_manifests", lambda root: {"usage": {"name": "usage", "needs": True}})
    monkeypatch.setattr(phone_view, "_paired", lambda root: list(box["phones"]))
    monkeypatch.setattr(needs, "_spawn_refresh", lambda root, name: box["refreshed"].append(name) or True)
    (tmp_path / ".orch" / "secrets").mkdir(parents=True)
    monkeypatch.setattr(
        phone_needs, "_state_path", lambda root: tmp_path / ".orch" / "secrets" / "needs-alerts.json"
    )
    monkeypatch.setattr(relay, "scan_outgoing", lambda root, body: None)
    monkeypatch.setattr(relay, "log_send_failure", lambda root, what, exc: box["logged"].append(what))

    def fake_message(root, to, kind, body, **kw):
        box["sent"].append({"to": to, "kind": kind, "body": body, **kw})
        return {"sent": True}

    monkeypatch.setattr(relay, "_message", fake_message)

    def save(rows, age=0):
        p = needs._cache_path(tmp_path, "usage")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rows), encoding="utf-8")
        t = time.time() - age
        os.utime(p, (t, t))

    box["save"] = save
    return box


def test_a_marked_row_is_sent_once_and_again_only_when_it_comes_back(tmp_path, wired):
    wired["save"]([row(), row("usage:switch-failed:2026-12-04T14:00:00Z", phone=None)])
    assert len(phone_needs.sync(tmp_path, NOW)) == 1
    (m,) = wired["sent"]
    assert m["to"] == "phones" and m["kind"] == "text" and "ticket" not in m
    assert m["body"]["text"] == (
        "Usage: Lead runs out soon. At today's pace Lead lasts about 3 hours, until today 18:00."
    )
    assert phone_needs.sync(tmp_path, NOW) == []  # quiet while it lasts
    wired["save"]([])  # gone from a fresh answer
    assert phone_needs.sync(tmp_path, NOW) == []
    wired["save"]([row("usage:runs-out:2026-12-04T16:00:00Z")])  # back later: a new row
    assert len(phone_needs.sync(tmp_path, NOW)) == 1


def test_a_row_missing_from_one_answer_and_back_with_the_same_id_is_not_sent_again(tmp_path, wired):
    """ORCH-5595: Usage keeps a warning's start time, and so its id, when it clears and returns within 10
    minutes (one look that could not read the numbers). The phone heard it already."""
    state = tmp_path / ".orch" / "secrets" / "needs-alerts.json"
    wired["save"]([row()])
    assert len(phone_needs.sync(tmp_path, NOW)) == 1
    wired["save"]([])  # missing from one fresh answer
    assert phone_needs.sync(tmp_path, NOW + timedelta(minutes=1)) == []
    assert json.loads(state.read_text(encoding="utf-8"))[row()["id"]]["gone"] == "2026-12-04T15:01:00Z"
    wired["save"]([row()])  # back, same id
    assert phone_needs.sync(tmp_path, NOW + timedelta(minutes=5)) == []
    assert len(wired["sent"]) == 1
    assert "gone" not in json.loads(state.read_text(encoding="utf-8"))[row()["id"]]  # the wait starts anew
    wired["save"]([])  # gone for good: forgotten a day after it was first missing, the file stays small
    assert phone_needs.sync(tmp_path, NOW + timedelta(hours=1)) == []
    assert row()["id"] in json.loads(state.read_text(encoding="utf-8"))
    assert phone_needs.sync(tmp_path, NOW + timedelta(hours=1) + phone_needs.FORGET_AFTER) == []
    assert json.loads(state.read_text(encoding="utf-8")) == {}


def test_a_held_row_that_flickers_is_counted_once_for_the_summary(tmp_path, wired, monkeypatch):
    """ORCH-5595: the same in quiet hours: missing for one answer and back, it is one held warning, not two."""
    from orch import notify

    monkeypatch.setattr(notify, "in_quiet", lambda root, now=None: True)
    for rows_now in ([row()], [], [row()]):
        wired["save"](rows_now)
        assert phone_needs.sync(tmp_path, NOW) == []
    monkeypatch.setattr(notify, "in_quiet", lambda root, now=None: False)
    assert notify.sync(tmp_path, NOW)
    (m,) = wired["sent"]
    assert m["body"]["text"] == "While it was quiet: 1 budget warning. Open orch to see them."


def test_nothing_is_sent_or_kept_while_the_relay_is_off_or_no_phone_is_paired(tmp_path, wired):
    wired["save"]([row()])
    wired["relay_on"] = False
    assert phone_needs.sync(tmp_path, NOW) == []
    wired["relay_on"], wired["phones"] = True, []
    assert phone_needs.sync(tmp_path, NOW) == []
    assert wired["sent"] == [] and not (tmp_path / ".orch" / "secrets" / "needs-alerts.json").exists()


def test_an_old_saved_answer_is_not_sent_from_and_asks_for_a_fresh_one(tmp_path, wired):
    wired["save"]([row()], age=needs.STALE_AFTER + 60)
    assert phone_needs.sync(tmp_path, NOW) == []
    assert wired["refreshed"] == ["usage"]


def test_a_row_on_a_ticket_is_left_to_the_ticket_messages(tmp_path, wired):
    wired["save"]([row(ticket="t_abc123")])
    assert phone_needs.sync(tmp_path, NOW) == []


def test_a_refused_send_is_logged_not_raised(tmp_path, wired, monkeypatch):
    def refuse(root, *a, **kw):
        raise RuntimeError("relay said no")

    monkeypatch.setattr(relay, "_message", refuse)
    wired["save"]([row()])
    assert phone_needs.sync(tmp_path, NOW) == []
    assert wired["logged"]
    monkeypatch.setattr(relay, "_message", lambda root, *a, **kw: {"sent": True})
    assert len(phone_needs.sync(tmp_path, NOW)) == 1  # tried again on the next pull


def test_the_inbox_pull_runs_it(tmp_path, monkeypatch):
    calls = []
    for name in ("sync_open", "sync", "sync_light", "sync_reviews", "sync_cards"):
        monkeypatch.setattr(phone_view, name, lambda root: [])
    monkeypatch.setattr(relay, "send_working", lambda root: None)
    monkeypatch.setattr(phone_needs, "sync", lambda root: calls.append(root) or [])
    relay.sync_phone_views(tmp_path)
    assert calls == [tmp_path]


def test_a_key_split_by_the_cut_is_refused_before_anything_is_sent(tmp_path, wired, monkeypatch):
    """Review F1: the whole row is scanned before it is cut, so half a key never reaches the phone."""
    from orch import secretscan

    key = "sk-ant-api03-" + "Q7f2" * 12
    title = "Usage: Lead, Code, Reviews, Builds, Scripts and Helpers run out soon"
    long_text = "x " * 210 + key  # whole in the row (under 500), cut to a stub by the long title before it
    cut = phone_needs.text(row(title=title, text=long_text))
    assert len(long_text) <= 500 and key[:9] in cut and key[:12] not in cut
    secretscan.refuse_if_secret_in(tmp_path, {"text": cut})  # the stub alone passes the scan
    monkeypatch.setattr(relay, "scan_outgoing", lambda root, body: secretscan.refuse_if_secret_in(root, body))
    wired["save"]([row(title=title, text=long_text)])
    assert phone_needs.sync(tmp_path, NOW) == []
    assert wired["sent"] == [] and wired["logged"]


def test_budget_switch_off_and_quiet_hours_hold_the_warning_for_the_summary(tmp_path, wired, monkeypatch):
    """ORCH-4150: Budget nearly used off = never sent; in quiet hours it is counted, then one summary."""
    from orch import config, notify

    config.set_notify(tmp_path, "budget", False)
    wired["save"]([row()])
    assert phone_needs.sync(tmp_path, NOW) == [] and wired["sent"] == []
    assert notify.sync(tmp_path, NOW) is None  # skipped, not held: no summary
    config.set_notify(tmp_path, "budget", True)
    wired["save"]([row("usage:runs-out:2026-12-04T16:00:00Z")])
    monkeypatch.setattr(notify, "in_quiet", lambda root, now=None: True)
    assert phone_needs.sync(tmp_path, NOW) == [] and wired["sent"] == []
    assert notify.sync(tmp_path, NOW) is None  # still quiet
    monkeypatch.setattr(notify, "in_quiet", lambda root, now=None: False)
    assert phone_needs.sync(tmp_path, NOW) == []  # held = never sent on its own
    assert notify.sync(tmp_path, NOW)
    (m,) = wired["sent"]
    assert m["body"]["text"] == "While it was quiet: 1 budget warning. Open orch to see them."
    assert notify.sync(tmp_path, NOW) is None  # once
