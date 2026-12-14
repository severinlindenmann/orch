"""ORCH-2513 and ORCH-2519: the Chat helper passes a note on to another ticket and a text to a connected
workspace (within the admin's allow), an open step holds a note without being ticked, and a note sent with
`orch relay send --update note` shows in the sender's conversation with its title."""

import json

import pytest

from orch import chat, cli, relay, relay_view, tickets
from orch.errors import Refused

WS = "ws_abcdefghij"
MUTE = "ws_0123456789"
PHONE = "ph_abcdefghij"


# ---------------------------------------------------------------- 2513b: a note on an open step


def test_an_open_step_holds_a_note_and_stays_open(proj, run, new_ticket):
    tid = new_ticket("Scan fix")
    run("check", "add", tid, "Fix the scan")
    code, out, err = run("check", "note", tid, "c1", "Half done: the import works, the export is left.")
    assert code == 0, err
    assert "still open" in out and "Next:" in out + err
    step = tickets.load(proj, tid)["checklist"][0]
    assert step["done"] is False
    (ev,) = step["evidence"]
    assert ev["type"] == "note" and ev["ref"].startswith("Half done") and ev["by"] and ev["at"]
    shown = run("ticket", "show", tid)[1]
    assert "Half done: the import works" in shown, shown
    # a second note is kept too; finishing the step still asks for its own evidence
    assert run("check", "note", tid, "c1", "Export done, tests left.", "--json")[0] == 0
    assert run("check", "done", tid, "c1")[0] == 2
    assert run("check", "done", tid, "c1", "--note", "All green.")[0] == 0
    step = tickets.load(proj, tid)["checklist"][0]
    assert step["done"] is True and len(step["evidence"]) == 3


def test_a_step_note_is_refused_when_empty_unknown_or_a_secret(proj, run, new_ticket):
    tid = new_ticket("Scan fix")
    run("check", "add", tid, "Fix the scan")
    assert run("check", "note", tid, "c1", "  ")[0] == 2
    assert run("check", "note", tid, "c9", "x")[0] == 2
    secret = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" + "k1L2m3N4o5P6q7R8"
    assert run("check", "note", tid, "c1", f"token {secret}")[0] == 2
    assert tickets.load(proj, tid)["checklist"][0]["evidence"] == []


# ---------------------------------------------------------------- 2513a: the helper passes things on


@pytest.fixture
def helper(proj, monkeypatch):
    directory = {
        "workspaces": [
            {"id": WS, "name": "Fernscout", "can_send": {"text": True}},
            {"id": MUTE, "name": "Archive", "can_send": {"files": True}},
        ],
        "phones": [{"id": PHONE, "name": "Phone", "can_send": {"text": True}}],
    }
    monkeypatch.setattr(relay, "_read_dir", lambda root: directory)
    gid = tickets.ensure_general(proj, "x")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ORCH_TICKET", gid)
    return proj, gid, directory


def _guard(root, *argv):
    args = cli.build_parser(show_all=True, helps=False).parse_args(list(argv))
    chat.guard(root, args)


def test_helper_may_send_a_plain_text_to_a_workspace_the_admin_allowed(helper):
    root, gid, _ = helper
    assert chat.is_helper(root)
    _guard(root, "relay", "send", WS, "The scan fix is in, see FERN-12.", "--no-ticket")
    inbox = root / ".orch" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "m_abcdefghijklmnop.json").write_text(json.dumps({"id": "m_abcdefghijklmnop", "from": WS}))
    _guard(root, "relay", "send", "Fernscout", "Thanks, got it.", "--reply-to", "m_abcdefghijklmnop")
    for argv in (
        ("relay", "send", MUTE, "x"),  # connected, but texts are not allowed
        ("relay", "send", "ws_notlisted0", "x"),  # not in the list
        ("relay", "send", WS, "x", "--ticket", gid),
        ("relay", "send", WS, "x"),  # ORCH-3932: a new text names its ticket or --no-ticket
        ("relay", "send", WS, "x", "--update", "note"),
        ("relay", "send", WS, "x", "--ref", "reference:https://example.com"),
        ("relay", "send", WS, "x", "--speak"),
        ("relay", "send", WS, "--file", "a.txt"),
        ("relay", "delegate", WS, "Do it"),
        ("relay", "start", WS, "KEY-1"),
        ("chat", "send", WS, "as the person"),
    ):
        with pytest.raises(Refused):
            _guard(root, *argv)


