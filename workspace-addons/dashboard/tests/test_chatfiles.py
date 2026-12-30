"""ORCH-4589: the Chat's Files and links: the paths, changes and pages a helper used, and the checked file view."""

import json
import os

import pytest

from orch_dashboard import chatfiles, sessiontalk

SID = "0364ced3-ceac-463a-a68d-53a565d7e9df"
KEY = "ghp_" + "a1B2c3D4e5" * 4


class _NoKeys:
    def hide_text(self, s):
        return s


@pytest.fixture(autouse=True)
def _no_stored_keys(monkeypatch):
    from orch import addons, phone_results, session_steps

    monkeypatch.setattr(phone_results, "value_hider", lambda root: _NoKeys())
    monkeypatch.setattr(addons, "discover", dict)
    monkeypatch.setitem(session_steps._NOTES, "at", float("-inf"))


def _use(cid, name, inp, at="2026-12-06T10:00:00Z"):
    return {
        "type": "assistant",
        "timestamp": at,
        "message": {"content": [{"type": "tool_use", "id": cid, "name": name, "input": inp}]},
    }


def _res(cid, text="ok", at="2026-12-06T10:00:01Z"):
    return {
        "type": "user",
        "timestamp": at,
        "message": {
            "content": [{"type": "tool_result", "tool_use_id": cid, "content": text, "is_error": False}]
        },
    }


def _say(text, at="2026-12-06T10:00:09Z"):
    return {
        "type": "assistant",
        "timestamp": at,
        "uuid": "u-1",
        "message": {"content": [{"type": "text", "text": text}]},
    }


def _session(tmp_path, monkeypatch, rows):
    from orch import session_steps, tickets

    sessiontalk._CACHE.clear()
    session_steps._FILES.clear()
    d = tmp_path / "claude" / "projects" / "-ws"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{SID}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    ticket = {
        "id": "t_abcdef",
        "sessions": [{"agent": "claude", "id": SID, "last_used": "2026-12-06T09:00:00Z"}],
    }
    monkeypatch.setattr(tickets, "load", lambda root, tid: ticket)


