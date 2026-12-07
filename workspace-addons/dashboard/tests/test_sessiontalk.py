"""ORCH-2204: the Chat view reads the helper's real conversation (GET /api/talk/<ticket>)."""

import json
import os
import re

import pytest

from orch_dashboard import sessiontalk

SID = "0364ced3-ceac-463a-a68d-53a565d7e9df"
OLD = "11111111-ceac-463a-a68d-53a565d7e9df"


class _NoKeys:
    """The hider of a workspace with no stored keys (the test folder is no orch home, so none is read)."""

    def hide_text(self, s):
        return s


@pytest.fixture(autouse=True)
def _no_stored_keys(monkeypatch):
    from orch import phone_results

    monkeypatch.setattr(phone_results, "value_hider", lambda root: _NoKeys())


@pytest.fixture(autouse=True)
def _lessons_installed(monkeypatch):
    """ORCH-3365: the Chat's lesson note comes from the Lessons add-on's manifest (chat_notes)."""
    from pathlib import Path

    from orch import addons, session_steps

    lessons = Path(__file__).resolve().parents[2] / "lessons"
    monkeypatch.setattr(addons, "discover", lambda: {"lessons": addons.folder_manifest(lessons)})
    monkeypatch.setitem(session_steps._NOTES, "at", float("-inf"))


def _ticket(sessions):
    return {"id": "t_abcdef", "sessions": sessions}


def _conv(tmp_path, monkeypatch, rows, sid=SID):
    d = tmp_path / "claude" / "projects" / "-ws"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{sid}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    return d / f"{sid}.jsonl"


def _load(monkeypatch, ticket):
    from orch import tickets

    monkeypatch.setattr(tickets, "load", lambda root, tid: ticket)


def test_real_turns_of_the_session_in_use_without_orch_notices(tmp_path, monkeypatch):
    sessiontalk._CACHE.clear()
    _conv(
        tmp_path,
        monkeypatch,
        [
            {
                "type": "user",
                "timestamp": "2026-11-26T09:00:00Z",
                "message": {"content": "Your task for orch ticket ORCH-1: x"},
            },
            {
                "type": "assistant",
                "timestamp": "2026-11-26T09:00:05Z",
                "message": {"content": [{"type": "text", "text": "Reading the ticket."}]},
            },
            {"type": "user", "timestamp": "2026-11-26T09:01:00Z", "message": {"content": "Use the blue one"}},
            {"type": "user", "message": {"content": "New input on orch ticket ORCH-1: hi"}},
        ],
    )
    _load(
        monkeypatch,
        _ticket(
            [
                {"agent": "claude", "id": OLD, "last_used": "2026-11-20T00:00:00Z"},
                {"agent": "claude", "id": SID, "last_used": "2026-11-26T09:00:00Z"},
            ]
        ),
    )
    d = sessiontalk.talk(tmp_path, "t_abcdef")
    assert d["available"] is True and d["more"] is False
    assert [{k: t[k] for k in ("w", "text", "at")} for t in d["turns"]] == [
        {"w": "h", "text": "Reading the ticket.", "at": "2026-11-26T09:00:05Z"},
        {"w": "y", "text": "Use the blue one", "at": "2026-11-26T09:01:00Z"},
    ]


def test_newest_turns_only_cut_and_cached(tmp_path, monkeypatch):
    sessiontalk._CACHE.clear()
    f = _conv(
        tmp_path,
        monkeypatch,
        [{"type": "assistant", "message": {"content": f"t{i} " + "x" * 5000}} for i in range(100)],
    )
    _load(monkeypatch, _ticket([{"agent": "claude", "id": SID, "last_used": "2026-11-26T09:00:00Z"}]))
    d = sessiontalk.talk(tmp_path, "t_abcdef")
    assert len(d["turns"]) == sessiontalk.TURNS and d["more"] is True
    assert d["turns"][-1]["text"].startswith("t99 ") and len(d["turns"][-1]["text"]) == sessiontalk.TEXT
    assert d["turns"][-1]["text"].endswith("…") and d["turns"][-1]["long"] is True  # Show all reads the rest
    assert sessiontalk.talk(tmp_path, "t_abcdef") is d  # the same file: no second read
    f.write_text(json.dumps({"type": "assistant", "message": {"content": "new"}}) + "\n", encoding="utf-8")
    os.utime(f, ns=(1, 2))
    assert [t["text"] for t in sessiontalk.talk(tmp_path, "t_abcdef")["turns"]] == ["new"]


