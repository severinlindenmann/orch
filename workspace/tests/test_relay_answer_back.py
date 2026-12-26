"""ORCH-4711: a ticket made from another workspace's message sends its result back there at Review, and the
sender sees where its message is (delivered, in the Inbox, on which ticket, answered).

Before, only a task handed over with `orch relay delegate` told its result; a ticket made from a plain text,
an Inbox file or Chat told only the person here, and a file that waited in the Inbox told its sender nothing.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json

from test_relay_client import PEER, connect, msg

from orch import chat, inbox_drop, inbox_place, relay, runs, tickets
from orch.errors import Refused

ME = "human:tester"
OTHER = "ws_contoso001"
ASK = "m_asks000000000001"


def _listed(rel) -> None:
    ok = {"text": True, "files": True, "delegate": True, "start": True}
    rel.snapshot["workspaces"]["workspaces"] = [
        {"id": PEER, "name": "Reports", "can_send": dict(ok), "accepts_from": dict(ok)}
    ]


def _text(rel, mid=ASK, text="Please answer our 9 questions", **kw) -> None:
    rel.inbox.append(msg(mid, "text", {"text": text}, **{"ticket": "t_theirs01", **kw}))


def _file(rel, mid=ASK, data=b"# Questions\n", text="", **kw) -> None:
    """With no words it waits in the Inbox; with words it is a request with its own ticket (ORCH-4702)."""
    blob = "b_" + mid[2:]
    rel.blobs[blob] = data
    body = {
        "blob_id": blob,
        "name": "questions.md",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "text": text,
    }
    rel.inbox.append(msg(mid, "file", body, **{"ticket": "t_theirs01", **kw}))


def _request(proj, run, rel, answer=relay.REQUEST_YES) -> str:
    """A plain text from Reports became a ticket of its own here; the person's answer on its card."""
    _text(rel)
    run("relay", "inbox")
    tid = relay.pickups(proj)[0]["ticket"]
    if answer:
        q = tickets.load(proj, tid)["questions"][0]
        tickets.answer(proj, tid, q["id"], answer, ME, "dashboard")
    return tid


def _finish(proj, run, tid, summary="All nine are answered.", role=None, name="answers.md") -> None:
    if not tickets.load(proj, tid)["checklist"]:
        assert run("check", "add", tid, "Answer them")[0] == 0
    f = proj / name
    f.write_text("# Answers\n")
    how = ["--role", role] if role else []
    assert run("check", "done", tid, "c1", "--file", str(f), "--title", name, *how)[0] == 0
    assert run("ticket", "summary", tid, summary)[0] == 0
    assert run("ticket", "status", tid, "review")[0] == 0


def _results(rel) -> list[dict]:
    """What went to Reports, without the receipts."""
    return [
        m
        for m in rel.sent
        if m["to"] == PEER
        and m["type"] in ("text", "file")
        and (m["body"].get("update") or {}).get("kind") != "ack"
    ]


def _receipts(rel) -> list[str]:
    return [m["body"]["text"] for m in rel.sent if (m["body"].get("update") or {}).get("kind") == "ack"]


def _history(proj, tid) -> list[str]:
    return [h["text"] for h in tickets.load(proj, tid)["history"]]


# ------------------------------------------------------------------ the result goes back


