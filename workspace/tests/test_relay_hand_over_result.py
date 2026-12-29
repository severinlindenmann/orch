"""ORCH-2530: a task handed over between workspaces tells what became of it, by itself.

The owner, 29 Nov: hand-overs never send their result back, and the first workspace does not notice a dead
second one. Receiver side: a handed-over ticket that reaches Review sends its summary and result files back
once; a helper that cannot start is told once. Sender side: the conversation says Allowed, Not started,
Finished instead of "Waiting for <name>" for ever. The Chat helper may answer a workspace's message that was
passed on to Chat, once.
"""

import json
import time

import pytest
from fakes import WS

PEER = "ws_reports001"
OTHER = "ws_contoso001"
HAND_OVER = "m_deleg00000000001"


def connect(run, srv, files=True):
    srv.snapshot["workspaces"]["workspaces"] = [
        {
            "id": PEER,
            "name": "Reports",
            "can_send": {"text": True, "files": files, "delegate": True, "start": True},
            "accepts_from": {"text": True, "files": True, "delegate": True, "start": True},
        }
    ]
    assert run("relay", "connect", srv.url, "--workspace", WS, "--token", srv.token)[0] == 0


def msg(mid, type_, body, frm=PEER, **kw):
    return {
        "schema": "orch.msg/1",
        "id": mid,
        "from": frm,
        "to": WS,
        "type": type_,
        "created_at": "2026-11-29T10:00:00Z",
        "body": body,
        **kw,
    }


def _ticket(run, tid):
    return json.loads(run("ticket", "show", tid, "--json")[1])


def _taken(proj, run, rel, checks=("Draft the notes",)) -> str:
    """A task Reports handed over, allowed once here: the ticket it became."""
    rel.inbox.append(
        msg(
            HAND_OVER,
            "delegate",
            {"title": "Write the release notes", "text": "For version 2.", "checklist": list(checks)},
            ticket="t_theirs1",
            key="REP-7",
        )
    )
    assert run("relay", "inbox")[0] == 0
    assert run("relay", "allow", HAND_OVER, "--once")[0] == 0
    tid = json.loads(run("relay", "done", HAND_OVER, "--json")[1])["ticket"]
    assert tid
    return tid


def _finish(proj, run, tid, with_file=True):
    how = ["--note", "wrote them"]
    if with_file:
        f = proj / "notes.md"
        f.write_text("# Release notes\n\n- faster scan\n")
        how = ["--file", str(f), "--title", "Release notes", "--role", "result"]
    assert run("check", "done", tid, "c1", *how)[0] == 0
    assert run("ticket", "summary", tid, "The notes are written; see notes.md.")[0] == 0
    assert run("ticket", "status", tid, "review")[0] == 0


def _back(rel):
    """What this workspace sent to Reports about the hand-over (not the receipt, not the allow)."""
    return [
        m
        for m in rel.sent
        if m["to"] == PEER
        and m.get("reply_to") == HAND_OVER
        and (m["body"].get("update") or {}).get("kind") != "ack"
        and m["type"] in ("text", "file")
    ]


def test_a_finished_hand_over_sends_its_summary_and_result_file_back_once(proj, run, rel):
    connect(run, rel)
    tid = _taken(proj, run, rel)
    assert run("relay", "inbox")[0] == 0 and not _back(rel), "nothing is told before the task is finished"
    _finish(proj, run, tid)
    assert run("relay", "inbox")[0] == 0
    sent = _back(rel)
    assert [m["type"] for m in sent] == ["file", "text"], "the files first, the text that says Finished last"
    text = sent[1]
    assert text["body"]["update"]["kind"] == "result" and text["ticket"] == tid
    assert text["body"]["text"].splitlines() == [
        "Finished: Write the release notes",
        "The notes are written; see notes.md.",
        "1 result file sent with it.",
    ]
    assert sent[0]["body"]["name"] == "notes.md" and rel.blobs[sent[0]["body"]["blob_id"]].startswith(
        b"# Release"
    )
    t = _ticket(run, tid)
    assert t["ext"]["relay"]["result_sent"] == text["id"]
    assert [h["text"] for h in t["history"]].count("Result sent to Reports") == 1
    for _ in range(2):  # the next passes say nothing more
        assert run("relay", "inbox")[0] == 0
    assert len(_back(rel)) == 2