def test_no_conversation_says_unavailable(tmp_path, monkeypatch):
    sessiontalk._CACHE.clear()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "none"))
    _load(monkeypatch, _ticket([{"agent": "claude", "id": SID}]))
    assert sessiontalk.talk(tmp_path, "t_abcdef")["available"] is False  # file not on this computer
    _load(monkeypatch, _ticket([{"agent": "generic", "id": SID}]))
    assert sessiontalk.talk(tmp_path, "t_abcdef")["available"] is False  # a tool that keeps none
    _load(monkeypatch, _ticket([{"agent": "claude", "id": "../../etc/passwd"}]))
    assert sessiontalk.talk(tmp_path, "t_abcdef")["available"] is False
    _load(monkeypatch, _ticket([]))
    assert sessiontalk.talk(tmp_path, "t_abcdef")["available"] is False


def test_unknown_ticket_says_unavailable(tmp_path):
    sessiontalk._CACHE.clear()
    assert sessiontalk.talk(tmp_path, "t_zzzzzz") == {"available": False, "turns": [], "more": False}


def test_secrets_in_a_turn_show_as_hidden(tmp_path, monkeypatch):
    """ORCH-2352 (security L3 of #3328): a key the helper printed never reaches the page; the rest stays."""
    sessiontalk._CACHE.clear()
    token = "ghp_" + "a1B2c3D4e5" * 4  # put together here: no token-shaped text in the repo
    stored = "zebra-" + "plum-" * 3 + "42"

    class Hide:
        def hide_text(self, s):
            return s.replace(stored, "[hidden]")

    from orch import phone_results

    monkeypatch.setattr(phone_results, "value_hider", lambda root: Hide())
    _conv(
        tmp_path,
        monkeypatch,
        [
            {"type": "assistant", "message": {"content": f"I read the file.\nThe token is {token}\nDone."}},
            {"type": "assistant", "message": {"content": "export API_KEY=" + "s3cr3t" * 4}},
            {"type": "user", "message": {"content": f"use {stored} for the shop"}},
            {"type": "assistant", "message": {"content": "First line.\n\n- one\n- two"}},
        ],
    )
    _load(monkeypatch, _ticket([{"agent": "claude", "id": SID, "last_used": "2026-11-26T09:00:00Z"}]))
    texts = [t["text"] for t in sessiontalk.talk(tmp_path, "t_abcdef")["turns"]]
    joined = "\n".join(texts)
    assert token not in joined and "s3cr3t" not in joined and stored not in joined
    assert (
        texts[0].startswith("I read the file.\n") and texts[0].endswith("\nDone.") and "[hidden]" in texts[0]
    )
    assert "[hidden]" in texts[1] and texts[2] == "use [hidden] for the shop"
    assert texts[3] == "First line.\n\n- one\n- two"  # plain text keeps its lines


def test_a_scrub_that_fails_shows_nothing_of_the_turn(tmp_path, monkeypatch):
    sessiontalk._CACHE.clear()
    from orch import phone_view

    monkeypatch.setattr(phone_view, "redact", lambda text: 1 / 0)
    _conv(tmp_path, monkeypatch, [{"type": "assistant", "message": {"content": "anything"}}])
    _load(monkeypatch, _ticket([{"agent": "claude", "id": SID, "last_used": "2026-11-26T09:00:00Z"}]))
    assert [t["text"] for t in sessiontalk.talk(tmp_path, "t_abcdef")["turns"]] == ["[hidden]"]


