"""Update requests from another workspace (ORCH-3016): the helper hands the request to orch; orch updates by
itself at a quiet moment when the person allowed it (their Always for that workspace, or Update now on the
card) and tells the sender the old and the new version. A helper still never changes services itself."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from orch import autoupdate, cli, commands, grants, msgtrust, relay, tickets, updateinfo, updaterequest
from orch.errors import Refused

ME = "ws_orchdev001"
MGMT = "ws_mgmtwks001"
PHONE = "ph_iphone0001"
MID = "m_" + "a" * 16
MID2 = "m_" + "b" * 16
OLD, NEW = "a" * 40, "b" * 40
NOW = time.time()  # the requests keep the real time they came


@pytest.fixture
def ws(proj, monkeypatch):
    d = proj / ".agents" / "skills" / "orch-relay"
    d.mkdir(parents=True, exist_ok=True)
    (d / "workspaces.json").write_text(
        json.dumps({"self": ME, "workspaces": [{"id": MGMT, "name": "Management"}]})
    )
    (proj / ".orch" / "run" / "tickets").mkdir(parents=True, exist_ok=True)
    assert not autoupdate.status()["updating"]  # no update attempt of another test (ORCH-6267)
    installed = {"sha": OLD, "release": 16}
    monkeypatch.setattr(updateinfo, "installed", lambda: dict(installed))
    monkeypatch.setattr(
        updateinfo,
        "info",
        lambda use_cache=True: {
            "installed": {"sha": installed["sha"], "release": installed["release"], "label": "orch 16"},
            "newest": {"sha": NEW, "release": 17, "label": "orch 17"},
            "update_available": installed["sha"] != NEW,
            "changes": [],
        },
    )
    monkeypatch.setattr(autoupdate, "_update_under_way", lambda: False)
    sent = []
    monkeypatch.setattr(
        relay, "send_text", lambda root, to, text, **kw: sent.append((to, text, kw.get("reply_to"))) or {}
    )
    return SimpleNamespace(root=proj, installed=installed, sent=sent)


def inbox(root, mid=MID, frm=MGMT):
    p = root / ".orch" / "inbox" / f"{mid}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps({"id": mid, "from": frm, "type": "text", "body": {"text": "please run orch update"}})
    )


def ticket(root):
    return tickets.create(root, "Management asks for an orch update", "agent:claude")["id"]


def always(root):
    with msgtrust.as_person():
        return grants.give(root, MGMT, "update_orch", by="human:Severin")


class Starter:
    def __init__(self, pid=None):
        self.calls, self.pid = 0, pid

    def __call__(self):
        self.calls += 1
        return self.pid or 999_999


def ended_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def test_with_the_always_orch_updates_by_itself_and_tells_the_sender(ws):
    inbox(ws.root)
    always(ws.root)
    r = updaterequest.request(ws.root, MID, by="agent:claude")
    assert r["state"] == "allowed" and "Do not run orch update" in r["text"]
    assert autoupdate.enabled() is False  # the automatic update is off: the request still runs
    assert autoupdate.tick(ws.root, Starter(pid=ended_pid()), now=NOW) == "started"
    ws.installed.update(sha=NEW, release=17)  # what the detached `orch update` did
    assert autoupdate.tick(ws.root, Starter(), now=NOW + 120) == "updated"
    [(to, text, reply_to)] = ws.sent
    assert to == MGMT and reply_to == MID
    assert "orch 16 -> orch 17" in text and "Self-check after the update: all fine." in text
    assert updaterequest.listing()[0]["result"] == "updated"
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW + 3600) == "off"  # nothing more asked
    assert start.calls == 0


def test_the_same_request_twice_is_recorded_once(ws):
    inbox(ws.root)
    always(ws.root)
    updaterequest.request(ws.root, MID, by="agent:claude")
    again = updaterequest.request(ws.root, MID, by="agent:claude")
    assert again["new"] is False and len(updaterequest.listing()) == 1


@pytest.mark.parametrize("allowed", [False, True])
def test_a_dry_run_says_what_would_happen_and_changes_nothing(ws, capsys, allowed):
    assert cli.main(["addon", "add", "relay", "--yes"]) == 0
    inbox(ws.root)
    if allowed:
        always(ws.root)
    tid = ticket(ws.root)
    before = tickets.load(ws.root, tid)
    assert cli.main(["relay", "update-request", MID, "--ticket", tid, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Dry run, nothing was changed" in out and "run it without --dry-run" in out
    assert ("update itself" if allowed else "one card") in out
    assert updaterequest.listing() == [] and tickets.load(ws.root, tid) == before


def test_a_webhook_address_has_no_dry_run_so_none_is_made_by_mistake(ws, monkeypatch):
    assert cli.main(["addon", "add", "relay", "--yes"]) == 0
    made = []
    monkeypatch.setattr(relay, "webhook_new", lambda *a, **k: made.append(a))
    with pytest.raises(SystemExit) as e:
        cli.main(["relay", "webhook", "new", "--once", "--dry-run"])
    assert e.value.code == 2 and made == []


def test_a_failed_update_tells_the_sender_why_and_the_version_it_stays_on(ws):
    inbox(ws.root)
    always(ws.root)
    updaterequest.request(ws.root, MID, by="agent:claude")
    assert autoupdate.tick(ws.root, Starter(pid=ended_pid()), now=NOW) == "started"
    assert autoupdate.tick(ws.root, Starter(), now=NOW + 120) == "failed"
    [(_, text, _)] = ws.sent
    assert text.startswith("The update did not finish") and "Still on orch 16" in text


def test_already_current_says_so_and_starts_nothing(ws):
    ws.installed["sha"] = NEW
    inbox(ws.root)
    always(ws.root)
    updaterequest.request(ws.root, MID, by="agent:claude")
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "current"
    assert start.calls == 0
    assert "Already up to date" in ws.sent[0][1]


def test_a_working_helper_holds_it_back_until_a_quiet_moment(ws):
    import os

    inbox(ws.root)
    always(ws.root)
    updaterequest.request(ws.root, MID, by="agent:claude")
    rec = ws.root / ".orch" / "run" / "tickets" / "t_abc123.json"
    rec.write_text(json.dumps({"run": "r_1", "ticket": "t_abc123", "pid": os.getpid()}))
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW).startswith("waiting:")
    assert autoupdate.tick(ws.root, start, now=NOW + 60) == "later"
    rec.unlink()
    assert autoupdate.tick(ws.root, start, now=NOW + autoupdate.RETRY_BUSY + 1) == "started"


def test_without_the_always_the_person_gets_one_card(ws):
    inbox(ws.root)
    tid = ticket(ws.root)
    r = updaterequest.request(ws.root, MID, ticket=tid, by="agent:claude")
    assert r["state"] == "asking" and "card" in r["text"]
    [q] = tickets.load(ws.root, tid)["questions"]
    assert q["kind"] == "update:request"
    assert q["options"] == ["Update now", "Always for Management", "Not now"]
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "off"  # nothing allowed yet
    tickets.answer(ws.root, tid, q["id"], "Update now", "human:Severin", "cli")
    assert autoupdate.tick(ws.root, start, now=NOW + 60) == "started"
    assert grants.fits(ws.root, MGMT, "update_orch") is None  # once: no Always


def test_always_on_the_card_keeps_the_rule_for_the_next_request(ws):
    inbox(ws.root)
    tid = ticket(ws.root)
    updaterequest.request(ws.root, MID, ticket=tid, by="agent:claude")
    [q] = tickets.load(ws.root, tid)["questions"]
    tickets.answer(ws.root, tid, q["id"], "Always for Management", "human:Severin", "cli")
    assert autoupdate.tick(ws.root, Starter(), now=NOW) == "started"
    g = grants.fits(ws.root, MGMT, "update_orch")
    assert g["created_by"] == "human:Severin"
    inbox(ws.root, MID2)
    assert updaterequest.request(ws.root, MID2, by="agent:claude")["state"] == "allowed"


def test_not_now_tells_the_sender_and_never_updates(ws):
    inbox(ws.root)
    tid = ticket(ws.root)
    updaterequest.request(ws.root, MID, ticket=tid, by="agent:claude")
    [q] = tickets.load(ws.root, tid)["questions"]
    tickets.answer(ws.root, tid, q["id"], "Not now", "human:Severin", "cli")
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "off"
    assert start.calls == 0
    assert ws.sent[0][0] == MGMT and "not now" in ws.sent[0][1]


def test_a_helpers_answer_decides_nothing(ws):
    inbox(ws.root)
    tid = ticket(ws.root)
    updaterequest.request(ws.root, MID, ticket=tid, by="agent:claude")
    [q] = tickets.load(ws.root, tid)["questions"]

    def helper_answers(t):
        q2 = t["questions"][0]
        q2.update(answer="Update now", answered_by="agent:claude")

    tickets.apply_op(ws.root, tid, helper_answers, by="agent:claude")
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "off"
    assert start.calls == 0 and updaterequest.listing()[0]["state"] == "asking"


def test_an_always_taken_back_before_the_update_stops_it(ws):
    inbox(ws.root)
    g = always(ws.root)
    updaterequest.request(ws.root, MID, by="agent:claude")
    with msgtrust.as_person():
        grants.end(ws.root, g["id"], by="human:Severin")
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "off"
    assert start.calls == 0 and "taken back" in ws.sent[0][1]


def test_only_a_workspace_message_in_the_inbox_asks(ws):
    with pytest.raises(Refused, match="not in .orch/inbox"):
        updaterequest.request(ws.root, MID, by="agent:claude")
    inbox(ws.root, frm=PHONE)
    with pytest.raises(Refused, match="another workspace"):
        updaterequest.request(ws.root, MID, by="agent:claude")


def test_without_the_always_a_ticket_is_needed_for_the_card(ws):
    inbox(ws.root)
    with pytest.raises(Refused, match="--ticket"):
        updaterequest.request(ws.root, MID, by="agent:claude")


def test_a_helper_cannot_give_the_always_itself(ws):
    with msgtrust.as_person(), pytest.raises(Refused, match="Only a person"):
        grants.give(ws.root, MGMT, "update_orch", by="agent:claude")


def test_the_update_rule_is_never_told_to_the_phones(ws):
    g = always(ws.root)
    assert commands.grant_wire(g, ME) is None
    assert "have orch updated" in grants.line(ws.root, g)


def test_a_helper_hands_it_over_from_the_cli_while_it_runs_itself(ws, monkeypatch, capsys):
    """The helper answering the request is itself an alive run: `orch update` stays refused (ORCH-549), the
    hand-over is not a service change and works."""
    import os

    from orch import addons, cli

    inbox(ws.root)
    always(ws.root)
    rec = ws.root / ".orch" / "run" / "tickets" / "t_abc123.json"
    rec.write_text(json.dumps({"run": "r_1", "ticket": "t_abc123", "pid": os.getpid()}))
    monkeypatch.setenv("ORCH_AGENT", "claude")
    monkeypatch.setattr(addons, "active", lambda root: ["relay"])
    monkeypatch.setattr(addons, "update", lambda *a, **k: pytest.fail("a helper must never update"))
    assert cli.main(["update"]) == 2
    err = capsys.readouterr().err
    assert "helper shell cannot change services" in err and "orch relay update-request" in err
    assert cli.main(["relay", "update-request", MID]) == 0
    assert "Handed to orch" in capsys.readouterr().out
    assert updaterequest.listing()[0]["state"] == "allowed"


def test_a_card_that_could_not_be_made_is_asked_again_on_the_next_try(ws, monkeypatch):
    """ORCH-5068: the request was recorded as 'asking' before its card was made. When the card was refused
    (or the command died in between), every later try said 'your person got one card' while no card existed
    and the request sat there for a week."""
    inbox(ws.root)
    tid = ticket(ws.root)
    real = tickets.ask

    def refused(*a, **kw):
        raise Refused("orch could not write the ticket just now.")

    monkeypatch.setattr(tickets, "ask", refused)
    with pytest.raises(Refused):
        updaterequest.request(ws.root, MID, ticket=tid, by="agent:claude")
    assert tickets.load(ws.root, tid).get("questions") in (None, [])
    monkeypatch.setattr(tickets, "ask", real)
    r = updaterequest.request(ws.root, MID, ticket=tid, by="agent:claude")
    assert r["state"] == "asking" and "card" in r["text"]
    [q] = tickets.load(ws.root, tid)["questions"]  # the card is there now, once
    assert q["kind"] == "update:request"
    [item] = updaterequest.listing()
    assert item["qid"] == q["id"]
    updaterequest.request(ws.root, MID, ticket=tid, by="agent:claude")
    assert len(tickets.load(ws.root, tid)["questions"]) == 1  # a third try makes no second card


@pytest.mark.parametrize("allowed_later", [False, True])
def test_a_dry_run_of_a_recorded_request_without_a_card_says_a_card_would_be_made(
    ws, monkeypatch, capsys, allowed_later
):
    """ORCH-5332: the real run asks again for such a request, so the dry run may not say nothing changes."""
    assert cli.main(["addon", "add", "relay", "--yes"]) == 0
    inbox(ws.root)
    tid = ticket(ws.root)
    real = tickets.ask

    def refused(*a, **kw):
        raise Refused("orch could not write the ticket just now.")

    monkeypatch.setattr(tickets, "ask", refused)
    with pytest.raises(Refused):
        updaterequest.request(ws.root, MID, ticket=tid, by="agent:claude")
    monkeypatch.setattr(tickets, "ask", real)
    if allowed_later:  # an Always given since: the recorded request still gets its card
        always(ws.root)
    dry = ["relay", "update-request", MID, "--ticket", tid, "--dry-run"]
    before = updaterequest.listing()
    capsys.readouterr()
    assert cli.main(dry) == 0
    out = capsys.readouterr().out
    assert "one card" in out and "nothing would change" not in out
    assert updaterequest.listing() == before and not tickets.load(ws.root, tid).get("questions")
    updaterequest.request(ws.root, MID, ticket=tid, by="agent:claude")
    assert len(tickets.load(ws.root, tid)["questions"]) == 1
    capsys.readouterr()
    assert cli.main(dry) == 0
    assert "nothing would change" in capsys.readouterr().out