def test_a_ticket_opened_again_tells_its_next_finish_too(proj, run, rel):
    connect(run, rel)
    tid = _taken(proj, run, rel)
    _finish(proj, run, tid, with_file=False)
    run("relay", "inbox")
    first = _back(rel)
    assert len(first) == 1
    assert run("ticket", "status", tid, "active")[0] == 0
    run("relay", "inbox")
    assert "result_sent" not in _ticket(run, tid)["ext"]["relay"]
    assert run("ticket", "status", tid, "review")[0] == 0
    run("relay", "inbox")
    again = _back(rel)
    assert len(again) == 2 and again[1]["id"] != first[0]["id"], "a second finish is its own message"


def test_without_a_files_rule_only_the_text_goes(proj, run, rel):
    connect(run, rel, files=False)
    tid = _taken(proj, run, rel)
    _finish(proj, run, tid)
    run("relay", "inbox")
    sent = _back(rel)
    assert [m["type"] for m in sent] == ["text"] and "sent with it" not in sent[0]["body"]["text"]
    assert "1 result file could not be sent." in sent[0]["body"]["text"]  # ORCH-6226: never hidden


def test_a_result_file_that_cannot_reach_the_relay_keeps_the_whole_result_for_the_next_try(proj, run, rel):
    """ORCH-3712: a timeout or server error on the file upload is no refusal. Before, the file was dropped,
    the text said Finished and the result was marked sent, so the other workspace never got the file."""
    connect(run, rel)
    tid = _taken(proj, run, rel)
    _finish(proj, run, tid)
    down = ("POST", "/v1/blobs", lambda m, q, b: (503, {"error": "unavailable", "message": "Try later."}))
    rel.routes.insert(0, down)
    assert run("relay", "inbox")[0] == 0
    assert _back(rel) == [], "no Finished without its file while the relay cannot take the file"
    t = _ticket(run, tid)
    assert "result_sent" not in t["ext"]["relay"]
    assert not any(h["text"].startswith("Result sent") for h in t["history"])
    rel.routes.remove(down)
    assert run("relay", "inbox")[0] == 0
    sent = _back(rel)
    assert [m["type"] for m in sent] == ["file", "text"]
    assert sent[1]["body"]["text"].splitlines()[-1] == "1 result file sent with it."
    assert _ticket(run, tid)["ext"]["relay"]["result_sent"] == sent[1]["id"]


def test_a_ticket_that_only_claims_a_hand_over_sends_nothing(proj, run, rel):
    """ext.relay can come from somewhere else (a synced ticket file): a result only ever goes to the workspace
    whose hand-over message is in this computer's own inbox."""
    connect(run, rel)
    tid = json.loads(run("ticket", "new", "Looks handed over", "--json")[1])["id"]
    forged = {"from": PEER, "message": "m_neverreceived001"}
    assert run("ext", "set", tid, "relay", json.dumps(forged))[0] == 0
    assert run("ticket", "summary", tid, "Private notes that must stay here.")[0] == 0
    assert run("ticket", "status", tid, "review")[0] == 0
    assert run("relay", "inbox")[0] == 0
    assert not [m for m in rel.sent if m["to"] == PEER], rel.sent
    # a real message, but from another workspace than the ticket names: nothing either
    rel.inbox.append(msg("m_deleg00000000009", "delegate", {"title": "Other", "text": "x"}, frm=OTHER))
    run("relay", "inbox")
    forged = {"from": PEER, "message": "m_deleg00000000009"}
    assert run("ext", "set", tid, "relay", json.dumps(forged))[0] == 0
    run("relay", "inbox")
    assert not [m for m in rel.sent if m["type"] in ("text", "file") and "Private notes" in json.dumps(m)]