def test_stored_keys_that_cannot_be_read_show_no_conversation(tmp_path, monkeypatch):
    sessiontalk._CACHE.clear()
    from orch import phone_results

    monkeypatch.setattr(phone_results, "value_hider", lambda root: None)
    _conv(tmp_path, monkeypatch, [{"type": "assistant", "message": {"content": "anything"}}])
    _load(monkeypatch, _ticket([{"agent": "claude", "id": SID, "last_used": "2026-11-26T09:00:00Z"}]))
    assert sessiontalk.talk(tmp_path, "t_abcdef") == {"available": False, "turns": [], "more": False}
    assert not sessiontalk._CACHE  # asked again next time


# ---- ORCH-3273: what the helper did and what came out, under each answer ----

PR = "https://github.com/acme/app/pull/33"


def _use(cid, cmd, at="2026-12-06T10:00:00Z", name="Bash", inp=None):
    return {
        "type": "assistant",
        "timestamp": at,
        "message": {
            "content": [{"type": "tool_use", "id": cid, "name": name, "input": inp or {"command": cmd}}]
        },
    }


def _res(cid, text, err=False, at="2026-12-06T10:00:01Z"):
    return {
        "type": "user",
        "timestamp": at,
        "message": {
            "content": [{"type": "tool_result", "tool_use_id": cid, "content": text, "is_error": err}]
        },
    }


def _say(text, at="2026-12-06T10:00:09Z", uid="u-1"):
    return {
        "type": "assistant",
        "timestamp": at,
        "uuid": uid,
        "message": {"content": [{"type": "text", "text": text}]},
    }


def _steps_session(tmp_path, monkeypatch, rows):
    from orch import session_steps

    sessiontalk._CACHE.clear()
    session_steps._FILES.clear()
    _conv(tmp_path, monkeypatch, rows)
    _load(monkeypatch, _ticket([{"agent": "claude", "id": SID, "last_used": "2026-12-06T09:00:00Z"}]))
    return sessiontalk.talk(tmp_path, "t_abcdef")


def test_steps_and_results_go_with_the_answer_after_them(tmp_path, monkeypatch):
    art = tmp_path / ".orch" / "tickets" / "t_abcdef" / "artifacts"
    art.mkdir(parents=True)
    (art / "shot-1280.png").write_bytes(b"png")
    (tmp_path / "outside.png").write_bytes(b"png")
    (art / "link.png").symlink_to(tmp_path / "outside.png")
    d = _steps_session(
        tmp_path,
        monkeypatch,
        [
            {"type": "user", "timestamp": "2026-12-06T09:59:00Z", "message": {"content": "Ship it"}},
            _use("c1", "gh pr create --fill"),
            _res("c1", PR + "\n"),
            _use("c2", "cp a.png .orch/tickets/t_abcdef/artifacts/shot-1280.png"),
            _res("c2", ""),
            _use("c3", "cp a.png .orch/tickets/t_abcdef/artifacts/gone.png"),  # not there (any more): no card
            _res("c3", ""),
            _use(
                "c4", "cp a.png .orch/tickets/t_abcdef/artifacts/link.png"
            ),  # a link out of the folder: no card
            _res("c4", ""),
            _use("c5", "cp a.png .orch/tickets/t_other1/artifacts/x.png"),  # another ticket's folder: no card
            _res("c5", ""),
            _use("c6", "uv run pytest -q"),
            _res("c6", "Exit code 1\nFAILED tests/t.py::test_a\n1 failed, 3 passed in 1.0s", err=True),
            _say("The pull request is open."),
            _use("c7", "gh pr view 33"),  # the same pull request again later: shown once
            _res("c7", PR),
            _use("c8", "orch ref add t_abcdef " + PR, at="2026-12-06T10:01:00Z"),
            _res("c8", "ok", at="2026-12-06T10:01:01Z"),
            _use("c9", "sleep 100", at="2026-12-06T10:02:00Z"),
        ],
    )
    you, answer, working = d["turns"]
    assert you == {"w": "y", "text": "Ship it", "at": "2026-12-06T09:59:00Z"}
    assert answer["text"] == "The pull request is open." and len(answer["steps"]) == 6
    assert answer["out"] == [
        {"kind": "pr", "url": PR, "at": "2026-12-06T10:00:01Z"},
        {"kind": "file", "where": "artifacts", "name": "shot-1280.png", "at": "2026-12-06T10:00:01Z"},
    ]
    test = answer["steps"][-1]
    assert test["state"] == "failed" and test["test"] == {
        "passed": 3,
        "failed": 1,
        "names": ["tests/t.py::test_a"],
    }
    assert working["text"] == "" and working["working"] is True and "out" not in working
    assert [s["state"] for s in working["steps"]] == ["ok", "ok", "running"]


