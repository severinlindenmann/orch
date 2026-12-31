"""ORCH-5122: a message the relay refused never went out, and nothing says it did.

Found in the walk with two workspaces on one relay: the admin took the pair away, the next `orch relay send`
was refused (right), but its line stayed in the sent log, so Chat listed the text as "Sent", `orch ticket
show` listed a refused task as "Waiting for <Name>", and the other workspace never got either. The sent line
was written before the post and never taken back.

Now the line leaves the sent log and is kept as "Not sent" with the reason; and the relay's own sentence for
a pair that was removed ("No reachable workspace with this id. Ask the admin.") is said with the name the
person wrote and the next step, like the refusal after a refresh.
"""

from __future__ import annotations

import json
import threading

import pytest
from test_relay_client import PEER, connect

from orch import chat, net, relay, relay_view, tickets
from orch.errors import Refused

NAME = "Werkstatt Zürich"
NO_REACHABLE = "No reachable workspace with this id. Ask the admin."  # relay/src/rules.rs
GOOD = f"{NAME} is not in your list yet: your admin chooses who you can write to on the relay admin page."


@pytest.fixture
def paired(proj, run, rel):
    """Connected, with Werkstatt Zürich (and one more workspace) in the list."""
    rel.snapshot["workspaces"]["workspaces"] = [
        {
            "id": PEER,
            "name": NAME,
            "can_send": {"text": True, "files": True, "delegate": True, "start": True},
        },
        {"id": "ws_home000001", "name": "Home", "can_send": {"text": True}},
    ]
    connect(run, rel)
    return proj


def _pair_removed(monkeypatch):
    """What the relay answers once the admin took the pair away (404, rules.rs NO_REACHABLE)."""

    def post(root, raw):
        e = Refused(NO_REACHABLE)
        e.status = 404
        raise e

    monkeypatch.setattr(relay, "_post_message", post)


def _sent_log(root) -> list[dict]:
    p = root / ".orch" / "run" / "relay" / "sent.jsonl"
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []


def test_a_refused_text_leaves_no_sent_line_and_chat_says_not_sent(paired, run, rel, new_ticket, monkeypatch):
    root = paired
    tid = new_ticket("Order the parts")
    assert run("relay", "send", NAME, "First hello", "--ticket", tid)[0] == 0
    _pair_removed(monkeypatch)
    code, out, err = run("relay", "send", NAME, "Are you still there?", "--ticket", tid)
    said = out + err
    # the first refusal names the workspace and the next step, never "this id"
    assert code != 0 and GOOD in said and "orch relay refresh" in said, said
    assert "with this id" not in said and "You can message: Home." in said, said
    # nothing says it was sent: no sent line, nothing waits, the relay has only the first text
    assert [e["preview"] for e in _sent_log(root)] == ["First hello"]
    assert relay.outbox_list(root) == [] and [m["body"]["text"] for m in rel.sent] == ["First hello"]
    # Chat shows it as not sent, with the reason
    rows = {r["text"]: r for r in relay_view.thread(root, PEER)}
    assert rows["First hello"]["status"]["label"] == "Sent"
    refused = rows["Are you still there?"]["status"]
    assert refused["tone"] == "warn" and refused["label"].startswith(f"Not sent: {NAME} is not in your list")
    shown = {m.get("text"): m for m in chat.dm_conversation(root, PEER, by="human:me")["messages"]}
    assert shown["Are you still there?"]["status"] == refused
    # `orch ticket show` says the same, and nobody waits for an answer to it
    lines = relay_view.sent_lines(root, tid)
    assert lines[0] == f"{NAME}: Sent - First hello" and lines[1].startswith(f"{NAME}: Not sent: "), lines
    assert relay._sent_ticket(root, rows["Are you still there?"]["id"], PEER) is None


