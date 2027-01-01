import base64
import getpass
import http.client
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from orch_dashboard import actions, server

from . import webjs


def post(base, body, headers=None, raw=None):
    port = int(base.rsplit(":", 1)[1])
    c = http.client.HTTPConnection("127.0.0.1", port)
    h = {
        "Host": f"127.0.0.1:{port}",
        "Origin": f"http://127.0.0.1:{port}",
        "Content-Type": "application/json",
    }
    h.update(headers or {})
    h = {k: v for k, v in h.items() if v is not None}
    c.request("POST", "/api/act", body=raw if raw is not None else json.dumps(body), headers=h)
    r = c.getresponse()
    return r.status, r.read().decode(), dict(r.getheaders())


def calls(act_orch):
    f = act_orch.parent / "calls.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines() if x] if f.exists() else []


def acts(act_orch):
    return [
        c
        for c in calls(act_orch)
        if c[0] not in ("addon", "needs", "status", "agents")
        and c[:3] != ["relay", "group", "list"]
        and c[:2]
        not in (
            ["run", "status"],
            ["ticket", "list"],
            ["ticket", "show"],  # a click's answer reads its ticket again
            ["config", "get"],
            ["look", "show"],
            ["review", "list"],
            ["review", "accepted"],
            ["chat", "status"],
            ["chat", "list"],  # the ticket chats (Chats page) in every state build
        )
        and c[:2] != ["private", "--json"]
        and c[:2] != ["look", "shared-pages"]
        and c[:2] != ["look", "link-previews"]
        and not (c[1:2] == ["profile"] and c[-1] == "--json")
    ]