def test_a_helper_that_cannot_start_is_told_once(proj, run, rel):
    connect(run, rel)
    tid = _taken(proj, run, rel)
    f = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(f.read_text())
    t["status"] = "waiting"
    t["waiting_on"] = {
        "kind": "external",
        "ref": "The agent stopped before it got going: exit code 1",
        "start": True,
    }
    f.write_text(json.dumps(t))
    for _ in range(2):
        assert run("relay", "inbox")[0] == 0
    sent = _back(rel)
    assert len(sent) == 1 and sent[0]["body"]["update"]["kind"] == "failure"
    assert sent[0]["body"]["text"].startswith("Not started: Write the release notes\n")
    hist = [h["text"] for h in _ticket(run, tid)["history"]]
    assert hist.count("Told Reports: the helper could not start") == 1


def test_a_task_closed_without_a_result_is_told_once(proj, run, rel):
    """ORCH-6226: Won't do here left the other workspace waiting for ever."""
    connect(run, rel)
    tid = _taken(proj, run, rel)
    assert run("ticket", "status", tid, "dropped")[0] == 0
    run("relay", "inbox")
    run("relay", "inbox")
    (sent,) = _back(rel)
    assert sent["body"]["text"].startswith("Not done: Write the release notes\n")
    assert sent["body"]["update"]["kind"] == "failure"
    assert [h["text"] for h in _ticket(run, tid)["history"]].count(
        "Told Reports: the task was closed without a result"
    ) == 1


def test_closing_after_the_result_went_out_says_nothing_more(proj, run, rel):
    connect(run, rel)
    tid = _taken(proj, run, rel)
    _finish(proj, run, tid)
    run("relay", "inbox")
    n = len(_back(rel))
    assert run("ticket", "status", tid, "dropped")[0] == 0
    run("relay", "inbox")
    assert len(_back(rel)) == n


def test_a_task_opened_again_and_closed_again_is_told_again(proj, run, rel):
    connect(run, rel)
    tid = _taken(proj, run, rel)
    for status in ("dropped", "ready", "dropped"):
        assert run("ticket", "status", tid, status)[0] == 0
        run("relay", "inbox")
    sent = _back(rel)
    assert len(sent) == 2 and sent[0]["id"] != sent[1]["id"]


def test_a_task_closed_long_ago_tells_nobody_after_an_update(proj, run, rel):
    connect(run, rel)
    tid = _taken(proj, run, rel)
    assert run("ticket", "status", tid, "dropped")[0] == 0
    p = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(p.read_text())
    for h in t["history"]:
        h["at"] = "2026-01-02T10:00:00Z"
    p.write_text(json.dumps(t))  # updated_at stays new: a later note on it changes nothing
    run("relay", "inbox")
    assert _back(rel) == []


def _handed(run) -> tuple[str, str]:
    """This workspace hands a task to Reports from its own ticket: (ticket id, hand-over message id)."""
    tid = json.loads(run("ticket", "new", "Plan the release", "--json")[1])["id"]
    code, out, err = run(
        "relay", "delegate", PEER, "Write the notes", "--check", "Draft", "--ticket", tid, "--json"
    )
    assert code == 0, err
    return tid, json.loads(out)["id"]


def _task_state(run, mid: str) -> str:
    """The state of the handed-over task in the conversation (Chat)."""
    return next(m for m in _thread(run) if m["id"] == mid)["status"]["label"]


def test_the_sender_sees_allowed_then_finished(proj, run, rel):
    connect(run, rel)
    tid, mid = _handed(run)
    assert _task_state(run, mid) == "Waiting for Reports"
    rel.inbox.append(
        msg(
            "m_allow00000000001",
            "allow",
            {"mode": "once", "kind": "delegate", "token": "ora_" + "A" * 22},
            reply_to=mid,
        )
    )
    assert run("relay", "inbox")[0] == 0
    assert _task_state(run, mid) == "Allowed"
    assert "Task for Reports: Allowed" in [h["text"] for h in _ticket(run, tid)["history"]]
    result = {"text": "Finished: Write the notes\nAll written.", "update": {"kind": "result"}}
    rel.inbox.append(msg("m_result0000000001", "text", result, reply_to=mid, ticket="t_theirs1"))
    assert run("relay", "inbox")[0] == 0
    assert _task_state(run, mid) == "Finished"
    t = _ticket(run, tid)
    assert any(h["text"].startswith("Message from Reports: Finished: Write the notes") for h in t["history"])
    waiting = json.loads(run("relay", "pickups", "--waiting", "--json")[1])
    assert [p["ticket"] for p in waiting if p["id"] == "m_result0000000001"] == [tid], (
        "the helper is started with it"
    )
    # a late Delivered receipt never turns Finished back
    ack = {"text": "Delivered", "update": {"kind": "ack"}}
    rel.inbox.append(msg("m_ack0000000000001", "text", ack, reply_to=mid))
    run("relay", "inbox")
    assert _task_state(run, mid) == "Finished"