def test_a_ticket_made_from_a_text_sends_summary_and_file_back_once(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    run("relay", "inbox")
    assert _results(rel) == [], "nothing before the ticket is finished"
    _finish(proj, run, tid)
    for _ in range(3):
        assert run("relay", "inbox")[0] == 0
    file, text = _results(rel)
    assert file["type"] == "file" and file["body"]["name"] == "answers.md" and file["reply_to"] == ASK
    assert text["body"]["update"]["kind"] == "result" and text["reply_to"] == ASK and text["ticket"] == tid
    assert text["body"]["text"].splitlines()[1:] == ["All nine are answered.", "1 result file sent with it."]
    assert _history(proj, tid).count("Result sent to Reports") == 1


def test_a_ticket_made_from_an_inbox_file_sends_its_result_back(proj, run, rel):
    """A file with no words waited in the Inbox, a person made a ticket from it."""
    _listed(rel)
    connect(run, rel)
    _file(rel)
    run("relay", "inbox")
    (g,) = inbox_drop.listing(proj)["groups"]
    tid = inbox_drop.new(proj, [g["batch"]], title="Answer Reports", by=ME)["ticket"]
    assert tickets.load(proj, tid)["ext"]["relay"]["asks"] == [{"from": PEER, "message": ASK}], "asked once"
    _finish(proj, run, tid)
    run("relay", "inbox")
    file, text = _results(rel)
    assert file["body"]["name"] == "answers.md" and text["reply_to"] == ASK
    assert text["body"]["text"].startswith("Finished: Answer Reports\n")


def test_a_request_with_a_file_sends_the_answer_back_and_never_their_own_file(proj, run, rel):
    """The reported case: words and a file in one message. It has a ticket of its own with their file on it
    (ORCH-4702); a second file sent right after joins it. Back go our words and our file, once."""
    _listed(rel)
    connect(run, rel)
    _file(rel, text="Please answer these")
    _file(rel, "m_asks000000000002", b"# More\n", ticket="t_theirs02")
    run("relay", "inbox")
    (tid,) = {p["ticket"] for p in relay.pickups(proj)}
    assert len(list(tickets.artifacts_dir(proj, tid).iterdir())) == 2, "both of their files are on it"
    assert tickets.load(proj, tid)["ext"]["relay"]["asks"] == [{"from": PEER, "message": ASK}]
    q = tickets.load(proj, tid)["questions"][0]
    tickets.answer(proj, tid, q["id"], relay.REQUEST_YES, ME, "dashboard")
    _finish(proj, run, tid)
    for _ in range(2):
        run("relay", "inbox")
    file, text = _results(rel)
    assert file["body"]["name"] == "answers.md" and file["reply_to"] == text["reply_to"] == ASK


def test_another_company_never_gets_a_result_by_itself(proj, run, rel):
    """ORCH-3386: what our ticket is about never goes to a relay partner; the helper answers it by hand."""
    _listed(rel)
    rel.snapshot["workspaces"]["workspaces"][0]["partner"] = {"name": "Acme AG", "relay_id": "rl_acmeacme00"}
    connect(run, rel)
    tid = _request(proj, run, rel)
    told = " ".join(i["text"] for i in runs.undelivered(proj, tid))
    assert "Answer it: orch relay send" in told and "do not send them yourself" not in told
    assert "add --summary" in told, "ORCH-5881: said before a long answer is refused"
    prompt = runs.fresh_prompt(tickets.load(proj, tid), [], proj)
    assert "made from a message of the workspace" not in prompt
    _finish(proj, run, tid)
    run("relay", "inbox")
    assert _results(rel) == []


def test_a_ticket_a_person_made_from_chat_sends_its_result_back(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    gid = tickets.ensure_general(proj, ME)
    _text(rel, ticket=gid)
    run("relay", "inbox")
    t = tickets.load(proj, tickets.create(proj, "Answer Reports", ME)["id"])
    chat._open_to(proj, t, {"by": PEER, "id": ASK})
    tickets.save(proj, t)
    _finish(proj, run, t["id"])
    run("relay", "inbox")
    assert [m["type"] for m in _results(rel)] == ["file", "text"]


def test_two_messages_of_one_workspace_get_one_result(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    _file(rel)
    _file(rel, "m_asks000000000002", b"# More questions\n")
    run("relay", "inbox")
    groups = [g["batch"] for g in inbox_drop.listing(proj)["groups"]]
    assert len(groups) == 2
    tid = inbox_drop.new(proj, groups, title="Answer Reports", by=ME)["ticket"]
    _finish(proj, run, tid)
    run("relay", "inbox")
    assert [m["type"] for m in _results(rel)] == ["file", "text"]


def test_an_item_put_on_a_ticket_of_ours_sends_no_result(proj, run, rel):
    """Only a ticket made FROM the message answers it: a file put on other work never sends that work."""
    _listed(rel)
    connect(run, rel)
    _file(rel)
    run("relay", "inbox")
    tid = tickets.create(proj, "Our own plan", ME)["id"]
    (g,) = inbox_drop.listing(proj)["groups"]
    inbox_drop.put(proj, [g["batch"]], tid, how="person", by=ME)
    _finish(proj, run, tid)
    run("relay", "inbox")
    assert _results(rel) == []


def test_items_of_two_workspaces_on_one_ticket_send_nothing_back(proj, run, rel):
    """What one workspace sent is never told to another: the person answers each."""
    _listed(rel)
    connect(run, rel)
    _file(rel)
    _file(rel, "m_asks000000000002", b"# Theirs\n")
    rel.inbox[-1]["from"] = OTHER
    run("relay", "inbox")
    groups = [g["batch"] for g in inbox_drop.listing(proj)["groups"]]
    assert len(groups) == 2
    tid = inbox_drop.new(proj, groups, title="Both", by=ME)["ticket"]
    _finish(proj, run, tid)
    run("relay", "inbox")
    assert not [m for m in rel.sent if m["type"] == "file" or "Finished" in m["body"]["text"]]
    assert inbox_drop.SEVERAL in _history(proj, tid)


def test_an_item_of_another_workspace_put_on_later_stops_the_result(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    _file(rel)
    run("relay", "inbox")
    (g,) = inbox_drop.listing(proj)["groups"]
    tid = inbox_drop.new(proj, [g["batch"]], title="Answer Reports", by=ME)["ticket"]
    _file(rel, "m_asks000000000002", b"# Theirs\n")
    rel.inbox[-1]["from"] = OTHER
    run("relay", "inbox")
    (g,) = inbox_drop.listing(proj)["groups"]
    inbox_drop.put(proj, [g["batch"]], tid, how="person", by=ME)
    assert inbox_drop.SEVERAL in _history(proj, tid)
    _finish(proj, run, tid)
    run("relay", "inbox")
    assert not [m for m in rel.sent if m["type"] == "file" or "Finished" in m["body"]["text"]]


def _nothing_went_back(proj, run, rel, tid) -> None:
    assert inbox_drop.SEVERAL in _history(proj, tid)
    assert "asks" not in tickets.load(proj, tid)["ext"]["relay"]
    _finish(proj, run, tid)
    run("relay", "inbox")
    assert not [m for m in rel.sent if m["type"] == "file" or "Finished" in m["body"]["text"]]


def test_a_message_of_another_workspace_moved_on_later_stops_the_result(proj, run, rel):
    """ORCH-5543: `orch relay move <message> --ticket` is a way onto the ticket like the Inbox put."""
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _text(rel, "m_asks000000000002", "Our numbers, for you only", ticket="t_other0001")
    rel.inbox[-1]["from"] = OTHER
    run("relay", "inbox")
    assert relay.move_peer(proj, "m_asks000000000002", tid, ME)["moved"] is True
    _nothing_went_back(proj, run, rel, tid)


def test_an_item_of_another_workspace_put_on_from_chat_stops_the_result(proj, run, rel):
    """ORCH-5543: `orch chat put`, Move in Chat and the guess (inbox_place.put) count the same."""
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _file(rel, "m_asks000000000002", b"# Theirs\n")
    rel.inbox[-1]["from"] = OTHER
    run("relay", "inbox")
    (g,) = inbox_drop.listing(proj)["groups"]
    assert inbox_place.put(proj, g["items"][0]["id"], tid, how="person", by=ME)["put"] is True
    _nothing_went_back(proj, run, rel, tid)


def test_a_second_message_of_the_asking_workspace_moved_on_keeps_the_result(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _text(rel, "m_asks000000000002", "One more thing", ticket="t_theirs02")
    run("relay", "inbox")
    relay.move_peer(proj, "m_asks000000000002", tid, ME)
    assert inbox_drop.SEVERAL not in _history(proj, tid)
    _finish(proj, run, tid)
    run("relay", "inbox")
    assert [m["type"] for m in _results(rel)] == ["file", "text"]


def test_a_file_put_on_our_ticket_does_not_open_it_to_the_sender(proj, run, rel):
    """The receipt names our ticket in words only: their next message that names it is still a new request
    that waits for the person's OK."""
    _listed(rel)
    connect(run, rel)
    _file(rel)
    run("relay", "inbox")
    tid = tickets.create(proj, "Our own plan", ME)["id"]
    (g,) = inbox_drop.listing(proj)["groups"]
    inbox_drop.put(proj, [g["batch"]], tid, how="person", by=ME)
    run("relay", "inbox")
    assert _receipts(rel)[-1] == f"Passed on to {tickets.load(proj, tid)['key']}"
    assert "ticket" not in rel.sent[-1] and tid not in json.dumps(rel.sent)
    _text(rel, "m_asks000000000002", "Now do this too", ticket=tid)
    assert "waiting for your OK" in run("relay", "inbox")[1]
    assert relay.pickups(proj)[-1]["ticket"] != tid


def test_marked_files_win_and_a_check_or_support_file_never_goes(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _finish(proj, run, tid, role="support", name="before.md")
    run("relay", "inbox")
    assert [m["type"] for m in _results(rel)] == ["text"], "a support file stays here"
    ev = [{"type": "file", "ref": "a"}, {"type": "file", "ref": "b", "role": "result"}]
    t = {"checklist": [{"evidence": ev}]}
    assert [e["ref"] for e in relay._result_evidence(t, True)] == ["b"]
    assert [e["ref"] for e in relay._result_evidence({"checklist": [{"evidence": ev[:1]}]}, True)] == ["a"]
    assert relay._result_evidence({"checklist": [{"evidence": ev[:1]}]}) == [], "a hand-over: marked only"


def test_no_yes_from_the_person_sends_nothing(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel, answer=None)
    tickets.apply_op(proj, tid, lambda t: t.update(status="done", summary="x"), by=tickets.SYSTEM)
    run("relay", "inbox")
    assert _results(rel) == []


def test_a_ticket_file_that_only_claims_a_request_sends_nothing(proj, run, rel):
    """ext.relay can come from another computer (sync): only a message in this computer's own inbox, from
    exactly that workspace, is answered."""
    _listed(rel)
    connect(run, rel)
    _text(rel, "m_asks000000000009", frm="ws_stranger01")
    run("relay", "inbox")
    for mid in ("m_neverreceived001", "m_asks000000000009"):
        t = tickets.load(proj, tickets.create(proj, "Private", ME)["id"])
        t["ext"] = {"relay": {"asks": [{"from": PEER, "message": mid}, "junk", {"from": 1}]}}
        t.update(status="review", summary="Private words")
        tickets.save(proj, t)
    run("relay", "inbox")
    assert "Private words" not in json.dumps(rel.sent)


def test_opened_again_tells_new_words_only(proj, run, rel):
    """A "thanks" that opens the ticket again must not make two workspaces answer each other in a circle."""
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _finish(proj, run, tid)
    run("relay", "inbox")
    first = len(_results(rel))
    for summary, more in (("All nine are answered.", 0), ("Number 4 is corrected.", 2)):
        assert run("ticket", "status", tid, "active")[0] == 0
        run("relay", "inbox")
        assert run("ticket", "summary", tid, summary)[0] == 0
        assert run("ticket", "status", tid, "review")[0] == 0
        run("relay", "inbox")
        run("relay", "inbox")
        assert len(_results(rel)) == first + more
    assert "Number 4 is corrected." in _results(rel)[-1]["body"]["text"]


def test_the_next_request_about_their_ticket_is_the_one_answered(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _finish(proj, run, tid)
    run("relay", "inbox")
    _text(rel, "m_asks000000000002", "And the same for next week")
    run("relay", "inbox")
    assert run("ticket", "status", tid, "active")[0] == 0
    run("relay", "inbox")
    assert run("ticket", "status", tid, "review")[0] == 0
    run("relay", "inbox")
    assert _results(rel)[-1]["reply_to"] == "m_asks000000000002"


def test_a_new_request_in_review_never_gets_the_old_result(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _finish(proj, run, tid)
    run("relay", "inbox")
    before = len(_results(rel))
    _text(rel, "m_asks000000000002", "And the same for next week")
    for _ in range(3):
        run("relay", "inbox")
    assert tickets.load(proj, tid)["status"] == "review" and len(_results(rel)) == before


def test_a_secret_in_the_summary_is_said_once_and_goes_when_it_is_gone(proj, run, rel):
    """Before, a refusal of our own secret check counted as "relay away": tried for ever, never said."""
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _finish(proj, run, tid)
    secret = "The login is password: " + "hunter2-Xk9" + "vQ4mZ7"
    tickets.apply_op(proj, tid, lambda t: t.update(summary=secret), by=tickets.SYSTEM)
    run("relay", "inbox")
    run("relay", "inbox")
    said = [h for h in _history(proj, tid) if h.startswith("The result was not sent to Reports")]
    assert len(said) == 1 and _results(rel) == []
    assert run("ticket", "summary", tid, "Without the secret.")[0] == 0
    run("relay", "inbox")
    assert "Without the secret." in _results(rel)[-1]["body"]["text"]


def test_a_file_with_a_secret_stays_and_the_rest_goes(proj, run, rel, monkeypatch):
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _finish(proj, run, tid)

    def refuse(data, root=None, name=None):
        raise Refused("The file has a secret value.")

    monkeypatch.setattr(relay, "scan_blob", refuse)
    run("relay", "inbox")
    assert [m["type"] for m in _results(rel)] == ["text"]


def test_two_processes_at_once_write_one_line(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _finish(proj, run, tid)
    old = tickets.load(proj, tid)  # both read the ticket before either told it
    assert relay._answer_asks(proj, json.loads(json.dumps(old)))
    relay._answer_asks(proj, json.loads(json.dumps(old)))
    assert _history(proj, tid).count("Result sent to Reports") == 1
    assert len({m["id"] for m in _results(rel)}) == 2, "the same ids: the relay drops the second"


def test_relay_away_is_tried_again_with_nothing_lost(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _finish(proj, run, tid)
    down = ("POST", "/v1/blobs", lambda m, q, b: (503, {"error": "unavailable", "message": "Try later."}))
    rel.routes.insert(0, down)
    run("relay", "inbox")
    assert _results(rel) == [] and "Result sent to Reports" not in _history(proj, tid)
    rel.routes.remove(down)
    run("relay", "inbox")
    assert [m["type"] for m in _results(rel)] == ["file", "text"]


def test_the_helper_is_told_that_orch_answers_them(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    told = " ".join(i["text"] for i in runs.undelivered(proj, tid))
    assert "back to Reports by itself: do not send them yourself" in told
    prompt = runs.fresh_prompt(tickets.load(proj, tid), [], proj)
    assert "made from a message of the workspace Reports" in prompt
    own = tickets.create(proj, "Our own", ME)
    assert "made from a message" not in runs.fresh_prompt(tickets.load(proj, own["id"]), [], proj)


# ------------------------------------------------------------------ the sender sees where it is


def test_a_file_in_the_inbox_says_so_and_then_its_ticket_once(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    _file(rel)
    run("relay", "inbox")
    run("relay", "inbox")
    assert _receipts(rel) == ["In the Inbox"]
    (g,) = inbox_drop.listing(proj)["groups"]
    r = inbox_drop.new(proj, [g["batch"]], title="Answer Reports", by=ME)
    run("relay", "inbox")
    run("relay", "inbox")
    assert _receipts(rel) == ["In the Inbox", f"Passed on to {r['key']}"]


def test_an_item_put_long_ago_is_not_told_any_more(proj, run, rel, monkeypatch):
    _listed(rel)
    connect(run, rel)
    _file(rel)
    run("relay", "inbox")
    (g,) = inbox_drop.listing(proj)["groups"]
    inbox_drop.new(proj, [g["batch"]], title="Answer Reports", by=ME)
    age = {"now": relay.PLACED_LOOK_BACK + 60}
    monkeypatch.setattr(relay, "_age_seconds", lambda stamp: age["now"])
    assert relay.tell_placed(proj) == []
    age["now"] = relay.PLACED_LOOK_BACK - 60
    assert relay.tell_placed(proj) == [ASK] and relay.tell_placed(proj) == []


def test_the_sending_ticket_shows_inbox_then_ticket_then_answered(proj, run, rel, new_ticket):
    _listed(rel)
    connect(run, rel)
    tid = new_ticket("Ask them")
    assert "Sent to other workspaces" not in run("ticket", "show", tid)[1]
    out = run("relay", "send", PEER, "Can you check the numbers?", "--ticket", tid, "--json")[1]
    mid = json.loads(out)["id"]

    def shown() -> str:
        lines = run("ticket", "show", tid)[1].splitlines()
        return lines[lines.index("Sent to other workspaces:") + 1].strip()

    assert shown() == "Reports: Sent - Can you check the numbers?"
    ack = {"update": {"kind": "ack"}}
    steps = (("In the Inbox", "In their Inbox"), ("Delivered", "In their Inbox"))
    steps += (("Passed on to RPT-12", "On their ticket RPT-12"), ("In the Inbox", "On their ticket RPT-12"))
    for n, (words, label) in enumerate(steps):
        rel.inbox.append(msg(f"m_acks00000000000{n}", "text", {"text": words, **ack}, reply_to=mid))
        run("relay", "inbox")
        assert shown() == f"Reports: {label} - Can you check the numbers?"
    lines = [h for h in _history(proj, tid) if h.startswith("Message to Reports")]
    assert lines == ["Message to Reports: In their Inbox", "Message to Reports: On their ticket RPT-12"]
    body = {"text": "Finished: Check the numbers\nAll fine.", "update": {"kind": "result"}}
    at = (dt.datetime.now(dt.UTC) + dt.timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rel.inbox.append({**msg("m_resu000000000001", "text", body, reply_to=mid), "created_at": at})
    run("relay", "inbox")
    assert any(h.startswith("Message from Reports: Finished: Check the numbers") for h in _history(proj, tid))
    assert shown().startswith("Reports: Answered, on their ticket RPT-12")