def test_a_refused_hand_over_is_not_waiting_for_the_other_workspace(paired, run, new_ticket, monkeypatch):
    """c3: a delegate or start the relay refused is no "Task you handed over - Waiting for <Name>"."""
    root = paired
    tid = new_ticket("Draw the logo")
    _pair_removed(monkeypatch)
    code, out, err = run("relay", "delegate", NAME, "Draw the logo", "--text", "In blue", "--ticket", tid)
    assert code != 0 and GOOD in out + err
    with pytest.raises(Refused, match="is not in your list yet"):
        relay.send_start(root, PEER, "weekly-report", "Run it", tid)
    assert _sent_log(root) == []
    rows = relay_view.thread(root, PEER)
    assert len(rows) == 2 and rows[0]["task"]["title"] == "Draw the logo", rows
    for r in rows:
        assert r["status"] == {"label": "Not sent", "tone": "warn"}, r
        assert r["task"]["note"].startswith(GOOD), r
    lines = relay_view.sent_lines(root, tid)
    assert len(lines) == 2 and all(ln.startswith(f"{NAME}: Not sent: {GOOD}") for ln in lines), lines
    code, out, _ = run("ticket", "show", tid)
    assert code == 0 and "Waiting for" not in out and "Not sent" in out, out
    # the ticket was not marked as handed over either
    assert "delegated" not in ((tickets.load(root, tid).get("ext") or {}).get("relay") or {})


def test_a_queued_text_refused_later_is_not_sent_either(paired, monkeypatch):
    """Saved while the relay was away, refused when the outbox went out: the same "Not sent", not "Sent"."""
    root = paired
    real = relay._post_message

    def down(r, raw):
        e = Refused("x")
        e.status = 503
        raise e

    monkeypatch.setattr(relay, "_post_message", down)
    queued = relay.send_text(root, "ws_denied0001", "to a workspace that refuses")
    assert queued["sent"] is False and [e["id"] for e in _sent_log(root)] == [queued["id"]]
    monkeypatch.setattr(relay, "_post_message", real)
    res = relay.resend_outbox(root)
    assert [d["id"] for d in res["dropped"]] == [queued["id"]]
    assert _sent_log(root) == [] and set(relay.not_sent(root)) == {queued["id"]}
    (row,) = relay_view.thread(root, "ws_denied0001")
    assert row["status"] == {"label": "Not sent: Pilatus may not send text to Denied.", "tone": "warn"}


def test_the_same_message_sent_again_is_sent_not_both(paired, monkeypatch):
    """A text is tried again under the same id (without its view, ORCH-2540): once it went out it is one sent
    line and no "Not sent" line. And an id the relay has already (409) did go out: its line stays."""
    root = paired
    mid = relay.new_id()
    _pair_removed(monkeypatch)
    with pytest.raises(Refused) as e:
        relay._message(root, PEER, "text", {"text": "hello"}, mid=mid)
    assert e.value.message_id == mid and e.value.status == 404
    assert _sent_log(root) == [] and [r["id"] for r in relay_view._not_sent(root)] == [mid]
    monkeypatch.setattr(relay, "_post_message", lambda r, raw: None)
    assert relay._message(root, PEER, "text", {"text": "hello"}, mid=mid)["sent"] is True
    assert [e["id"] for e in _sent_log(root)] == [mid] and relay_view._not_sent(root) == []

    def used(r, raw):
        e = Refused("This message id was already used.")
        e.status = 409
        raise e

    monkeypatch.setattr(relay, "_post_message", used)
    again = relay.new_id()
    with pytest.raises(Refused):
        relay._message(root, PEER, "text", {"text": "stored already"}, mid=again)
    assert [e["id"] for e in _sent_log(root)] == [mid, again] and relay_view._not_sent(root) == []


def test_a_person_s_refused_chat_text_is_one_line_and_try_again_clears_it(paired, monkeypatch):
    """The person's own Chat line says it failed: the relay's record of the same message adds no second line,
    and after Try again there is the sent one alone."""
    root = paired
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    _pair_removed(monkeypatch)
    failed = chat.dm_send(root, PEER, "Are you still there?", by="human:me")
    assert failed["state"] == "failed" and failed["error"].startswith(GOOD)
    rows = chat.dm_conversation(root, PEER, by="human:me")["messages"]
    assert [(m["text"], m["state"]) for m in rows] == [("Are you still there?", "failed")], rows
    monkeypatch.setattr(relay, "_post_message", lambda r, raw: None)
    again = chat.dm_send(root, PEER, "Are you still there?", by="human:me", retry=failed["id"])
    assert again["state"] == "delivered"
    rows = chat.dm_conversation(root, PEER, by="human:me")["messages"]
    assert [(m["text"], m["state"]) for m in rows] == [("Are you still there?", "delivered")], rows
    assert relay_view._not_sent(root) == []