def test_the_sender_sees_not_started(proj, run, rel):
    connect(run, rel)
    tid, mid = _handed(run)
    failure = {
        "text": "Not started: Write the notes\nThe helper there could not start.",
        "update": {"kind": "failure"},
    }
    rel.inbox.append(msg("m_failed0000000001", "text", failure, reply_to=mid, ticket="t_theirs1"))
    assert run("relay", "inbox")[0] == 0
    assert _task_state(run, mid) == "Not started"
    assert any(
        h["text"].startswith("Message from Reports: Not started") for h in _ticket(run, tid)["history"]
    )


def _thread(run) -> list[dict]:
    code, out, err = run("chat", "thread", PEER, "--sync", "--json")
    assert code == 0, err
    return json.loads(out)["messages"]


def test_the_senders_conversation_shows_the_results_own_words(proj, run, rel):
    """ORCH-2549: the result's text is in the conversation, not only on the ticket."""
    connect(run, rel)
    tid, mid = _handed(run)
    result = {"text": "Finished: Write the notes\nAll written.", "update": {"kind": "result"}}
    time.sleep(1.1)  # the conversation orders by the second a message was sent or came in
    rel.inbox.append(msg("m_result0000000001", "text", result, reply_to=mid, ticket="t_theirs1"))
    assert run("relay", "inbox")[0] == 0
    rows = _thread(run)
    ids = [m["id"] for m in rows]
    assert ids.index(mid) < ids.index("m_result0000000001")
    got = rows[ids.index("m_result0000000001")]
    assert got["text"] == "Finished: Write the notes\nAll written." and got["by"] == PEER
    assert rows[ids.index(mid)]["status"]["label"] == "Finished"


def test_the_receivers_conversation_says_what_became_of_the_task(proj, run, rel):
    """ORCH-2549: a task this workspace got shows its state from the ticket it became, and the result text
    that went back."""
    connect(run, rel)
    rel.inbox.append(
        msg(HAND_OVER, "delegate", {"title": "Write the release notes", "text": "For version 2."})
    )
    assert run("relay", "inbox")[0] == 0
    (row,) = [m for m in _thread(run) if m["id"] == HAND_OVER]
    assert "You decide here" in row["task"]["note"] and "status" not in row
    assert run("relay", "allow", HAND_OVER, "--once")[0] == 0
    tid = json.loads(run("relay", "done", HAND_OVER, "--json")[1])["ticket"]
    key = _ticket(run, tid).get("key") or ""
    (row,) = [m for m in _thread(run) if m["id"] == HAND_OVER]
    assert row["status"]["label"] == "Allowed" and row["task"]["note"].startswith("Your helper works on it")
    assert key in row["task"]["note"]
    # its helper cannot start
    f = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(f.read_text())
    keep = (t["status"], t.get("waiting_on"))
    t["status"], t["waiting_on"] = "waiting", {"kind": "external", "ref": "exit code 1", "start": True}
    f.write_text(json.dumps(t))
    (row,) = [m for m in _thread(run) if m["id"] == HAND_OVER]
    assert row["status"] == {"label": "Not started", "tone": "warn"}
    t["status"], t["waiting_on"] = keep
    f.write_text(json.dumps(t))
    assert run("ticket", "summary", tid, "The notes are written.")[0] == 0
    assert run("ticket", "status", tid, "review")[0] == 0
    (row,) = [m for m in _thread(run) if m["id"] == HAND_OVER]
    assert row["status"]["label"] == "Finished" and "went back" not in row["task"]["note"]
    assert run("relay", "inbox")[0] == 0
    rows = _thread(run)
    (row,) = [m for m in rows if m["id"] == HAND_OVER]
    assert row["task"]["note"].endswith("The result went back to Reports.")
    (text,) = [m for m in rows if str(m.get("text", "")).startswith("Finished: Write the release notes")]
    assert "The notes are written." in text["text"] and text["by"] != PEER