def test_secrets_in_steps_and_links_are_hidden(tmp_path, monkeypatch):
    token = "ghp_" + "a1B2c3D4e5" * 4
    d = _steps_session(
        tmp_path,
        monkeypatch,
        [
            _use("c1", f"curl -H 'Authorization: token {token}' https://api.example.org"),
            _res("c1", f"token={token}\nok"),
            _use("c2", "orch publish x.html"),
            _res("c2", f"https://pub.example.org/f/a?token={token}\nhttps://pub.example.org/f/b#k=abc"),
            _say("Done."),
        ],
    )
    blob = json.dumps(d)
    assert token not in blob
    (a,) = d["turns"]
    assert a["out"] == [
        {"kind": "link", "url": "https://pub.example.org/f/b#k=abc", "at": "2026-12-06T10:00:01Z"}
    ]


def test_many_steps_keep_the_failed_ones_and_count_the_rest(tmp_path, monkeypatch):
    rows = []
    for i in range(80):
        rows += [_use(f"c{i}", f"echo {i}"), _res(f"c{i}", "x", err=(i == 3))]
    d = _steps_session(tmp_path, monkeypatch, rows + [_say("Done.")])
    (a,) = d["turns"]
    assert len(a["steps"]) == sessiontalk.STEPS and a["steps_more"] == 80 - sessiontalk.STEPS
    assert a["steps"][0]["words"] == "Ran echo 3" and a["steps"][-1]["words"] == "Ran echo 79"


def test_show_all_reads_one_whole_answer(tmp_path, monkeypatch):
    long = "start " + "y" * 9000 + " end"
    d = _steps_session(tmp_path, monkeypatch, [_say(long, uid="abc-1")])
    (a,) = d["turns"]
    assert a["long"] is True and len(a["text"]) == sessiontalk.TEXT
    got = sessiontalk.turn_text(tmp_path, "t_abcdef", a["id"])
    assert got == {"found": True, "text": long}
    assert sessiontalk.turn_text(tmp_path, "t_abcdef", "nope")["found"] is False


def test_a_key_across_the_shown_line_end_is_still_hidden(tmp_path, monkeypatch):
    """The scrub runs on the whole output before a long line is cut for showing (a cut key is no key to it)."""
    token = "ghp_" + "a1B2c3D4e5" * 4
    line = "x" * (sessiontalk.LINE - 10) + " " + token
    d = _steps_session(tmp_path, monkeypatch, [_use("c1", "echo " + token), _res("c1", line), _say("Done.")])
    blob = json.dumps(d)
    assert token[:12] not in blob and "[hidden]" in d["turns"][0]["steps"][0]["cmd"]


def test_a_linked_ticket_or_artifacts_folder_gives_no_file_card(tmp_path, monkeypatch):
    """A link anywhere from the tickets folder down (the ticket folder, its artifacts folder): no card."""
    real = tmp_path / "elsewhere"
    (real / "artifacts").mkdir(parents=True)
    (real / "artifacts" / "shot.png").write_bytes(b"png")
    tickets_dir = tmp_path / ".orch" / "tickets"
    tickets_dir.mkdir(parents=True)
    (tickets_dir / "t_abcdef").symlink_to(real)
    d = _steps_session(
        tmp_path,
        monkeypatch,
        [_use("c1", "cp a.png .orch/tickets/t_abcdef/artifacts/shot.png"), _res("c1", ""), _say("Done.")],
    )
    (a,) = d["turns"]
    assert "out" not in a