def test_not_sent_log_is_bounded_and_never_fails_the_send(paired, monkeypatch):
    root = paired
    _pair_removed(monkeypatch)
    for n in range(relay_view.NOT_SENT_MAX + 5):
        with pytest.raises(Refused):
            relay._message(root, PEER, "text", {"text": f"hello {n}"})
    kept = relay_view._not_sent(root)
    assert (
        len(kept) == relay_view.NOT_SENT_MAX and kept[-1]["preview"] == f"hello {relay_view.NOT_SENT_MAX + 4}"
    )
    # a link in the way: the refusal is still the refusal, and nothing is written through the link
    log = root / ".orch" / "run" / "relay" / "not-sent.jsonl"
    log.unlink()
    target = root / "elsewhere.txt"
    target.write_text("mine")
    try:
        log.symlink_to(target)
    except OSError:
        pytest.skip("no links on this system")
    with pytest.raises(Refused, match="is not in your list yet"):
        relay._message(root, PEER, "text", {"text": "once more"})
    assert target.read_text() == "mine" and _sent_log(root) == []


def test_a_send_while_a_refused_line_is_taken_out_keeps_its_line(tmp_path, monkeypatch):
    def message(mid):
        return {
            "id": mid,
            "to": "ws_b",
            "type": "text",
            "created_at": "2026-12-24T10:00:00Z",
            "body": {"text": mid},
        }

    relay_view.record_sent(tmp_path, message("m_refused"))
    real, other = net.write_atomic, []

    def write(*args):
        if not other:  # another send arrives after the log was read, before it is written back
            other.append(threading.Thread(target=relay_view.record_sent, args=(tmp_path, message("m_other"))))
            other[0].start()
            other[0].join(0.5)
        real(*args)

    monkeypatch.setattr(net, "write_atomic", write)
    relay_view.not_sent(tmp_path, "m_refused", "no")
    other[0].join(10)
    assert [e["id"] for e in relay_view._sent(tmp_path)] == ["m_other"]


def test_a_waiting_message_another_send_removes_meanwhile_does_not_stop_the_send(paired, rel, monkeypatch):
    """ORCH-6818: the flush had read a waiting message, another command sent and removed it, and the send of
    the new one crashed with FileNotFoundError."""
    root = paired
    real_post, real_scan = relay._post_message, relay.scan_outgoing

    def down(r, raw):
        e = Refused("x")
        e.status = 503
        raise e

    monkeypatch.setattr(relay, "_post_message", down)
    older = relay.send_text(root, PEER, "older")
    monkeypatch.setattr(relay, "_post_message", real_post)

    def gone_meanwhile(r, data, *args):
        real_scan(r, data, *args)
        if older["id"] in str(data):  # only once the flush has read the older one
            (root / ".orch" / "outbox" / f"{older['id']}.json").unlink(missing_ok=True)

    monkeypatch.setattr(relay, "scan_outgoing", gone_meanwhile)
    newer = relay.send_text(root, PEER, "newer")
    assert newer["sent"] is True and relay.outbox_list(root) == []
    assert [m["body"]["text"] for m in rel.sent] == ["newer"]


def test_a_message_another_send_removes_during_a_failed_check_is_not_marked_not_sent(paired, monkeypatch):
    """ORCH-6818: the other command sent it, then our check could not run: it was recorded "Not sent"."""
    root = paired
    real_post = relay._post_message

    def down(r, raw):
        e = Refused("x")
        e.status = 503
        raise e

    monkeypatch.setattr(relay, "_post_message", down)
    older = relay.send_text(root, PEER, "older")
    monkeypatch.setattr(relay, "_post_message", real_post)

    def gone_then_unchecked(r, data, *args):
        (root / ".orch" / "outbox" / f"{older['id']}.json").unlink()
        e = Refused("The check could not run. Try again.")
        e.unchecked = True
        raise e

    monkeypatch.setattr(relay, "scan_outgoing", gone_then_unchecked)
    res = relay.resend_outbox(root)
    assert res["failed"] == [] and relay.not_sent(root) == {}