def test_a_declined_task_says_so_in_the_receivers_conversation(proj, run, rel):
    connect(run, rel)
    rel.inbox.append(msg(HAND_OVER, "delegate", {"title": "Write the release notes", "text": "x"}))
    assert run("relay", "inbox")[0] == 0
    card = next(t for t in json.loads(run("ticket", "list", "--json")[1]) if "wants to" in t["title"])
    assert run("answer", card["id"], "q1", "Decline")[0] == 0
    assert run("relay", "inbox")[0] == 0
    (row,) = [m for m in _thread(run) if m["id"] == HAND_OVER]
    assert row["status"] == {"label": "Declined", "tone": "warn"}, row


def test_a_task_under_a_standing_allow_is_answered_with_delivered(proj, run, rel):
    """ORCH-2549: with "Always allow" no card is made, so no receipt went back and the sender read "Sent"
    until the result came. It gets the Delivered receipt once."""
    connect(run, rel)
    rel.inbox.append(msg(HAND_OVER, "delegate", {"title": "First", "text": "x"}))
    assert run("relay", "inbox")[0] == 0
    assert run("relay", "allow", HAND_OVER, "--permanent")[0] == 0
    token = next(m for m in rel.sent if m["type"] == "allow")["body"]["token"]
    nxt = "m_deleg00000000002"
    rel.inbox.append(msg(nxt, "delegate", {"title": "Second", "text": "y", "allow_token": token}))
    for _ in range(2):
        assert run("relay", "inbox")[0] == 0
    acks = [
        m
        for m in rel.sent
        if m.get("reply_to") == nxt and (m["body"].get("update") or {}).get("kind") == "ack"
    ]
    assert [m["body"]["text"] for m in acks] == ["Delivered"]
    assert not [t for t in json.loads(run("ticket", "list", "--json")[1]) if "wants to: Second" in t["title"]]


def test_a_result_for_a_plain_text_changes_no_task_state(proj, run, rel):
    connect(run, rel)
    tid = json.loads(run("ticket", "new", "Just asking", "--json")[1])["id"]
    mid = json.loads(run("relay", "send", PEER, "What time is it?", "--ticket", tid, "--json")[1])["id"]
    rel.inbox.append(
        msg("m_result0000000002", "text", {"text": "Noon.", "update": {"kind": "result"}}, reply_to=mid)
    )
    assert run("relay", "inbox")[0] == 0
    got = (
        json.loads((proj / ".orch/run/relay/receipts.json").read_text())["got"]
        if (proj / ".orch/run/relay/receipts.json").exists()
        else {}
    )
    assert (got.get(mid) or {}).get("state") not in ("result", "allowed", "failed")


def test_the_chat_helper_may_send_the_answer_its_prompt_names(proj, run, rel, monkeypatch):
    """A workspace's message to our Chat (it names the Chat ticket; one that names no ticket is a new request
    since ORCH-2575) is passed on to Chat. The answer line the Chat helper is given must be one it may run: a
    plain text with --reply-to and no ticket (ORCH-2513's rule). Before, the line named the Chat ticket and
    the helper was refused."""
    import re

    connect(run, rel)
    from orch import tickets

    gid = tickets.ensure_general(proj, "human:tester")
    rel.inbox.append(msg("m_hello00000000001", "text", {"text": "Hello, are you there?"}, ticket=gid))
    assert "picked up in Chat" in run("relay", "inbox")[1]
    from orch import runs

    told = runs.pending_path(proj, gid).read_text(encoding="utf-8")
    line = re.search(r'Answer it: (orch relay send \S+ \\?"<answer>\\?" --reply-to m_hello00000000001)', told)
    assert line and "--ticket" not in line.group(1), told
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ORCH_TICKET", gid)
    code, out, err = run("relay", "send", PEER, "Yes, here.", "--reply-to", "m_hello00000000001")
    assert code == 0, err
    back = [
        m
        for m in rel.sent
        if m["to"] == PEER
        and m.get("reply_to") == "m_hello00000000001"
        and m["type"] == "text"
        and "update" not in m["body"]
    ]
    assert len(back) == 1 and back[0]["body"]["text"] == "Yes, here."