def test_show_all_of_a_very_long_answer_is_cut_and_says_so(tmp_path, monkeypatch):
    """Longer than the scrub looks at: never split in parts (a key across a cut would slip); cut, keys hidden,
    and a plain line says the rest is too long."""
    token = "ghp_" + "a1B2c3D4e5" * 4
    lines = [f"line {i} " + "w" * 60 for i in range(900)]
    lines[100] = "the key " + token
    lines[600] = "-----BEGIN PRIVATE KEY-----"
    d = _steps_session(tmp_path, monkeypatch, [_say("\n".join(lines), uid="abc-2")])
    got = sessiontalk.turn_text(tmp_path, "t_abcdef", d["turns"][0]["id"])
    assert got["found"] and token not in got["text"] and "line 0 " in got["text"]
    assert "line 899" not in got["text"] and got["text"].endswith(sessiontalk.TOO_LONG)
    assert sessiontalk.SHOW_MAX == __import__("orch.phone_view").phone_view.TEXT_CUT


def test_a_step_note_reaches_the_chat_with_secrets_hidden(tmp_path, monkeypatch):
    """ORCH-3275: the Chat's own widgets read the step's note; its texts are scrubbed like the rest."""
    token = "ghp_" + "a1B2c3D4e5" * 4
    d = _steps_session(
        tmp_path,
        monkeypatch,
        [
            _use("c1", f'orch lessons add "use {token} for the shop"'),
            _res("c1", "Saved."),
            _use("c2", "orch ticket summary t_abcdef x"),
            _res("c2", "Refused: A summary is at most 200 characters."),
            _say("Done."),
        ],
    )
    assert token not in json.dumps(d)
    (a,) = d["turns"]
    assert a["steps"][0]["note"] == {
        "kind": "lesson",
        "text": "[hidden]",
    }  # hidden in its source: left out whole
    assert a["steps"][1]["note"] == {"kind": "refused", "why": "A summary is at most 200 characters."}


def test_a_note_text_is_left_out_when_its_whole_source_held_a_secret(tmp_path, monkeypatch):
    """A scrub that needs the words around a key (a label before it) runs on the whole command or line the
    note was taken from; when it hid anything there, the note's texts go as [hidden], never cut out raw."""

    class Hide:  # hides the word only next to its label, as a context-dependent scrub does
        def hide_text(self, s):
            return re.sub(r'add "plumtree9', 'add "[hidden]', s)

    from orch import phone_results

    monkeypatch.setattr(phone_results, "value_hider", lambda root: Hide())
    d = _steps_session(
        tmp_path,
        monkeypatch,
        [_use("c1", 'orch lessons add "plumtree9 opens the shop"'), _res("c1", "Saved."), _say("Done.")],
    )
    assert "plumtree9" not in json.dumps(d)
    (a,) = d["turns"]
    assert a["steps"][0]["note"] == {"kind": "lesson", "text": "[hidden]"}


def test_a_pushed_branch_is_hidden_when_the_push_output_held_a_secret(tmp_path, monkeypatch):
    """The branch of a push note is cut from git's output: a scrub that needs the words around it reads the output."""

    class Hide:
        def hide_text(self, s):
            return re.sub(r"token-for plumtree9", "token-for [hidden]", s)

    from orch import phone_results

    monkeypatch.setattr(phone_results, "value_hider", lambda root: Hide())
    out = "remote: token-for plumtree9\nTo github.com:a/b.git\n * [new branch]      plumtree9 -> plumtree9"
    d = _steps_session(
        tmp_path, monkeypatch, [_use("c1", "git push -u origin HEAD"), _res("c1", out), _say("Done.")]
    )
    (a,) = d["turns"]
    assert a["steps"][0]["note"] == {"kind": "push", "branch": "[hidden]", "new": True}