@pytest.fixture
def ws(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    (root / "forms").mkdir(parents=True)
    (root / "forms" / "signup.js").write_text("to: 'support'\n", encoding="utf-8")
    (root / "notes.md").write_text(f"# Notes\nkey {KEY}\n", encoding="utf-8")
    (root / "page.html").write_text(f"<h1>Thanks</h1><p>{KEY}</p>", encoding="utf-8")
    (root / "shot.png").write_bytes(b"\x89PNG....")
    (root / "clip.mp4").write_bytes(b"0123456789")
    (root / ".env").write_text("A=1\n", encoding="utf-8")
    (root / "secret-plan.md").write_text("x\n", encoding="utf-8")
    (root / "untouched.md").write_text("x\n", encoding="utf-8")
    (root / "bin.txt").write_bytes(b"\xff\xfe\x00bad")
    (tmp_path / "out.md").write_text("outside\n", encoding="utf-8")
    (root / "link.md").symlink_to(tmp_path / "out.md")
    (root / "linked").symlink_to(tmp_path, target_is_directory=True)
    os.link(tmp_path / "out.md", root / "hard.md")
    w = str(root)
    rows = [
        _use(
            "e1",
            "Edit",
            {
                "file_path": w + "/forms/signup.js",
                "old_string": "to: 'office'",
                "new_string": "to: 'support'",
            },
        ),
        _res("e1"),
        _use("r1", "Read", {"file_path": w + "/notes.md"}),
        _res("r1"),
        _use("r2", "Read", {"file_path": w + "/shot.png"}),
        _res("r2"),
        _use("r10", "Read", {"file_path": w + "/clip.mp4"}),
        _res("r10"),
        _use("w3", "Write", {"file_path": w + "/page.html", "content": "<h1>Thanks</h1>"}),
        _res("w3"),
        _use("r3", "Read", {"file_path": w + "/.env"}),
        _res("r3"),
        _use("r4", "Read", {"file_path": w + "/secret-plan.md"}),
        _res("r4"),
        _use("r5", "Read", {"file_path": w + "/link.md"}),
        _res("r5"),
        _use("r6", "Read", {"file_path": w + "/linked/out.md"}),
        _res("r6"),
        _use("r7", "Read", {"file_path": w + "/bin.txt"}),
        _res("r7"),
        _use("r9", "Read", {"file_path": w + "/hard.md"}),
        _res("r9"),
        _use("r8", "Read", {"file_path": str(tmp_path / "out.md")}),
        _res("r8"),
        _use("w1", "Write", {"file_path": w + "/.env", "content": "A=" + KEY}),
        _res("w1"),
        _use("w2", "Write", {"file_path": str(tmp_path / "plain.md"), "content": "outside"}),
        _res("w2"),
        _use("f1", "WebFetch", {"url": "https://docs.example.org/forms", "prompt": "read"}),
        _res("f1"),
        _use("f2", "WebFetch", {"url": f"https://x.example.org/?t={KEY}", "prompt": "read"}),
        _res("f2"),
        _say("Changed the address."),
    ]
    _session(tmp_path, monkeypatch, rows)
    return root


def test_steps_carry_the_file_the_tool_and_the_page_it_read(ws):
    d = sessiontalk.talk(ws, "t_abcdef")
    steps = d["turns"][-1]["steps"]
    by = {s["id"]: s for s in steps}
    edit = by["se1"]
    assert edit["tool"] == "Edit" and edit["file"]["path"] == "forms/signup.js" and edit["change"] is True
    assert "outside" not in edit["file"]
    out = by["sr8"]["file"]
    assert out["path"] == "out.md" and out["outside"] is True and out["key"] != by["sr5"]["file"]["key"]
    assert "change" not in by["sw1"]  # a key-like file never offers its change
    assert by["sw1"]["file"]["locked"] is True and "locked" not in edit["file"]
    assert by["sf1"]["url"] == "https://docs.example.org/forms"
    blob = json.dumps(d)
    assert 'change": "' not in blob  # the change itself is never in the talk (read on the click)


def test_a_touched_text_file_is_served(ws):
    code, body, ctype, _ = chatfiles.file(ws, "t_abcdef", "notes.md")
    data = json.loads(body)
    assert code == 200 and data["kind"] == "md" and KEY in data["text"]
    code, body, ctype, _ = chatfiles.file(ws, "t_abcdef", "shot.png")
    assert code == 200 and ctype == "image/png" and body.startswith(b"\x89PNG")


@pytest.mark.parametrize(
    "rel",
    [
        "untouched.md",
        ".env",
        "secret-plan.md",
        "link.md",
        "linked/out.md",
        "bin.txt",
        "hard.md",
        "../out.md",
        "/etc/hosts",
        "forms/../notes.md",
        "",
        "nope.md",
        "forms\\signup.js",
    ],
)
def test_every_refusal_is_the_same_404(ws, rel):
    assert chatfiles.file(ws, "t_abcdef", rel) == chatfiles.NOT_FOUND


def test_another_tickets_session_touched_nothing(ws, monkeypatch):
    from orch import tickets

    monkeypatch.setattr(tickets, "load", lambda root, tid: {"id": tid, "sessions": []})
    assert chatfiles.file(ws, "t_other1", "notes.md") == chatfiles.NOT_FOUND


def test_see_change_reads_one_steps_change_scrubbed(ws):
    code, body, _, _ = chatfiles.change(ws, "t_abcdef", "se1")
    data = json.loads(body)
    assert code == 200 and data["name"] == "forms/signup.js"
    assert data["text"] == "- to: 'office'\n+ to: 'support'"
    assert chatfiles.change(ws, "t_abcdef", "sw1") == chatfiles.NOT_FOUND  # .env
    assert chatfiles.change(ws, "t_abcdef", "sw2") == chatfiles.NOT_FOUND  # outside the workspace
    assert chatfiles.change(ws, "t_abcdef", "sr1") == chatfiles.NOT_FOUND  # a read has no change
    assert chatfiles.change(ws, "t_abcdef", "nope") == chatfiles.NOT_FOUND


def test_names_that_are_never_shown():
    for bad in [
        ".env",
        "a/.git/config",
        "id_rsa",
        "x/server.pem",
        "my-secret.md",
        "Credentials.json",
        "a/.ssh/k",
        "API_TOKEN.txt",
        "node_modules/x.js",
        "TERRAFORM.TFSTATE",
    ]:
        assert not chatfiles.allowed(bad), bad
    for ok in ["forms/signup.js", "README", "docs/plan.md"]:
        assert chatfiles.allowed(ok), ok
    assert (
        chatfiles.kind("a.svg") is None
        and chatfiles.kind("Makefile") == "text"
        and chatfiles.kind("a.mp4") == "media"
    )


def test_a_page_it_wrote_is_served_as_itself_only_raw_for_pages(ws):
    code, body, ctype, _ = chatfiles.file(ws, "t_abcdef", "page.html", raw=True)
    assert (
        code == 200 and ctype.startswith("text/html") and b"<h1>Thanks</h1>" in body and KEY.encode() in body
    )
    assert chatfiles.file(ws, "t_abcdef", "notes.md", raw=True) == chatfiles.NOT_FOUND
    assert (
        "sandbox" in chatfiles.PAGE_CSP
        and "default-src 'none'" in chatfiles.PAGE_CSP
        and "script" not in chatfiles.PAGE_CSP
    )


def test_the_dashboard_serves_it_with_its_rules(ws, monkeypatch):
    """GET /api/chat-file/<ticket> through the real server: no-store, a page under the page rule, byte ranges for
    video, the change on ?s=, one 404."""
    import http.client
    import threading

    from orch_dashboard.server import make_server

    (ws / ".orch" / "tickets").mkdir(parents=True, exist_ok=True)
    srv = make_server(ws, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def get(path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **(headers or {})})
        r = c.getresponse()
        return r.status, r.read(), {k.lower(): v for k, v in r.getheaders()}

    try:
        code, body, h = get("/api/chat-file/t_abcdef?p=page.html&raw=1")
        assert code == 200 and h["content-type"].startswith("text/html") and h["cache-control"] == "no-store"
        assert "sandbox" in h["content-security-policy"] and "script-src" not in h["content-security-policy"]
        code, body, h = get("/api/chat-file/t_abcdef?p=clip.mp4", {"Range": "bytes=2-4"})
        assert code == 206 and body == b"234" and h["content-range"] == "bytes 2-4/10"
        code, body, h = get("/api/chat-file/t_abcdef?s=se1")
        assert code == 200 and json.loads(body)["text"].startswith("- to:")
        assert get("/api/chat-file/t_abcdef?p=.env")[0] == 404
        assert get("/api/chat-file/t_abcdef?p=../out.md")[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_copy_that_can_leave_keeps_chat_links_masked():
    """ORCH-6743: the live Chat shows the real address; a published copy does not."""
    from orch_dashboard import snapshot

    url = f"https://pub.example.org/a/?token={KEY}"
    card = {"kind": "reference", "url": url, "title": url}
    state = {
        "chat": {
            "messages": [{"refs": [dict(card)]}],
            "needs_you": [{"refs": [dict(card)]}],
            "chats": [{"preview": "see " + url}],  # an older chat's line
            "days": [{"day": "2026-12-01", "last": "see " + url}],  # the History list
        },
        "ticket_chats": [{"preview": "see " + url}],
    }
    snapshot._mask_chat(state)
    assert KEY not in json.dumps(state)