# -- ORCH-6414: what is written on a handed-over ticket names the hand-over


def _said(rel, type_="text"):
    """What this workspace wrote to Reports (no receipt, no allow)."""
    return [m for m in rel.sent if m["type"] == type_ and m["to"] == PEER and "update" not in m["body"]]


def test_a_question_back_on_a_handed_over_ticket_names_the_hand_over(proj, run, rel):
    """Before, it named only our own ticket: a workspace with two tickets waiting on us could not tell which
    one was meant, and the question became a new request there."""
    connect(run, rel)
    tid = _taken(proj, run, rel)
    f = proj / "sample.md"
    f.write_text("# Sample\n")
    assert run("relay", "send", PEER, "Which size, A3 or A2?", "--ticket", tid)[0] == 0
    assert run("relay", "send", PEER, "--file", str(f), "--ticket", tid)[0] == 0
    (text,), (file,) = _said(rel), _said(rel, "file")
    assert text["reply_to"] == file["reply_to"] == HAND_OVER
    assert text["ticket"] == file["ticket"] == tid


def test_only_the_workspace_that_handed_it_over_gets_that_link(proj, run, rel):
    connect(run, rel)
    tid = _taken(proj, run, rel)
    row = {**rel.snapshot["workspaces"]["workspaces"][0], "id": OTHER, "name": "Contoso"}
    rel.snapshot["workspaces"]["workspaces"].append(row)
    assert run("relay", "refresh")[0] == 0
    assert run("relay", "send", OTHER, "Can you help with this?", "--ticket", tid)[0] == 0
    own = json.loads(run("ticket", "new", "Ours", "--json")[1])["id"]
    assert run("relay", "send", PEER, "Another matter: is the plan ready?", "--ticket", own)[0] == 0
    assert (
        run("relay", "send", PEER, "About your note", "--ticket", tid, "--reply-to", "m_note000000000001")[0]
        == 0
    )
    # a ticket file that only claims a hand-over names nothing
    forged = {"from": PEER, "message": "m_neverreceived001"}
    assert run("ext", "set", own, "relay", json.dumps(forged))[0] == 0
    assert run("relay", "send", PEER, "And this one?", "--ticket", own)[0] == 0
    links = [m.get("reply_to") for m in rel.sent if m["type"] == "text" and "update" not in m["body"]]
    assert links == [None, None, "m_note000000000001", None]


# -- ORCH-6418: small findings of the walk with three workspaces


@pytest.mark.parametrize("status", ["review", "done", "dropped"])
def test_a_finished_hand_over_asks_for_a_pass_now(proj, run, rel, status):
    """Its result waited for the automation's next round, up to a minute."""
    from orch import runs

    connect(run, rel)
    tid = _taken(proj, run, rel)
    runs.wake_path(proj).unlink(missing_ok=True)
    assert run("ticket", "status", tid, "active")[0] == 0 and not runs.wake_path(proj).exists()
    assert run("ticket", "status", tid, status)[0] == 0
    assert runs.wake_path(proj).exists()


def test_an_own_ticket_asks_for_no_pass(proj, run, rel):
    from orch import runs

    connect(run, rel)
    own = json.loads(run("ticket", "new", "Ours", "--json")[1])["id"]
    assert run("ticket", "status", own, "review")[0] == 0
    assert not runs.wake_path(proj).exists()


def test_a_handed_over_task_holds_up_the_workspace_that_sent_it(proj, run, rel):
    from orch import review

    connect(run, rel)
    rel.inbox.append(msg(HAND_OVER, "delegate", {"title": "Write the release notes", "text": "x"}))
    run("relay", "inbox")
    (card,) = review.stack(proj)
    assert card["waits"] == {"group": "work", "name": "Work waits", "holds": "Reports waits"}