def test_helper_may_put_a_note_on_another_ticket_but_not_tick_or_note_steps(helper, run, monkeypatch):
    root, gid, _ = helper
    monkeypatch.delenv("CLAUDECODE")
    code, out, _ = run("ticket", "new", "Scan fix", "--json", "--by", "human:tester")
    tid = json.loads(out)["id"]
    monkeypatch.setenv("CLAUDECODE", "1")
    _guard(root, "log", tid, "From Chat: the scan fix is merged.")
    with pytest.raises(Refused):
        _guard(root, "log", gid, "x")


def test_helper_prompt_says_how_to_pass_on_and_names_the_relay_only_when_connected(helper, monkeypatch):
    root, gid, directory = helper
    t = tickets.load(root, gid)
    told = chat.helper_prompt(root, t, [], "")
    assert 'orch log <KEY> "<note>"' in told and 'orch relay send <workspace> "<text>"' in told
    directory["workspaces"] = [directory["workspaces"][1]]  # no workspace it may write to
    told = chat.helper_prompt(root, t, [], "")
    assert "orch log <KEY>" in told and "relay send" not in told and "another workspace" not in told
    monkeypatch.setattr(relay, "_read_dir", lambda root: {})  # no relay at all (R1.1)
    assert "relay" not in chat.helper_prompt(root, t, [], "").lower()


# ---------------------------------------------------------------- 2519: a sent update note shows


def _sent(i, body, to=WS):
    return {
        "id": f"m_sentnote0000000{i}",
        "to": to,
        "type": "text",
        "created_at": f"2026-11-29T15:3{i}:00Z",
        "ticket": "t_abcdef",
        "body": body,
    }


def test_a_sent_update_note_shows_in_the_conversation_with_its_title(proj, monkeypatch):
    monkeypatch.setattr(relay, "_read_dir", lambda root: {"workspaces": [{"id": WS, "name": "Fernscout"}]})
    note = {"text": "Run 2 still refuses src/auth.rs.", "update": {"kind": "note", "title": "Publish check"}}
    relay_view.record_sent(proj, _sent(1, note))
    relay_view.record_sent(proj, _sent(2, {"text": "On it", "update": {"kind": "working", "title": "T"}}))
    relay_view.record_sent(proj, _sent(3, {"text": "Seen", "update": {"kind": "note"}}))
    in_group = {"text": "In the group", "update": {"kind": "note"}, "group": {"id": "g"}}
    relay_view.record_sent(proj, _sent(4, in_group))
    relay_view.record_sent(proj, _sent(5, note, to="phones"))
    (row,) = relay_view.thread(proj, WS)
    assert row["id"] == "m_sentnote00000001" and row["by"] in ("person", "helper", "workspace")
    assert row["text"] == "Publish check\nRun 2 still refuses src/auth.rs."
    assert row["status"]["label"] == "Sent"
    # and in Chat's conversation with that workspace (the person's view)
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    talk = chat.dm_conversation(proj, WS, "human:me")["messages"]
    assert [m["text"] for m in talk] == ["Publish check\nRun 2 still refuses src/auth.rs."]
    # the Relay page's log links the row to that conversation
    rows = relay_view._log_rows(proj, relay_view._peer_items(proj, [], relay_view._sent(proj), {}, set()))
    assert [r[1].get("link") for r in rows] == [f"app:chat/{WS}/m_sentnote00000001"]