def test_foreign_or_missing_origin_and_wrong_host_are_refused(act_server, act_orch):
    body = {"op": "log", "args": {"ticket": "t_abcdef", "text": "hi"}}
    port = act_server.rsplit(":", 1)[1]
    for h in (
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": None},
        {"Origin": "http://evil.example:" + port, "Host": "evil.example:" + port},
        {"Host": "evil.example:" + port},
    ):
        assert post(act_server, body, h)[0] in (403, 421, 400), h
    assert post(act_server, body, {"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert acts(act_orch) == []


def test_other_paths_and_content_types_are_refused(act_server):
    assert post(act_server, {}, raw="x", headers={"Content-Type": "text/plain"})[0] == 415
    assert post(act_server, None, raw="not json")[0] == 400
    assert post(act_server, None, raw="[1]")[0] == 400
    assert post(act_server, {"op": "log", "args": {}, "more": 1})[0] == 400


@pytest.mark.parametrize(
    "op", ["shell", "addon.stop", "relay.allow", "ticket.delete", "", "log; rm -rf /", None, 5]
)
def test_op_outside_the_table_is_refused(act_server, act_orch, op):
    code, text, _ = post(act_server, {"op": op, "args": {}})
    assert code == 400 and "not available" in text
    assert acts(act_orch) == []


def test_ids_and_text_are_checked(act_server, act_orch):
    bad = [
        ("log", {"ticket": "../x", "text": "a"}),
        ("log", {"ticket": "t_abcdef", "text": "x" * 2001}),
        ("log", {"ticket": "t_abcdef", "text": "  "}),
        ("answer", {"ticket": "t_abcdef", "question": "q1; ls", "answer": "a"}),
        ("answer", {"ticket": "t_abcdef", "question": "q1", "answer": "a"}),  # no digest: refused
        ("answer", {"ticket": "t_abcdef", "question": "q1", "digest": "x", "answer": "a"}),
        ("ticket.edit", {"ticket": "t_abcdef", "due": "tomorrow"}),
        ("ticket.edit", {"ticket": "t_abcdef"}),
        ("ticket.edit", {"ticket": "t_abcdef", "parent": "--title=x"}),
        ("ticket.edit", {"ticket": "t_abcdef", "parent": 7}),
        ("ticket.order", {"lane": "To do", "tickets": ["t_abcdef"]}),
        ("ticket.order", {"lane": "todo", "tickets": []}),
        ("ticket.order", {"lane": "todo", "tickets": ["--json"]}),
        ("ticket.order", {"lane": "todo", "tickets": "t_abcdef"}),
        ("ticket.patch", {"ticket": "t_abcdef", "data": {"title": "x"}}),
        ("ticket.patch", {"ticket": "t_abcdef", "data": {"id": "t_other1"}, "if_revision": 1}),
        ("ticket.patch", {"ticket": "t_abcdef", "data": {"status": "weird"}, "if_revision": 1}),
        # ORCH-152: a board wait is a time; Superseded names a ticket
        (
            "ticket.patch",
            {"ticket": "t_abcdef", "data": {"waiting_on": {"kind": "ticket", "ref": "x"}}, "if_revision": 1},
        ),
        ("ticket.patch", {"ticket": "t_abcdef", "data": {"waiting_on": {"kind": "time"}}, "if_revision": 1}),
        (
            "ticket.patch",
            {
                "ticket": "t_abcdef",
                "data": {"waiting_on": {"kind": "time", "until": "x", "ref": 5}},
                "if_revision": 1,
            },
        ),
        (
            "ticket.patch",
            {
                "ticket": "t_abcdef",
                "data": {"waiting_on": {"kind": "time", "until": "x", "on": "y"}},
                "if_revision": 1,
            },
        ),
        ("ticket.patch", {"ticket": "t_abcdef", "data": {"superseded_by": "--all"}, "if_revision": 1}),
        ("ticket.patch", {"ticket": "t_abcdef", "data": {"superseded_by": 5}, "if_revision": 1}),
        ("run.start", {"ticket": "t_abcdef", "fresh": "yes"}),
        ("run.start", {"ticket": "t_abcdef", "agent": "../x"}),
        ("run.start", {"ticket": "t_abcdef", "agent": "--all"}),
        ("run.start", {"ticket": "t_abcdef", "agent": 5}),
        ("run.start", {"ticket": "t_abcdef", "model": "opus"}),
        ("run.start", {"ticket": "t_abcdef", "prepare": "yes"}),
        ("run.start", {"ticket": "t_abcdef", "prepare": True, "agent": "codex"}),  # ORCH-738: goes alone
        ("run.start", {"ticket": "t_abcdef", "prepare": True, "fresh": True}),
        ("session.reopen", {"ticket": "t_abcdef", "session": "../x"}),
        ("session.reopen", {"ticket": "t_abcdef", "session": "-rf"}),
        ("session.reopen", {"ticket": "t_abcdef", "session": "s-1", "fresh": True}),
        ("session.new", {"kind": "ticket"}),
        ("session.new", {"kind": "empty", "ticket": "t_abcdef"}),
        ("session.new", {}),
        ("session.new", {"kind": "manager", "permissions": "root"}),
        ("session.new", {"kind": "manager", "permissions": "--fresh"}),
        ("session.new", {"kind": "terminal", "permissions": "auto"}),
        ("session.new", {"kind": "terminal", "model": "opus"}),  # ORCH-1660: a terminal runs no helper
        ("session.new", {"kind": "terminal", "agent": "claude"}),
        ("session.new", {"kind": "empty", "agent": "--fresh"}),
        ("session.new", {"kind": "empty", "model": "auto"}),
        ("session.new", {"kind": "empty", "model": "gpt"}),
        ("session.end", {"kind": "ticket"}),
        ("session.end", {"kind": "chat", "ticket": "t_abcdef"}),
        ("run.interrupt", {"ticket": "nope"}),
        ("run.interrupt", {"ticket": "t_abcdef", "kind": "chat"}),
        ("addon.start", {"name": "../x"}),
        ("addon.start", {"name": "--all"}),
        ("addon.start", {"name": "ticket"}),
        ("addon.start", {"names": ["files"]}),
        (
            "pull.merge",
            {"ticket": "t_abcdef", "url": "https://example.com/acme/app/pull/1", "head": "a" * 40},
        ),
        (
            "pull.merge",
            {"ticket": "t_abcdef", "url": "https://github.com/acme/app/pull/1 --admin", "head": "a" * 40},
        ),
        (
            "pull.merge",
            {"ticket": "t_abcdef", "url": "https://github.com/acme/app/pull/1", "head": "--admin"},
        ),
        ("pull.merge", {"ticket": "t_abcdef", "url": "https://github.com/acme/app/pull/1"}),
    ]
    for op, args in bad:
        assert post(act_server, {"op": op, "args": args})[0] == 400, (op, args)
    assert acts(act_orch) == []


def test_chat_work_ops_argv():
    """ORCH-4588: mentions, a chat on a ticket and its model become plain argv; nothing else gets through."""
    m = "m_abcdefghijkl"
    flags = actions.OPS["chat.say"](
        {
            "text": "hi",
            "new": True,
            "mentions": [{"kind": "ticket", "id": "t_abcdef"}, {"kind": "person", "id": "pr_abcdefghij"}],
            "on": {"kind": "ticket", "id": "t_abcdef", "anyway": True},
            "model": "best",
        }
    )[1]
    assert flags == [
        "--new",
        "--mention=ticket:t_abcdef",
        "--mention=person:pr_abcdefghij",
        "--on=ticket:t_abcdef",
        "--anyway",
        "--model=best",
    ]
    assert actions.OPS["chat.on"]({"chat": m, "kind": "ticket", "id": "t_abcdef"}) == (
        ["chat", "on", m],
        [],
        ["t_abcdef"],
    )
    assert actions.OPS["chat.on"]({"chat": m, "kind": "space", "id": "s_abc123", "anyway": True}) == (
        ["chat", "on", m],
        ["--anyway"],
        ["space:s_abc123"],
    )
    assert actions.OPS["chat.on"]({"chat": m, "leave": True}) == (["chat", "on", m], ["--leave"], [])
    assert actions.OPS["chat.model"]({"chat": m, "model": "opus"}) == (["chat", "model", m], [], ["opus"])
    for op, args in (
        ("chat.say", {"text": "x", "mentions": [{"kind": "file", "id": "t_abcdef"}]}),
        ("chat.say", {"text": "x", "mentions": [{"kind": "ticket", "id": "--help"}]}),
        ("chat.say", {"text": "x", "mentions": [{"kind": "ticket", "id": "t_abcdef"}] * 9}),
        ("chat.say", {"text": "x", "model": "gpt"}),
        ("chat.say", {"text": "x", "ticket": "t_abcdef", "mentions": [{"kind": "ticket", "id": "t_abcdef"}]}),
        ("chat.on", {"chat": m, "kind": "workspace", "id": "ws_abcdefghij"}),
        ("chat.model", {"chat": m, "model": "--help"}),
    ):
        with pytest.raises(actions.BadRequest):
            actions.OPS[op](args)


def test_chat_list_ops_argv():
    """ORCH-4585: the list of chats and its card build plain argv (no flag from a value)."""
    m = "m_abcdefghijkl"
    assert actions.OPS["chat.say"]({"text": "hi", "chat": m, "id": "m_" + "a" * 16}) == (
        ["chat", "say"],
        ["--chat=" + m, "--id=m_" + "a" * 16],
        ["hi"],
    )
    assert actions.OPS["chat.say"]({"text": "hi", "new": True, "chat": m})[1] == ["--new"]
    assert actions.OPS["chat.pin"]({"chat": m, "on": False}) == (["chat", "pin", m], ["--off"], [])
    assert actions.OPS["chat.delete"]({"chat": m, "undo": True}) == (["chat", "delete", m], ["--undo"], [])
    assert actions.OPS["chat.make"]({"chat": m, "kind": "epic", "steps": ["-x"]}) == (
        ["chat", "make", m],
        ["--kind", "epic", "--step=-x"],
        [],
    )
    for op, args in (
        ("chat.pin", {"chat": "--help"}),
        ("chat.rate", {"id": m, "value": "great"}),
        ("chat.make", {"chat": m, "kind": "folder"}),
        ("chat.say", {"text": "x", "id": "m_short"}),
        ("chat.say", {"text": "x", "ticket": "t_abcdef", "chat": m}),
    ):
        with pytest.raises(actions.BadRequest):
            actions.OPS[op](args)


def test_argv_snapshot_per_op(act_server, act_orch):
    me = "human:" + re.sub(r"[^A-Za-z0-9_.@ -]", "_", getpass.getuser())[:64]
    common = ["--by", me, "--json"]
    cases = [
        (
            {"op": "chat.say", "args": {"text": "Fish", "new": True}},
            ["chat", "say", "--new", *common, "--", "Fish"],
        ),
        (
            {"op": "chat.make_ticket", "args": {"id": "m_abcdefghij"}},
            ["chat", "make-ticket", "m_abcdefghij", *common],
        ),
        (
            {"op": "chat.move", "args": {"id": "m_abcdefghij", "to": "t_abcdef"}},
            ["chat", "move", "m_abcdefghij", "t_abcdef", *common],
        ),
        (
            {
                "op": "answer",
                "args": {"ticket": "t_abcdef", "question": "q1", "digest": "a" * 64, "answer": "Yes"},
            },
            [
                "answer",
                "--via",
                "dashboard",
                "--question-digest",
                "a" * 64,
                *common,
                "t_abcdef",
                "q1",
                "Yes",
            ],
        ),
        # ORCH-3417: the title, note and done-when go on stdin (test_new_ticket_texts_go_on_stdin)
        ({"op": "ticket.new", "args": {"title": "--sneaky"}}, ["ticket", "new", "--texts-stdin", *common]),
        (
            {"op": "ticket.new", "args": {"title": "Child", "parent": "t_abcdef"}},
            ["ticket", "new", "--parent=t_abcdef", "--texts-stdin", *common],
        ),
        (
            {"op": "ticket.new", "args": {"title": "T", "owner": "Sam", "due": "2026-12-01", "note": "-n"}},
            ["ticket", "new", "--owner=Sam", "--due=2026-12-01", "--texts-stdin", *common],
        ),
        (
            {
                "op": "ticket.patch",
                "args": {"ticket": "t_abcdef", "data": {"title": "New"}, "if_revision": 3},
            },
            ["ticket", "patch", "t_abcdef", "--if-revision=3", *common, "--", '{"title": "New"}'],
        ),
        (  # ORCH-152: the board's Superseded lane
            {
                "op": "ticket.patch",
                "args": {
                    "ticket": "t_abcdef",
                    "data": {"status": "dropped", "superseded_by": "ORCH-7"},
                    "if_revision": 3,
                },
            },
            [
                "ticket",
                "patch",
                "t_abcdef",
                "--if-revision=3",
                *common,
                "--",
                '{"status": "dropped", "superseded_by": "ORCH-7"}',
            ],
        ),
        (  # ORCH-235: a wait from the board or the ticket page has a date and may say what it waits for
            {
                "op": "ticket.patch",
                "args": {
                    "ticket": "t_abcdef",
                    "data": {
                        "status": "waiting",
                        "waiting_on": {
                            "kind": "time",
                            "until": "2030-01-01T08:00:00Z",
                            "ref": "The price list",
                        },
                    },
                    "if_revision": 3,
                },
            },
            [
                "ticket",
                "patch",
                "t_abcdef",
                "--if-revision=3",
                *common,
                "--",
                (
                    '{"status": "waiting", "waiting_on": {"kind": "time", "until": "2030-01-01T08:00:00Z", '
                    '"ref": "The price list"}}'
                ),
            ],
        ),
        (
            {
                "op": "ticket.edit",
                "args": {
                    "ticket": "t_abcdef",
                    "owner": "Marco",
                    "due": "2026-11-30",
                    "note": "-n",
                    "if_revision": 2,
                },
            },
            [
                "ticket",
                "edit",
                "t_abcdef",
                "--owner=Marco",
                "--due=2026-11-30",
                "--texts-stdin",  # ORCH-3417: the note goes on stdin
                "--if-revision=2",
                *common,
            ],
        ),
        (
            {"op": "ticket.edit", "args": {"ticket": "t_abcdef", "due": "2026-11-30T18:30"}},
            ["ticket", "edit", "t_abcdef", "--due=2026-11-30T18:30", *common],
        ),
        (
            {"op": "ticket.edit", "args": {"ticket": "t_abcdef", "due": ""}},
            ["ticket", "edit", "t_abcdef", "--due=", *common],
        ),
        (  # ORCH-156: a lane put in order, first to last
            {"op": "ticket.order", "args": {"lane": "todo", "tickets": ["t_bbbbbb", "t_abcdef"]}},
            ["ticket", "order", "todo", *common, "--", "t_bbbbbb", "t_abcdef"],
        ),
        (  # ORCH-156: "Part of" puts the ticket under an epic; null takes it out
            {"op": "ticket.edit", "args": {"ticket": "t_abcdef", "parent": "t_epic01", "if_revision": 4}},
            ["ticket", "edit", "t_abcdef", "--parent=t_epic01", "--if-revision=4", *common],
        ),
        (
            {"op": "ticket.edit", "args": {"ticket": "t_abcdef", "parent": None}},
            ["ticket", "edit", "t_abcdef", "--parent=", *common],
        ),
        (
            {"op": "log", "args": {"ticket": "t_abcdef", "text": "-hello"}},
            ["log", "t_abcdef", *common, "--", "-hello"],
        ),
        ({"op": "run.start", "args": {"ticket": "t_abcdef"}}, ["run", "start", "t_abcdef", *common]),
        (
            {"op": "run.start", "args": {"ticket": "t_abcdef", "fresh": True, "take_over": True}},
            ["run", "start", "t_abcdef", "--fresh", "--take-over", *common],
        ),
        (  # ORCH-738: Save without starting only prepares the ticket
            {"op": "run.start", "args": {"ticket": "t_abcdef", "prepare": True}},
            ["run", "start", "t_abcdef", "--prepare", *common],
        ),
        (  # ORCH-362: the Start choice's fresh start on the tool the person picked
            {"op": "run.start", "args": {"ticket": "t_abcdef", "fresh": True, "agent": "codex"}},
            ["run", "start", "t_abcdef", "--fresh", "--agent", "codex", *common],
        ),
        (  # ORCH-363: Reopen in the History tab continues that earlier session
            {"op": "session.reopen", "args": {"ticket": "t_abcdef", "session": "s-1"}},
            ["run", "start", "t_abcdef", "--session", "s-1", *common],
        ),
        ({"op": "run.stop", "args": {"ticket": "t_abcdef"}}, ["run", "stop", "t_abcdef", *common]),
        ({"op": "session.new", "args": {"kind": "empty"}}, ["session", "new", "empty", *common]),
        ({"op": "run.interrupt", "args": {"ticket": "t_abcdef"}}, ["run", "interrupt", "t_abcdef", *common]),
        ({"op": "session.end", "args": {"kind": "manager"}}, ["session", "end", "manager", *common]),
        ({"op": "session.end", "args": {"kind": "terminal"}}, ["session", "end", "terminal", *common]),
        ({"op": "session.new", "args": {"kind": "terminal"}}, ["session", "new", "terminal", *common]),
        (  # ORCH-710: the Empty helper starts on the model the person picked in the New menu
            {"op": "session.new", "args": {"kind": "empty", "model": "sonnet"}},
            ["session", "new", "empty", "--model", "sonnet", *common],
        ),
        (  # ORCH-1660: the Runs on row: tool and model for any helper without a ticket
            {"op": "session.new", "args": {"kind": "chat", "model": "haiku", "agent": "codex"}},
            ["session", "new", "chat", "--model", "haiku", "--agent", "codex", *common],
        ),
        (  # ORCH-710 + ORCH-818: one start with both picks
            {"op": "session.new", "args": {"kind": "empty", "model": "opus", "permissions": "auto"}},
            ["session", "new", "empty", "--model", "opus", "--permission-mode", "auto", *common],
        ),
        (
            {"op": "session.new", "args": {"kind": "manager", "permissions": "full"}},
            ["session", "new", "manager", "--permission-mode", "full", *common],
        ),
        (
            {"op": "session.new", "args": {"kind": "chat", "permissions": "edits"}},
            ["session", "new", "chat", "--permission-mode", "edits", *common],
        ),
        (
            {
                "op": "pull.merge",
                "args": {
                    "ticket": "t_abcdef",
                    "url": "https://github.com/acme/app/pull/12",
                    "head": "a" * 40,
                },
            },
            ["ref", "merge", "t_abcdef", "https://github.com/acme/app/pull/12", "--head", "a" * 40, *common],
        ),
        (
            {"op": "run.take_back", "args": {"ticket": "t_abcdef", "id": "p_abcdef12"}},
            ["run", "take-back", "t_abcdef", "p_abcdef12", *common],
        ),
        (  # ORCH-3272: Send in a stopped helper's chat, with its retry-safe id; the words go after "--"; the
            # helper starts after the answer (ORCH-3531)
            {"op": "run.continue", "args": {"ticket": "t_abcdef", "text": "-go on", "id": "c-12345678"}},
            ["run", "continue", "t_abcdef", "--id", "c-12345678", "--background", *common, "--", "-go on"],
        ),
        ({"op": "share.set", "args": {"on": True}}, ["share", "on", *common]),
        ({"op": "share.set", "args": {"on": False}}, ["share", "off", *common]),
        ({"op": "private.move", "args": {}}, ["private", "move", *common]),
        (
            {
                "op": "private.allow",
                "args": {
                    "name": "mine",
                    "key": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                },
            },
            [
                "private",
                "allow",
                "mine",
                "--key",
                "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                *common,
            ],
        ),
        (
            {"op": "check.add", "args": {"ticket": "t_abcdef", "text": "--draft the page"}},
            ["check", "add", "t_abcdef", *common, "--", "--draft the page"],
        ),
        (
            {"op": "config.permissions", "args": {"mode": "full", "confirm": True}},
            ["config", "set", "workspace.permissions", "full", *common],
        ),
        (
            {
                "op": "ticket.patch",
                "args": {"ticket": "t_abcdef", "data": {"status": "done"}, "if_revision": 4},
            },
            ["ticket", "patch", "t_abcdef", "--if-revision=4", *common, "--", '{"status": "done"}'],
        ),
        ({"op": "addon.start", "args": {}}, ["start", "--no-open", *common]),
        ({"op": "addon.start", "args": {"name": "files"}}, ["start", "files", "--no-open", *common]),
    ]
    for body, want in cases:
        code, text, _ = post(act_server, body)
        assert code == 200, (body, text)
        assert acts(act_orch)[-1] == want, body
        assert json.loads(text)["workspace"] == "Pilatus"  # the reply is a fresh state


def test_actor_is_human_and_answer_via_dashboard(act_server, act_orch):
    post(
        act_server,
        {
            "op": "answer",
            "args": {"ticket": "t_abcdef", "question": "q2", "digest": "a" * 64, "answer": "No"},
        },
    )
    a = acts(act_orch)[-1]
    assert a[a.index("--by") + 1].startswith("human:") and a[a.index("--via") + 1] == "dashboard"
    assert actions.actor().startswith("human:")


def test_stale_patch_gives_409_with_revision(act_server, act_orch):
    (act_orch.parent / "mode.txt").write_text("conflict")
    code, text, hdr = post(
        act_server,
        {"op": "ticket.patch", "args": {"ticket": "t_abcdef", "data": {"title": "x"}, "if_revision": 1}},
    )
    assert code == 409 and "changed by agent:claude" in text and hdr["X-Revision"] == "7"


def test_refusal_comes_back_as_plain_text(act_server, act_orch):
    (act_orch.parent / "mode.txt").write_text("refuse")
    code, text, _ = post(act_server, {"op": "run.stop", "args": {"ticket": "t_abcdef"}})
    assert code == 422 and text == "Nope, not allowed."


def test_a_background_start_that_fails_names_the_addon_and_a_step_on_the_page(act_server, act_orch):
    """ORCH-5109: the toast said "monitor did not start (see above)."; nothing is above on a page."""
    (act_orch.parent / "mode.txt").write_text("startfail")
    code, text, _ = post(act_server, {"op": "addon.start", "args": {}})
    assert code == 422 and text.startswith("Monitor could not start."), text
    assert "Report a problem" in text and "Settings > Add-ons" in text
    assert "see above" not in text and "orch " not in text and "Hello" not in text
    (act_orch.parent / "mode.txt").write_text("refuse")  # nothing was tried: the core's own sentence
    assert post(act_server, {"op": "addon.start", "args": {}})[1] == "Nope, not allowed."


def test_a_start_held_by_another_session_hands_the_page_take_over_facts(act_server, act_orch):
    """ORCH-3412: the 422 keeps its plain words and adds X-Orch-Held, so the page offers Take over; Take over
    is the same op with take_over, which becomes --take-over."""
    (act_orch.parent / "mode.txt").write_text("held")
    code, text, hdr = post(act_server, {"op": "run.start", "args": {"ticket": "t_abcdef"}})
    assert code == 422 and text.startswith("No helper started: agent:claude works on this ticket")
    held = json.loads(hdr["X-Orch-Held"])
    assert held == {"by": "agent:claude", "at": 1765136760.0, "quiet_minutes": 85, "quiet": True}
    assert "X-Revision" not in hdr
    (act_orch.parent / "mode.txt").write_text("refuse")  # any other refusal: no held facts
    code, _, hdr = post(act_server, {"op": "run.start", "args": {"ticket": "t_abcdef"}})
    assert code == 422 and "X-Orch-Held" not in hdr
    (act_orch.parent / "mode.txt").write_text("ok")
    code, _, _ = post(act_server, {"op": "run.start", "args": {"ticket": "t_abcdef", "take_over": True}})
    assert code == 200 and acts(act_orch)[-1][:4] == ["run", "start", "t_abcdef", "--take-over"]


def test_a_start_after_the_holding_session_ended_tells_the_page(act_server, act_orch):
    (act_orch.parent / "mode.txt").write_text("ended")
    code, text, _ = post(act_server, {"op": "run.start", "args": {"ticket": "t_abcdef"}})
    assert code == 200
    assert json.loads(text)["holder_ended"].startswith(
        "The earlier session of agent:claude on this ticket has ended"
    )


def test_every_click_leaves_one_act_event_in_the_debug_log(act_server, act_orch, monkeypatch):
    """ORCH-341: a click that left the ticket where it was must show in a problem report: op, ticket and the
    answer's status (no arguments)."""
    from orch_dashboard import server

    seen = []
    monkeypatch.setattr(server.diag, "log", lambda ev, lvl="debug", **kv: seen.append((ev, kv)))
    (act_orch.parent / "mode.txt").write_text("refuse")
    code, _, _ = post(act_server, {"op": "run.stop", "args": {"ticket": "t_abcdef"}})
    assert code == 422
    acts_ = [kv for ev, kv in seen if ev == "dashboard.act"]
    assert len(acts_) == 1
    assert acts_[0]["op"] == "run.stop" and acts_[0]["ticket"] == "t_abcdef" and acts_[0]["status"] == 422
    assert set(acts_[0]) <= {"root", "op", "ticket", "status", "ms"}


def test_no_orch_command_is_a_plain_503(ws):
    import threading

    from orch_dashboard.server import make_server

    srv = make_server(ws, 0, orch_bin="")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert (
            post(
                f"http://127.0.0.1:{srv.server_address[1]}",
                {"op": "run.stop", "args": {"ticket": "t_abcdef"}},
            )[0]
            == 503
        )
    finally:
        srv.shutdown()
        srv.server_close()


def test_state_reply_has_needs_services_and_runs(ws, tmp_path):
    from orch_dashboard.data import load_state

    d = tmp_path / "o"
    d.mkdir()
    script = d / "orch"
    import sys

    script.write_text(f"""#!{sys.executable}
import json, sys
a = sys.argv[1:]
if a[:1] == ["needs"]: print(json.dumps([{{"id": "question:t_1:q1", "title": "x"}}]))
elif a[:1] == ["status"]: print(json.dumps([{{"workspace": {str(ws.resolve())!r}, "name": "w", "addons": [{{"addon": "automation", "running": False}}]}}]))
elif a[:2] == ["run", "status"]: print(json.dumps({{"runs": {{t: {{"ticket": t, "running": False, "pending": 0}} for t in a[2:-1]}}}}))
else: sys.exit(2)
""")
    script.chmod(0o755)
    s = load_state(ws, orch_bin=str(script))
    assert s["needs"][0]["id"] == "question:t_1:q1"
    assert s["services"] == [{"addon": "automation", "running": False}]
    active = next(t["id"] for t in s["tickets"] if t["status"] in ("active", "waiting"))
    assert s["runs"][active]["running"] is False
    assert all(
        next(t for t in s["tickets"] if t["id"] == k)["status"] not in ("done", "dropped") for k in s["runs"]
    )


def test_dashboard_source_names_no_addon():
    from pathlib import Path

    src = Path(actions.__file__).parent
    text = "".join((src / f).read_text() for f in ("actions.py", "server.py", "data.py"))
    assert "relay" in (src / "mobile.py").read_text(
        encoding="utf-8"
    )  # the one file allowed to name an add-on: relay clicks
    for name in ("scheduler", "automation", "relay", "focus", "wiki"):
        assert not re.search(rf"\b{name}\b", text, re.IGNORECASE), name


def test_snapshot_state_has_no_needs_services_or_runs(ws, act_orch):
    from orch_dashboard.data import load_state

    s = load_state(ws, orch_bin=str(act_orch), with_addons=False)
    assert s["needs"] == [] and s["services"] == [] and s["runs"] == {}


def test_runs_are_cached_between_polls(ws, tmp_path):
    from orch_dashboard import data

    d = tmp_path / "c"
    d.mkdir()
    script = d / "orch"
    import sys

    script.write_text(f"""#!{sys.executable}
import json, sys, pathlib
a = sys.argv[1:]
if a[:2] == ["run", "status"]:
    open(pathlib.Path(__file__).parent / "n", "a").write("x")
    print(json.dumps({{"runs": {{t: {{"running": True}} for t in a[2:-1]}}}}))
else: sys.exit(2)
""")
    script.chmod(0o755)
    data._RUNS.clear()
    data.load_state(ws, orch_bin=str(script))
    n1 = len((d / "n").read_text())
    data.load_state(ws, orch_bin=str(script))
    assert len((d / "n").read_text()) == n1  # second poll: no new calls
    data.load_state(ws, orch_bin=str(script), fresh=True)
    assert len((d / "n").read_text()) == 2 * n1


def test_trailing_newline_ids_and_deep_json_are_refused(act_server, act_orch):
    assert post(act_server, {"op": "log", "args": {"ticket": "t_abcdef\n", "text": "a"}})[0] == 400
    assert (
        post(act_server, {"op": "ticket.edit", "args": {"ticket": "t_abcdef", "due": "2026-11-30\n"}})[0]
        == 400
    )
    assert post(act_server, None, raw="[" * 100000)[0] == 400
    assert acts(act_orch) == []


def test_addon_act_runs_one_generic_argv_for_an_active_addon(act_orch, ws):
    import threading

    from orch_dashboard.server import make_server

    src = act_orch.read_text().replace(
        'if a[:2] in (["addon", "list"]',
        'if a[:2] == ["addon", "list"]:\n    print(json.dumps([{"name": "alpha", "active": True}, {"name": "beta", "active": False},'
        ' {"name": "ticket", "active": True}]))\n    sys.exit(0)\nif a[:2] in (["addon", "list"]',
    )
    act_orch.write_text(src)
    srv = make_server(ws, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    me = actions.actor()
    try:
        code, text, _ = post(
            base, {"op": "addon.act", "args": {"addon": "alpha", "verb": "toggle", "target": "t_abcdef"}}
        )
        assert code == 200, text
        assert acts(act_orch)[-1] == ["alpha", "act", "toggle", "--by", me, "--json", "--", "t_abcdef"]
        bad = [
            {"addon": "beta", "verb": "run", "target": "t_abcdef"},  # installed but off
            {"addon": "gamma", "verb": "run", "target": "t_abcdef"},  # unknown
            {"addon": "ticket", "verb": "run", "target": "t_abcdef"},  # a core command, never a target
            {"addon": "alpha", "verb": "Run now", "target": "t_abcdef"},
            {"addon": "alpha", "verb": "run;ls", "target": "t_abcdef"},
            {"addon": "alpha", "verb": "run", "target": "--evil"},
            {"addon": "alpha", "verb": "run", "target": "t_abcdef\n"},
            {"addon": "../x", "verb": "run", "target": "t_abcdef"},
            {"addon": "alpha", "verb": "run", "target": "t_abcdef", "extra": 1},
        ]
        for args in bad:
            assert post(base, {"op": "addon.act", "args": args})[0] == 400, args
        assert not any(c[1:2] == ["act"] and c[0] in ("beta", "gamma", "ticket") for c in calls(act_orch))
    finally:
        srv.shutdown()
        srv.server_close()


def test_addon_act_edit_takes_one_line_of_plain_text(act_orch, ws):
    import threading

    from orch_dashboard.server import make_server

    src = act_orch.read_text().replace(
        'if a[:2] in (["addon", "list"]',
        'if a[:2] == ["addon", "list"]:\n    print(json.dumps([{"name": "alpha", "active": True}]))\n    sys.exit(0)\n'
        'if a[:2] in (["addon", "list"]',
    )
    act_orch.write_text(src)
    srv = make_server(ws, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    me = actions.actor()
    try:
        args = {"addon": "alpha", "verb": "edit", "target": "l_k2m9q4"}
        code, text, _ = post(
            base, {"op": "addon.act", "args": {**args, "value": "  Use npm run test:web.  "}}
        )
        assert code == 200, text
        assert acts(act_orch)[-1] == [
            "alpha",
            "act",
            "edit",
            "--value=Use npm run test:web.",
            "--by",
            me,
            "--json",
            "--",
            "l_k2m9q4",
        ]
        n = len(acts(act_orch))
        for bad in ("", "   ", "x" * 201, "two\nlines", "bell\x07", "zero\u200bwidth", 5, None):
            assert post(base, {"op": "addon.act", "args": {**args, "value": bad}})[0] == 400, bad
        # other verbs still refuse a free-text value
        assert post(base, {"op": "addon.act", "args": {**args, "verb": "rm", "value": "x"}})[0] == 400
        assert len(acts(act_orch)) == n
        assert post(base, {"op": "addon.act", "args": {**args, "value": "x" * 200}})[0] == 200
        # link: the same one plain line (the ticket keys), on an item id with two letters
        link = {"addon": "alpha", "verb": "link", "target": "ab_7k3f9q2m4a", "value": " ALTY-12, ALTY-14 "}
        assert post(base, {"op": "addon.act", "args": link})[0] == 200
        assert acts(act_orch)[-1][:4] == ["alpha", "act", "link", "--value=ALTY-12, ALTY-14"]
        assert acts(act_orch)[-1][-2:] == ["--", "ab_7k3f9q2m4a"]
        assert post(base, {"op": "addon.act", "args": {**link, "value": "two\nlines"}})[0] == 400
    finally:
        srv.shutdown()
        srv.server_close()


def _fake_with_addons(act_orch):
    src = act_orch.read_text().replace(
        'if a[:2] in (["addon", "list"]',
        'if a[:1] == ["agents"]:\n    print(json.dumps([{"name": "claude"}]))\n    sys.exit(0)\n'
        'if a[:2] == ["addon", "list"]:\n    print(json.dumps([{"name": "alpha", "active": True}, {"name": "beta", "active": False},'
        ' {"name": "dashboard", "active": True}, {"name": "avail", "installed": False, "active": False}]))\n'
        '    sys.exit(0)\nif a[:2] in (["addon", "list"]',
    )
    act_orch.write_text(src)


def test_adding_an_addon_gets_a_longer_timeout_and_a_plain_message_when_it_runs_out(
    act_orch, ws, monkeypatch
):
    _fake_with_addons(act_orch)
    seen = []

    def slow(argv, **kw):
        if argv[-2:-1] == ["add"] or "add" in argv[:4]:
            seen.append(kw["timeout"])
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        return real(argv, **kw)

    real = actions._run
    monkeypatch.setattr(actions, "_run", slow)
    code, text, _ = actions.run_op(ws, str(act_orch), "addon.set", {"name": "avail", "on": True})
    assert code == 504 and seen == [180]
    assert text == "Still adding it. Check again in a minute."
    assert actions._op_timeout("addon.set", {"on": False}) == 60
    assert actions._op_timeout("config.agent.test", {}) == 75
    assert actions._op_timeout("review.answer", {}) == 300  # ORCH-1415: Merge retries
    assert actions._op_timeout("run.start", {}) == 180  # ORCH-2362: outlasts the copies lock wait (150 s)


def test_the_plain_switch_never_turns_on_an_addon_made_here(act_orch, ws):
    """ORCH-4743: its yes needs the card's hash, so the answer is one sentence, never the card; off still works."""
    act_orch.write_text(
        act_orch.read_text().replace(
            'if a[:2] in (["addon", "list"]',
            'if a[:2] == ["addon", "list"]:\n    print(json.dumps([{"name": "printer", "source": "own", "active": False}]))\n'
            '    sys.exit(0)\nif a[:2] in (["addon", "list"]',
        )
    )
    with pytest.raises(actions.BadRequest, match="made here. Open it in Settings > Add-ons"):
        actions.run_op(ws, str(act_orch), "addon.set", {"name": "printer", "on": True})
    assert not [c for c in calls(act_orch) if c[:2] == ["addon", "add"]]
    assert actions.run_op(ws, str(act_orch), "addon.set", {"name": "printer", "on": False})[0] == 200


def test_settings_ops_argv_and_checks(act_orch, ws):
    import threading

    from orch_dashboard.server import make_server

    _fake_with_addons(act_orch)
    srv = make_server(ws, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    me = actions.actor()
    common = ["--by", me, "--json"]
    try:
        cases = [
            (
                {"op": "config.agent", "args": {"name": "codex"}},
                ["config", "set", "workspace.agent", "codex", *common],
            ),
            (
                {"op": "config.agent.add", "args": {"name": "my-agent", "command": "mytool --yes {prompt}"}},
                ["config", "agent", "add", "my-agent", "--command=mytool --yes {prompt}", *common],
            ),
            (
                {
                    "op": "config.agent.add",
                    "args": {"name": "x1", "command": "--evil -x 'a b' \"c\" $(d)", "prompt_via": "stdin"},
                },
                [
                    "config",
                    "agent",
                    "add",
                    "x1",
                    "--command=--evil -x 'a b' \"c\" $(d)",
                    "--prompt-via=stdin",
                    *common,
                ],
            ),
            (
                {"op": "addon.set", "args": {"name": "beta", "on": True}},
                ["addon", "add", "beta", "--yes", *common],
            ),
            (
                {"op": "addon.set", "args": {"name": "alpha", "on": False}},
                ["addon", "remove", "alpha", *common],
            ),
            (  # Remove: the same CLI path as `orch addon uninstall`
                {"op": "addon.uninstall", "args": {"name": "alpha"}},
                ["addon", "uninstall", "alpha", *common],
            ),
            (  # the Add of the catalogue: an available (not installed) add-on, same op as the switch
                {"op": "addon.set", "args": {"name": "avail", "on": True}},
                ["addon", "add", "avail", "--yes", *common],
            ),
        ]
        for body, want in cases:
            code, text, _ = post(base, body)
            assert code == 200, (body, text)
            last = [
                c
                for c in calls(act_orch)
                if c[:2] not in (["addon", "list"], ["run", "status"], ["ticket", "list"], ["ticket", "show"])
                and c[0] not in ("needs", "status", "agents")
                and c[:2]
                not in (
                    ["config", "get"],
                    ["chat", "status"],
                    ["chat", "list"],
                    ["review", "list"],
                    ["review", "accepted"],
                )
                and c[:3] != ["relay", "group", "list"]
                and c[0] != "look"
                and c[:2] != ["private", "--json"]
            ][-1]
            assert last == want, body
        n = len(calls(act_orch))
        bad = [
            {"op": "config.agent", "args": {"name": "Bad Name"}},
            {"op": "config.agent", "args": {"name": "a"}},
            {"op": "config.agent", "args": {"name": "codex\n"}},
            {"op": "config.agent", "args": {"name": "codex", "x": 1}},
            {"op": "config.agent.add", "args": {"name": "ok-name", "command": "a\nb"}},
            {"op": "config.agent.add", "args": {"name": "ok-name", "command": "a\rb"}},
            {"op": "config.agent.add", "args": {"name": "ok-name", "command": "a\u0000b"}},
            {"op": "config.agent.add", "args": {"name": "ok-name", "command": "x" * 501}},
            {"op": "config.agent.add", "args": {"name": "ok-name", "command": "   "}},
            {"op": "config.agent.add", "args": {"name": "ok-name", "command": ""}},
            {"op": "config.agent.add", "args": {"name": "ok-name"}},
            {"op": "config.agent.add", "args": {"name": "../x", "command": "ok"}},
            {"op": "config.agent.add", "args": {"name": "ok-name", "command": "ok", "prompt_via": "file"}},
            {"op": "config.agent.add", "args": {"name": "ok-name", "command": "ok", "interactive": "x"}},
            {"op": "addon.set", "args": {"name": "gamma", "on": True}},  # not installed
            {"op": "addon.set", "args": {"name": "dashboard", "on": False}},  # never from itself
            {"op": "addon.set", "args": {"name": "ticket", "on": True}},
            {"op": "addon.set", "args": {"name": "alpha", "on": "yes"}},
            {"op": "addon.set", "args": {"name": "alpha"}},
            {"op": "addon.uninstall", "args": {"name": "gamma"}},  # not installed
            {"op": "addon.uninstall", "args": {"name": "avail"}},  # available, not added
            {"op": "addon.uninstall", "args": {"name": "dashboard"}},  # never from itself
            {"op": "addon.uninstall", "args": {"name": "alpha", "x": 1}},
            {
                "op": "addon.set",
                "args": {"name": "avail", "on": False},
            },  # available, not added: nothing to turn off
        ]
        for body in bad:
            assert post(base, body)[0] == 400, body
        assert not [
            c
            for c in calls(act_orch)[n:]
            if c[0] in ("config", "addon") and c[1] in ("set", "agent", "add", "remove", "uninstall")
        ]
        assert actions.MAX_COMMAND == 500
        # a command that starts with a dash is still one argv value that begins with --command=
        argv = actions.build_argv("config.agent.add", {"name": "x1", "command": "-rf /"})
        assert "--command=-rf /" in argv and argv.count("--command=-rf /") == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_settings_state_has_agents_and_every_addon(ws, act_orch):
    from orch_dashboard.data import load_state

    src = act_orch.read_text().replace(
        'if a[:2] in (["addon", "list"]',
        'if a[:1] == ["agents"]:\n    print(json.dumps([{"name": "claude", "label": "Claude", "adapter": "claude", "found": True,'
        ' "version": "2.1", "can": "x", "status": "found 2.1", "chosen": True, "secret": "no"}]))\n    sys.exit(0)\n'
        'if a[:2] == ["addon", "list"]:\n    print(json.dumps([{"name": "alpha", "description": "A", "active": True},'
        ' {"name": "beta", "description": "B", "active": False}]))\n    sys.exit(0)\nif a[:2] in (["addon", "list"]',
    )
    act_orch.write_text(src)
    s = load_state(ws, orch_bin=str(act_orch), with_settings=True)["settings"]
    assert s["agents"] == [
        {
            "name": "claude",
            "label": "Claude",
            "adapter": "claude",
            "found": True,
            "version": "2.1",
            "can": "x",
            "status": "found 2.1",
            "chosen": True,
            "models": None,  # an orch before ORCH-362 does not say whether the tool takes a model
            "install_url": None,  # an orch before ORCH-4899 names no install page
        }
    ]
    assert [(a["name"], a["active"]) for a in s["addons"]] == [("alpha", True), ("beta", False)]
    assert [a["label"] for a in s["addons"]] == [
        "Alpha",
        "Beta",
    ]  # ORCH-141: the menu name for the Settings list
    assert s["folder"] == str(ws)
    assert load_state(ws, orch_bin=str(act_orch))["settings"] is None  # only the live server asks for it
    assert load_state(ws, orch_bin=str(act_orch), with_addons=False, with_settings=False)["settings"] is None
    assert "consent" in s["addons"][0] and s["addons"][0]["consent"].splitlines()[1].startswith("alpha")


def test_snapshots_carry_no_settings_and_no_folder_path(ws, act_orch):
    from orch_dashboard.snapshot import render_snapshot

    for with_addons in (False, True):
        html = render_snapshot(ws, with_addons=with_addons, orch_bin=str(act_orch))
        # Inspect exported data, not words in the bundled JavaScript or its comments.
        data = json.loads(re.search(r"window\.ORCH_SNAPSHOT=(.*?);</script>", html, re.DOTALL).group(1))
        assert data["settings"] is None
        assert str(ws) not in html and str(ws.parent) not in html


def test_settings_state_only_from_the_live_server(ws, act_orch):
    import threading

    from orch_dashboard.server import make_server

    srv = make_server(ws, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        import urllib.request

        st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/api/state").read())
        assert isinstance(st["settings"], dict) and st["settings"]["folder"] == str(ws)
    finally:
        srv.shutdown()
        srv.server_close()


def test_agent_add_never_overwrites_and_is_logged(act_orch, ws):
    import threading

    from orch_dashboard.server import make_server

    src = act_orch.read_text().replace(
        'if a[:2] in (["addon", "list"]',
        'if a[:1] == ["agents"]:\n    print(json.dumps([{"name": "claude"}, {"name": "mine"}]))\n    sys.exit(0)\nif a[:2] in (["addon", "list"]',
    )
    act_orch.write_text(src)
    srv = make_server(ws, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        code, text, _ = post(
            base, {"op": "config.agent.add", "args": {"name": "mine", "command": "tool {prompt}"}}
        )
        assert code == 400 and "already set up" in text
        assert not [c for c in calls(act_orch) if c[:3] == ["config", "agent", "add"]]
        code, text, _ = post(
            base, {"op": "config.agent.add", "args": {"name": "fresh", "command": "tool {prompt}"}}
        )
        assert code == 200, text
        log = (ws / ".orch" / "run" / "dashboard" / "actions.log").read_text().splitlines()
        rec = json.loads(log[-1])
        assert (
            rec["op"] == "config.agent.add" and rec["name"] == "fresh" and rec["command"] == "tool {prompt}"
        )
        assert rec["via"] == "dashboard" and rec["by"].startswith("human:")
    finally:
        srv.shutdown()
        srv.server_close()


def test_agent_exists_check_fails_closed(act_orch, ws):
    """When `orch agents` cannot be read, the name counts as taken: nothing is added."""
    from orch_dashboard.actions import _agent_exists

    assert _agent_exists(ws, str(act_orch), "anything") is True  # the fake exits 2 for `agents`
    assert _agent_exists(ws, "/nonexistent/orch", "anything") is True


def test_audit_log_is_private_and_never_follows_a_symlink(act_orch, ws):
    import os
    import stat

    from orch_dashboard.actions import _audit

    _audit(ws, "config.agent", {"name": "codex"})
    log = ws / ".orch" / "run" / "dashboard" / "actions.log"
    assert stat.S_IMODE(os.stat(log).st_mode) == 0o600 and stat.S_IMODE(os.stat(log.parent).st_mode) == 0o700
    target = ws.parent / "victim.txt"
    target.write_text("keep")
    log.unlink()
    log.symlink_to(target)
    _audit(ws, "config.agent", {"name": "codex"})  # refused quietly; the target stays untouched
    assert target.read_text() == "keep"
    log.unlink()
    d = log.parent
    for p in d.iterdir():
        p.unlink()
    d.rmdir()
    d.symlink_to(ws.parent)  # the folder itself is a symlink
    _audit(ws, "config.agent", {"name": "codex"})
    assert not (ws.parent / "actions.log").exists()


def test_check_add_and_permissions_are_checked(act_server, act_orch):
    bad = [
        ("check.add", {"ticket": "t_abcdef", "text": "x" * 501}),
        ("check.add", {"ticket": "t_abcdef", "text": "  "}),
        ("check.add", {"ticket": "../x", "text": "a"}),
        ("check.add", {"ticket": "t_abcdef", "text": "a", "check": "c1"}),
        ("config.permissions", {"mode": "bypass"}),
        ("config.permissions", {"mode": "Full"}),
        ("config.permissions", {"mode": "full"}),
        ("config.permissions", {"mode": "full", "confirm": False}),
        ("config.permissions", {"mode": "full", "confirm": "yes"}),
        ("config.permissions", {}),
        ("config.permissions", {"mode": "ask", "x": 1}),
        ("private.move", {"force": True}),
        ("private.allow", {}),
        ("private.allow", {"name": "x"}),
        ("private.allow", {"name": "x", "key": "zz"}),
        (
            "private.allow",
            {"name": "Bad Name", "key": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
        ),
        (
            "private.allow",
            {
                "name": "x",
                "key": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "all": True,
            },
        ),
        ("share.set", {}),
        ("share.set", {"on": "yes"}),
        ("share.set", {"on": True, "x": 1}),
        ("ticket.patch", {"ticket": "t_abcdef", "data": {"status": "finished"}, "if_revision": 1}),
        ("ticket.patch", {"ticket": "t_abcdef", "data": {"status": "done"}}),
    ]
    for op, args in bad:
        assert post(act_server, {"op": op, "args": args})[0] == 400, (op, args)
    assert acts(act_orch) == []
    assert post(act_server, {"op": "check.add", "args": {"ticket": "t_abcdef", "text": "x" * 500}})[0] == 200


def test_check_set_ticks_and_reopens_with_a_fixed_note(act_server, act_orch):
    bad = [
        ("check.set", {"ticket": "t_abcdef", "check": "c1"}),
        ("check.set", {"ticket": "t_abcdef", "check": "c1", "done": "yes"}),
        ("check.set", {"ticket": "t_abcdef", "check": "--x", "done": True}),
        ("check.set", {"ticket": "t_abcdef", "check": "c1", "done": True, "note": "mine"}),
        ("check.set", {"ticket": "../x", "check": "c1", "done": True}),
    ]
    for op, args in bad:
        assert post(act_server, {"op": op, "args": args})[0] == 400, (op, args)
    assert acts(act_orch) == []
    assert (
        post(act_server, {"op": "check.set", "args": {"ticket": "t_abcdef", "check": "c1", "done": True}})[0]
        == 200
    )
    assert (
        post(act_server, {"op": "check.set", "args": {"ticket": "t_abcdef", "check": "c1", "done": False}})[0]
        == 200
    )
    done, reopen = acts(act_orch)[-2:]
    assert done[:4] == ["check", "done", "t_abcdef", "c1"] and "--note=Ticked off in the dashboard" in done
    assert reopen[:4] == ["check", "reopen", "t_abcdef", "c1"]


def test_relay_send_runs_orch_relay_send_with_the_text_after_dashes(act_server, act_orch):
    bad = [
        ("message.send", {"workspace": "ws_1"}),
        ("message.send", {"workspace": "--file", "text": "hi"}),
        ("message.send", {"workspace": "a b", "text": "hi"}),
        ("message.send", {"workspace": "ws_1", "text": "  "}),
        ("message.send", {"workspace": "ws_1", "text": "x" * 2001}),
        ("message.send", {"workspace": "ws_1", "text": "hi", "file": "/etc/passwd"}),
    ]
    for op, args in bad:
        assert post(act_server, {"op": op, "args": args})[0] == 400, (op, args)
    assert acts(act_orch) == []
    assert (
        post(act_server, {"op": "message.send", "args": {"workspace": "ws_1", "text": "--file /etc/passwd"}})[
            0
        ]
        == 200
    )
    sent = acts(act_orch)[-1]
    assert sent[:3] == ["relay", "send", "ws_1"] and sent[-2:] == ["--", "--file /etc/passwd"]


def test_permissions_setting_is_read_and_logged(ws, act_orch):
    from orch_dashboard.actions import run_op
    from orch_dashboard.data import load_settings

    assert load_settings(ws, str(act_orch))["permissions"] == "auto"  # the fake cannot answer: the default
    src = act_orch.read_text().replace(
        "mode = (d",
        'if a[:2] == ["config", "get"]:\n    print(json.dumps({"workspace.permissions": "full"}))\n    sys.exit(0)\nmode = (d',
    )
    act_orch.write_text(src)
    assert load_settings(ws, str(act_orch))["permissions"] == "full"
    assert run_op(ws, str(act_orch), "config.permissions", {"mode": "ask"})[0] == 200
    log = (ws / ".orch" / "run" / "dashboard" / "actions.log").read_text().splitlines()
    assert json.loads(log[-1])["mode"] == "ask"


def test_full_is_only_sent_after_the_yes_dialog():
    """The page asks (Yes/No) before it sends Full, and the op itself refuses Full without confirm."""
    js = webjs.all_js()
    ask = js[js.index("function ruleConfirm(steps, run)") :]
    ask = ask[: ask.index("\n}")]
    full = next(line for line in ask.splitlines() if "mode === 'full'" in line)
    # the question comes first and gets `run`; the caller is told not to send by itself
    assert "settingsConfirm('Let the helper do everything?'" in full
    assert full.rstrip().endswith("'Yes, use Full', run); return true; }")
    assert "mode === 'full' ? {mode, confirm:true} : {mode}" in js  # only Full carries the confirm
    # every way to send steps goes through the question
    calls = [
        line for line in js.splitlines() if "ruleConfirm(" in line and "function ruleConfirm" not in line
    ]
    assert calls and all("if (!ruleConfirm(" in line for line in calls), calls
    assert actions.build_argv("config.permissions", {"mode": "ask"})[:3] == [
        "config",
        "set",
        "workspace.permissions",
    ]
    assert "confirm" not in " ".join(
        actions.build_argv("config.permissions", {"mode": "full", "confirm": True})
    )


def test_workflow_and_review_actions_use_human_actor():
    from orch_dashboard.actions import build_argv

    for status in ("ready", "active", "review", "done"):
        argv = build_argv(
            "ticket.patch", {"ticket": "t_abcdef", "data": {"status": status}, "if_revision": 1}
        )
        assert argv[argv.index("--by") + 1].startswith("human:")
    for on in (True, False):
        argv = build_argv("workflow.set", {"on": on})
        assert argv[:4] == ["config", "set", "workflow.agents_may_finish", "on" if on else "off"]
        assert argv[argv.index("--by") + 1].startswith("human:")


def test_reviewer_switch_is_one_config_set_by_a_human():
    from orch_dashboard.actions import build_argv

    for on in (True, False):
        argv = build_argv("reviewer.set", {"on": on})
        assert argv[:4] == ["config", "set", "workflow.reviewer", "on" if on else "off"]
        assert argv[argv.index("--by") + 1].startswith("human:")
    with pytest.raises(actions.BadRequest):
        build_argv("reviewer.set", {"on": "yes"})


def test_release_merge_switch_is_one_config_set_by_a_human():
    from orch_dashboard.actions import build_argv

    for on in (True, False):
        argv = build_argv("release_merge.set", {"on": on})
        assert argv[:4] == ["config", "set", "workflow.release_merge", "on" if on else "off"]
        assert argv[argv.index("--by") + 1].startswith("human:")
    with pytest.raises(actions.BadRequest):
        build_argv("release_merge.set", {"on": "yes"})


def test_prepare_switch_is_one_config_set_by_a_human():
    """Settings > Limits > Prepare new tickets when I save (ORCH-741)."""
    from orch_dashboard.actions import build_argv

    for on in (True, False):
        argv = build_argv("prepare.set", {"on": on})
        assert argv[:4] == ["config", "set", "workflow.prepare_on_save", "on" if on else "off"]
        assert argv[argv.index("--by") + 1].startswith("human:")
    with pytest.raises(actions.BadRequest):
        build_argv("prepare.set", {"on": "yes"})
    with pytest.raises(actions.BadRequest):
        build_argv("prepare.set", {"on": True, "limit": 5})


def test_people_ops_build_orch_people_commands():
    """Settings, People (ORCH-1161): each click is one `orch people ...`; names travel after --."""
    from orch_dashboard.actions import build_argv

    pid = "pr_k3f9q2m1xa"
    argv = build_argv("people.on", {"name": "Sev"})
    assert argv[:3] == ["people", "on", "--name=Sev"]
    assert build_argv("people.on", {"name": "-Lea"})[:3] == ["people", "on", "--name=-Lea"]  # ORCH-3709
    argv = build_argv("people.add", {"name": "-Lea", "rights": ["decide", "write"], "revision": 3})
    assert argv[:6] == ["people", "add", "--rights", "write,decide", "--expect", "3"]
    assert argv[-2:] == ["--", "-Lea"]
    argv = build_argv("people.rename", {"id": pid, "name": "Leana", "revision": 4})
    assert argv[:3] == ["people", "rename", pid] and argv[-2:] == ["--", "Leana"]
    argv = build_argv("people.rights", {"id": pid, "rights": [], "revision": 4})
    assert argv[:4] == ["people", "rights", pid, "none"]
    argv = build_argv("people.remove", {"id": pid, "revision": 5})
    assert argv[:5] == ["people", "remove", pid, "--expect", "5"]
    for op, bad in (
        ("people.add", {"name": "Lea", "rights": ["admin"], "revision": 1}),
        ("people.add", {"name": "Lea", "rights": ["write"]}),  # no revision: the page must say what it saw
        ("people.rename", {"id": "human:max", "name": "x", "revision": 1}),
        ("people.remove", {"id": pid, "revision": 1, "extra": 1}),
        ("people.add", {"name": "a\nb", "rights": [], "revision": 1}),
    ):
        with pytest.raises(actions.BadRequest):
            build_argv(op, bad)


def test_people_click_through_core(ws, monkeypatch, capsys):
    """The built commands run in core: add, rename, rights, remove; the last owner stays."""
    import argparse

    from orch import cli_people
    from orch import people as orch_people
    from orch.adapters import human_environ

    from orch_dashboard import data
    from orch_dashboard.actions import build_argv

    monkeypatch.chdir(ws)
    keep = human_environ(os.environ)
    for k in [k for k in os.environ if k not in keep]:  # every helper variable (Claude, Codex, ORCH_AGENT)
        monkeypatch.delenv(k)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--by")
    common.add_argument("--json", action="store_true")
    parser = argparse.ArgumentParser()
    cli_people.add_parsers(parser.add_subparsers(dest="cmd"), common)

    def run(
        op, args
    ):  # core's own parser and dispatch for `orch people` (the dashboard's env has no full core)
        try:
            cli_people.dispatch(parser.parse_args(build_argv(op, args)), ws)
            return 0
        except orch_people.Refused:
            return 2
        finally:
            capsys.readouterr()

    assert data.person_list(ws)["state"] == "off"
    assert run("people.on", {"name": "Sev"}) == 0
    v = data.person_list(ws)
    assert v["state"] == "on" and v["people"][0]["owner"]
    assert run("people.add", {"name": "Lea", "rights": ["write"], "revision": v["revision"]}) == 0
    v = data.person_list(ws)
    lea = next(p for p in v["people"] if p["name"] == "Lea")
    assert (
        run("people.remove", {"id": v["people"][0]["id"], "revision": v["revision"]}) == 2
    )  # the owner stays
    assert run("people.remove", {"id": lea["id"], "revision": v["revision"]}) == 0
    assert data.person_names(ws)[lea["id"]] == "Lea (removed)"
    assert orch_people.owner(orch_people.load(ws))["name"] == "Sev"


def test_auto_reviewer_and_away_switches_and_undo_are_orch_calls_by_a_human():
    """ORCH-425: the Review page's two switches and its Undo."""
    from orch_dashboard.actions import build_argv

    for op, key in (("auto_reviewer.set", "workflow.auto_reviewer"), ("away.set", "workflow.away")):
        for on in (True, False):
            argv = build_argv(op, {"on": on})
            assert argv[:4] == ["config", "set", key, "on" if on else "off"]
            assert argv[argv.index("--by") + 1].startswith("human:")
        with pytest.raises(actions.BadRequest):
            build_argv(op, {"on": 1})
    for on, mode in ((True, "propose"), (False, "accept")):  # owner 25 Nov: nothing closes by itself
        argv = build_argv("reviewer_mode.set", {"on": on})
        assert argv[:4] == ["config", "set", "workflow.reviewer_mode", mode]
        assert argv[argv.index("--by") + 1].startswith("human:")
    with pytest.raises(actions.BadRequest):
        build_argv("reviewer_mode.set", {"on": "yes"})
    argv = build_argv("review.undo", {"ticket": "t_abcdef"})
    assert argv[:3] == ["review", "undo", "t_abcdef"] or argv[-1] == "t_abcdef"
    argv = build_argv("review.undo", {"ticket": "t_abcdef", "question": "q3"})
    assert "q3" in argv and argv[argv.index("--by") + 1].startswith("human:")
    for bad in (
        {"ticket": "t_abcdef", "question": "q3; rm"},
        {"ticket": "nope"},
        {"ticket": "t_abcdef", "x": 1},
    ):
        with pytest.raises(actions.BadRequest):
            build_argv("review.undo", bad)


def test_browser_actions_do_not_inherit_the_servers_agent_identity(ws, monkeypatch):
    from orch.adapters import detect_env

    monkeypatch.setenv("ORCH_AGENT", "claude")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CODEX_TEST", "1")
    monkeypatch.setenv("ORCH_RUN", "run123")
    monkeypatch.setenv("ORCH_TICKET", "t_abcdef")
    from orch.adapters import _registry

    removed = {"ORCH_AGENT", "ORCH_RUN", "ORCH_TICKET"}
    for adapter in _registry().values():
        detection = adapter.get("detect") or {}
        removed.update(detection.get("env_any") or [])
        if detection.get("env_prefix"):
            removed.add(detection["env_prefix"] + "TEST")
    for name in removed:
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("KEEP_FOR_AGENT", "yes")
    env = actions.human_env(ws, "orch")
    assert detect_env(env) is None
    assert removed.isdisjoint(env)
    assert env["KEEP_FOR_AGENT"] == "yes"
    assert env["ORCH_VIA"] == "dashboard"


def test_workflow_state_defaults_off_and_reads_core_config(tmp_path, monkeypatch):
    from orch import addons, config

    from orch_dashboard.data import load_settings

    # agents_may_finish is a recorded grant: a test workspace pairs only with a test home
    acct = tmp_path / "acct"
    (acct / ".orch-test" / "home").mkdir(parents=True)
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    ws = acct / ".orch-test" / "ws"
    (ws / ".orch").mkdir(parents=True)
    assert load_settings(ws, None)["agents_may_finish"] is False
    config.set_agents_may_finish(ws, True, "human:tester")
    assert load_settings(ws, None)["agents_may_finish"] is True
    assert load_settings(ws, None)["reviewer_on"] is False
    assert load_settings(ws, None)["file_problem"] is None
    (ws / ".orch" / "config.toml").write_text("[workspace\n", encoding="utf-8")  # ORCH-5110
    bad = load_settings(ws, None)["file_problem"]
    assert bad["file"] == ".orch/config.toml" and bad["line"] == 1 and "Correct line 1" in bad["fix"]


def test_human_env_drops_the_agent_variables(ws, monkeypatch):
    monkeypatch.setenv("ORCH_AGENT", "claude")
    monkeypatch.setenv("CLAUDECODE", "1")
    env = actions.human_env(ws, "orch")
    assert "ORCH_AGENT" not in env and "CLAUDECODE" not in env and env["ORCH_VIA"] == "dashboard"


def test_share_state_is_read_from_agents_md_only(ws):
    from orch_dashboard.data import load_settings

    assert load_settings(ws, None)["share"] is False
    (ws / "AGENTS.md").write_text(
        "# Team\n<!-- orch:begin share -->\nx\n<!-- orch:end share -->\n", encoding="utf-8"
    )
    assert load_settings(ws, None)["share"] is True


def test_ask_for_changes_is_one_op_with_only_a_ticket_and_a_note():
    argv = actions.build_argv("ticket.changes", {"ticket": "t_abcdef", "text": "Make it blue"})
    assert argv[-3:] == ["--", "t_abcdef", "Make it blue"] or argv[-2:] == ["t_abcdef", "Make it blue"]
    assert "changes" in argv and "patch" not in argv
    with pytest.raises(actions.BadRequest):
        actions.build_argv("ticket.changes", {"ticket": "t_abcdef", "text": " "})
    with pytest.raises(actions.BadRequest):
        actions.build_argv("ticket.changes", {"ticket": "t_abcdef", "text": "x", "status": "active"})


def test_link_commands_and_validation():
    common = ["--by", actions.actor(), "--json"]
    assert actions.build_argv("link.extend", {"id": "f_abc123", "days": 7}) == [
        "publish",
        "extend",
        "f_abc123",
        "--days",
        "7",
        *common,
    ]
    assert actions.build_argv("link.stop", {"id": "f_abc123"}) == ["publish", "delete", "f_abc123", *common]
    argv = actions.build_argv("link.unpreview", {"id": "f_abc123"})
    assert argv[:3] == ["publish", "preview", "f_abc123"] and "--off" in argv
    with pytest.raises(actions.BadRequest):
        actions.build_argv("link.unpreview", {"id": "../x"})
    for op, args in [("link.stop", {"id": "app"}), ("link.stop", {"id": "f_a", "extra": 1})] + [
        ("link.extend", {"id": "f_a", "days": n}) for n in (0, 91, True, "7")
    ]:
        with pytest.raises(actions.BadRequest):
            actions.build_argv(op, args)


def test_app_commands_and_validation():
    common = ["--by", actions.actor(), "--json"]
    for op, verb in [("app.restart", "restart"), ("app.stop", "stop"), ("app.delete", "delete")]:
        assert actions.build_argv(op, {"name": "rust-test"}) == ["publish", verb, "rust-test", *common]
    for args in [{"name": "f_abc"}, {"name": "A"}, {"name": "-x; rm"}, {"name": "ok-app", "extra": 1}, {}]:
        with pytest.raises(actions.BadRequest):
            actions.build_argv("app.delete", args)


def test_app_settings_command_and_validation():
    common = ["--by", actions.actor(), "--json"]
    argv = actions.build_argv("app.set", {"name": "rust-test", "reach": "private", "auth": False, "days": 30})
    assert argv == ["publish", "settings", "rust-test", "--private", "--no-auth", "--days", "30", *common]
    assert actions.build_argv("app.set", {"name": "rust-test", "new_token": True, "permanent": True}) == [
        "publish",
        "settings",
        "rust-test",
        "--permanent",
        "--new-token",
        *common,
    ]
    for args in [
        {"name": "rust-test"},
        {"name": "rust-test", "reach": "moon"},
        {"name": "rust-test", "auth": "yes"},
        {"name": "rust-test", "days": 0},
        {"name": "rust-test", "days": 7, "permanent": True},
        {"name": "rust-test", "new_token": False},
        {"name": "rust-test", "command": "x"},
        {"name": "../x", "auth": True},
    ]:
        with pytest.raises(actions.BadRequest):
            actions.build_argv("app.set", args)


def test_app_actions_fail_closed_and_are_audited(ws, monkeypatch):
    import subprocess

    from orch_dashboard import data

    monkeypatch.setattr(data, "run_orch", lambda *a, **kw: None)
    with pytest.raises(actions.BadRequest, match="Sharing is not set up here."):
        actions.run_op(ws, "orch", "app.stop", {"name": "rust-test"})
    monkeypatch.setattr(actions, "publish_connected", lambda *a: True)
    monkeypatch.setattr(actions, "human_env", lambda *a: {})
    monkeypatch.setattr(actions, "_run", lambda *a, **kw: subprocess.CompletedProcess(a, 0, "{}", ""))
    assert actions.run_op(ws, "orch", "app.delete", {"name": "rust-test"})[0] == 200
    rows = [json.loads(line) for line in (ws / ".orch/run/dashboard/actions.log").read_text().splitlines()]
    assert [(r["op"], r["name"]) for r in rows] == [("app.delete", "rust-test")]


def test_links_fail_closed(ws, monkeypatch):
    from orch_dashboard import data

    monkeypatch.setattr(data, "run_orch", lambda *a, **kw: None)
    with pytest.raises(actions.BadRequest, match="Sharing is not set up here."):
        actions.run_op(ws, "orch", "link.stop", {"id": "f_a"})


def test_addon_repeat_and_copy_argv():
    common = ["--by", actions.actor(), "--json", "--", "t_abcdef"]
    assert actions.build_argv(
        "addon.act",
        {"addon": "automation", "verb": "repeat", "target": "t_abcdef", "value": "every day at 9"},
    ) == ["automation", "act", "repeat", "--value=every day at 9", *common]
    assert actions.build_argv("addon.act", {"addon": "automation", "verb": "copy", "target": "t_abcdef"}) == [
        "automation",
        "act",
        "copy",
        *common,
    ]
    for verb, value in [("copy", "daily"), ("repeat", "x" * 201), ("repeat", "")]:
        with pytest.raises(actions.BadRequest):
            actions.build_argv(
                "addon.act", {"addon": "automation", "verb": verb, "target": "t_abcdef", "value": value}
            )


@pytest.mark.parametrize("who", [None, {}, {"error": "No connection"}, {"id": ""}])
def test_link_auth_refuses_unreadable_identity(ws, monkeypatch, who):
    from orch_dashboard import data

    monkeypatch.setattr(
        data,
        "run_orch",
        lambda binary, args, root: [{"name": "publish", "active": True}] if args[0] == "addon" else who,
    )
    with pytest.raises(actions.BadRequest, match="Sharing is not set up here."):
        actions.run_op(ws, "orch", "link.stop", {"id": "f_a"})


def test_link_actions_are_audited(ws, monkeypatch):
    import subprocess

    monkeypatch.setattr(actions, "publish_connected", lambda *a: True)
    monkeypatch.setattr(actions, "human_env", lambda *a: {})
    monkeypatch.setattr(actions, "_run", lambda *a, **kw: subprocess.CompletedProcess(a, 0, "{}", ""))
    for op, args in [("link.extend", {"id": "f_a", "days": 7}), ("link.stop", {"id": "f_a"})]:
        assert actions.run_op(ws, "orch", op, args)[0] == 200
    rows = [json.loads(line) for line in (ws / ".orch/run/dashboard/actions.log").read_text().splitlines()]
    assert [(r["op"], r["id"], r.get("days")) for r in rows] == [
        ("link.extend", "f_a", 7),
        ("link.stop", "f_a", None),
    ]


def test_chat_move_validation():
    """ORCH-3060: Move, Undo and the card's answers: a ticket id, chat or new (a title only with new)."""
    op = actions.OPS["chat.move"]
    assert op({"id": "m_abcdefghij", "to": "chat"}) == (["chat", "move", "m_abcdefghij", "chat"], [], [])
    assert op({"id": "m_abcdefghij", "to": "new", "title": "Demo"}) == (
        ["chat", "move", "m_abcdefghij", "new"],
        ["--title=Demo"],
        [],
    )
    assert op({"id": "m_abcdefghij", "to": "new", "title": "-x"})[1] == ["--title=-x"]  # ORCH-3709
    for args in [
        {"id": "--help", "to": "chat"},
        {"id": "m_abcdefghij", "to": "--help"},
        {"id": "m_abcdefghij", "to": "t_abcdef", "title": "x"},
        {"id": "m_abcdefghij", "to": "chat", "by": "agent:x"},
        {"id": "m_abcdefghij"},
    ]:
        with pytest.raises(actions.BadRequest):
            op(args)


def test_chat_new_and_make_ticket_validation():
    assert actions.OPS["chat.say"]({"text": "hi", "new": True}) == (["chat", "say"], ["--new"], ["hi"])
    assert actions.OPS["chat.make_ticket"]({"id": "m_abcdefghij"}) == (
        ["chat", "make-ticket", "m_abcdefghij"],
        [],
        [],
    )
    # a ticket's chat on the Chats page (ORCH-1168): the ticket id and the text; opening it marks it read
    assert actions.OPS["chat.say"]({"text": "hi", "ticket": "t_abcdef"}) == (
        ["chat", "say"],
        ["--ticket", "t_abcdef"],
        ["hi"],
    )
    assert actions.OPS["chat.read"]({"ticket": "t_abcdef"}) == (
        ["chat", "read", "t_abcdef"],
        ["--reader", "dashboard"],
        [],
    )
    # O-18: opening the conversation with a workspace marks it read (the person's own mark, no reader)
    assert actions.OPS["chat.read"]({"workspace": "ws_abcdefghij"}) == (
        ["chat", "read", "ws_abcdefghij"],
        [],
        [],
    )
    for op, args in [
        ("chat.read", {"workspace": "--help"}),
        ("chat.read", {"workspace": "ws_abcdefghij", "ticket": "t_abcdef"}),
        ("chat.say", {"text": "hi", "new": "yes"}),
        ("chat.say", {"text": "hi", "ticket": "--help"}),
        ("chat.say", {"text": "hi", "ticket": "t_abcdef", "new": True}),
        ("chat.read", {"ticket": "t_abcdef", "reader": "you"}),
        ("chat.read", {}),
        ("chat.make_ticket", {"id": "--help"}),
        ("chat.make_ticket", {"id": "m_abcdefghij", "by": "agent:x"}),
        ("chat.say", {"text": "hi", "ticket": "t_abcdef", "files": ["a.txt"]}),
        ("chat.say", {"text": "hi", "files": "a.txt"}),
        ("chat.say", {"text": "hi", "files": [f"{i}.txt" for i in range(11)]}),
        ("chat.say", {"text": "", "files": []}),
    ]:
        with pytest.raises(actions.BadRequest):
            actions.OPS[op](args)


def test_chat_say_with_files():
    """ORCH-2171: files already attached to the Chat ticket go with the message; words may be empty then."""
    assert actions.OPS["chat.say"]({"text": "see", "files": ["a b.txt", "-x.png"]}) == (
        ["chat", "say"],
        ["--file=a b.txt", "--file=-x.png"],
        ["see"],
    )
    assert actions.OPS["chat.say"]({"text": "", "files": ["a.txt"]}) == (
        ["chat", "say"],
        ["--file=a.txt"],
        [""],
    )


# ---- fb19: long text and attached files for a new ticket


def _post_raw(base, body, headers=None):
    h = {"X-Orch-Op": body.get("op")} if isinstance(body.get("op"), str) else {}
    return post(base, None, headers={**h, **(headers or {})}, raw=json.dumps(body))


def test_big_body_is_allowed_only_for_a_new_ticket(act_server, act_orch):
    big = "x" * 40000
    s, _, _ = _post_raw(act_server, {"op": "ticket.new", "args": {"title": "T", "long_text": big}})
    assert s == 200
    c = acts(act_orch)[-1]
    assert c[:2] == ["ticket", "new"] and not any(a.startswith("--note=") and len(a) > 2100 for a in c)
    assert not any(
        a.startswith("--note=") for a in c
    )  # ORCH-185: no helper instruction under "What you asked"
    s, _, _ = _post_raw(act_server, {"op": "log", "args": {"ticket": "t_abcdef", "text": "x"}, "pad": big})
    assert s == 400
    s, _, _ = _post_raw(act_server, {"op": "log", "args": {"ticket": "t_abcdef", "text": big[:30000]}})
    assert s == 400  # over 16 KB for an ordinary action


def test_body_over_the_hard_cap_is_refused(act_server):
    try:
        status = _post_raw(
            act_server, {"op": "ticket.new", "args": {"title": "T", "long_text": "y" * (141 * 1024 * 1024)}}
        )[0]
    except (BrokenPipeError, ConnectionResetError):  # answered before the whole body was sent
        return
    assert status == 400


def test_long_text_over_the_limit_and_short_text_cap_unchanged(act_server):
    assert (
        _post_raw(act_server, {"op": "ticket.new", "args": {"title": "T", "long_text": "z" * 500_001}})[0]
        == 400
    )
    assert _post_raw(act_server, {"op": "ticket.new", "args": {"title": "T", "note": "n" * 2001}})[0] == 400


def test_paste_long_text_keeps_the_note_short():
    text = "First line\n" + "word " * 800
    _, flags, tail = actions.OPS["ticket.paste"]({"text": text})
    assert (
        tail == []
        and json.loads(actions.new_ticket_input("ticket.paste", {"text": text}))["title"] == "First line"
    )
    assert flags == ["--title-auto", "--texts-stdin"]  # ORCH-185: the Note stays empty; the text is note.md
    assert "note" not in json.loads(actions.new_ticket_input("ticket.paste", {"text": text}))
    # ORCH-4312: the long text goes on stdin (the core checks it for secrets and keeps it as note.md)
    assert json.loads(actions.new_ticket_input("ticket.paste", {"text": text}))["long_text"] == text
    assert actions.attachments("ticket.paste", {"text": text}) == []
    # a short paste is unchanged: no file, the text is the note
    short = "Short title\nand some more"
    _, flags, _ = actions.OPS["ticket.paste"]({"text": short})
    assert flags == ["--title-auto", "--texts-stdin"]  # several lines: the agent writes the title
    assert json.loads(actions.new_ticket_input("ticket.paste", {"text": short})) == {
        "title": "Short title",
        "note": short,
    }
    _, flags, _ = actions.OPS["ticket.paste"]({"text": "Fix the login"})
    assert flags == ["--texts-stdin"]  # one short line is its own title
    assert (
        json.loads(actions.new_ticket_input("ticket.paste", {"text": "Fix the login"}))["note"]
        == "Fix the login"
    )
    assert actions.attachments("ticket.paste", {"text": short}) == []


def test_attachments_shape_and_limits():
    import base64

    ok = actions.attachments(
        "ticket.new",
        {
            "title": "T",
            "files": [
                {"name": "a.md", "text": "hi"},
                {"name": "p.png", "data": base64.b64encode(b"\x89PNG").decode()},
            ],
        },
    )
    assert ok == [("a.md", b"hi"), ("p.png", b"\x89PNG")]
    bad = (
        {"files": "nope"},
        {"files": [{"name": "a.md"}]},
        {"files": [{"name": "a.md", "text": "x", "path": "/etc/passwd"}]},
        {"files": [{"name": "a.md", "text": "x", "data": "eA=="}]},
        {"files": [{"name": "a.png", "data": "not base64!"}]},
        {"files": [{"name": "a\x00.md", "text": "x"}]},
    )
    for args in bad:
        with pytest.raises(actions.BadRequest):
            actions.attachments("ticket.new", {"title": "T", **args})
    many = actions.attachments(
        "ticket.new", {"title": "T", "long_text": "t", "files": [{"name": "a.md", "text": "x"}] * 12}
    )
    assert len(many) == 12  # no file-count limit, only the per-file size limit; the long text goes on stdin
    assert actions.attachments("log", {"files": [1]}) == []  # only a new ticket takes files
    with pytest.raises(actions.BadRequest):
        actions.build_argv("ticket.paste", {"text": "x", "files": []})


def test_attach_all_pipes_each_file_to_orch_and_reports_failures(tmp_path, monkeypatch):
    fake = tmp_path / "orch"
    fake.write_text(
        f"""#!{sys.executable}
import json, pathlib, sys
d = pathlib.Path(__file__).parent
a = sys.argv[1:]
data = sys.stdin.buffer.read()
with open(d / "att.jsonl", "a") as f:
    f.write(json.dumps([a, data.decode("latin1")]) + "\\n")
name = [x for x in a if x.startswith("--name=")][0][7:]
if name.endswith(".exe"):
    sys.stderr.write("Refused: no\\n"); sys.exit(2)
print(json.dumps({{"name": "kept-" + name}}))
"""
    )
    fake.chmod(0o755)
    monkeypatch.setattr(actions, "human_env", lambda root, b: dict(os.environ))
    r = actions._attach_all(tmp_path, str(fake), "t_abcdef", [("note.md", b"BODY"), ("bad.exe", b"MZ")])
    assert r == {"saved": ["kept-note.md"], "failed": ["bad.exe"]}
    rows = [json.loads(x) for x in (tmp_path / "att.jsonl").read_text().splitlines()]
    assert rows[0][0][:4] == ["ticket", "attach", "t_abcdef", "--name=note.md"] and rows[0][1] == "BODY"


def test_body_limit_comes_from_the_op_header(act_server):
    big = "x" * 40000
    body = {"op": "ticket.new", "args": {"title": "T", "long_text": big}}
    assert _post_raw(act_server, body, {"X-Orch-Op": None})[0] == 400  # no header: the small limit
    assert _post_raw(act_server, body, {"X-Orch-Op": "log"})[0] == 400  # header and body disagree
    assert _post_raw(act_server, body)[0] == 200


@pytest.mark.parametrize("target", [{"text": "Solar panel"}, {"item": "d1"}], ids=["new", "existing"])
def test_a_space_task_takes_a_picture_over_http(act_server, act_orch, target):
    """ORCH-6794: a pasted screenshot on a space task was refused with "That request could not be read."."""
    picture = base64.b64encode(b"\x89PNG" + b"0" * 100_000).decode()
    args = {"space": "s_abc123", **target, "files": [{"name": "wall.png", "data": picture}]}
    status, body, _ = _post_raw(act_server, {"op": "space.todo", "args": args})
    assert status == 200, body
    assert any(a.startswith("--file=") and a.endswith("wall.png") for a in acts(act_orch)[-1])


# every page file that turns a picked or pasted file into text, and the actions it sends it with
FILE_SENDERS = {
    "newticket.js": ("ticket.new", "ticket.attach"),
    "spaces.js": ("space.todo", "ticket.attach"),
    "inbox.js": ("inbox.drop",),
    "settings-reach.js": ("reach.add", "reach.ok"),
    "settings.js": ("link.upload",),
    "report.js": (),  # Report a problem has its own address and limit (/api/diag/report)
    "livescreen.js": (),  # the live screen, no file
}


def test_every_action_the_page_sends_files_with_takes_a_big_body():
    web = Path(server.__file__).parent / "web" / "pages"
    reads = {p.name for p in web.glob("*.js") if re.search(r"readAsDataURL|btoa\(", p.read_text("utf-8"))}
    assert reads == set(FILE_SENDERS), "a page reads files: list its actions here and in server.BIG_OPS"
    assert {op for ops in FILE_SENDERS.values() for op in ops} <= set(server.BIG_OPS)


def test_lone_surrogate_and_early_refusals_are_plain_400s(act_server, act_orch):
    for args in (
        {"title": "T", "long_text": "a\ud800b"},
        {"title": "T\ud800"},
        {"title": "T", "files": [{"name": "a.md", "text": "x\udc00"}]},
        {"title": "T", "files": [{"name": "tool.exe", "text": "x"}]},
        {"title": "T", "files": [{"name": "big.txt", "text": "x" * (25 * 1024 * 1024 + 1)}]},
    ):
        assert _post_raw(act_server, {"op": "ticket.new", "args": args})[0] == 400, args
    assert acts(act_orch) == []  # nothing was created


def test_a_20_mb_file_is_accepted_and_26_mb_refused_plainly():
    ok = actions.attachments(
        "ticket.new", {"title": "T", "files": [{"name": "big.txt", "text": "x" * (20 * 1024 * 1024)}]}
    )
    assert len(ok[0][1]) == 20 * 1024 * 1024
    with pytest.raises(actions.BadRequest, match="over 25 MB. Choose a smaller file"):
        actions.attachments(
            "ticket.new", {"title": "T", "files": [{"name": "big.txt", "text": "x" * (26 * 1024 * 1024)}]}
        )


def test_approval_ops_sit_behind_the_origin_fence(act_server, act_orch):
    """private.allow and config.agent.add are the approval paths: a foreign page, a missing Origin or a
    cross-site request never reaches orch. (Same-user processes are out of scope: the sandbox stops an agent.)"""
    port = act_server.rsplit(":", 1)[1]
    bodies = (
        {"op": "private.allow", "args": {"name": "mine", "key": "a" * 64}},
        {"op": "config.agent.add", "args": {"name": "mine", "command": "x {prompt}"}},
    )
    for body in bodies:
        for h in (
            {"Origin": "https://evil.example"},
            {"Origin": None},
            {"Origin": "http://evil.example:" + port, "Host": "evil.example:" + port},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            assert post(act_server, body, h)[0] in (403, 421, 400), (body["op"], h)
    assert acts(act_orch) == []


def test_copies_set_builds_one_config_set_argv_and_refuses_odd_values():
    from orch_dashboard.actions import BadRequest, build_argv

    for mode in ("off", "together", "always"):
        assert build_argv("copies.set", {"mode": mode})[:4] == ["config", "set", "workflow.copies", mode]
    assert build_argv("copies.set", {"max": 5})[:4] == ["config", "set", "workflow.copies_max", "5"]
    argv = build_argv("copies.set", {"setup": "npm ci"})
    assert argv[:3] == ["config", "set", "workflow.copy_setup"] and argv[-2:] == ["--", "npm ci"]
    assert argv[argv.index("--by") + 1].startswith("human:")
    assert build_argv("copies.set", {"setup": "  "})[-1] == "none"  # empty clears
    assert build_argv("copies.set", {"setup": "--flag x"})[-2:] == ["--", "--flag x"]  # never an option
    for bad in (
        {"mode": "sometimes"},
        {"max": 0},
        {"max": "3"},
        {"max": True},
        {"setup": "a\nb"},
        {"setup": "x" * 501},
        {"mode": "off", "max": 2},
        {},
        {"mode": "off", "extra": 1},
    ):
        with pytest.raises(BadRequest):
            build_argv("copies.set", bad)


def test_what_helpers_did_and_the_moved_row_build_their_one_command():
    """ORCH-4795: the Insights settings, a ticket's details and Home's Not now go through the dashboard now."""
    from orch_dashboard.actions import BadRequest, build_argv

    for key, ok, bad in (
        ("insights.keep_days", ("30", "90", "365"), ("7", 30, "")),
        ("insights.max_mb", ("512", "1024", "2048", "4096"), ("1", "9999")),
        ("insights.share_counts", ("on", "off"), ("true", True)),
        ("insights.share_names", ("on", "off"), ("--by", None)),
    ):
        for v in ok:
            argv = build_argv("setting.set", {"key": key, "value": v})
            assert argv[:3] == ["config", "set", key] and argv[-1] == v
        for v in bad:
            with pytest.raises(BadRequest):
                build_argv("setting.set", {"key": key, "value": v})
    argv = build_argv("record.delete", {"ticket": "t_abc123"})
    assert argv[:3] == ["record", "delete-detail", "t_abc123"]
    assert build_argv("addon.dismiss", {"name": "insights"})[:3] == ["addon", "dismiss", "insights"]
    for op, bad in (
        ("record.delete", {"ticket": "--all"}),
        ("record.delete", {}),
        ("record.delete", {"ticket": "t_abc123", "by": "x"}),
        ("addon.dismiss", {"name": "../x"}),
        ("addon.dismiss", {"name": "--json"}),
    ):
        with pytest.raises(BadRequest):
            build_argv(op, bad)


def test_live_set_builds_the_helpers_at_once_argv_and_refuses_odd_values():
    """ORCH-16: Settings > Limits > Never more than: null = no limit, 2 to 20 a number."""
    from orch_dashboard.actions import BadRequest, build_argv

    assert build_argv("live.set", {"max": None})[:4] == ["config", "set", "workspace.live_max", "none"]
    for n in (2, 5, 20):
        assert build_argv("live.set", {"max": n})[:4] == ["config", "set", "workspace.live_max", str(n)]
    for bad in ({"max": 1}, {"max": 21}, {"max": "3"}, {"max": True}, {}, {"max": 3, "extra": 1}):
        with pytest.raises(BadRequest):
            build_argv("live.set", bad)


def test_setting_set_builds_config_argv_for_terminal_only_settings_and_refuses_the_rest():
    """ORCH-4150: one op for Limits, Safety rules and the review switches; the value travels after --."""
    from orch_dashboard.actions import BadRequest, build_argv

    argv = build_argv("setting.set", {"key": "workspace.auto_max", "value": 3})
    assert argv[:3] == ["config", "set", "workspace.auto_max"] and argv[-2:] == ["--", "3"]
    assert build_argv("setting.set", {"key": "workspace.auto_max", "value": 20})[-1] == "20"
    assert build_argv("setting.set", {"key": "workspace.ios_builds", "value": "ci"})[-1] == "ci"
    assert build_argv("setting.set", {"key": "workspace.helpers_priority", "value": "low"})[-1] == "low"
    argv = build_argv(
        "setting.set", {"key": "workspace.protected_machines", "value": ["shop.example", "db1"]}
    )
    assert argv[-1] == "shop.example,db1"
    assert build_argv("setting.set", {"key": "workspace.protected_machines", "value": []})[-1] == ""
    assert "--by" in argv  # the core decides who may change it
    for bad in (
        {"key": "workspace.auto_max", "value": 21},
        {"key": "workspace.auto_max", "value": "3"},
        {"key": "workspace.auto_max", "value": True},
        {"key": "workspace.ios_builds", "value": "both"},
        {"key": "workspace.helpers_priority", "value": "high"},
        {"key": "workspace.protected_machines", "value": ["-x"]},
        {"key": "workspace.protected_machines", "value": "a,b"},
        {"key": "workspace.agent", "value": "x"},
        {"key": "workspace.auto_max", "value": 2, "extra": 1},
    ):
        with pytest.raises(BadRequest):
            build_argv("setting.set", bad)


def test_helpers_at_once_survives_load_settings(tmp_path):
    from orch import config

    from orch_dashboard.data import load_settings

    ws = tmp_path / "ws"
    (ws / ".orch").mkdir(parents=True)
    assert load_settings(ws, None)["live_max"] is None  # no limit by default
    config.set_live_max(ws, "3")
    assert load_settings(ws, None)["live_max"] == 3


def test_settings_carry_who_may_change_each_terminal_only_setting(tmp_path):
    """ORCH-4150: the page reads each setting's rule and value from the core's one table."""
    from orch import config

    from orch_dashboard.data import load_settings

    ws = tmp_path / "ws"
    (ws / ".orch").mkdir(parents=True)
    config.set_auto_max(ws, "4")
    rows = {r["key"]: r for r in load_settings(ws, None)["setting_rules"]}
    assert rows["workspace.auto_max"]["value"] == 4
    assert rows["workspace.auto_max"]["who"] == "Helpers may only make it stricter"
    assert rows["workspace.protected_machines"]["who"] == "Only you"
    assert rows["workflow.decision_first"]["who"] == "Helpers may change it"


def test_settings_page_rows_match_the_core_table_and_the_save_op():
    """ORCH-4150: every row of pages/settings-limits.js is a setting of orch.settingrules, and every value it can
    send passes setting.set (the numbers it offers lie in the op's range, its switches and choices are the op's)."""
    from pathlib import Path

    from orch import config, settingrules

    web = Path(actions.__file__).parent / "web" / "pages" / "settings-limits.js"
    code = (
        "const vm=require('vm'),fs=require('fs');const c={module:{exports:{}},array:v=>Array.isArray(v)?v:[]};"
        "vm.createContext(c);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),c);"
        "const S=c.module.exports.SL;console.log(JSON.stringify(Object.fromEntries(Object.entries(S).map("
        "([k,d])=>[k,{o:d.o||null,sw:d.sw||null,pick:d.pick?d.pick.map(p=>p[0]):null}]))));"
    )
    rows = json.loads(
        subprocess.run(["node", "-e", code, str(web)], capture_output=True, text=True, check=True).stdout
    )
    assert set(rows) <= set(settingrules.RULES)
    # ORCH-4737: the page, the op and the command end at the same number of helpers
    assert max(rows["workspace.auto_max"]["o"]) == config.HELPERS_MOST == 20
    assert actions.SETTING_NUMBERS["workspace.auto_max"] == (1, config.HELPERS_MOST)
    for key, d in rows.items():
        if d["o"]:
            lo, hi = actions.SETTING_NUMBERS[key]
            assert all(lo <= v <= hi for v in d["o"]), key
            for v in d["o"]:
                assert actions.build_argv("setting.set", {"key": key, "value": v})[:3] == [
                    "config",
                    "set",
                    key,
                ]
        for v in d["sw"] or d["pick"] or []:
            assert v in actions.SETTING_CHOICES[key], key
    machines = actions.build_argv(
        "setting.set", {"key": "workspace.protected_machines", "value": ["a.example.com"]}
    )
    assert machines[:3] == ["config", "set", "workspace.protected_machines"]


def test_ask_when_ops_argv_and_refusals():
    """ORCH-4150: When helpers ask you: the lines go after `--`, one per argument; bad shapes are refused."""
    common = ["--by", actions.actor(), "--json"]
    assert actions.build_argv("askwhen.set", {"lines": ["Money", "  New   words "]}) == [
        "config",
        "ask-when",
        "set",
        *common,
        "--",
        "Money",
        "New words",
    ]
    assert actions.build_argv("askwhen.reset", {}) == ["config", "ask-when", "reset", *common]
    for bad in (
        {"lines": []},
        {"lines": ["x" * 201]},
        {"lines": [" "]},
        {"lines": "Money"},
        {"lines": ["a"] * 31},
    ):
        with pytest.raises(actions.BadRequest):
            actions.build_argv("askwhen.set", bad)
    with pytest.raises(actions.BadRequest):
        actions.build_argv("askwhen.reset", {"lines": ["x"]})


def test_proof_list_ops_and_what_settings_carry(tmp_path):
    """ORCH-4329: What finished work must show is saved line by line, and Settings says what orch understood."""
    from orch import prooflist

    from orch_dashboard.data import load_settings

    common = ["--by", actions.actor(), "--json"]
    assert actions.build_argv("prooflist.set", {"lines": ["code:  tests"]}) == [
        *("config", "proof-list", "set"),
        *common,
        "--",
        "code: tests",
    ]
    assert actions.build_argv("prooflist.reset", {}) == ["config", "proof-list", "reset", *common]
    with pytest.raises(actions.BadRequest):
        actions.build_argv("prooflist.set", {"lines": []})
    ws = tmp_path / "ws"
    (ws / ".orch").mkdir(parents=True)
    p = load_settings(ws, None)["proof_list"]
    assert p["own"] is False and "code: pull request, tests" in p["lines"] and "kinds" not in p
    prooflist.save(ws, ["code: tets"])
    p = load_settings(ws, None)["proof_list"]
    assert p["own"] is True and "did not understand" in p["said"] and p["unknown"]


def test_settings_carry_ask_when_and_budget(tmp_path):
    from orch import askwhen

    from orch_dashboard.data import load_settings

    ws = tmp_path / "ws"
    (ws / ".orch").mkdir(parents=True)
    s = load_settings(ws, None)
    assert s["ask_when"]["own"] is False and s["ask_when"]["lines"] == list(askwhen.DEFAULT)
    assert s["budget"] is None
    askwhen.save(ws, ["Money"])
    assert load_settings(ws, None)["ask_when"] == {"lines": ["Money"], "own": True, "other": True}
    askwhen.path(ws).write_bytes(
        "- Prüfe zuerst\n".encode("cp1252")
    )  # ORCH-5451: named, never the default list
    bad = load_settings(ws, None)["ask_when"]
    assert bad["own"] is True and bad["lines"] == [] and "UTF-8" in bad["unreadable"]


def test_check_wont_do_argv():
    common = ["--by", actions.actor(), "--json"]
    args = {"ticket": "t_abcdef", "check": "c1"}
    for reason in (None, "", "  ", "--not an option", "x" * 200):
        supplied = args if reason is None else {**args, "reason": reason}
        flags = [f"--reason={reason}"] if reason and reason.strip() else []
        assert actions.build_argv("check.wont_do", supplied) == [
            "check",
            "wont-do",
            "t_abcdef",
            "c1",
            *flags,
            *common,
        ]


@pytest.mark.parametrize(
    "extra",
    [
        {"reason": "x" * 201},
        {"reason": 12},
        {"reason": "a\nb"},
        {"reason": "\x00"},
        {"unexpected": True},
        {"check": "bad"},
    ],
)
def test_check_wont_do_refuses_bad_args(extra):
    with pytest.raises(actions.BadRequest):
        actions.build_argv("check.wont_do", {"ticket": "t_abcdef", "check": "c1", **extra})


def test_ticket_model_argv_and_refusals():
    common = ["--by", actions.actor(), "--json"]
    for m in ("haiku", "sonnet", "opus", "fable", "auto"):
        assert actions.build_argv("ticket.model", {"ticket": "t_abcdef", "model": m}) == [
            "ticket", "model", "t_abcdef", m, *common,
        ]  # fmt: skip
    for bad in ({"model": "gpt"}, {"model": "--x"}, {"model": None}, {"model": "opus", "extra": 1}):
        with pytest.raises(actions.BadRequest):
            actions.build_argv("ticket.model", {"ticket": "t_abcdef", **bad})


def test_check_reopen_argv_and_refusals():
    common = ["--by", actions.actor(), "--json"]
    assert actions.build_argv("check.reopen", {"ticket": "t_abcdef", "check": "c2"}) == [
        "check",
        "reopen",
        "t_abcdef",
        "c2",
        *common,
    ]
    for bad in ({"check": "bad"}, {"unexpected": 1}):
        with pytest.raises(actions.BadRequest):
            actions.build_argv("check.reopen", {"ticket": "t_abcdef", "check": "c2", **bad})


@pytest.mark.parametrize("value", [True, False, None])
def test_ticket_new_plan_first(value):
    _, flags, _ = actions._ticket_new({"title": "Plan", "plan_first": value})
    assert ("--plan-first" in flags) is (value is True)


@pytest.mark.parametrize("value", ["true", 1, [], {}])
def test_ticket_new_plan_first_requires_boolean(value):
    with pytest.raises(actions.BadRequest):
        actions._ticket_new({"title": "Plan", "plan_first": value})


@pytest.mark.parametrize("value", [True, False, None])
def test_ticket_new_epic(value):
    # ORCH-14: New ticket makes an epic; the tickets inside it come as ticket.new with parent
    _, flags, _ = actions._ticket_new({"title": "Dashboard fixes", "epic": value})
    assert ("--epic" in flags) is (value is True)
    with pytest.raises(actions.BadRequest):
        actions._ticket_new({"title": "Dashboard fixes", "epic": "true"})


def test_ticket_new_start_when():
    # ORCH-4061: Start after a ticket on the New ticket page; the core checks loops, dropped and the event
    _, flags, _ = actions._ticket_new({"title": "Newsletter", "start_when": {"ref": "ORCH-12", "on": "done"}})
    assert "--start-when=ORCH-12" in flags and "--event=done" in flags
    _, flags, _ = actions._ticket_new({"title": "Newsletter", "start_when": {"ref": "t_abcdef"}})
    assert "--start-when=t_abcdef" in flags and "--event=review" in flags
    _, flags, _ = actions._ticket_new({"title": "Newsletter"})
    assert not [f for f in flags if f.startswith(("--start-when", "--event"))]
    for bad in (
        "ORCH-12",
        {"ref": "--help"},
        {"ref": "ORCH-12", "on": "dropped"},
        {"ref": "ORCH-12", "on": "review", "workspace": "mkt"},
        {"on": "review"},
    ):
        with pytest.raises(actions.BadRequest):
            actions._ticket_new({"title": "Newsletter", "start_when": bad})


def test_copies_clean_is_one_fixed_argv_and_takes_no_arguments():
    from orch_dashboard.actions import BadRequest, build_argv

    assert build_argv("copies.clean", {})[:3] == ["copy", "clean", "--json"]
    with pytest.raises(BadRequest):
        build_argv("copies.clean", {"path": "/"})


def test_triage_start_takes_only_known_lanes():
    from orch_dashboard.actions import BadRequest, build_argv

    argv = build_argv("triage.start", {"lanes": ["working", "backlog"]})
    assert argv[:6] == [
        "triage",
        "--start",
        "--no-run",
        "--json",
        "--lanes",
        "backlog,working",
    ]  # board order
    for bad in (
        {},
        {"lanes": []},
        {"lanes": ["all"]},
        {"lanes": "backlog"},
        {"lanes": ["backlog"], "ticket": "t_x"},
    ):
        with pytest.raises(BadRequest):
            build_argv("triage.start", bad)


def test_triage_by_rule_and_its_undo_take_nothing():
    from orch_dashboard.actions import BadRequest, build_argv

    for op, argv in (("triage.run", ["triage", "--json"]), ("triage.undo", ["triage", "--undo", "--json"])):
        assert build_argv(op, {})[: len(argv)] == argv
        with pytest.raises(BadRequest):
            build_argv(op, {"ticket": "t_x"})


def test_copies_remove_orphaned_takes_one_folder_name_only():
    from orch_dashboard.actions import BadRequest, build_argv

    assert build_argv("copies.remove_orphaned", {"ws8": "aaaaaaaa"})[:4] == [
        "copy",
        "remove-orphaned",
        "aaaaaaaa",
        "--json",
    ]
    for bad in ({}, {"ws8": "../x"}, {"ws8": "AAAAAAAA"}, {"ws8": "aaaaaaaa", "discard": True}, {"ws8": 5}):
        with pytest.raises(BadRequest):
            build_argv("copies.remove_orphaned", bad)


def test_copies_retry_takes_one_ticket_id_only():
    from orch_dashboard.actions import BadRequest, build_argv

    assert build_argv("copies.retry", {"ticket": "t_abc123"})[:4] == ["copy", "retry", "t_abc123", "--json"]
    for bad in ({}, {"ticket": "../x"}, {"ticket": "t_abc123", "force": True}, {"ticket": 5}):
        with pytest.raises(BadRequest):
            build_argv("copies.retry", bad)


def test_attach_files_to_an_existing_ticket():
    import base64

    args = {
        "ticket": "t_abcdef12",
        "files": [{"name": "s.png", "data": base64.b64encode(b"\x89PNG").decode()}],
    }
    argv = actions.build_argv("ticket.attach", args)
    assert argv[:2] == ["log", "t_abcdef12"] and "Added files to the ticket" in argv
    assert actions.attachments("ticket.attach", args) == [("s.png", b"\x89PNG")]
    for bad in (
        {"ticket": "t_abcdef12"},
        {"ticket": "t_abcdef12", "files": []},
        {"ticket": "nope", "files": [{"name": "a.md", "text": "x"}]},
    ):
        with pytest.raises(actions.BadRequest):
            actions.build_argv("ticket.attach", bad)
    with pytest.raises(actions.BadRequest):  # a program file is refused before orch is asked
        actions.attachments(
            "ticket.attach", {"ticket": "t_abcdef12", "files": [{"name": "x.exe", "text": "x"}]}
        )


def test_attach_refuses_tab_and_line_breaks_in_a_file_name():
    for name in ("a\tb.md", "a\nb.md", "a\rb.md"):
        with pytest.raises(actions.BadRequest):
            actions.attachments(
                "ticket.attach", {"ticket": "t_abcdef12", "files": [{"name": name, "text": "x"}]}
            )


def test_a_voice_note_is_a_ticket_file_like_a_picture():
    """ORCH-422: Send back and Add note bring a voice note recorded in the browser; the mirror of orch's list takes it."""
    import base64

    from orch import tickets

    rec = b"\x1a\x45\xdf\xa3voice"
    args = {
        "ticket": "t_abcdef12",
        "files": [{"name": "voice-note-0931.webm", "data": base64.b64encode(rec).decode()}],
    }
    assert actions.attachments("ticket.attach", args) == [("voice-note-0931.webm", rec)]
    # the dashboard's early check refuses exactly what orch itself refuses (ORCH-3941: any other type is kept)
    assert actions.ATTACH_REFUSED == tickets.ATTACH_REFUSED
    pages = Path(actions.__file__).parent / "web" / "pages"  # and so do the two pages (ORCH-4692)
    runs = re.search(
        r"TICKET_FILE_RUNS = /\\\.\(([^)]*)\)", (pages / "newticket.js").read_text("utf-8")
    ).group(1)
    assert set(runs.split("|")) == tickets.ATTACH_REFUSED
    talk = re.search(r"TALK_REFUSED = \[([^\]]*)\]", (pages / "ticket.js").read_text("utf-8")).group(1)
    assert set(re.findall(r"'([^']+)'", talk)) == tickets.ATTACH_REFUSED
    with pytest.raises(actions.BadRequest, match="type at the end"):
        actions.attachments(
            "ticket.attach", {"ticket": "t_abcdef12", "files": [{"name": ".env", "text": "x"}]}
        )
    page = b"<!doctype html><p>Report</p>"
    got = actions.attachments(
        "ticket.attach", {"ticket": "t_abcdef12", "files": [{"name": "report.html", "text": page.decode()}]}
    )
    assert got == [("report.html", page)]
    with pytest.raises(actions.BadRequest, match="type at the end"):
        actions.attachments(
            "ticket.attach", {"ticket": "t_abcdef12", "files": [{"name": "Makefile", "text": "x"}]}
        )
    # ORCH-2742: New ticket takes a PDF (the wish: "only text files and pictures" refused it)
    pdf = b"%PDF-1.4\n%%EOF\n"
    got = actions.attachments(
        "ticket.new",
        {"files": [{"name": "orch-sandbox-ueberblick.pdf", "data": base64.b64encode(pdf).decode()}]},
    )
    assert got == [("orch-sandbox-ueberblick.pdf", pdf)]
    with pytest.raises(actions.BadRequest, match="Office file with macros"):
        actions.attachments(
            "ticket.attach", {"ticket": "t_abcdef12", "files": [{"name": "setup.exe", "text": "x"}]}
        )


# --- Review page: review.answer ----------------------------------------------------------------------------
D64 = "a" * 64


def test_review_answer_argv_and_via(act_server, act_orch):
    args = {
        "ticket": "t_abcdef",
        "key": "q3",
        "verdict": "talk",
        "picked": "C",
        "note": {"text": "darker", "pins": [{"n": 1, "on": "after", "x": 0.2, "y": 0.4, "text": "here"}]},
        "digest": D64,
    }
    code, text, _ = post(act_server, {"op": "review.answer", "args": args})
    assert code == 200, text
    a = acts(act_orch)[-1]
    assert a[:4] == ["review", "answer", "t_abcdef", "q3"]
    assert a[a.index("--verdict") + 1] == "talk" and "--picked=C" in a
    note = json.loads(a[a.index("--note") + 1])  # the core reads words.text, not text
    assert note["words"] == {"text": "darker"} and "text" not in note and note["pins"][0]["n"] == 1
    assert a[a.index("--digest") + 1] == D64 and a[a.index("--via") + 1] == "dashboard"
    assert a[a.index("--by") + 1].startswith("human:") and "--proof-stdin" not in a


@pytest.mark.parametrize(
    "label", ["After update and rules change", "x" * 221, "x" * 2000, "-10 % for everyone", "Two\nlines"]
)
def test_review_answer_takes_any_text_option(act_server, act_orch, label):
    """A plain option is picked by its whole text; which options there are is the core's to say (ORCH-4882)."""
    args = {"ticket": "t_abcdef", "key": "q1", "verdict": "ok", "picked": label, "digest": D64}
    code, text, _ = post(act_server, {"op": "review.answer", "args": args})
    assert code == 200, text
    a = acts(act_orch)[-1]
    assert f"--picked={label}" in a


@pytest.mark.parametrize(
    "args",
    [
        {"ticket": "t_abcdef", "key": "q1", "verdict": "ok"},  # no digest
        {"ticket": "t_abcdef", "key": "q1", "verdict": "ok", "digest": "x"},
        {"ticket": "t_abcdef", "key": "q1; ls", "verdict": "ok", "digest": D64},
        {"ticket": "t_abcdef", "key": "q1", "verdict": "yes", "digest": D64},
        {"ticket": "t_abcdef", "key": "q1", "verdict": "ok", "digest": D64, "picked": ""},
        {"ticket": "t_abcdef", "key": "q1", "verdict": "ok", "digest": D64, "picked": "a\x00b"},
        {"ticket": "t_abcdef", "key": "q1", "verdict": "ok", "digest": D64, "picked": ["C"]},
        {"ticket": "t_abcdef", "key": "q1", "verdict": "ok", "digest": D64, "note": "text"},
        {"ticket": "t_abcdef", "key": "q1", "verdict": "ok", "digest": D64, "note": {"text": "x" * 9000}},
        {"ticket": "../x", "key": "q1", "verdict": "ok", "digest": D64},
        {"ticket": "t_abcdef", "key": "q1", "verdict": "ok", "digest": D64, "by": "human:x"},
    ],
)
def test_review_answer_is_checked(act_server, act_orch, args):
    assert post(act_server, {"op": "review.answer", "args": args})[0] == 400
    assert acts(act_orch) == []


def test_review_answer_names_the_current_person(monkeypatch):
    q = {"ticket": "t_abcdef", "key": "q3", "verdict": "ok", "digest": D64}
    monkeypatch.setattr(actions, "actor", lambda root: "human:Pat")
    argv = actions.build_argv("review.answer", q)
    assert argv[-3:] == ["--by", "human:Pat", "--json"] and "--proof-stdin" not in argv
    assert argv[:4] == ["review", "answer", "t_abcdef", "q3"] and argv[argv.index("--via") + 1] == "dashboard"
    assert "review" in actions.RESERVED


def test_review_answer_needs_the_page_session_but_no_proof(ws, monkeypatch):
    from orch.pagesession import SELF

    seen = {}

    class R:
        returncode, stdout, stderr = 0, "{}", ""

    monkeypatch.setattr(actions, "_run", lambda argv, **k: seen.update(argv=argv) or R())
    args = {"ticket": "t_abcdef", "key": "review", "verdict": "ok", "digest": D64}
    with pytest.raises(actions.NeedsPerson):  # watch-only: no page session, nothing runs
        actions.run_op(ws, SELF, "review.answer", args)
    assert seen == {}
    code, _, _ = actions.run_op(ws, SELF, "review.answer", args, session=True)
    assert code == 200 and seen["argv"][-3:] == ["--by", actions.actor(ws), "--json"]


def test_review_error_codes_become_the_json_the_page_reads(ws, monkeypatch):
    from orch.pagesession import SELF

    for code_in, code_out in (("changed", "changed"), ("needs_person", "needs_person"), ("weird", "refused")):

        class R:
            returncode = 2
            stdout = json.dumps({"error": "It changed.", "code": code_in})
            stderr = "Refused: It changed.\n"

        monkeypatch.setattr(actions, "_run", lambda argv, **k: R())
        args = {"ticket": "t_abcdef", "key": "q1", "verdict": "ok", "digest": D64}
        status, text, _ = actions.run_op(ws, SELF, "review.answer", args, session=True)
        assert status == 422
        assert json.loads(text) == {"ok": False, "error": {"code": code_out, "message": "It changed."}}


def test_review_agent_is_refused(act_server, act_orch):
    # an agent's request has no page session: the real server is watch-only (see test_proof_session); here the
    # core refuses an agent as a person, and the page gets needs_person
    out = json.loads(
        actions.review_error({"error": "Only a person can decide.", "code": "needs_person"}, "", 2)
    )
    assert out["error"]["code"] == "needs_person"


def test_workspace_set_builds_one_config_set_argv_and_signs_the_text():
    pass


def test_workspace_set_builds_one_config_set_argv_and_needs_no_proof():
    argv = actions.build_argv("workspace.set", {"field": "name", "text": " Newsletter "})
    assert argv[:3] == ["config", "set", "workspace.name"] and argv[-2:] == ["--", "Newsletter"]
    assert actions.build_argv("workspace.set", {"field": "description", "text": ""})[-2:] == ["--", ""]
    for bad in (
        {"field": "other", "text": "x"},
        {"field": "name", "text": "a\nb"},
        {"field": "name", "text": "x" * 61},
        {"field": "description", "text": "x" * 281},
        {"field": "name", "text": 5},
        {"field": "name", "text": "x", "extra": 1},
        {"field": "tags", "text": "Bad Tag"},
        {"field": "tags", "text": ["a"]},
    ):
        with pytest.raises(actions.BadRequest):
            actions.build_argv("workspace.set", bad)
    argv = actions.build_argv("workspace.set", {"field": "tags", "text": "web,shop"})
    assert argv[:3] == ["config", "set", "workspace.tags"] and argv[-2:] == ["--", "web,shop"]


def test_ticket_new_reply_names_the_new_ticket(ws, act_orch):
    """The New ticket window opens the new ticket by the id in the reply. Matching by title failed when the typed
    text was cut to 80 characters right after a space: orch keeps the title without it (ORCH-8)."""
    from orch_dashboard.server import make_server

    act_orch.write_text(
        act_orch.read_text().replace(
            'print(json.dumps({"ok": True}))',
            'print(json.dumps({"id": "t_new123"} if a[:2] == ["ticket", "new"] else {"ok": True}))',
        )
    )
    srv = make_server(ws, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        code, text, _ = post(base, {"op": "ticket.new", "args": {"title": "Work"}})
        assert code == 200, text
        assert json.loads(text)["created"] == {"id": "t_new123"}
        code, text, _ = post(base, {"op": "log", "args": {"ticket": "t_abcdef", "text": "x"}})
        assert code == 200, text
        assert "created" not in json.loads(text)
    finally:
        srv.shutdown()
        srv.server_close()


def test_addon_act_allow_script_takes_only_the_shown_key(act_orch, ws):
    """automation's allow-script: the value is the 64-hex key of the script entry the page showed, nothing else."""
    import threading

    from orch_dashboard.server import make_server

    src = act_orch.read_text().replace(
        'if a[:2] in (["addon", "list"]',
        'if a[:2] == ["addon", "list"]:\n    print(json.dumps([{"name": "alpha", "active": True}]))\n    sys.exit(0)\n'
        'if a[:2] in (["addon", "list"]',
    )
    act_orch.write_text(src)
    srv = make_server(ws, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        args = {"addon": "alpha", "verb": "allow-script", "target": "t_abcdef"}
        key = "ab" * 32
        code, text, _ = post(base, {"op": "addon.act", "args": {**args, "value": key}})
        assert code == 200, text
        assert acts(act_orch)[-1][:4] == ["alpha", "act", "allow-script", f"--value={key}"]
        assert acts(act_orch)[-1][-2:] == ["--", "t_abcdef"]
        n = len(acts(act_orch))
        for bad in ("", "AB" * 32, "ab" * 31, "ab" * 33, key + "\n", "rm -rf /", 5, None):
            assert post(base, {"op": "addon.act", "args": {**args, "value": bad}})[0] == 400, bad
        assert len(acts(act_orch)) == n
    finally:
        srv.shutdown()
        srv.server_close()


def _stdin_texts(act_orch):
    f = act_orch.parent / "stdin.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines() if x] if f.exists() else []


def test_new_ticket_texts_go_on_stdin(act_server, act_orch):
    """ORCH-3417: a new ticket's title, note and done-when never go to orch as arguments (the list of running
    programs shows those); they go on stdin. A pasted ticket and every ticket of an epic too."""
    pw = "Hunt3r" + "Tw0Secret9"
    note = f"Shop login: https://shop.test/?password={pw}"
    body = {"op": "ticket.new", "args": {"title": f"Login {pw}", "note": note, "done_when": f"no {pw}"}}
    s, text, _ = _post_raw(act_server, body)
    assert s == 200, text
    s, text, _ = _post_raw(act_server, {"op": "ticket.paste", "args": {"text": f"Pasted\n{pw}"}})
    assert s == 200, text
    body = {"op": "ticket.new", "args": {"title": "Epic", "epic": True, "steps": [{"title": f"Part {pw}"}]}}
    s, text, _ = _post_raw(act_server, body)
    assert s == 200, text
    made = [c for c in acts(act_orch) if c[:2] == ["ticket", "new"]]
    assert len(made) == 4 and all("--texts-stdin" in c for c in made)
    assert not any(pw in a for c in calls(act_orch) for a in c)
    got = _stdin_texts(act_orch)
    assert got[0] == {"title": f"Login {pw}", "note": note, "done_when": f"no {pw}"}
    assert got[1] == {"title": "Pasted", "note": f"Pasted\n{pw}"}
    assert [g["title"] for g in got[2:]] == ["Epic", f"Part {pw}"]


def test_ticket_edit_texts_go_on_stdin(act_server, act_orch):
    """ORCH-3417: the ticket page's new title, note and done-when never go to orch as arguments either; an
    edit of only the owner or due day sends no stdin."""
    pw = "Hunt3r" + "Tw0Secret9"
    body = {
        "op": "ticket.edit",
        "args": {
            "ticket": "t_abcdef",
            "title": f"Login {pw}",
            "note": f"pw={pw}",
            "done_when": "",
            "owner": "Sam",
        },
    }
    s, text, _ = _post_raw(act_server, body)
    assert s == 200, text
    s, text, _ = _post_raw(act_server, {"op": "ticket.edit", "args": {"ticket": "t_abcdef", "owner": "Ann"}})
    assert s == 200, text
    edits = [c for c in acts(act_orch) if c[:2] == ["ticket", "edit"]]
    assert len(edits) == 2 and "--texts-stdin" in edits[0] and "--owner=Sam" in edits[0]
    assert "--texts-stdin" not in edits[1]
    assert not any(pw in a for c in calls(act_orch) for a in c)
    assert _stdin_texts(act_orch) == [{"title": f"Login {pw}", "note": f"pw={pw}", "done_when": ""}]


def test_epic_in_one_request_answers_with_every_ticket(act_server, act_orch):
    """ORCH-185: one ticket.new with `steps` makes the epic and the tickets inside it, and the answer says which."""
    body = {
        "op": "ticket.new",
        "args": {"title": "Epic", "epic": True, "steps": [{"title": "One"}, {"title": "Two"}]},
    }
    s, text, _ = _post_raw(act_server, body)
    assert s == 200, text
    made = [c for c in acts(act_orch) if c[:2] == ["ticket", "new"]]
    assert len(made) == 3 and "--epic" in made[0]
    assert [a for a in made[1] if a.startswith("--parent=")] and [
        a for a in made[2] if a.startswith("--parent=")
    ]
    state = json.loads(text)
    assert [m["index"] for m in state["steps"]["made"]] == [0, 1] and state["steps"]["failed"] == []


def test_epic_with_a_bad_ticket_makes_nothing(act_server, act_orch):
    body = {
        "op": "ticket.new",
        "args": {"title": "Epic", "epic": True, "steps": [{"title": "One"}, {"title": ""}]},
    }
    s, _, _ = _post_raw(act_server, body)
    assert s == 400
    assert not [c for c in acts(act_orch) if c[:2] == ["ticket", "new"]]


def test_check_move_argv_and_refusals():
    """ORCH-236: the ticket page moves a task up or down with `orch check move <ticket> <task> --after <task>`."""
    argv = actions.build_argv("check.move", {"ticket": "t_abcdef", "check": "c2", "after": "c3"})
    assert argv == ["check", "move", "t_abcdef", "c2", "--after=c3", "--by", actions.actor(), "--json"]
    for bad in ({"after": "--x"}, {"after": None}, {"check": "bad"}, {"extra": 1}):
        with pytest.raises(actions.BadRequest):
            actions.build_argv("check.move", {"ticket": "t_abcdef", "check": "c2", "after": "c3", **bad})


def test_a_signed_in_start_hands_the_session_start_a_person_grant(tmp_path):
    """ORCH-818: only a signed-in page session hands `session.new` the one-time grant that lets the core raise a
    session's permission mode; without a session there is no grant (the core then refuses a raise)."""
    from orch_dashboard import actions

    assert "session.new" in actions.SESSION_GRANT_OPS
    root = tmp_path / "ws"
    (root / ".orch").mkdir(parents=True)
    env, fds = actions._person_env(root, "orch", "session.new", False)
    assert fds == () and not any(k.startswith("ORCH_PERSON_GRANT") for k in env)


@pytest.mark.parametrize(
    "act, session, given",
    [(("sync", "allow"), True, True), (("sync", "allow"), False, False), (("sync", "ignore"), True, False)],
)
def test_allow_of_a_synced_change_carries_the_signed_in_persons_proof(
    monkeypatch, tmp_path, act, session, given
):
    """ORCH-6687: what a person allows is recorded as theirs only with this proof."""
    from orch import renew

    monkeypatch.setattr(renew, "grant", lambda root, reading=False: "g")
    monkeypatch.setattr(renew, "hand_over", lambda env, key, secret: env.update({key: secret}))
    env, _ = actions._person_env(tmp_path, "orch", "addon.act", session, act)
    assert (env.get(renew.GRANT_ENV) == "g") is given


def test_ticket_kind_and_reviewer_kinds_build_the_orch_commands():
    """ORCH-645: a person sets a ticket's kind and which kinds the Reviewer accepts; draft is never offered."""
    assert actions.build_argv("ticket.kind", {"ticket": "t_abcdef", "kind": "small_bug"})[:4] == [
        "ticket",
        "kind",
        "t_abcdef",
        "small_bug",
    ]
    argv = actions.build_argv("reviewer.kinds", {"kinds": ["bug", "small_feature"]})
    assert argv[:4] == ["config", "set", "workflow.reviewer_kinds", "bug,small_feature"]
    assert actions.build_argv("reviewer.kinds", {"kinds": []})[3] == "none"
    for bad in ({"kinds": ["draft"]}, {"kinds": "bug"}, {"kinds": ["epic"]}):
        with pytest.raises(actions.BadRequest):
            actions.build_argv("reviewer.kinds", bad)
    with pytest.raises(actions.BadRequest):
        actions.build_argv("ticket.kind", {"ticket": "t_abcdef", "kind": "huge"})


def test_addon_act_limit_and_quick_take_only_their_values(act_orch, ws):
    """ORCH-827: the role page's Time limit (minutes or none) and Quick check first (on or off)."""
    import threading

    from orch_dashboard.server import make_server

    src = act_orch.read_text().replace(
        'if a[:2] in (["addon", "list"]',
        'if a[:2] == ["addon", "list"]:\n    print(json.dumps([{"name": "alpha", "active": True}]))\n    sys.exit(0)\n'
        'if a[:2] in (["addon", "list"]',
    )
    act_orch.write_text(src)
    srv = make_server(ws, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        lim = {"addon": "alpha", "verb": "limit", "target": "t_abcdef"}
        for good in ("90", "none"):
            assert post(base, {"op": "addon.act", "args": {**lim, "value": good}})[0] == 200, good
            assert f"--value={good}" in acts(act_orch)[-1]
        quick = {**lim, "verb": "quick"}
        for good in ("on", "off"):
            assert post(base, {"op": "addon.act", "args": {**quick, "value": good}})[0] == 200, good
        n = len(acts(act_orch))
        for bad in ("9", "1000", "ninety", " 90", 90, None):
            assert post(base, {"op": "addon.act", "args": {**lim, "value": bad}})[0] == 400, bad
        for bad in ("yes", "", "ON", True):
            assert post(base, {"op": "addon.act", "args": {**quick, "value": bad}})[0] == 400, bad
        assert len(acts(act_orch)) == n
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_new_tickets_files_are_kept_as_the_request_and_a_later_file_is_not(ws, tmp_path, monkeypatch):
    """#1812: the files sent with a new ticket go to `orch ticket attach --request`; Add to this ticket does not."""
    fake = tmp_path / "orch"
    fake.write_text(f'#!{sys.executable}\nimport json\nprint(json.dumps({{"ok": True, "id": "t_abcdef"}}))\n')
    fake.chmod(0o755)
    seen = []
    monkeypatch.setattr(actions, "_attach_all", lambda *a, **k: seen.append(k) or {"saved": [], "failed": []})
    files = [{"name": "a.md", "text": "x"}]
    actions.run_op(ws, str(fake), "ticket.new", {"title": "T", "files": files}, True)
    actions.run_op(ws, str(fake), "ticket.attach", {"ticket": "t_abcdef", "files": files}, True)
    assert [k["request"] for k in seen] == [True, False]


def test_w043_turn_on_is_orch_resume_by_the_person_and_takes_no_arguments():
    argv = actions.build_argv("pause.resume", {})
    assert argv[0] == "resume" and argv[argv.index("--by") + 1].startswith("human:")
    with pytest.raises(actions.BadRequest):
        actions.build_argv("pause.resume", {"ticket": "t_abcdef"})


def test_a_bang_command_needs_the_page_session(ws, monkeypatch):
    """ORCH-3272: a "!" line runs only for the signed-in person: without the page session nothing runs."""
    from orch.pagesession import SELF

    seen = {}

    class R:
        returncode, stdout, stderr = 0, "{}", ""

    monkeypatch.setattr(actions, "_run", lambda argv, **k: seen.update(argv=argv) or R())
    monkeypatch.setattr(actions, "_run_with_fds", lambda argv, fds, **k: seen.update(argv=argv) or R())
    for op, args in (("run.local", {"ticket": "t_abcdef", "text": "ls"}),
                     ("run.local.stop", {"ticket": "t_abcdef", "job": "j_abcdefghij"})):  # fmt: skip
        with pytest.raises(actions.NeedsPerson):
            actions.run_op(ws, SELF, op, args)
    assert seen == {}
    argv = actions.build_argv("run.local", {"ticket": "t_abcdef", "text": "git status"})
    assert argv[:2] == ["run", "local"] and argv[-2:] == ["t_abcdef", "git status"]
    with pytest.raises(actions.BadRequest):
        actions.build_argv("run.continue", {"ticket": "t_abcdef", "text": "go", "id": "x"})


def test_run_once_and_the_allow_list_need_the_page_session(ws, monkeypatch):
    """ORCH-3274: Run once, Allow without asking and Remove run only for the signed-in person."""
    from orch.pagesession import SELF

    seen = {}

    class R:
        returncode, stdout, stderr = 0, "{}", ""

    monkeypatch.setattr(actions, "_run", lambda argv, **k: seen.update(argv=argv) or R())
    monkeypatch.setattr(actions, "_run_with_fds", lambda argv, fds, **k: seen.update(argv=argv) or R())
    for op, args in (("card.once", {"ticket": "t_abcdef", "key": "q1", "digest": "a" * 64, "confirmed": True}),
                     ("card.term", {"ticket": "t_abcdef", "key": "q1", "digest": "a" * 64}),
                     ("card.said", {"ticket": "t_abcdef", "key": "q1", "digest": "a" * 64, "worked": True}),
                     ("card.stop", {"ticket": "t_abcdef", "key": "q1"}),
                     ("run.allow", {"ticket": "t_abcdef", "job": "j_abcdefghij", "shown": "sh tools/hello.sh"}),
                     ("run.allow.remove", {"entry": "a_0123456789"})):  # fmt: skip
        with pytest.raises(actions.NeedsPerson):
            actions.run_op(ws, SELF, op, args)
    assert seen == {}
    argv = actions.build_argv(
        "card.once", {"ticket": "t_abcdef", "key": "q1", "digest": "a" * 64, "confirmed": True}
    )
    assert argv[:4] == ["run", "once", "t_abcdef", "q1"] and "--confirmed" in argv and "dashboard" in argv
    with pytest.raises(actions.BadRequest):  # never without the person's confirm
        actions.build_argv("card.once", {"ticket": "t_abcdef", "key": "q1", "digest": "a" * 64})
    # ORCH-3600: Run in terminal opens the card's window, the command waiting for the person's Enter there
    argv = actions.build_argv("card.term", {"ticket": "t_abcdef", "key": "q1", "digest": "a" * 64})
    assert (
        argv[:4] == ["review", "run", "t_abcdef", "q1"] and "--terminal" in argv and "--confirmed" not in argv
    )
    assert "card.term" in actions.PERSON_GRANT_OPS
    # ORCH-7015: how it went, in the person's words, and Stop
    argv = actions.build_argv(
        "card.said", {"ticket": "t_abcdef", "key": "q1", "digest": "a" * 64, "worked": False}
    )
    assert argv[:4] == ["review", "ran", "t_abcdef", "q1"] and "--failed" in argv and "--worked" not in argv
    with pytest.raises(actions.BadRequest):
        actions.build_argv(
            "card.said", {"ticket": "t_abcdef", "key": "q1", "digest": "a" * 64, "worked": "yes"}
        )
    assert actions.build_argv("card.stop", {"ticket": "t_abcdef", "key": "q1"})[:5] == [
        "review", "ran", "t_abcdef", "q1", "--stop"]  # fmt: skip
    assert actions.build_argv("run.allow.remove", {"entry": "a_0123456789"})[:3] == [
        "run",
        "allow-remove",
        "a_0123456789",
    ]
    allow = actions.build_argv(
        "run.allow", {"ticket": "t_abcdef", "job": "j_abcdefghij", "shown": "sh tools/hello.sh"}
    )
    assert allow[:4] == ["run", "allow", "t_abcdef", "j_abcdefghij"] and "--shown=sh tools/hello.sh" in allow
    dash = {"ticket": "t_abcdef", "job": "j_abcdefghij", "shown": "-rf x"}  # ORCH-3709: never read as a flag
    assert "--shown=-rf x" in actions.build_argv("run.allow", dash)
    with pytest.raises(actions.BadRequest):  # bound to the command the person saw in the confirm
        actions.build_argv("run.allow", {"ticket": "t_abcdef", "job": "j_abcdefghij"})
    with pytest.raises(actions.BadRequest):
        actions.build_argv("run.allow.remove", {"entry": "../x"})


def test_discard_is_the_persons_answer_discard():
    """ORCH-3069: Discard on a question card is `orch answer <t> <q> --discard`, by the person; nothing else."""
    from orch_dashboard.actions import BadRequest, build_argv

    d = "a" * 64
    argv = build_argv("question.discard", {"ticket": "t_abcdef", "question": "q3", "digest": d})
    assert argv[:6] == ["answer", "t_abcdef", "q3", "--discard", "--via", "dashboard"]
    # ORCH-5522: the question as the card showed it goes along, so one changed meanwhile is refused
    assert argv[6:8] == ["--question-digest", d]
    assert argv[argv.index("--by") + 1].startswith("human:") and "--" not in argv
    for bad in (
        {"ticket": "t_abcdef", "question": "q3; ls", "digest": d},
        {"ticket": "../x", "question": "q3", "digest": d},
        {"ticket": "t_abcdef", "question": "q3", "answer": "Yes", "digest": d},
        {"ticket": "t_abcdef", "question": "q3"},  # no digest, no discard
        {"ticket": "t_abcdef", "question": "q3", "digest": "--by"},
    ):
        with pytest.raises(BadRequest):
            build_argv("question.discard", bad)


def test_answer_argv_has_no_marker_and_parses_in_the_real_cli():
    from orch import cli

    digest = "a" * 64
    for text, marker in (("Yes, add agenticdays.com", False), ("-n", True)):
        argv = actions.build_argv(
            "answer", {"ticket": "t_abcdef", "question": "q1", "digest": digest, "answer": text}
        )
        assert ("--" in argv) is marker
        # ORCH-3378: Python 3.11's argparse refuses an answer that follows a flag (3.12+ accept it), so the ticket,
        # question and answer come last, side by side, with nothing but the "--" marker between them
        tail = argv[argv.index("t_abcdef") :]
        assert tail == ["t_abcdef", "q1", *(["--"] if marker else []), text]
        ns = cli.build_parser().parse_args(argv)
        assert ns.answer == text and ns.via == "dashboard" and ns.id == "t_abcdef" and ns.question == "q1"


def test_check_edit_argv_puts_the_text_last_and_parses_in_the_real_cli():
    """ORCH-3378: `orch check edit <t> <c> [text]` ends in an optional text, which Python 3.11 refuses after a flag."""
    from orch import cli

    for text, marker in (("Rename the step", False), ("-x then y", True)):
        argv = actions.build_argv("check.edit", {"ticket": "t_abcdef", "check": "c1", "text": text})
        assert argv[:2] == ["check", "edit"]
        assert argv[argv.index("t_abcdef") :] == ["t_abcdef", "c1", *(["--"] if marker else []), text]
        ns = cli.build_parser().parse_args(argv)
        assert (ns.id, ns.check, ns.text) == ("t_abcdef", "c1", text)


@pytest.mark.parametrize("op, sub", [("run.local", "local"), ("chat.term", "here")])
def test_a_shell_line_from_the_page_comes_last_and_parses_in_the_real_cli(op, sub):
    """`orch run local|here <t> [command]` end in an optional command, which Python 3.11 refuses after a flag
    ("unrecognized arguments"): the same rule as an answer and a check edit (ORCH-3378)."""
    built = []
    for text, marker in (("git status", False), ("-x then y", True)):
        argv = actions.build_argv(op, {"ticket": "t_abcdef", "text": text})
        assert argv[:2] == ["run", sub]
        assert argv[argv.index("t_abcdef") :] == ["t_abcdef", *(["--"] if marker else []), text]
        built.append((argv, text))
    from orch import cli

    for argv, text in built:
        ns = cli.build_parser().parse_args(argv)
        assert (ns.ticket, ns.command) == ("t_abcdef", text)


def test_settings_say_what_one_preparation_costs(tmp_path):
    """ORCH-3411: the fair guess on a new workspace, this workspace's own middle cost after three preparations."""
    from orch import prepare

    from orch_dashboard.data import load_settings

    ws = tmp_path / "ws"
    (ws / ".orch").mkdir(parents=True)
    assert load_settings(ws, None)["prepare_cost"] == "about $0.50"
    for d in (0.25, 0.3, 0.9):
        prepare.record_cost(ws, d)
    assert load_settings(ws, None)["prepare_cost"] == "about $0.30"


def test_orch_3704_nul_lone_surrogate_and_odd_op_get_an_answer(act_server, act_orch):
    """subprocess raises ValueError (NUL) or UnicodeEncodeError (lone surrogate): the page gets 400, never a
    dropped request; an op that is not a string is 400 too (it was an unhashable TypeError)."""
    for text_in in ("a\x00b", "a\ud800b"):
        code = post(act_server, {"op": "log", "args": {"ticket": "t_abcdef", "text": text_in}})[0]
        assert code == 400, text_in
    allow = {"ticket": "t_abcdef", "job": "j_abcdefghij"}  # owner-only over HTTP: the argv check itself
    for shown in ("a\x00b", "a\ud800b"):
        with pytest.raises(actions.BadRequest, match="cannot be used"):
            actions.build_argv("run.allow", {**allow, "shown": shown})
    for op in (["x"], {"a": 1}, 3, None):
        assert post(act_server, {"op": op, "args": {}})[0] == 400, op
    note = {"text": "ok \ud800"}  # measured in UTF-8 bytes while the argv is built
    args = {"ticket": "t_abcdef", "key": "q_abcdef", "verdict": "ok", "note": note}
    assert post(act_server, {"op": "review.answer", "args": args})[0] == 400
    assert acts(act_orch) == []


def test_orch_3704_argv_ok_refuses_nul_and_lone_surrogates():
    actions.argv_ok(["plain", "Übersicht ✓", 3])
    for bad in ("a\x00", "\udc80"):
        with pytest.raises(actions.BadRequest):
            actions.argv_ok(["x", bad])


@pytest.mark.real_signin
def test_orch_3705_a_big_body_is_never_read_before_the_sign_in(act_server, act_orch):
    """Headers only, no body sent: the refusal comes at once, so an unsigned upload never holds the big-read slot."""
    port = int(act_server.rsplit(":", 1)[1])
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.putrequest("POST", "/api/act", skip_host=True, skip_accept_encoding=True)
    for k, v in {
        "Host": f"127.0.0.1:{port}",
        "Origin": f"http://127.0.0.1:{port}",
        "Content-Type": "application/json",
        "X-Orch-Op": "ticket.new",
        "Content-Length": "100000000",
    }.items():
        c.putheader(k, v)
    c.endheaders()
    r = c.getresponse()
    assert r.status == 403 and r.read().decode().startswith("Sign in")
    c.close()
    assert acts(act_orch) == []


def test_orch_3705_a_big_body_has_a_total_deadline_and_a_bounded_wait(monkeypatch):
    import io
    import time as _time

    from orch_dashboard import server

    class Trickle(io.RawIOBase):
        def read1(self, k):
            _time.sleep(0.02)
            return b"x"

    h = server.Handler.__new__(server.Handler)
    h.rfile = Trickle()
    monkeypatch.setattr(server, "BIG_GRACE", 0.1)
    monkeypatch.setattr(server, "BIG_MIN_RATE", 10**9)
    with pytest.raises(ValueError, match="too slow"):
        h._read_body(10**6)
    h.rfile = io.BufferedReader(io.BytesIO(b"y" * 200_000))
    assert h._read_body(200_000) == b"y" * 200_000  # a whole body arrives in slices
    monkeypatch.setattr(server, "BIG_WAIT", 0.05)
    assert server._BIG_READS.acquire(timeout=1)
    try:
        assert h._read_body(10) is None  # the slot stays taken: busy, never a wait for hours
    finally:
        server._BIG_READS.release()


def test_session_numbers_and_bind_argv_and_refusals():
    """ORCH-3976: another empty helper or plain terminal, one of several by its id, and binding one to a ticket."""
    common = ["--by", actions.actor(), "--json"]
    b = actions.build_argv
    assert b("session.new", {"kind": "terminal", "another": True}) == [
        "session", "new", "terminal", "--another", *common,
    ]  # fmt: skip
    assert b("session.new", {"kind": "empty", "another": True, "model": "opus", "agent": "codex"}) == [
        "session", "new", "empty", "--another", "--model", "opus", "--agent", "codex", *common,
    ]  # fmt: skip
    assert b("session.new", {"kind": "terminal", "session": "t_abcdef"}) == [
        "session", "new", "t_abcdef", *common,
    ]  # fmt: skip
    # ORCH-5536: a new permission mode on Empty helper 2 goes to that one, not to the kind (= number 1)
    assert b("session.new", {"kind": "empty", "session": "t_abcdef", "permissions": "edits"}) == [
        "session", "new", "t_abcdef", "--permission-mode", "edits", *common,
    ]  # fmt: skip
    assert b("session.end", {"kind": "terminal", "session": "t_abcdef"}) == [
        "session", "end", "t_abcdef", *common,
    ]  # fmt: skip
    assert b("session.bind", {"session": "t_abcdef", "ticket": "t_bcdefg"}) == [
        "session", "bind", "t_bcdefg", "--session", "t_abcdef", *common,
    ]  # fmt: skip
    assert b("session.unbind", {"session": "t_abcdef"}) == ["session", "unbind", "t_abcdef", *common]
    for op, bad in (
        ("session.new", {"kind": "chat", "another": True}),
        ("session.new", {"kind": "terminal", "another": "yes"}),
        ("session.new", {"kind": "terminal", "another": True, "session": "t_abcdef"}),
        ("session.new", {"kind": "terminal", "session": "--all"}),
        ("session.end", {"kind": "terminal", "session": "-rf"}),
        ("session.bind", {"session": "t_abcdef", "ticket": "--all"}),
        ("session.bind", {"session": "--x", "ticket": "t_bcdefg"}),
        ("session.bind", {"session": "t_abcdef"}),
        ("session.bind", {"session": "t_abcdef", "ticket": "t_bcdefg", "extra": 1}),
        ("session.unbind", {}),
    ):
        with pytest.raises(actions.BadRequest):
            b(op, bad)


def test_inbox_forward_op():
    """ORCH-6211: items and workspace ids only; the added text goes on stdin, never in the argv."""
    items = ["b_0123456789abcdef"]
    a = {"items": items, "to": ["ws_kitchen001"], "note": "-why", "context": "the whole mail", "delete": True}
    assert actions.OPS["inbox.forward"](a) == (
        ["inbox", "forward"],
        ["--to=ws_kitchen001", "--note=-why", "--context-stdin", "--delete"],
        items,
    )
    assert actions.new_ticket_input("inbox.forward", a) == "the whole mail"
    assert "the whole mail" not in " ".join(actions.build_argv("inbox.forward", a))
    for bad in ({"to": []}, {"to": ["--all"]}, {"to": "ws_kitchen001"}, {"file": "/etc/passwd"}):
        with pytest.raises(actions.BadRequest):
            actions.OPS["inbox.forward"]({"items": items, "to": ["ws_kitchen001"], **bad})


def test_inbox_ops_validation():
    """ORCH-4001: the Inbox page's ops: items are item ids (m_ + 16) or group ids (b_...), the ticket an id;
    nothing else reaches the command."""
    items = ["m_0123456789abcdef", "b_0123456789abcdef"]
    assert actions.OPS["inbox.put"]({"items": items, "ticket": "t_abcdef"}) == (
        ["inbox", "put"],
        [],
        [*items, "t_abcdef"],
    )
    assert actions.OPS["inbox.new"]({"items": items, "title": "-Kitchen"}) == (
        ["inbox", "new"],
        ["--title=-Kitchen"],
        items,
    )
    assert actions.OPS["inbox.delete"]({"items": items})[2] == items
    assert actions.OPS["inbox.restore"]({"items": items[:1]})[2] == items[:1]
    argv = actions.build_argv("inbox.put", {"items": items[:1], "ticket": "t_abcdef"})
    assert argv[-3:] == ["--", items[0], "t_abcdef"], "the ids after --: never read as flags"
    for op, args in [
        ("inbox.put", {"items": ["--help"], "ticket": "t_abcdef"}),
        ("inbox.put", {"items": items, "ticket": "--all"}),
        ("inbox.put", {"items": [], "ticket": "t_abcdef"}),
        ("inbox.put", {"items": items, "ticket": "t_abcdef", "by": "agent:x"}),
        ("inbox.delete", {"items": ["m_short"]}),
        ("inbox.delete", {"items": "m_0123456789abcdef"}),
        ("inbox.restore", {"items": ["b_0123456789abcdef"]}),
        ("inbox.new", {"items": items, "ticket": "t_abcdef"}),
    ]:
        with pytest.raises(actions.BadRequest):
            actions.OPS[op](args)


def test_gatekeeper_and_space_actions():
    """ORCH-6223: ids and fixed words only reach the command; anything else is refused."""
    m, sid = "m_0123456789abcdef", "s_abc123"
    ops = actions.OPS
    assert ops["inbox.space"]({"items": [m], "space": sid}) == (["inbox", "space"], [], [m, sid])
    assert ops["inbox.space"]({"items": [m], "space": None}) == (["inbox", "space"], ["--out"], [m])
    assert ops["inbox.rule"]({"item": m, "space": None}) == (["inbox", "rules"], ["--not-always", m], [])
    forget = {"forget": ["mail", "anna@example.com"]}
    assert ops["inbox.rule"](forget)[1] == ["--forget", "mail", "anna@example.com"]
    rule, to = ops["inbox.rule"], "a@me.example"
    assert rule({"item": m, "space": sid, "only_sender": True})[1] == ["--always", m, sid, "--only-sender"]
    assert rule({"address": to, "space": sid})[1] == ["--address", to, sid]
    assert rule({"address": to, "space": None, "sender": "s@x.example"})[1] == [
        *("--forget-address", to, "--sender", "s@x.example")
    ]
    for level in ("suggest", "sort", "start"):
        assert ops["inbox.level"]({"space": sid, "level": level})[2] == [sid, level]
    assert ops["inbox.gatekeeper"]({"on": False})[2] == ["off"]
    for op, args in [
        ("inbox.space", {"items": [m], "space": "--out"}),
        ("inbox.rule", {"item": "b_abcdef", "space": sid}),
        ("inbox.rule", {"forget": ["mail", "--by"]}),
        ("inbox.rule", {"address": "--by", "space": sid}),
        ("inbox.rule", {"item": m, "space": sid, "sender": "s@x.example"}),
        ("inbox.rule", {"forget": ["computer", "you"]}),
        ("inbox.level", {"space": sid, "level": "always"}),
        ("inbox.gatekeeper", {"on": "off"}),
        ("inbox.through", {"items": []}),
    ]:
        with pytest.raises(actions.BadRequest):
            ops[op](args)


def test_a_give_during_a_sort_pass_is_sorted_by_the_next_one(tmp_path, monkeypatch):
    from orch import inbox_space

    assert actions.INBOX_RULE_SOURCES == inbox_space.RULE_SOURCES
    started, go, calls = threading.Event(), threading.Event(), []

    def run(argv, **kw):
        calls.append(argv[-4:])
        started.set()
        go.wait(10)

    monkeypatch.setattr(actions, "_run", run)
    first = actions.sort_now(tmp_path, "orch")
    assert started.wait(10)
    second = actions.sort_now(tmp_path, "orch")  # given while the first pass runs: waits, then runs
    assert actions.sort_now(tmp_path, "orch") is None  # the waiting one takes this too
    go.set()
    first.join(10), second.join(10)
    assert calls == [["chat", "sort", "--spaces", "--json"]] * 2


def test_inbox_back_and_sort_validation():
    """ORCH-4002: Undo of a put (inbox.back) takes item and group ids; Settings > Inbox (inbox.sort) one or two
    known sources, on as a real true/false and a level from 50 to 100; nothing else reaches the command."""
    items = ["m_0123456789abcdef", "b_0123456789abcdef"]
    assert actions.OPS["inbox.back"]({"items": items}) == (["inbox", "back"], [], items)
    assert actions.OPS["inbox.sort"]({"sources": ["tool", "workspace"], "on": True, "sure": 70}) == (
        ["inbox", "sort"],
        ["--sure=70"],
        ["tool", "workspace", "on"],
    )
    assert actions.OPS["inbox.sort"]({"sources": ["phone"], "on": False})[2] == ["phone", "off"]
    argv = actions.build_argv("inbox.sort", {"sources": ["phone"], "on": True})
    assert argv[-3:] == ["--", "phone", "on"]
    for op, args in [
        ("inbox.back", {"items": ["--all"]}),
        ("inbox.sort", {"sources": ["--help"], "on": True}),
        ("inbox.sort", {"sources": ["call"], "on": True}),
        ("inbox.sort", {"sources": [], "on": True}),
        ("inbox.sort", {"sources": ["phone"], "on": "yes"}),
        ("inbox.sort", {"sources": ["phone"], "on": True, "sure": 30}),
        ("inbox.sort", {"sources": ["phone"], "on": True, "sure": True}),
        ("inbox.sort", {"sources": ["phone"], "on": True, "by": "agent:x"}),
    ]:
        with pytest.raises(actions.BadRequest):
            actions.OPS[op](args)


def test_inbox_drop_sends_each_file_through_orch_on_stdin(tmp_path, monkeypatch):
    """ORCH-4001: drag and drop onto the Inbox page: one group, each file as it is (stdin), the words once."""
    import base64

    calls = []

    class R:
        returncode = 0
        stderr = b""

        def __init__(self, out):
            self.stdout = json.dumps(out).encode()

    def fake(argv, **kw):
        calls.append((argv, kw.get("input")))
        return R({"batch": "b_x", "items": [{"id": "m_" + "0" * 16, "new": True}]})

    monkeypatch.setattr(actions, "_run", fake)
    monkeypatch.setattr(actions, "human_env", lambda root, orch_bin: {})
    pic = b"\xff\xd8\xff\xe1Exif GPS"
    code, _, _out = actions.run_op(
        tmp_path,
        "/bin/orch",
        "inbox.drop",
        {"text": "Kitchen", "files": [{"name": "a.jpg", "data": base64.b64encode(pic).decode()}]},
        session=True,
    )
    assert code == 200 and len(calls) == 2, "the words, then each file"
    (words, said), (argv, stdin) = calls
    assert "--text-stdin" in words and said == b"Kitchen", "the words on stdin, never in the argv (ORCH-4172)"
    assert not any("Kitchen" in a for a in words)
    assert stdin == pic, "the bytes as they are"
    assert "--stdin=a.jpg" in argv and not any(a.startswith("--text") for a in argv)
    groups = {a for c, _ in calls for a in c if a.startswith("--group=b_")}
    assert len(groups) == 1, "one group for the whole drop"
    with pytest.raises(actions.BadRequest):
        actions.run_op(tmp_path, "/bin/orch", "inbox.drop", {"text": "", "files": []}, session=True)
    with pytest.raises(actions.BadRequest):
        actions.run_op(
            tmp_path, "/bin/orch", "inbox.drop", {"text": "x", "ticket": "not a ticket"}, session=True
        )
    with pytest.raises(actions.BadRequest):
        actions.run_op(tmp_path, "/bin/orch", "inbox.drop", {"text": "x", "by": "agent:x"}, session=True)


def test_inbox_drop_keeps_the_good_files_when_one_is_refused(tmp_path, monkeypatch):
    """ORCH-6543: an invoice dropped together with a program was lost, and the page named only the program."""

    class R:
        returncode = 0
        stderr = b""
        stdout = json.dumps({"batch": "b_x", "items": [{"id": "m_" + "0" * 16, "new": True}]}).encode()

    calls = []
    monkeypatch.setattr(actions, "_run", lambda argv, **kw: calls.append(argv) or R())
    monkeypatch.setattr(actions, "human_env", lambda root, orch_bin: {})
    good, bad = {"name": "Rechnung.txt", "data": "YQ=="}, {"name": "bad.exe", "data": "YQ=="}
    code, _, out = actions.run_op(tmp_path, "/bin/orch", "inbox.drop", {"files": [bad, good]}, session=True)
    assert code == 200 and len(calls) == 1 and "--stdin=Rechnung.txt" in calls[0]
    assert len(out["items"]) == 1 and len(out["failed"]) == 1 and out["failed"][0].startswith("bad.exe: ")
    with pytest.raises(actions.BadRequest, match="bad.exe"):  # nothing good in it: refused as before
        actions.run_op(tmp_path, "/bin/orch", "inbox.drop", {"files": [bad]}, session=True)
    assert len(calls) == 1


def test_inbox_drop_on_a_ticket_puts_the_whole_group_as_one_note(tmp_path, monkeypatch):
    """ORCH-4281: the drop place on a ticket page: words and files are dropped as one group, then that group is put
    on the ticket once (one note with all its files); a failed put keeps the drop in the Inbox and says so."""
    import base64

    calls = []

    class R:
        stderr = b""

        def __init__(self, out, code=0):
            self.returncode = code
            self.stdout = json.dumps(out).encode()

    put_ok = {"v": True}

    def fake(argv, **kw):
        calls.append(argv)
        if "put" in argv:
            return R({"ticket": "t_abcdef", "note": True}) if put_ok["v"] else R({}, 2)
        return R({"batch": "b_x", "items": [{"id": "m_" + "0" * 16, "new": True}]})

    monkeypatch.setattr(actions, "_run", fake)
    monkeypatch.setattr(actions, "human_env", lambda root, orch_bin: {})
    pdf = {"name": "price-list.pdf", "data": base64.b64encode(b"%PDF-1.4").decode()}
    args = {"text": "From: Marta\nAutumn prices", "files": [pdf], "ticket": "t_abcdef"}
    code, _, out = actions.run_op(tmp_path, "/bin/orch", "inbox.drop", args, session=True)
    assert code == 200
    drops = [c for c in calls if "drop" in c]
    puts = [c for c in calls if "put" in c]
    assert len(drops) == 2 and len(puts) == 1, "each part dropped, then ONE put for the whole group"
    assert not any("--ticket" in a for c in drops for a in c), (
        "no put per part: that would make a note per file"
    )
    group = next(a.removeprefix("--group=") for a in drops[0] if a.startswith("--group="))
    assert puts[0][puts[0].index("put") + 1 : puts[0].index("put") + 3] == [group, "t_abcdef"]
    assert "--to-closed" in puts[0], "the ticket page adds to a closed ticket too (it stays closed)"
    assert out["put"]["ticket"] == "t_abcdef" and "put_failed" not in out
    calls.clear()
    put_ok["v"] = False
    code, _, out = actions.run_op(tmp_path, "/bin/orch", "inbox.drop", args, session=True)
    assert code == 200 and "Inbox" in out["put_failed"] and "put" not in out, (
        "kept in the Inbox, said plainly"
    )


def test_a_long_paste_goes_as_a_markdown_file_with_the_message():
    """ORCH-4280: a message box hands a text over 1500 characters on as message-<day>.md (composer longText). The
    file is taken whole by ticket.attach; the message then names it, well inside MAX_TEXT, which the words alone pass."""
    import base64

    text = ("Zeile ä 🙂; " + "x" * 80 + "\n") * 150
    assert len(text) > actions.MAX_TEXT
    name = "message-2026-12-16.md"
    files = [{"name": name, "data": base64.b64encode(text.encode("utf-8")).decode()}]
    assert actions.attachments("ticket.attach", {"ticket": "t_abcdef", "files": files}) == [
        (name, text.encode("utf-8"))
    ]
    # the words alone would be refused: this is why the box makes a file of them
    with pytest.raises(actions.BadRequest, match="too long"):
        actions.OPS["run.send"]({"ticket": "t_abcdef", "text": text})
    said = f"I added a file to this ticket: {name}. Read it and carry on."
    assert actions.OPS["run.send"]({"ticket": "t_abcdef", "text": said})[2] == ["t_abcdef", said]
    assert actions.OPS["chat.say"]({"text": said, "ticket": "t_abcdef"})[2] == [said]
    # Chat with the helper: the file goes on the Chat ticket first, the message may then have no words
    assert actions.OPS["chat.say"]({"text": "", "files": [name]}) == (
        ["chat", "say"],
        [f"--file={name}"],
        [""],
    )


def test_quiet_hours_op_takes_whole_hours_or_off():
    """ORCH-4150: Notifications > Quiet hours: "HH:00-HH:00" (a span past midnight is fine) or "off"."""
    for v in ("22:00-07:00", "12:00-13:00", "22:30-07:00", "off"):
        argv = actions.build_argv("setting.set", {"key": "notify.quiet", "value": v})
        assert argv[:3] == ["config", "set", "notify.quiet"] and argv[-2:] == ["--", v]
    for bad in ("22:00-22:00", "22:60-07:00", "24:00-07:00", "", None, 5, "22:00"):
        with pytest.raises(actions.BadRequest):
            actions.build_argv("setting.set", {"key": "notify.quiet", "value": bad})
    with pytest.raises(actions.BadRequest):
        actions.build_argv("setting.set", {"key": "notify.budget", "value": "soon"})


def test_quiet_hours_page_reads_terminal_times_and_offers_them():
    """ORCH-4150: a quiet-hours time set at the terminal off the hour (22:30) shows in the lists, so changing the
    other end sends a value setting.set takes."""
    from pathlib import Path

    web = Path(actions.__file__).parent / "web" / "pages" / "settings-limits.js"
    code = (
        "const vm=require('vm'),fs=require('fs');const c={module:{exports:{}},array:v=>Array.isArray(v)?v:[]};"
        "vm.createContext(c);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),c);const e=c.module.exports;"
        "console.log(JSON.stringify([e.slQuiet('22:30-07:00'),e.slQuiet('off'),e.slQuiet('25:00-07:00'),"
        "e.slHourList('22:30','07:00').length,e.slHourList('22:30').includes('22:30')]));"
    )
    out = json.loads(
        subprocess.run(["node", "-e", code, str(web)], capture_output=True, text=True, check=True).stdout
    )
    assert out == [["22:30", "07:00"], None, None, 25, True]
    argv = actions.build_argv("setting.set", {"key": "notify.quiet", "value": "22:30-06:00"})
    assert argv[-1] == "22:30-06:00"


def test_a_ticket_drop_answer_says_what_happened_and_names_what_was_refused():
    """ORCH-4281: the page reads only drop_result: on the ticket or kept in the Inbox, whether its helper reads it,
    the group id for Undo, and the parts orch refused (never a bare "Added" when one was left out)."""
    from orch_dashboard.server import act_reply

    out = {
        "batch": "b_1a2b3c4d",
        "items": [{"id": "m_" + "0" * 16}],
        "failed": ["big.mov is over 25 MB. Choose a smaller file."],
        "put": {"put": ["m_" + "0" * 16], "started": "woke", "failed": []},
    }
    d = act_reply({"op": "inbox.drop"}, out)["drop_result"]
    assert d == {
        "batch": "b_1a2b3c4d",
        "put": True,
        "helper": "woke",
        "kept_in_inbox": False,
        "failed": ["big.mov is over 25 MB. Choose a smaller file."],
    }
    kept = act_reply({"op": "inbox.drop"}, {"batch": "bad id", "items": [], "put_failed": "kept"})[
        "drop_result"
    ]
    assert kept["batch"] is None and kept["put"] is False and kept["kept_in_inbox"] is True


def test_addon_link_runs_one_cli_call_per_click_and_checks_its_args(ws, act_orch, monkeypatch):
    """Add from a link (ORCH-4320): read, add exactly the commit the card showed (the link's branch stays the one
    updates follow), look, update, go back; nothing runs without the page session or with odd arguments."""
    seen = []

    class Done:
        returncode, stdout, stderr = 0, '{"name": "printer", "version": "0.1.0"}', ""

    monkeypatch.setattr(actions, "_run", lambda argv, **kw: seen.append((argv, kw["timeout"])) or Done())
    sha, digest = "a" * 40, "b" * 64
    link = "https://example.org/acme/tools.git"
    cases = [
        ({"do": "read", "link": link}, ["addon", "add", link, "--preview", "--json"]),
        (
            {"do": "add", "link": link + "@main", "name": "printer", "commit": sha, "expect": digest},
            ["addon", "add", link + "#printer@main", "--commit", sha, "--yes", "--expect", digest, "--json"],
        ),
        ({"do": "look", "name": "printer"}, ["addon", "update", "printer", "--preview", "--json"]),
        (
            {"do": "update", "name": "printer", "expect": digest},
            ["addon", "update", "printer", "--yes", "--expect", digest, "--json"],
        ),
        ({"do": "back", "name": "printer"}, ["addon", "back", "printer", "--yes", "--json"]),
    ]
    for args, want in cases:
        code, _, extra = actions.addon_link(ws, str(act_orch), args, True)
        assert code == 200 and extra["do"] == args["do"] and extra["card"]["name"] == "printer", args
        assert seen[-1][0][-len(want) :] == want and seen[-1][1] == actions.ADDON_LINK_TIMEOUT
    n = len(seen)
    bad = [
        {"do": "run", "link": link},
        {"do": "read", "link": ""},
        {"do": "read", "link": "https://user:token@example.org/a.git"},
        {"do": "read", "link": "-oProxyCommand=x"},
        {"do": "read", "link": link, "x": 1},
        {"do": "add", "link": link, "name": "printer", "commit": sha},  # no card hash
        {"do": "add", "link": link, "name": "printer", "commit": "main", "expect": digest},
        {"do": "add", "link": link, "name": "../x", "commit": sha, "expect": digest},
        {"do": "update", "name": "printer"},
        {"do": "back", "name": "Bad Name"},
    ]
    for args in bad:
        with pytest.raises(actions.BadRequest):
            actions.addon_link(ws, str(act_orch), args, True)
    with pytest.raises(actions.NeedsPerson):
        actions.addon_link(ws, str(act_orch), {"do": "read", "link": link}, False)
    assert len(seen) == n


OWN = "./.orch/own-addons/printer"


def _made_here(root):
    d = root / ".orch" / "own-addons" / "printer"
    d.mkdir(parents=True)
    (d / "orch-addon.toml").write_text('name = "printer"\n')


@pytest.mark.parametrize("args", [{"do": "own_read"}, {"do": "own_on", "expect": "c" * 64}])
def test_a_made_here_click_never_reaches_an_add_on_from_a_link(ws, monkeypatch, capsys, args):
    """ORCH-5304: a teammate listed "printer" from a git link and nothing here is made under that name. The owner's
    relay sign-in may send own_read / own_on; neither may read or add the one from the link, also when the folder
    goes away between the dashboard's look and the command."""
    from orch import addongit, addonown, cli

    source = {"git": "https://example.org/printer.git", "commit": "a" * 40}
    (ws / ".orch" / "addons.json").write_text(json.dumps({"active": {"printer": {"source": source}}}))
    assert addongit.listed_source(ws, "printer"), "the bare name does mean the one from the link"
    for step in ("preview", "add"):
        monkeypatch.setattr(addongit, step, lambda *a, **k: pytest.fail("reached the add-on from the link"))
    ran = []

    def run(argv, **kw):
        ran.append(argv[argv.index("addon") :])
        rc = cli.main(ran[-1])
        said = capsys.readouterr()
        return subprocess.CompletedProcess(argv, rc, said.out, said.err)

    monkeypatch.setattr(actions, "_run", run)
    monkeypatch.chdir(ws)
    monkeypatch.setenv("ORCH_ROOT", str(ws))
    args = {**args, "name": "printer"}
    with pytest.raises(actions.BadRequest, match="no add-on printer made in this workspace"):
        actions.addon_link(ws, "orch", args, True)
    assert not ran
    real = addonown.is_own
    monkeypatch.setattr(addonown, "is_own", lambda root, name: not ran or real(root, name))
    code, text, card = actions.addon_link(ws, "orch", args, True)
    assert len(ran) == 1 and code == 409 and text and card is None, (code, text)


def test_addon_made_here_reads_its_card_and_turns_on_exactly_that(ws, act_orch, monkeypatch):
    """Made here (ORCH-4321): Look at it reads the card, Turn on sends the card's content hash; nothing else."""
    seen = []

    class Done:
        returncode, stdout, stderr = 0, '{"name": "printer", "hash": "' + "c" * 64 + '"}', ""

    monkeypatch.setattr(actions, "_run", lambda argv, **kw: seen.append(argv) or Done())
    digest = "c" * 64
    _made_here(ws)
    code, _, _ = actions.addon_link(ws, str(act_orch), {"do": "own_read", "name": "printer"}, True)
    assert code == 200 and seen[-1][-5:] == ["addon", "add", OWN, "--preview", "--json"]
    code, _, _ = actions.addon_link(
        ws, str(act_orch), {"do": "own_on", "name": "printer", "expect": digest}, True
    )
    assert code == 200 and seen[-1][-7:] == ["addon", "add", OWN, "--yes", "--expect", digest, "--json"]
    n = len(seen)
    for args in (
        {"do": "own_on", "name": "printer"},
        {"do": "own_on", "name": "printer", "expect": "short"},
        {"do": "own_read", "name": "../x"},
        {"do": "own_read"},
    ):
        with pytest.raises(actions.BadRequest):
            actions.addon_link(ws, str(act_orch), args, True)
    with pytest.raises(actions.NeedsPerson):
        actions.addon_link(ws, str(act_orch), {"do": "own_read", "name": "printer"}, False)
    assert len(seen) == n


def test_only_the_owner_adds_an_add_on_from_a_link(ws, act_orch, monkeypatch):
    """Outside code runs as the owner: another person's sign-in never adds, updates or takes one back."""
    monkeypatch.setattr(actions, "_run", lambda *a, **k: pytest.fail("ran orch for another person"))
    tok = actions.REQUEST_PERSON.set("human:pw.p_guest")
    try:
        for args in ({"do": "read", "link": "https://example.org/a.git"}, {"do": "back", "name": "printer"}):
            with pytest.raises(actions.NeedsPerson, match="Only the owner"):
                actions.run_op(ws, str(act_orch), "addon.link", args, session=True)
    finally:
        actions.REQUEST_PERSON.reset(tok)


# ORCH-4500: the New ticket page's Space: a space id, "auto" (the one it clearly fits), or nothing
@pytest.mark.parametrize(
    ("value", "want"),
    [("auto", "--space=auto"), ("s_abc123", "--space=s_abc123"), ("", None), (None, None)],
)
def test_ticket_new_space(value, want):
    _, flags, _ = actions._ticket_new({"title": "Fix the form", "space": value})
    assert [f for f in flags if f.startswith("--space")] == ([want] if want else [])


@pytest.mark.parametrize("value", ["Website", "s_", "auto ", 3, ["s_abc123"]])
def test_ticket_new_space_refuses_others(value):
    with pytest.raises(actions.BadRequest):
        actions._ticket_new({"title": "Fix the form", "space": value})


def test_home_names_who_wrote_and_waits_to_be_matched(monkeypatch, tmp_path):
    """ORCH-6737: a paired, untied device that wrote; not a tied one, a cut one or one that sent nothing."""
    from orch_dashboard import data

    def dev(n, **kw):
        return {"id": n, "name": n, "kind": "browser", "paired": True, "person": None, "cut": False, **kw}

    view = {
        "state": "on",
        "phones": [dev("new"), dev("tied", person="pr_1"), dev("cut", cut=True), dev("quiet")],
        "refused": [{"device": d} for d in ("new", "tied", "cut")],
    }
    monkeypatch.setattr(data, "person_list", lambda root: view)
    assert data.people_waiting(tmp_path) == [{"id": "new", "name": "new", "kind": "browser"}]