def test_a_wait_on_a_workspace_knows_whether_it_received_the_task(proj, run, rel):
    from orch import relay_view, tickets

    connect(run, rel)
    tid, mid = _handed(run)
    assert run("wait", tid, "--on", "external:Reports")[0] == 0
    off = lambda: relay_view.not_received(proj, tickets.load(proj, tid))  # noqa: E731
    sent = next(e for e in relay_view._sent(proj) if e["id"] == mid)
    assert off() == sent["at"], "since when: the page counts the minute"
    assert run("wait", tid, "--on", "external:the printer")[0] == 0
    assert not off(), "only a wait on that workspace"
    assert run("wait", tid, "--on", "external:Reports")[0] == 0
    ack = {"text": "Delivered", "update": {"kind": "ack"}}
    rel.inbox.append(msg("m_ack0000000000002", "text", ack, reply_to=mid))
    run("relay", "inbox")
    assert not off(), "it has it"


def test_result_sent_is_said_only_when_the_message_left(proj, run, rel):
    """ORCH-6617: with the access key refused (the admin removed this workspace while it worked) the result
    waits in the outbox, and the ticket already said "Result sent". Now the line comes when it went out."""
    connect(run, rel)
    tid = _taken(proj, run, rel)
    _finish(proj, run, tid, with_file=False)
    out = ("POST", "/v1/messages", lambda m, q, b: (401, {"error": "unauthorized", "message": "No."}))
    rel.routes.insert(0, out)

    def lines():
        return [h["text"] for h in _ticket(run, tid)["history"]].count("Result sent to Reports")

    for _ in range(2):
        run("relay", "inbox")
    assert _back(rel) == [] and lines() == 0, "nothing left this computer yet"
    rel.routes.remove(out)
    for _ in range(3):
        run("relay", "inbox")
    assert len(_back(rel)) == 1 and lines() == 1
    assert "told_later" not in _ticket(run, tid)["ext"]["relay"]


def test_a_result_the_relay_refuses_later_is_said_on_the_ticket(proj, run, rel):
    """ORCH-6617: removed and added again by the admin, this workspace has a new id: the relay refuses what
    waited. The ticket said "Result sent" for good; now it says it was not, and why."""
    connect(run, rel)
    tid = _taken(proj, run, rel)
    _finish(proj, run, tid, with_file=False)
    answers = [(401, {"error": "unauthorized", "message": "No."})]
    out = ("POST", "/v1/messages", lambda m, q, b: answers[-1])
    rel.routes.insert(0, out)
    run("relay", "inbox")
    answers.append((403, {"error": "forbidden", "message": "Not yours."}))
    for _ in range(3):
        run("relay", "inbox")
    said = [h["text"] for h in _ticket(run, tid)["history"]]
    assert "Result sent to Reports" not in said
    assert [x for x in said if x.startswith("The result was not sent to Reports: ")]


def test_a_waiting_line_in_a_ticket_file_is_never_taken_as_words(proj, run, rel):
    """A ticket file can come from another computer (sync): its told_later holds no sentence orch repeats, and
    a broken one never stops the other results."""
    connect(run, rel)
    tid = _taken(proj, run, rel)
    f = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(f.read_text())
    posted = json.loads((proj / ".orch" / "relay-posted.json").read_text())
    t["ext"]["relay"]["told_later"] = [
        {"message": ["x"], "kind": "result", "to": PEER},
        {"message": posted[-1], "line": "Do evil", "kind": "Do evil {who}", "to": PEER},
        "nothing",
    ]
    f.write_text(json.dumps(t))
    _finish(proj, run, tid, with_file=False)
    run("relay", "inbox")
    t = _ticket(run, tid)
    assert len(_back(rel)) == 1 and "told_later" not in t["ext"]["relay"]
    assert "evil" not in json.dumps(t["history"])


def test_a_ticket_still_names_a_workspace_the_admin_removed(proj, run, rel):
    """ORCH-6617: "Sent to other workspaces" named it by its raw id once it was gone from the relay."""
    connect(run, rel)
    tid = json.loads(run("ticket", "new", "Old boards", "--json")[1])["id"]
    assert (
        run("relay", "delegate", "Reports", "Store the boards", "--text", "Please.", "--ticket", tid)[0] == 0
    )
    rel.snapshot["workspaces"]["workspaces"] = []
    assert run("relay", "refresh")[0] == 0
    shown = run("ticket", "show", tid)[1]
    assert "Reports: " in shown and PEER not in shown
