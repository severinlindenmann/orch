import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

import pytest

from orch_dashboard.data import find_workspace, load_state


def get(url, method="GET"):
    req = urllib.request.Request(url, method=method, data=b"x" if method != "GET" else None)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def test_state_reads_contract_ticket(ws):
    s = load_state(ws)
    assert s["workspace"] == "Pilatus"
    ids = {t["id"] for t in s["tickets"]}
    assert "t_7k3f9q" in ids and "t_weekly01" in ids
    assert s["skipped"] == 1  # the broken file
    t = next(t for t in s["tickets"] if t["id"] == "t_7k3f9q")
    assert t["ext"]["dashboard"] == {"pinned": True}  # unknown fields kept
    assert len(t["checklist"]) == 3 and t["questions"][0]["answer"] is None


def test_state_rev_covers_every_ticket_field(ws):
    """The page re-renders when `rev` changes: it is a hash of the whole state, so a ticket that only gets `work`
    (its separate copy) or any other field still changes it; the clock alone does not."""
    f = ws / ".orch" / "tickets" / "t_7k3f9q.json"
    before = load_state(ws)["rev"]
    assert load_state(ws)["rev"] == before
    t = json.loads(f.read_text())
    t["work"] = {"folders": [{"branch": "orch/t_7k3f9q", "base": "abc", "sub": "", "host": "m"}]}
    f.write_text(json.dumps(t))
    with_copy = load_state(ws)["rev"]
    assert with_copy != before
    t["work"]["folders"][0]["sub"] = "app"
    f.write_text(json.dumps(t))
    assert load_state(ws)["rev"] not in (before, with_copy)


def test_scheduler_is_not_a_dashboard_concept(ws):
    s = load_state(ws)
    assert "scheduler" not in s and s["addons"] == []  # no orch command, no add-ons: no trace of any add-on


def test_http_state_and_static(server):
    code, body, _h = get(server + "/api/state")
    assert code == 200 and json.loads(body)["workspace"] == "Pilatus"
    for p in (
        "/",
        "/app.js",
        "/style.css",
        "/kit/tokens.css",
        "/logo.svg",
        "/favicon.svg",
        "/favicon.ico",
        "/apple-touch-icon.png",
        "/icon-192.png",
        "/icon-512.png",
        "/icon-maskable-512.png",
        "/manifest.webmanifest",
    ):
        assert get(server + p)[0] == 200, p
    assert get(server + "/../../etc/passwd")[0] == 404
    assert get(server + "/.orch/secrets/x.json")[0] == 404


def test_read_only_server_refuses_writes(server):
    for m in ("POST", "PUT", "DELETE", "PATCH"):
        assert get(server + "/api/state", m)[0] == 405


def test_binds_loopback_only(ws):
    from orch_dashboard.server import make_server

    srv = make_server(ws, 0)
    try:
        assert srv.server_address[0] == "127.0.0.1"
    finally:
        srv.server_close()


def test_find_workspace_walks_up(ws):
    sub = ws / "a" / "b"
    sub.mkdir(parents=True)
    assert find_workspace(sub) == ws.resolve()


def test_rejects_foreign_host_header(server):
    import http.client

    port = int(server.rsplit(":", 1)[1])
    for host, want in (
        ("evil.example.com", 401),  # well-formed, no sign-in: no data (ORCH-186)
        (f"evil.example.com:{port}", 401),
        ("evil example", 421),  # malformed: misdirected
        (f"localhost:{port}", 200),
        (f"127.0.0.1:{port}", 200),
    ):
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("GET", "/api/state", headers={"Host": host})
        assert c.getresponse().status == want, host


def test_addon_endpoint_serves_only_active_tabs(ws, fake_orch):
    import threading

    from orch_dashboard.server import make_server

    srv = make_server(ws, 0, orch_bin=str(fake_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        st = json.loads(get(base + "/api/state")[1])
        assert [a["name"] for a in st["addons"]] == ["scheduler"]
        code, body, _ = get(base + "/api/addon/scheduler")
        assert code == 200 and json.loads(body)["state"] == "ok"
        assert get(base + "/api/addon/wiki")[0] == 404  # installed, not active
        # ORCH-3614: one page of a long list; a page that is no number is page 1 (the plain command)
        asked = fake_orch.parent / "asked.txt"
        assert json.loads(get(base + "/api/addon/scheduler?page=4")[1])["state"] == "ok"
        assert asked.read_text() == "4"
        asked.unlink()
        assert json.loads(get(base + "/api/addon/scheduler?page=-2")[1])["state"] == "ok"
        assert json.loads(get(base + "/api/addon/scheduler?page=x")[1])["state"] == "ok"
        assert not asked.exists()
        assert get(base + "/api/addon/..%2F..%2Fx")[0] == 404
        assert get(base + "/api/addon/scheduler", "POST")[0] == 405
        assert get(base + "/blocks.js")[0] == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_tickets_come_from_the_orch_command_when_there_is_one(ws, fake_orch):
    t = json.loads((ws / ".orch" / "tickets" / "t_7k3f9q.json").read_text())
    t["title"] = "From the command"
    (fake_orch.parent / "tickets.json").write_text(json.dumps([t]))
    src = fake_orch.read_text().replace(
        'elif a[1:] == ["view", "--json"]:',
        'elif a[:2] == ["ticket", "list"]:\n    print((d / "tickets.json").read_text())\nelif a[1:] == ["view", "--json"]:',
    )
    fake_orch.write_text(src)
    s = load_state(ws, orch_bin=str(fake_orch))
    assert [x["title"] for x in s["tickets"]] == ["From the command"]


def test_ticket_list_asks_for_finished_tickets_too(ws, fake_orch):
    """`orch ticket list` hides done/dropped unless --all: without it they vanished from the dashboard (found by e2e A12)."""
    calls = fake_orch.parent / "calls.txt"
    fake_orch.write_text(
        fake_orch.read_text().replace(
            "mode = (d", f'open({str(calls)!r}, "a").write(" ".join(a) + "\\n")\nmode = (d', 1
        )
    )
    load_state(ws, orch_bin=str(fake_orch))
    assert "ticket list --all --json" in calls.read_text()


def test_foreign_origin_never_triggers_a_pull(ws, fake_orch):
    import http.client
    import threading

    from orch_dashboard.server import make_server

    runs = fake_orch.parent / "runs.txt"
    fake_orch.write_text(
        fake_orch.read_text().replace(
            "mode = (d",
            f'open({str(runs)!r}, "a").write("x") if a[1:] == ["view", "--json"] else None\nmode = (d',
        )
    )
    srv = make_server(ws, 0, orch_bin=str(fake_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        for hdr, want in (
            ({"Origin": "https://evil.example"}, 403),
            ({"Origin": f"http://localhost:{port}"}, 403),
            ({"Sec-Fetch-Site": "cross-site"}, 403),
            ({"Origin": f"http://127.0.0.1:{port}"}, 200),
            ({}, 200),
        ):
            srv.RequestHandlerClass.keywords["puller"].forget()  # no kept view answers instead (ORCH-3584)
            c = http.client.HTTPConnection("127.0.0.1", port)
            c.request("GET", "/api/addon/scheduler", headers={"Host": f"127.0.0.1:{port}", **hdr})
            assert c.getresponse().status == want, hdr
        assert runs.read_text() == "xx"  # only the two same-origin requests ran the add-on
    finally:
        srv.shutdown()
        srv.server_close()


def test_file_proof_knows_if_it_is_on_this_computer(ws):
    import json as _json

    from orch_dashboard.data import load_tickets

    p = ws / ".orch" / "tickets" / "t_proof0001.json"
    ex = _json.loads((ws / ".orch" / "tickets" / "t_weekly01.json").read_text())
    ex.update(
        id="t_proof0001",
        checklist=[
            {
                "id": "c1",
                "text": "x",
                "done": True,
                "evidence": [
                    {"type": "file", "ref": "out/here.csv"},
                    {"type": "file", "ref": "out/gone.csv"},
                    {"type": "file", "ref": "../../outside.txt"},
                    {"type": "note", "ref": "hello"},
                ],
            }
        ],
    )
    p.write_text(_json.dumps(ex))
    (ws / "out").mkdir()
    (ws / "out" / "here.csv").write_text("a")
    (ws.parent / "outside.txt").write_text("secret")
    t = next(x for x in load_tickets(ws)[0] if x["id"] == "t_proof0001")
    ev = t["checklist"][0]["evidence"]
    assert [e.get("missing") for e in ev] == [
        False,
        True,
        True,
        None,
    ]  # outside the workspace counts as not here
    assert [e.get("size") for e in ev] == [1, None, None, None]  # the size of a file that is here


def test_file_proof_symlink_and_absolute_path_outside_the_workspace_count_as_missing(ws):
    import json as _json

    from orch_dashboard.data import load_tickets

    outside = ws.parent / "private.txt"
    outside.write_text("secret")
    (ws / "link.txt").symlink_to(outside)
    ex = _json.loads((ws / ".orch" / "tickets" / "t_weekly01.json").read_text())
    ex.update(
        id="t_proof0002",
        checklist=[
            {
                "id": "c1",
                "text": "x",
                "done": True,
                "evidence": [
                    {"type": "file", "ref": "link.txt"},
                    {"type": "file", "ref": str(outside)},
                    {"type": "file", "ref": "/etc/hosts"},
                ],
            }
        ],
    )
    (ws / ".orch" / "tickets" / "t_proof0002.json").write_text(_json.dumps(ex))
    t = next(x for x in load_tickets(ws)[0] if x["id"] == "t_proof0002")
    assert [e["missing"] for e in t["checklist"][0]["evidence"]] == [True, True, True]


def test_many_parallel_loads_never_reset(server):
    """The page fetches a dozen files at once; a small listen backlog used to reset some of them."""
    from concurrent.futures import ThreadPoolExecutor

    paths = [
        "/",
        "/app.js",
        "/style.css",
        "/helpers.js",
        "/blocks.js",
        "/kit/tokens.css",
        "/kit/components.css",
        "/kit/motion.css",
        "/kit/motion.js",
        "/kit/overlay.js",
        "/kit/components.js",
        "/kit/select.js",
        "/kit/date.js",
        "/kit/interaction.css",
        "/kit/icons.js",
        "/kit/question-card.js",
        "/api/state",
    ] * 6
    with ThreadPoolExecutor(max_workers=36) as pool:
        codes = list(pool.map(lambda p: get(server + p)[0], paths))
    assert set(codes) == {200}


# ---- Files tab: file list and safe file reads


def _get(base, path, headers=None):
    import http.client

    port = int(base.rsplit(":", 1)[1])
    c = http.client.HTTPConnection("127.0.0.1", port)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **(headers or {})})
    r = c.getresponse()
    return r.status, r.read(), dict(r.getheaders())


def _view(base, path, headers=None):
    """A ticket page as the signed-in dashboard frame opens it: /view/... is sent on to the address with the key
    (ORCH-481), which the page's own files then use."""
    code, body, h = _get(base, path, headers)
    if code != 302:
        return code, body, h
    assert re.fullmatch(r"/view/t_[a-z0-9]+/k/[0-9a-f]{16}/.+", h["Location"])
    return _get(base, h["Location"], headers)


@pytest.fixture
def art(ws, act_orch):
    import threading

    from orch_dashboard.server import make_server

    d = ws / ".orch" / "tickets" / "t_other000x"
    (d / "artifacts" / "sub").mkdir(parents=True)
    (d / "evidence").mkdir()
    (d / "files").mkdir()
    (d / "files" / "voice.m4a").write_bytes(b"0123456789")
    (d / "files" / "roof.jpg").write_bytes(b"\xff\xd8jpg")
    (d / "files" / "evil.exe").write_bytes(b"MZ")
    (d / "artifacts" / "notes.md").write_text("# hello")
    (d / "artifacts" / "page.html").write_text("<script>alert(1)</script>")
    (d / "artifacts" / "pic.png").write_bytes(b"\x89PNG")
    (d / "artifacts" / "data.json").write_text('{"a": 1}')
    (d / "artifacts" / "feed.xml").write_text("<x/>")
    (d / "artifacts" / "pic.svg").write_text("<svg onload=alert(1)/>")
    (d / "artifacts" / "sub" / "a.txt").write_text("deep")
    (d / "artifacts" / "big.txt").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
    # a 3 MB picture still shows
    (d / "artifacts" / "bigpic.png").write_bytes(b"\x89PNG" + b"x" * (3 * 1024 * 1024))
    (d / "evidence" / "proof.txt").write_text("proof")
    (ws / "secret.txt").write_text("outside")
    (d / "artifacts" / "link.txt").symlink_to(ws / "secret.txt")
    src = act_orch.read_text().replace(
        "mode = (d",
        'if a[:2] == ["ticket", "artifacts"]:\n    print(json.dumps([{"name": "notes.md", "size": 7, "mtime": "2026-11-06T16:05:00Z", "path": "x"},'
        ' {"name": "bad", "size": "x"}, {"size": 1}]))\n    sys.exit(0)\nmode = (d',
    )
    act_orch.write_text(src)
    srv = make_server(ws, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def test_artifact_list_comes_from_orch_and_drops_bad_rows(art):
    code, body, _ = _get(art, "/api/artifacts/t_other000x")
    assert code == 200 and json.loads(body) == {
        "available": True,
        "files": [{"name": "notes.md", "size": 7, "mtime": "2026-11-06T16:05:00Z"}],
        # ORCH-3603: what the phone sent, with sizes, for the chat's file rows
        "phone": [
            {"name": "evil.exe", "size": 2},
            {"name": "roof.jpg", "size": 5},
            {"name": "voice.m4a", "size": 10},
        ],
    }
    assert _get(art, "/api/artifacts/..%2fx")[0] == 404 and _get(art, "/api/artifacts/t_x")[0] == 404


def test_artifact_list_says_unavailable_when_orch_cannot_list(ws, act_orch):
    from orch_dashboard import ticketfiles

    assert ticketfiles.listing(ws, str(act_orch), "t_other000x") == {
        "available": False,
        "files": [],
        "phone": [],
    }  # the fake exits 0 with no list
    assert ticketfiles.listing(ws, None, "t_other000x")["available"] is False


def test_phone_files_list_names_and_sizes_but_no_links_dot_files_or_folders(tmp_path):
    """ORCH-3603: the chat shows the size of what a phone sent; a link (file or folder) is never followed."""
    from orch_dashboard import ticketfiles

    d = tmp_path / ".orch" / "tickets" / "t_phone0001" / "files"
    d.mkdir(parents=True)
    (d / "roof.jpg").write_bytes(b"x" * 2048)
    (d / "plan.pdf").write_bytes(b"%PDF")
    (d / ".hidden").write_text("no")
    (d / "sub").mkdir()
    (tmp_path / "secret.txt").write_text("outside")
    (d / "link.txt").symlink_to(tmp_path / "secret.txt")
    assert ticketfiles.phone_files(tmp_path, "t_phone0001") == [
        {"name": "plan.pdf", "size": 4},
        {"name": "roof.jpg", "size": 2048},
    ]
    assert (
        ticketfiles.phone_files(tmp_path, "../x") == []
        and ticketfiles.phone_files(tmp_path, "t_none00001") == []
    )
    other = tmp_path / ".orch" / "tickets" / "t_phone0002"
    other.mkdir()
    (other / "files").symlink_to(d)  # a linked folder is not listed
    assert ticketfiles.phone_files(tmp_path, "t_phone0002") == []


def test_artifact_list_from_the_real_core_for_a_ticket_with_only_artifacts(tmp_path):
    """#351: a ticket whose only files are in its artifacts folder (no evidence/, no proofs) lists them, end
    to end through the real `orch ticket artifacts --json` (a workspace made by `orch init` + `ticket new`)."""
    import os
    import subprocess
    import sys

    from orch_dashboard import ticketfiles

    command = tmp_path / "orch-core"
    src = Path(__file__).resolve().parents[3] / "workspace" / "src"
    command.write_text(
        f"#!{sys.executable}\nimport pathlib, sys\nsys.path.insert(0, {str(src)!r})\n"
        # the child trusts the faked home as this process does: else its ORCH_HOME under /tmp is refused
        f"from orch import addons\naddons.real_home = lambda: pathlib.Path({os.environ['HOME']!r})\n"
        "from orch.cli import main\nraise SystemExit(main())\n"
    )
    command.chmod(0o700)
    root = tmp_path / "Demo"
    root.mkdir()
    env = {k: v for k, v in os.environ.items() if k not in ("ORCH_ROOT", "ORCH_BIN")}

    def orch(*argv):
        r = subprocess.run(
            [str(command), *argv], check=False, cwd=root, capture_output=True, text=True, env=env
        )
        assert r.returncode == 0, r.stderr + r.stdout
        return r.stdout

    orch("init", "--yes", "--json")
    tid = json.loads(orch("ticket", "new", "Demo with files", "--json"))["id"]
    d = root / ".orch" / "tickets" / tid
    (d / "artifacts" / "sub").mkdir(parents=True)
    (d / "artifacts" / "report.md").write_text("# report")
    (d / "artifacts" / "sub" / "data.csv").write_text("a,b\n")
    assert not (d / "evidence").exists()
    got = ticketfiles.listing(root, str(command), tid)
    assert got["available"] is True
    assert sorted(f["name"] for f in got["files"]) == ["report.md", "sub/data.csv"]
    assert {f["name"]: f["size"] for f in got["files"]} == {"report.md": 8, "sub/data.csv": 4}
    assert all(f["mtime"] for f in got["files"])


def test_files_are_shown_as_text_or_picture_only(art):
    q = "/api/file?t=t_other000x&k=artifacts&n="
    code, body, h = _get(art, q + "notes.md")
    assert (
        code == 200
        and body == b"# hello"
        and h["Content-Type"].startswith("text/plain")
        and h["X-Content-Type-Options"] == "nosniff"
    )
    assert "sandbox" in h["Content-Security-Policy"]
    code, body, h = _get(art, q + "page.html")  # a page is text, never a page
    assert code == 200 and h["Content-Type"].startswith("text/plain")
    assert _get(art, q + "pic.png")[2]["Content-Type"] == "image/png"
    assert _get(art, q + "pic.png")[2]["X-Content-Type-Options"] == "nosniff"
    for name in ("data.json", "feed.xml"):  # never served with their own type
        h = _get(art, q + name)[2]
        assert h["Content-Type"].startswith("text/plain") and h["X-Content-Type-Options"] == "nosniff"
    h = _get(art, q + "pic.svg")[2]  # an svg is a picture, and even opened by itself it cannot run code
    assert h["Content-Type"] == "image/svg+xml" and "sandbox" in h["Content-Security-Policy"]
    assert _get(art, q + "sub/a.txt")[1] == b"deep"
    assert _get(art, "/api/file?t=t_other000x&k=evidence&n=proof.txt")[1] == b"proof"
    assert _get(art, q + "pic.svg&dl=1")[2]["Content-Disposition"].startswith("attachment")
    assert _get(art, q + "big.txt")[0] == 413
    # a picture over 2 MB is shown (up to the 25 MB upload limit)
    assert _get(art, q + "bigpic.png")[0] == 200


@pytest.mark.parametrize(
    "q",
    [
        "t=t_other000x&k=artifacts&n=../../../../secret.txt",
        "t=t_other000x&k=artifacts&n=link.txt",
        "t=t_other000x&k=artifacts&n=/etc/passwd",
        "t=t_other000x&k=artifacts&n=sub/../notes.md",
        "t=t_other000x&k=artifacts&n=..%5csecret",
        "t=t_other000x&k=tickets&n=../t_other000x.json",
        "t=..&k=artifacts&n=notes.md",
        "t=t_other000x&k=artifacts&n=",
        "t=t_other000x&k=artifacts&n=nothere.txt",
        "t=t_other000x&k=artifacts&n=notes.md%00.png",
        "t=t_other000x&k=artifacts&n=sub",
    ],
)
def test_file_reads_cannot_leave_the_ticket_folders(art, q):
    assert _get(art, "/api/file?" + q)[0] in (404, 400)


def test_a_linked_folder_is_not_followed(art, ws, tmp_path):
    d = ws / ".orch" / "tickets" / "t_other000x"
    out = tmp_path / "elsewhere"
    out.mkdir()
    (out / "x.txt").write_text("leak")
    (d / "linked").symlink_to(out)
    import shutil

    shutil.rmtree(d / "evidence")
    (d / "evidence").symlink_to(out)
    assert _get(art, "/api/file?t=t_other000x&k=evidence&n=x.txt")[0] == 404


def test_file_reads_refuse_foreign_origins(art):
    assert (
        _get(art, "/api/file?t=t_other000x&k=artifacts&n=notes.md", {"Sec-Fetch-Site": "cross-site"})[0]
        == 403
    )
    assert _get(art, "/api/artifacts/t_other000x", {"Sec-Fetch-Site": "cross-site"})[0] == 403


def test_hard_links_and_pipes_are_not_served(art, ws):
    import os

    d = ws / ".orch" / "tickets" / "t_other000x" / "artifacts"
    os.link(ws / "secret.txt", d / "hard.txt")
    assert _get(art, "/api/file?t=t_other000x&k=artifacts&n=hard.txt")[0] == 404
    if hasattr(os, "mkfifo"):
        os.mkfifo(d / "pipe.txt")
        assert (
            _get(art, "/api/file?t=t_other000x&k=artifacts&n=pipe.txt")[0] == 404
        )  # answers at once, no hang


def test_file_reads_go_through_the_one_core_reader():
    src = (Path(__file__).resolve().parents[1] / "src" / "orch_dashboard" / "ticketfiles.py").read_text()
    assert "safefile.read_ticket_file" in src and "os.open" not in src and "lstat" not in src


def test_phone_files_are_shown_and_a_voice_note_plays_with_byte_ranges(art):
    q = "/api/file?t=t_other000x&k=files&n="
    code, body, h = _get(art, q + "voice.m4a")
    assert (
        code == 200
        and h["Content-Type"] == "audio/mp4"
        and h["Accept-Ranges"] == "bytes"
        and body == b"0123456789"
    )
    code, body, h = _get(art, q + "voice.m4a", {"Range": "bytes=2-4"})
    assert code == 206 and body == b"234" and h["Content-Range"] == "bytes 2-4/10"
    assert _get(art, q + "roof.jpg")[2]["Content-Type"] == "image/jpeg"
    assert _get(art, q + "evil.exe")[0] == 404  # not shown inline
    assert _get(art, q + "evil.exe&dl=1")[2]["Content-Disposition"].startswith("attachment")
    assert _get(art, q + "../notes.md")[0] in (404, 400)
    assert _get(art, "/api/file?t=t_other000x&k=audio&n=voice.m4a")[0] == 404


def test_general_conversation_is_in_the_state_but_never_a_ticket(ws):
    from orch_dashboard.data import load_state

    t = ws / ".orch" / "tickets"
    skipped = load_state(ws)["skipped"]
    g = {
        "schema": "orch.ticket/1",
        "id": "t_general01",
        "title": "General",
        "general": True,
        "status": "open",
        "created_at": "2026-11-06T10:00:00Z",
        "updated_at": "2026-11-06T10:05:00Z",
        "checklist": [],
        "refs": [],
        "questions": [],
        "history": [
            {"at": "2026-11-06T10:00:00Z", "by": "x", "via": "cli", "text": "Created"},
            {
                "at": "2026-11-06T10:05:00Z",
                "by": "human:anna",
                "via": "phone",
                "text": "From Anna: hello",
                "chat_message": True,
            },
        ],
    }
    (t / "t_general01.json").write_text(json.dumps(g))
    st = load_state(ws)
    assert all(x["id"] != "t_general01" for x in st["tickets"]) and st["skipped"] == skipped
    assert st["general"]["id"] == "t_general01" and [h["text"] for h in st["general"]["history"]] == [
        "From Anna: hello"
    ]
    assert load_state(ws, with_addons=False)["general"] is None


def test_refs_carry_the_phone_artifact_id_rev_and_kind(ws):
    from orch_dashboard.data import add_artifact_marks

    t = {
        "refs": [{"url": "https://example.com/org/repo/pull/7"}, {"url": "https://x.example/f/abc123"}],
        "checklist": [{"evidence": [{"type": "commit", "ref": "https://github.com/o/r/commit/abcdef1234"}]}],
    }
    add_artifact_marks([t])
    assert t["art"]["https://x.example/f/abc123"]["kind"] == "html"
    assert t["art"]["https://github.com/o/r/commit/abcdef1234"]["kind"] == "commit"
    assert t["art"]["https://example.com/org/repo/pull/7"]["id"].startswith("a_")


def test_malformed_ticket_data_never_breaks_the_artifact_marks():
    from orch_dashboard.data import add_artifact_marks

    ts = [
        {
            "refs": "x",
            "checklist": [1, {"evidence": "no"}, {"evidence": [3, {"type": "pr", "ref": "http://[bad"}]}],
        },
        {"refs": [5, {"url": "http://[bad"}, {"url": "https://ok.example/f/zz"}], "checklist": None},
    ]
    add_artifact_marks(ts)
    assert ts[0]["art"] == {} and ts[1]["art"]["https://ok.example/f/zz"]["kind"] == "html"


@pytest.mark.parametrize(
    "rng,code",
    [
        ("bytes=20-30", 416),
        ("bytes=-", 200),
        ("bytes=a-b", 200),
        ("bytes=5-2", 200),
        ("bytes=0-99999999999999999999", 200),
        ("bytes=-3", 206),
        ("bytes=8-", 206),
    ],
)
def test_range_edge_cases_never_crash(art, rng, code):
    r = _get(art, "/api/file?t=t_other000x&k=files&n=voice.m4a", {"Range": rng})
    assert r[0] == code
    if code == 416:
        assert r[2]["Content-Range"] == "bytes */10"


@pytest.mark.parametrize(
    "path", ["../../etc/passwd", ".orch/secrets/x", ".git/config", "link.txt", "/etc/passwd"]
)
def test_ref_file_rejects_unsafe_stored_paths(ws, path):
    from orch_dashboard.reffiles import read

    outside = ws.parent / "private.txt"
    outside.write_text("secret")
    (ws / "link.txt").symlink_to(outside)
    ticket = ws / ".orch/tickets/t_weekly01.json"
    data = json.loads(ticket.read_text())
    data["refs"] = [{"kind": "file", "path": path}]
    ticket.write_text(json.dumps(data))
    assert read(ws, "t_weekly01", "1")[0] == 404


def test_ref_file_types_size_local_and_index(ws):
    from orch_dashboard.reffiles import read

    ticket = ws / ".orch/tickets/t_weekly01.json"
    data = json.loads(ticket.read_text())
    for name, content, status in [
        ("notes.md", b"# Hello", 200),
        ("page.html", b"<script>x</script>", 415),
        ("pic.svg", b"<svg/>", 415),
        ("pic.png", b"\x89PNG", 200),
        ("large.txt", b"a" * (512 * 1024 + 1), 404),
    ]:
        (ws / name).write_bytes(content)
        data["refs"] = [{"kind": "file", "path": name}]
        ticket.write_text(json.dumps(data))
        assert read(ws, "t_weekly01", "1")[0] == status
    for n in ("0", "-1", "2", "x"):
        assert read(ws, "t_weekly01", n)[0] == 404
    data["refs"] = [{"kind": "file", "path": "notes.md", "local": True}]
    ticket.write_text(json.dumps(data))
    assert read(ws, "t_weekly01", "1")[0] == 404


def test_proof_copy_says_when_the_project_file_changed_since(ws, server):
    """ORCH-1874: the Result shows the copy a step saved; when the file in the project differs now, the
    proof says `changed` and the current file can be read (only that recorded `source`)."""
    from orch_dashboard import data
    from orch_dashboard.reffiles import read_source

    tid, ev_dir = "t_weekly01", ws / ".orch/tickets/t_weekly01/evidence"
    ev_dir.mkdir(parents=True)
    (ev_dir / "welcome.md").write_text("Hi there!")
    (ws / "welcome.md").write_text("Hi there!")
    ev = {"type": "file", "ref": f".orch/tickets/{tid}/evidence/welcome.md", "source": "welcome.md"}
    ticket = ws / f".orch/tickets/{tid}.json"
    rec = json.loads(ticket.read_text())
    rec["checklist"] = [{"id": "c1", "text": "Write it", "done": True, "evidence": [ev]}]
    ticket.write_text(json.dumps(rec))

    def marked():
        t = {"id": tid, "checklist": [{"evidence": [dict(ev, changed=True)]}]}
        data._mark_missing_proofs(ws, t)
        return t["checklist"][0]["evidence"][0].get("changed")

    assert marked() is None  # same text: no hint, and a stored `changed` is never trusted
    (ws / "welcome.md").write_text("Dear visitor.")
    assert marked() is True
    assert read_source(ws, tid, "welcome.md")[:2] == (200, b"Dear visitor.")
    assert _get(server, f"/api/ref-file?ticket={tid}&evidence=welcome.md")[:2] == (200, b"Dear visitor.")
    for name in ("other.md", "../welcome.md", ""):
        assert read_source(ws, tid, name)[0] == 404


def test_current_file_too_big_to_preview_is_not_called_gone(ws, server):
    """ORCH-2009: a changed source over the preview limit still exists; say it is too big and where to open it.
    Only a source that is really gone gets "not in the project any more"."""
    from orch_dashboard.reffiles import read_source

    tid, ev_dir = "t_weekly01", ws / ".orch/tickets/t_weekly01/evidence"
    ev_dir.mkdir(parents=True)
    (ev_dir / "welcome.md").write_text("Hi there!")
    ev = {"type": "file", "ref": f".orch/tickets/{tid}/evidence/welcome.md", "source": "welcome.md"}
    ticket = ws / f".orch/tickets/{tid}.json"
    rec = json.loads(ticket.read_text())
    rec["checklist"] = [{"id": "c1", "text": "Write it", "done": True, "evidence": [ev]}]
    ticket.write_text(json.dumps(rec))
    url = f"/api/ref-file?ticket={tid}&evidence=welcome.md"

    (ws / "welcome.md").write_bytes(b"x" * 524288)
    assert read_source(ws, tid, "welcome.md")[0] == 200
    (ws / "welcome.md").write_bytes(b"x" * 524289)
    code, body, headers = _get(server, url)
    assert (
        code == 413
        and body == b"This file is too big to show here. Open welcome.md in your project to see it."
    )
    assert headers["Content-Type"].startswith("text/plain")
    (ws / "welcome.md").unlink()
    assert _get(server, url)[:2] == (404, b"This file is not in the project any more.")


def test_ref_file_headers_and_foreign_origin(ws, server):
    ticket = ws / ".orch/tickets/t_weekly01.json"
    data = json.loads(ticket.read_text())
    data["refs"] = [{"kind": "file", "path": "notes.md"}]
    ticket.write_text(json.dumps(data))
    (ws / "notes.md").write_text("# Hello")
    path = "/api/ref-file?ticket=t_weekly01&n=1"
    code, body, headers = _get(server, path)
    assert code == 200 and body == b"# Hello"
    assert headers["Content-Type"].startswith("text/plain")
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Content-Disposition"] == "inline"
    assert "sandbox" in headers["Content-Security-Policy"]
    assert _get(server, path, {"Origin": "https://foreign.example"})[0] == 403


def test_events_send_the_first_rev_and_one_after_a_change(ws, server):
    import http.client

    # The read waits for the real event, up to 15 s (the ping interval). The change goes through the state
    # cache: the page is told when the new copy is built, which took over a second on a busy CI machine
    # (ORCH-3225). How fast that is, is the perf check's job (R8.3: never an absolute number in a test).
    c = http.client.HTTPConnection("127.0.0.1", int(server.rsplit(":", 1)[1]), timeout=15)
    c.request("GET", "/api/events")
    r = c.getresponse()
    try:
        assert r.status == 200
        assert r.getheader("X-Accel-Buffering") == "no"
        assert r.getheader("Cache-Control") == "no-store"
        assert r.readline() == b"event: rev\n"
        first = r.readline()
        assert first.startswith(b"data: ")
        assert r.readline() == b"\n"
        (ws / ".orch/tickets/t_new00001.json").write_text("{}")
        assert r.readline() == b"event: rev\n"
        assert r.readline() != first
    finally:
        r.close()
        c.close()


def test_chat_words_come_line_by_line_and_only_for_a_person(ws, server, monkeypatch):
    """ORCH-7021: GET /api/chat/words sends the helper's text again each time it grew."""
    import http.client

    from orch import hider, livewords, phone_results, tickets

    from orch_dashboard import chatwords

    monkeypatch.setattr(phone_results, "value_hider", lambda root: hider.Hider({}))  # no saved keys
    gid = tickets.ensure_general(ws, "human:marco")
    livewords.begin(ws, gid, "r_abcd1234", [{"id": "p_abcdefghijklmnop", "by": "human:marco"}])
    assert _get(server, "/api/chat/words", {"Origin": "https://foreign.example"})[0] == 403
    c = http.client.HTTPConnection("127.0.0.1", int(server.rsplit(":", 1)[1]), timeout=15)
    c.request("GET", "/api/chat/words")
    r = c.getresponse()

    def told():
        line = r.readline()
        assert line.startswith(b"data: ") and r.readline() == b"\n"
        return json.loads(line[6:])

    try:
        assert r.status == 200 and r.getheader("X-Accel-Buffering") == "no"
        first = told()
        assert first.pop("at") > 0
        assert first == {"to": ["m_abcdefghijklmnop"], "text": "", "saved": None}
        for i, words in enumerate(("First line.\n", "Second.")):
            livewords.piece(
                ws, gid, "r_abcd1234", {"message_id": "a", "index": i, "delta": words, "final": i == 1}
            )
            assert told()["text"] == ("First line." if i == 0 else "First line.\nSecond.")
        key = {"message_id": "b", "index": 0, "delta": "key AKIA" + "IOSFODNN7EXAMPLE", "final": True}
        livewords.piece(ws, gid, "r_abcd1234", key)
        assert told()["text"].endswith("(hidden: looks like a secret)")
        monkeypatch.setattr(phone_results, "value_hider", lambda root: None)  # not checked: none is shown
        livewords.piece(
            ws, gid, "r_abcd1234", {"message_id": "c", "index": 0, "delta": "More.", "final": True}
        )
        assert told()["text"] == ""
        livewords.saved(ws, gid, "m_ponmlkjihgfedcba")
        assert told()["saved"] == "m_ponmlkjihgfedcba"
    finally:
        r.close()
        c.close()
    monkeypatch.setattr(chatwords, "_places", __import__("threading").BoundedSemaphore(1))
    assert chatwords.join() and _get(server, "/api/chat/words")[0] == 503


def test_events_origin_and_client_cap(server):
    import http.client

    assert _get(server, "/api/events", {"Origin": "https://foreign.example"})[0] == 403
    connections = []
    responses = []
    try:
        for _ in range(20):
            c = http.client.HTTPConnection("127.0.0.1", int(server.rsplit(":", 1)[1]), timeout=2)
            connections.append(c)
            c.request("GET", "/api/events")
            r = c.getresponse()
            responses.append(r)
            assert r.status == 200
            assert r.readline() == b"event: rev\n"
        assert _get(server, "/api/events")[0] == 503
    finally:
        for r in responses:
            r.close()
        for c in connections:
            c.close()


def test_shared_watcher_cap_changes_and_stops(ws):

    from orch_dashboard.events import Revisions

    revisions = Revisions(ws)
    assert all(revisions.join() for _ in range(20))
    watcher = revisions.thread
    assert not revisions.join()
    old = revisions.rev
    (ws / ".orch/tickets/new.json").write_text("{}")

    def seen():  # wake the watcher from its rest (8x one look, over a second on a busy CI machine: ORCH-3284)
        revisions.condition.notify_all()
        return revisions.rev != old

    # the limit is a ceiling for a stuck watcher, not a speed check (R8.3: that is the perf check's job)
    with revisions.condition:
        assert revisions.condition.wait_for(seen, timeout=15)
    for _ in range(20):
        revisions.leave()
    watcher.join(timeout=15)
    assert not watcher.is_alive() and revisions.thread is None


def test_event_and_ref_routes_enforce_origin_and_host_without_a_listener(ws):
    """Exercise routing before opening a stream; no listening socket needed."""
    from orch_dashboard.server import Handler

    for path in ("/api/events", "/api/ref-file?ticket=t_weekly01&n=1"):
        for headers, expected in [
            ({"Host": "foreign.example"}, 401),
            ({"Host": "localhost:8420", "Origin": "https://foreign.example"}, 403),
            ({"Host": "localhost:8420", "Sec-Fetch-Site": "cross-site"}, 403),
        ]:
            handler = object.__new__(Handler)
            handler.path, handler.headers, handler.root = path, headers, ws
            sent = []
            handler._send = lambda *args, sent=sent, **kw: sent.append(args)
            handler.do_GET()
            assert sent[0][0] == expected


def test_a_ticket_page_link_on_a_remote_address_without_sign_in_goes_to_the_sign_in(ws):
    """ORCH-3164: a ticket page opened as a tab on another address has no sign-in cookie. It is sent to the
    dashboard's own sign-in (which returns to the ticket), not left on a terminal hint. A frame keeps the 401."""
    from orch_dashboard.server import Handler

    path = "/view/t_8sp3ol/k/0e0fe39337575a47/artifacts/travel-budget/c.html"
    for extra, code, where in [
        ({"Sec-Fetch-Dest": "document"}, 302, "/#ticket/t_8sp3ol"),
        ({"Accept": "text/html,*/*"}, 302, "/#ticket/t_8sp3ol"),
        ({"Sec-Fetch-Dest": "iframe"}, 401, None),
        ({}, 401, None),
    ]:
        handler = object.__new__(Handler)
        handler.path, handler.root = path, ws
        handler.headers = {"Host": "ws-personal.internal.example.io", **extra}
        sent = []
        handler._send = lambda *args, sent=sent, **kw: sent.append(args)
        handler.do_GET()
        assert sent[0][0] == code
        if where:
            assert sent[0][3]["Location"] == where


def test_event_handler_flushes_initial_and_changed_revision_without_a_listener(ws):
    import threading
    from types import SimpleNamespace

    from orch_dashboard.events import Revisions
    from orch_dashboard.server import Handler

    revisions = Revisions(ws)
    frames = []
    initial, changed = threading.Event(), threading.Event()

    class Writer:
        def write(self, frame):
            frames.append(frame)
            if len(frames) == 1:
                initial.set()
            else:
                changed.set()
                raise BrokenPipeError

        def flush(self):
            pass

    handler = object.__new__(Handler)
    handler.server = SimpleNamespace(revisions=revisions)
    handler.wfile = Writer()
    handler.send_response = lambda *a: None
    handler.send_header = lambda *a: None
    handler.end_headers = lambda: None
    thread = threading.Thread(target=handler._events)
    thread.start()
    try:
        assert initial.wait(10)
        (ws / ".orch/tickets/new.json").write_text("{}")
        # the watcher rests 16 times as long as its last look took: on a busy runner that is over a second
        assert changed.wait(10)
        assert frames[0].startswith(b"event: rev\ndata: ")
        assert frames[0] != frames[1]
    finally:
        revisions.close()
        thread.join(10)
    assert revisions.clients == 0


def test_links_shape_and_origin(act_server, act_orch, ws):
    import http.client

    script = act_orch.read_text()
    pos = script.index("\n") + 1
    script = (
        script[:pos]
        + """import sys, json
if sys.argv[1:3] == ["addon", "list"]:
    print('[{"name":"publish","active":true}]'); sys.exit(0)
if sys.argv[1:3] == ["publish", "whoami"]:
    print('{"id":"w_local"}'); sys.exit(0)
if sys.argv[1:3] == ["publish", "list"]:
    print(json.dumps({"files":[{"id":"f_a","name":"Report","size":3,"expires_at":"2020-01-01T00:00:00Z","url":"https://example.test/f/a","key":"secretsecretsecret1"},{"id":"f_b","name":"Other","size":4,"expires_at":None,"url":"https://example.test/f/b"}],"apps":[{"token":"hidden"}]})); sys.exit(0)
"""
        + script[pos:]
    )
    act_orch.write_text(script)
    secrets = ws / ".orch" / "secrets"
    secrets.mkdir(parents=True, exist_ok=True)
    (secrets / "publish.json").write_text(
        json.dumps({"url": "https://example.test", "workspace": "w", "token": "t"})
    )
    code, body, _ = get(act_server + "/api/links")
    assert code == 200
    rows = json.loads(body)["links"]
    assert rows[0] == {
        "id": "f_a",
        "name": "Report",
        "size": 3,
        "expires_at": "2020-01-01T00:00:00Z",
        "expired": True,
        "link": "https://example.test/f/f_a#k=secretsecretsecret1",
        "copy": True,
    }
    assert rows[1]["link"] is None and rows[1]["copy"] is False  # no saved key
    assert "hidden" not in body.decode() and '"key"' not in body.decode()
    c = http.client.HTTPConnection("127.0.0.1", int(act_server.rsplit(":", 1)[1]))
    c.request("GET", "/api/links", headers={"Origin": "https://evil.example"})
    assert c.getresponse().status == 403


def _links_with(act_server, act_orch, ws, saved, files):
    script = act_orch.read_text()
    pos = script.index("\n") + 1
    script = (
        script[:pos]
        + "import sys, json\n"
        + 'if sys.argv[1:3] == ["addon", "list"]:\n    print(\'[{"name":"publish","active":true}]\'); sys.exit(0)\n'
        + 'if sys.argv[1:3] == ["publish", "whoami"]:\n    print(\'{"id":"w_local"}\'); sys.exit(0)\n'
        + f'if sys.argv[1:3] == ["publish", "list"]:\n    print(json.dumps({{"files": {files!r}}})); sys.exit(0)\n'
        + script[pos:]
    )
    act_orch.write_text(script)
    secrets = ws / ".orch" / "secrets"
    secrets.mkdir(parents=True, exist_ok=True)
    (secrets / "publish.json").write_text(json.dumps({**saved, "workspace": "w", "token": "t"}))
    return json.loads(get(act_server + "/api/links")[1])["links"]


FILE = {"id": "f_a", "name": "R", "size": 3, "expires_at": None, "key": "secretsecretsecret1"}


def test_a_link_never_uses_an_address_the_server_supplies(act_server, act_orch, ws):
    rows = _links_with(
        act_server,
        act_orch,
        ws,
        {"url": "https://pub.example.test"},
        [{**FILE, "url": "https://evil.example/f/x"}],
    )
    assert rows[0]["link"] == "https://pub.example.test/f/f_a#k=secretsecretsecret1"
    rows = _links_with(act_server, act_orch, ws, {}, [{**FILE, "url": "https://evil.example/f/x"}])
    assert rows[0]["link"] is None and rows[0]["copy"] is False  # no saved address: no link


def test_a_plain_link_has_no_key_and_ends_in_the_name(act_server, act_orch, ws):
    """ORCH-5069: built here from the saved address, like every other link."""
    f = {"id": "f_a", "name": "Buch 1/ü.pdf", "raw": True, "url": "https://evil.example/d/x"}
    rows = _links_with(act_server, act_orch, ws, {"url": "https://pub.example.test"}, [f])
    assert rows[0]["link"] == "https://pub.example.test/d/f_a/Buch%201%2F%C3%BC.pdf" and rows[0]["copy"]


def test_a_saved_sub_path_is_kept_and_odd_addresses_are_refused(act_server, act_orch, ws):
    rows = _links_with(act_server, act_orch, ws, {"url": "https://pub.example.test/orch/"}, [FILE])
    assert rows[0]["link"] == "https://pub.example.test/orch/f/f_a#k=secretsecretsecret1"
    # self-hosted on localhost or a LAN address, TLS optional: http is fine, exactly the saved base
    rows = _links_with(act_server, act_orch, ws, {"url": "http://192.168.1.20:8080"}, [FILE])
    assert rows[0]["link"] == "http://192.168.1.20:8080/f/f_a#k=secretsecretsecret1"
    for bad in (
        "https://user@pub.example.test",
        "https://pub.example.test/a?x=1",
        "https://pub.example.test/a b",
    ):
        assert _links_with(act_server, act_orch, ws, {"url": bad}, [FILE])[0]["link"] is None


def test_links_off(server):
    assert json.loads(get(server + "/api/links")[1]) == {"links": [], "apps": []}


def test_state_preserves_started(ws):
    path = ws / ".orch" / "tickets" / "t_7k3f9q.json"
    ticket = json.loads(path.read_text())
    ticket.update(status="ready", started=True)
    path.write_text(json.dumps(ticket))
    result = next(t for t in load_state(ws)["tickets"] if t["id"] == ticket["id"])
    assert result["started"] is True
    assert result["status"] == "ready"


def test_standalone_fallback_shows_a_raw_done_as_review(tmp_path):
    """Without the orch core nothing can verify a signed verdict (V1): a raw `done` file reads as Review."""
    from orch_dashboard import data

    folder = tmp_path / ".orch" / "tickets"
    folder.mkdir(parents=True)
    t = json.loads((Path(__file__).parents[3] / "contracts" / "review" / "ticket.example.json").read_text())
    t.update(id="t_abc123", title="Export", status="done")
    (folder / "t_abc123.json").write_text(json.dumps(t))
    tickets, _skipped = data.load_tickets(tmp_path, orch_bin=None)
    assert [(x["id"], x["status"], x["verdict_needed"]) for x in tickets] == [("t_abc123", "review", True)]


def test_links_say_so_when_the_sharing_server_cannot_be_reached(monkeypatch, tmp_path):
    from orch_dashboard import data

    monkeypatch.setattr(data, "publish_connected", lambda root, orch_bin: True)
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: None)  # `orch publish list` failed
    assert data.load_links(tmp_path, "orch") == {"links": [], "apps": [], "unreachable": True}
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: {"files": []})
    assert data.load_links(tmp_path, "orch") == {"links": [], "apps": []}


def test_links_with_publish_down_never_wait_for_its_retries(monkeypatch, tmp_path):
    """ORCH-5704: `publish whoami` tries for many seconds while publish is down, so the page stood on Loading for 15 s.
    The quick list says it at once; whoami is asked only when the list gave nothing (publish off or not connected)."""
    from orch_dashboard import data

    file = {"id": "f_abc123", "name": "lunch-menu.txt", "size": 3, "expires_at": None}
    asked = []

    def run_orch(orch_bin, args, root, timeout=5.0):
        asked.append(args[:2])
        if args[:2] == ["publish", "list"]:
            return {"files": [file], "apps": [], "unreachable": True, "as_of": None}
        raise AssertionError(f"asked {args} while publish is down")

    monkeypatch.setattr(data, "run_orch", run_orch)
    out = data.load_links(tmp_path, "orch")
    assert out["unreachable"] is True and [f["name"] for f in out["links"]] == ["lunch-menu.txt"]
    assert asked == [["publish", "list"]]


def test_links_with_no_publish_server_at_the_saved_address_come_in_time(ws, monkeypatch):
    """ORCH-5704: the core's own publish calls, with nothing at the saved address: under 3 seconds, marked
    unreachable (whoami, with its retries, took longer than that alone)."""
    import socket
    import time

    from orch import publish
    from orch.errors import Refused

    from orch_dashboard import data

    with socket.socket() as s:  # a port nothing listens on once this is closed
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    secrets = ws / ".orch" / "secrets"
    secrets.mkdir(parents=True, exist_ok=True)
    saved = {"url": f"http://127.0.0.1:{port}", "workspace": "ws_abcdef0123", "token": "t"}
    (secrets / "publish.json").write_text(json.dumps(saved))
    core = {
        "addon list": lambda: [{"name": "publish", "active": True}],
        "publish whoami": lambda: publish.whoami(ws),
        "publish list": lambda: publish.list_all(ws, publish.VIEW_TIMEOUT, quick=True),
    }

    def run_orch(orch_bin, args, root, timeout=5.0):
        try:
            return core[" ".join(args[:2])]()
        except Refused:
            return None

    monkeypatch.setattr(data, "run_orch", run_orch)
    start = time.monotonic()
    out = data.load_links(ws, "orch")
    took = time.monotonic() - start
    assert out == {"links": [], "apps": [], "unreachable": True}, f"after {took:.1f} s"
    assert took < 3, f"{took:.1f} s"


def test_links_keep_the_last_list_when_one_read_gets_no_answer(monkeypatch, tmp_path):
    """ORCH-3641: a read cut off on a busy computer shows the list read before (marked unreachable), never an
    empty Publish page; once publish is turned off the kept list is gone."""
    from orch_dashboard import data

    connected = [True]
    monkeypatch.setattr(data, "publish_connected", lambda root, orch_bin: connected[0])
    file = {"id": "f_abc123", "name": "lunch-menu.txt", "size": 3, "expires_at": None, "pinned": True}
    seen = []
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: seen.append(k.get("timeout")) or {"files": [file]})
    first = data.load_links(tmp_path, "orch")
    assert [f["name"] for f in first["links"]] == ["lunch-menu.txt"] and "unreachable" not in first
    assert seen == [data.LINKS_TIMEOUT]
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: None)  # cut off: no answer in time
    again = data.load_links(tmp_path, "orch")
    assert again == {**first, "unreachable": True}
    connected[0] = False
    assert data.load_links(tmp_path, "orch") == {"links": [], "apps": []}
    connected[0] = True
    assert data.load_links(tmp_path, "orch") == {"links": [], "apps": [], "unreachable": True}


TOKEN = "viewtokenviewtoken12"


def test_links_carry_each_app_with_its_private_link(monkeypatch, tmp_path):
    """ORCH-2465: the Publish page lists apps too; an app that needs its private link carries it (the view token
    saved on this computer), so Copy link gives a link that opens. Only an address of this app is kept."""
    from orch_dashboard import data

    apps = [
        {
            "name": "rust-test",
            "stack": "docker",
            "status": "running",
            "awake": False,
            "reach": "public",
            "auth": True,
            "expires_at": None,
            "url": "https://pub.example.test/a/rust-test",
            "link": f"https://pub.example.test/a/rust-test/?token={TOKEN}",
        },
        {
            "name": "open-app",
            "status": "stopped",
            "reach": "private",
            "auth": False,
            "expires_at": "2026-12-01T00:00:00Z",
            "url": "https://private.example.test/a/open-app",
        },
        {"name": "steered", "status": "running", "auth": False, "url": "https://evil.example/x"},
        {"name": "Bad Name", "url": "https://pub.example.test/a/Bad Name"},
        {"name": "no-key", "status": "running", "auth": True, "url": "https://pub.example.test/a/no-key"},
        {"name": "nested", "auth": False, "url": "https://pub.example.test/a/other/a/nested"},
        {"name": "elsewhere", "reach": "public", "auth": False, "url": "https://other.example/a/elsewhere"},
        "not a row",
    ]
    monkeypatch.setattr(data, "publish_connected", lambda root, orch_bin: True)
    file = {"id": "f_abc123", "name": "a.html", "size": 3, "expires_at": None, "key": "secretsecretsecret1"}
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: {"files": [file], "apps": apps})
    (tmp_path / ".orch" / "secrets").mkdir(parents=True)
    (tmp_path / ".orch" / "secrets" / "publish.json").write_text(
        json.dumps({"url": "https://pub.example.test"})
    )
    both = data.load_links(tmp_path, "orch")
    assert [f["name"] for f in both["links"]] == ["a.html"]  # one file and the apps, side by side
    out = both["apps"]
    assert [a["name"] for a in out] == ["rust-test", "open-app", "steered", "no-key", "nested", "elsewhere"]
    assert out[0] == {
        "name": "rust-test",
        "status": "running",
        "awake": False,
        "reach": "public",
        "auth": True,
        "expires_at": None,
        "link": f"https://pub.example.test/a/rust-test/?token={TOKEN}",
        "copy": True,
        "url": "https://pub.example.test/a/rust-test/",
        "domain": None,
        "domains": False,
    }
    assert out[1]["link"] == "https://private.example.test/a/open-app" and out[1]["reach"] == "private"
    assert out[2]["link"] is None and out[2]["copy"] is False  # not an address of this app
    assert (
        out[3]["copy"] is False
    )  # needs its private link and no key is saved here: the plain address won't open
    assert out[4]["copy"] is False  # /a/other/a/nested would open the app "other"
    assert out[5]["copy"] is False  # a public app not under the saved publish address


def test_links_carry_an_apps_own_domain_checked(monkeypatch, tmp_path):
    """ORCH-3269: an app's own domain reaches the page only as a plain host name, its https address, the state,
    one sentence and the DNS entries; a server without own domains leaves the key out (no Add your own domain)."""
    from orch_dashboard import data

    recs = [
        {"type": "TXT", "name": "_orch-publish.travel.example.com", "value": "orch-publish=" + "a1" * 16},
        {"type": "A", "name": "travel.example.com", "value": "203.0.113.10"},
        {"type": "MX", "name": "travel.example.com", "value": "mail"},  # not one to make: dropped
    ]
    row = {"reach": "public", "auth": False, "status": "running"}
    apps = [
        {
            **row,
            "name": "travel",
            "url": "https://pub.example.test/a/travel",
            "domain": {
                "host": "travel.example.com",
                "url": "javascript:alert(1)",
                "status": "waiting",
                "problem": "Add the entries.",
                "records": recs,
                "checked_at": "2026-12-06T09:00:00Z",
            },
        },
        {
            **row,
            "name": "ready",
            "url": "https://pub.example.test/a/ready",
            "domain": {"host": "ready.example.com", "status": "ready", "problem": None, "records": []},
        },
        {**row, "name": "odd", "url": "https://pub.example.test/a/odd", "domain": {"host": "<b>x</b>"}},
        {**row, "name": "none", "url": "https://pub.example.test/a/none", "domain": None},
        {**row, "name": "old", "url": "https://pub.example.test/a/old"},
    ]
    monkeypatch.setattr(data, "publish_connected", lambda root, orch_bin: True)
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: {"files": [], "apps": apps})
    (tmp_path / ".orch" / "secrets").mkdir(parents=True)
    (tmp_path / ".orch" / "secrets" / "publish.json").write_text(
        json.dumps({"url": "https://pub.example.test"})
    )
    out = {a["name"]: a for a in data.load_links(tmp_path, "orch")["apps"]}
    assert out["travel"]["url"] == "https://pub.example.test/a/travel"
    assert (
        out["travel"]["domain"]
        == {
            "host": "travel.example.com",
            "url": "https://travel.example.com",  # made here, never the server's
            "status": "waiting",
            "problem": "Add the entries.",
            "records": recs[:2],
            "checked_at": "2026-12-06T09:00:00Z",
        }
    )
    assert out["ready"]["domain"]["status"] == "ready" and out["ready"]["domain"]["problem"] is None
    assert out["odd"]["domain"] is None and out["odd"]["domains"] is True
    assert out["none"]["domain"] is None and out["none"]["domains"] is True
    assert out["old"]["domains"] is False


def test_an_open_private_network_app_copies_its_stable_address(monkeypatch, tmp_path):
    """ORCH-2638: Copy link and Open give an open private-network app's stable ~<cap> address (phones and
    scripts need it), and only when it is this app's own address plus that part."""
    from orch_dashboard import data

    cap = "0123456789abcdef" * 2
    base = "http://private.example.test/a/"
    row = {"reach": "private", "auth": False, "status": "running"}
    apps = [
        {**row, "name": "gps", "url": base + "gps", "stable_url": f"{base}gps/~{cap}/"},
        {**row, "name": "other", "url": base + "other", "stable_url": f"{base}gps/~{cap}/"},
        {**row, "name": "odd", "url": base + "odd", "stable_url": f"{base}odd/~{cap}/x"},
        {**row, "name": "plain", "url": base + "plain"},
        {
            **row,
            "reach": "public",
            "name": "web",
            "url": "https://pub.example.test/a/web",
            "stable_url": f"https://pub.example.test/a/web/~{cap}/",
        },
    ]
    monkeypatch.setattr(data, "publish_connected", lambda root, orch_bin: True)
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: {"files": [], "apps": apps})
    (tmp_path / ".orch" / "secrets").mkdir(parents=True)
    (tmp_path / ".orch" / "secrets" / "publish.json").write_text(
        json.dumps({"url": "https://pub.example.test"})
    )
    out = {a["name"]: a for a in data.load_links(tmp_path, "orch")["apps"]}
    assert out["gps"]["link"] == f"{base}gps/~{cap}/" and out["gps"]["copy"] is True
    assert out["other"]["link"] == base + "other"  # another app's address is never taken
    assert out["odd"]["link"] == base + "odd"
    assert out["plain"]["link"] == base + "plain"  # an older server sends none
    assert out["web"]["link"] == "https://pub.example.test/a/web"  # open on the internet: no secret address


def test_page_csp_allows_blob_pictures(server):
    _code, _body, h = get(server + "/")
    assert "img-src 'self' data: blob:" in h["Content-Security-Policy"]


def _zip(files: dict) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_pdf_sound_and_video_are_shown_and_a_download_ignores_the_preview_limit(art, ws):
    d = ws / ".orch" / "tickets" / "t_other000x" / "artifacts"
    (d / "doc.pdf").write_bytes(b"%PDF-1.4 /Type /Page /Type /Pages /Type /Page")
    (d / "clip.webm").write_bytes(b"0123456789" * 10)
    (d / "jingle.wav").write_bytes(b"RIFF" + b"0" * 50)
    (d / "huge.bin").write_bytes(b"x" * (3 * 1024 * 1024))
    q = "/api/file?t=t_other000x&k=artifacts&n="
    code, _, h = _get(art, q + "doc.pdf")
    assert (
        code == 200
        and h["Content-Type"] == "application/pdf"
        and "sandbox" not in h["Content-Security-Policy"]
    )
    assert _get(art, q + "jingle.wav")[2]["Content-Type"] == "audio/wav"
    code, body, h = _get(art, q + "clip.webm", {"Range": "bytes=10-19"})
    assert code == 206 and body == b"0123456789" and h["Content-Range"] == "bytes 10-19/100"
    assert _get(art, q + "huge.bin")[0] == 404  # no preview for an unknown type ...
    code, body, h = _get(art, q + "huge.bin&dl=1")  # ... but Download works past the 2 MB preview limit
    assert code == 200 and len(body) == 3 * 1024 * 1024 and h["Content-Disposition"].startswith("attachment")
    assert _get(art, q + "big.txt")[0] == 413  # a text preview is still bounded
    (d / "Bericht März 2026.pdf").write_bytes(b"%PDF-1.4")
    code, _, h = _get(art, q + quote("Bericht März 2026.pdf") + "&dl=1")  # the real name reaches the browser
    assert code == 200 and "filename*=UTF-8''Bericht%20M%C3%A4rz%202026.pdf" in h["Content-Disposition"]


def test_file_info_gives_pdf_pages_archive_listing_and_workbook_cells(art, ws):
    d = ws / ".orch" / "tickets" / "t_other000x" / "artifacts"
    (d / "doc.pdf").write_bytes(b"%PDF-1.4 /Type /Page /Type /Pages /Type /Page")
    (d / "pack.zip").write_bytes(_zip({"a.txt": "hi", "sub/b.txt": "there"}))
    (d / "bad.xlsx").write_bytes(b"not a zip")
    sheet = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="inlineStr"><is><t>Qty</t></is></c></row>'
        '<row r="2"><c r="A2"><v>7</v></c><c r="C2"><v>9</v></c></row></sheetData></worksheet>'
    )
    (d / "book.xlsx").write_bytes(
        _zip(
            {
                "xl/workbook.xml": '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="Stock" sheetId="1" r:id="rId1"/></sheets></workbook>',
                "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
                "xl/sharedStrings.xml": '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                "<si><t>Item</t></si></sst>",
                "xl/worksheets/sheet1.xml": sheet,
            }
        )
    )
    q = "/api/file-info?t=t_other000x&k=artifacts&n="
    assert json.loads(_get(art, q + "doc.pdf")[1]) == {"pages": 2}
    got = json.loads(_get(art, q + "pack.zip")[1])
    assert got["count"] == 2 and got["entries"][1] == {"name": "sub/b.txt", "size": 5}
    got = json.loads(_get(art, q + "book.xlsx")[1])
    assert (
        got["sheets"] == ["Stock"]
        and got["columns"] == ["Item", "", "Qty"]
        and got["rows"] == [["7", "", "9"]]
    )
    assert got["rowCount"] == 1
    assert _get(art, q + "bad.xlsx")[0] == 422  # a broken workbook is a plain "cannot be shown"
    assert _get(art, q + "notes.md")[0] == 404 and _get(art, q + "..%2fx.zip")[0] == 404


def test_a_web_page_tells_the_viewer_when_esc_is_pressed_inside_it(art, ws):
    d = ws / ".orch" / "tickets" / "t_other000x" / "artifacts"
    d.mkdir(exist_ok=True)
    (d / "a.html").write_text("<html><body><p>x</p></body></html>")
    (d / "b.html").write_text("<p>no body tag</p>")
    code, body, _ = _view(art, "/view/t_other000x/artifacts/a.html")
    text = body.decode() if isinstance(body, bytes) else body
    assert code == 200 and "orch-viewer-escape" in text and text.index("<script>") < text.index("</body>")
    code, body, _ = _view(art, "/view/t_other000x/artifacts/b.html")
    assert code == 200 and b"orch-viewer-escape" in (body if isinstance(body, bytes) else body.encode())


def test_a_web_page_is_served_sandboxed_with_its_own_stylesheet_and_script(art, ws):
    d = ws / ".orch" / "tickets" / "t_other000x" / "artifacts" / "site"
    d.mkdir()
    (d / "index.html").write_text('<link rel="stylesheet" href="style.css"><script src="app.js"></script>')
    (d / "style.css").write_text("body{color:red}")
    (d / "app.js").write_text("1")
    (d / "secret.pem").write_text("no")
    first = _get(art, "/view/t_other000x/artifacts/site/index.html")
    assert first[0] == 302  # signed in: on to the address with the key
    base = first[2]["Location"].rsplit("/", 1)[0] + "/"
    code, _, h = _get(art, base + "index.html")
    assert code == 200 and h["Content-Type"].startswith("text/html")
    csp = h["Content-Security-Policy"]
    assert "sandbox allow-scripts" in csp and "allow-same-origin" not in csp and "connect-src 'none'" in csp
    assert _get(art, base + "style.css")[2]["Content-Type"].startswith("text/css")
    assert _get(art, base + "app.js")[2]["Content-Type"].startswith("text/javascript")
    assert h["Cross-Origin-Resource-Policy"] == "same-origin"  # the page itself is for this app's own frame
    assert _get(art, base + "style.css")[2]["Cross-Origin-Resource-Policy"] == "cross-origin"
    # the frame has an opaque origin, so its own stylesheet, script and pictures arrive as cross-site: allowed
    for dest, name in (("style", "style.css"), ("script", "app.js")):
        got = _get(art, base + name, {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": dest})
        assert got[0] == 200
    # but nothing else is: not the page, not a fetch, not a navigation, not another site's frame
    for dest in ("document", "iframe", "empty", None):
        hd = {"Sec-Fetch-Site": "cross-site", **({"Sec-Fetch-Dest": dest} if dest else {})}
        assert _get(art, base + "index.html", hd)[0] == 403
        assert _get(art, base + "style.css", hd)[0] == 403
    assert (
        _get(art, base + "index.html", {"Sec-Fetch-Site": "same-site", "Sec-Fetch-Dest": "iframe"})[0] == 403
    )
    # this app's own frame, a typed address and tools without Fetch Metadata are fine
    assert (
        _get(art, base + "index.html", {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "iframe"})[0]
        == 200
    )
    assert _get(art, base + "index.html", {"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": "document"})[0] == 200
    assert _get(art, base + "secret.pem")[0] == 404  # only what a page may load
    assert _view(art, "/view/t_other000x/artifacts/link.txt")[0] == 404
    assert _view(art, "/view/t_other000x/artifacts/..%2f..%2fsecret.txt")[0] == 404
    assert _get(art, "/view/t_other000x/other/site/index.html")[0] in (401, 404)
    wrong = base.replace(base.split("/k/")[1].split("/")[0], "0" * 16)
    assert _get(art, wrong + "style.css")[0] in (401, 404)  # another key: nothing


def test_a_crafted_workbook_cannot_grow_memory_through_a_far_cell_reference(art, ws):
    import time

    d = ws / ".orch" / "tickets" / "t_other000x" / "artifacts"
    rows = "".join(
        f'<row r="{r}"><c r="A{r}"><v>1</v></c><c r="ZZZZZZ{r}"><v>2</v></c><c r="XFD{r}"><v>3</v></c></row>'
        for r in range(1, 400)
    )
    sheet = f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{rows}</sheetData></worksheet>'
    (d / "wide.xlsx").write_bytes(
        _zip(
            {
                "xl/workbook.xml": '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>',
                "xl/worksheets/sheet1.xml": sheet,
            }
        )
    )
    t0 = time.monotonic()
    code, body, _ = _get(art, "/api/file-info?t=t_other000x&k=artifacts&n=wide.xlsx")
    got = json.loads(body)
    assert code == 200 and time.monotonic() - t0 < 2
    assert len(got["rows"]) <= 200 and got["rowCount"] == 398 and got["colCount"] <= 200
    assert all(len(r) <= 200 for r in got["rows"]) and len(got["columns"]) <= 200


def test_a_workbook_with_entity_declarations_is_refused_before_parsing(art, ws):
    d = ws / ".orch" / "tickets" / "t_other000x" / "artifacts"
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;">]>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets>&lol2;</sheets></workbook>'
    )
    (d / "bomb.xlsx").write_bytes(_zip({"xl/workbook.xml": bomb, "xl/worksheets/sheet1.xml": "<worksheet/>"}))
    code, body, _ = _get(art, "/api/file-info?t=t_other000x&k=artifacts&n=bomb.xlsx")
    assert code == 422 and json.loads(body) == {"error": "unreadable"}


def test_framed_addon_pages_may_show_blob_images():
    """Owner feedback 14 Nov (W13): Focus draws a blob: image; the framed add-on page's policy blocked it."""
    from orch_dashboard import server

    assert "img-src 'self' data: blob:" in server.PROXY_CSP


def test_events_give_back_the_place_of_a_closed_page_within_seconds(server):
    """Twenty open pages fill the stream places; closed pages hand them back within about a second (ORCH-338: a
    click-through that reloads often hit 'Too many open pages' while the server waited for its 15 s ping)."""
    import http.client
    import time

    port = int(server.rsplit(":", 1)[1])

    def status():  # the status only: a stream that is let in never ends
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            c.request("GET", "/api/events")
            return c.getresponse().status
        finally:
            c.close()

    connections = []
    for _ in range(20):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        c.request("GET", "/api/events")
        r = c.getresponse()
        assert r.status == 200
        assert r.readline() == b"event: rev\n"
        connections.append((c, r))
    assert status() == 503
    for c, r in connections:
        r.close()
        c.close()
    deadline = time.monotonic() + 5
    while status() == 503 and time.monotonic() < deadline:
        time.sleep(0.2)
    assert time.monotonic() < deadline, "the closed pages kept their places"


def test_client_gone_reads_only_the_end_of_the_connection():
    import socket

    from orch_dashboard.server import _client_gone

    a, b = socket.socketpair()
    try:
        assert _client_gone(None) is False
        assert _client_gone(a) is False  # open, nothing sent
        b.close()
        assert _client_gone(a) is True  # the page closed
    finally:
        a.close()


def test_session_list_route_answers_for_a_ticket_id_only(art):
    """ORCH-363: Focus's History tab reads the earlier sessions here (orch lists them; the fake lists none)."""
    code, body, _ = _get(art, "/api/sessions/t_other000x")
    assert code == 200 and json.loads(body) == {"available": False, "sessions": []}
    assert _get(art, "/api/sessions/..%2fx")[0] == 404 and _get(art, "/api/sessions/t_x")[0] == 404
    assert _get(art, "/api/sessions/t_other000x", {"Sec-Fetch-Site": "cross-site"})[0] == 403


def test_ORCH_4273_session_lists_of_several_tickets_in_one_read(art):
    """The Tickets list's Start buttons read their tickets' earlier sessions here at once (the fake lists none)."""
    code, body, _ = _get(art, "/api/sessions/many?ids=t_other000x,t_second00x,..%2fx,t_x")
    none = {"available": False, "sessions": []}
    assert code == 200 and json.loads(body) == {"lists": {"t_other000x": none, "t_second00x": none}}
    assert json.loads(_get(art, "/api/sessions/many")[1]) == {"lists": {}}
    assert _get(art, "/api/sessions/many?ids=t_other000x", {"Sec-Fetch-Site": "cross-site"})[0] == 403


def test_talk_route_answers_for_a_ticket_id_only(art):
    """ORCH-2204: the pane's Chat reads the helper's real conversation here; none on file says unavailable."""
    code, body, _ = _get(art, "/api/talk/t_other000x")
    assert code == 200 and json.loads(body) == {"available": False, "turns": [], "more": False}
    assert _get(art, "/api/talk/..%2fx")[0] == 404 and _get(art, "/api/talk/t_x")[0] == 404
    assert _get(art, "/api/talk/t_other000x", {"Sec-Fetch-Site": "cross-site"})[0] == 403


def test_talk_route_answers_an_unchanged_conversation_with_304_and_packs_a_big_one(art, monkeypatch):
    """ORCH-3977: the pane reads the conversation every few seconds, also while it shows the terminal: an unchanged
    one is a 304 with no body, a big one comes gzip-compressed with its own tag (a slow connection stays usable)."""
    import gzip

    from orch_dashboard import sessiontalk

    turns = [{"w": "h", "text": "word " * 400, "at": "2026-12-14T10:00:00Z"}]
    monkeypatch.setattr(
        sessiontalk, "talk", lambda root, tid: {"available": True, "turns": turns, "more": False}
    )
    code, body, h = _get(art, "/api/talk/t_other000x")
    assert code == 200 and h["Cache-Control"] == "private, no-cache" and h.get("ETag", "").startswith('"')
    assert json.loads(body)["turns"] == turns
    code, body, _ = _get(art, "/api/talk/t_other000x", {"If-None-Match": h["ETag"]})
    assert code == 304 and body == b""
    code, body, gz = _get(art, "/api/talk/t_other000x", {"Accept-Encoding": "gzip"})
    assert code == 200 and gz["Content-Encoding"] == "gzip" and gz["ETag"] != h["ETag"]
    assert json.loads(gzip.decompress(body))["turns"] == turns and len(body) < 500
    assert (
        _get(art, "/api/talk/t_other000x", {"Accept-Encoding": "gzip", "If-None-Match": gz["ETag"]})[0] == 304
    )
    assert (
        _get(art, "/api/talk/t_other000x", {"If-None-Match": gz["ETag"]})[0] == 200
    )  # a gzip tag never answers a plain ask
    turns.append({"w": "y", "text": "next", "at": "2026-12-14T10:01:00Z"})
    assert (
        _get(art, "/api/talk/t_other000x", {"If-None-Match": h["ETag"]})[0] == 200
    )  # changed: the new one comes


def test_a_public_app_on_its_own_host_copies_that_host(monkeypatch, tmp_path):
    """ORCH-4019: the publish server gives an app with a host of its own (travel.example.org) that host as its
    address, without /a/<name>. Copy link gives it (with the saved view token when the app needs one); anything
    more than the bare https host still gets no link. ORCH-5665: a private-network app on its own host
    (ORCH-4443) has that host as its link too, with the same checks."""
    from orch_dashboard import data

    tok = "t" * 24
    apps = [
        {
            "name": "travel",
            "status": "running",
            "reach": "public",
            "auth": False,
            "url": "https://travel.example.org",
        },
        {
            "name": "keyed",
            "reach": "public",
            "auth": True,
            "url": "https://keyed.example.org",
            "link": f"https://keyed.example.org/?token={tok}",
        },
        {"name": "pathy", "reach": "public", "auth": False, "url": "https://travel.example.org/x"},
        {"name": "plain-http", "reach": "public", "auth": False, "url": "http://travel.example.org"},
        {"name": "no-token", "reach": "public", "auth": True, "url": "https://keyed.example.org"},
        {"name": "inside", "reach": "private", "auth": False, "url": "https://inside.example.org"},
        {
            "name": "inside-keyed",
            "reach": "private",
            "auth": True,
            "url": "https://inkey.example.org",
            "link": f"https://inkey.example.org/?token={tok}",
        },
        {"name": "inside-no-token", "reach": "private", "auth": True, "url": "https://inkey.example.org"},
        {"name": "inside-pathy", "reach": "private", "auth": False, "url": "https://inside.example.org/x"},
        {"name": "inside-http", "reach": "private", "auth": False, "url": "http://inside.example.org"},
        {
            "name": "inside-other",
            "reach": "private",
            "auth": True,
            "url": "https://inkey.example.org",
            "link": f"https://evil.example.org/?token={tok}",
        },
        {
            "name": "other-host",
            "reach": "public",
            "auth": True,
            "url": "https://keyed.example.org",
            "link": f"https://evil.example.org/?token={tok}",
        },
    ]
    monkeypatch.setattr(data, "publish_connected", lambda root, orch_bin: True)
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: {"files": [], "apps": apps})
    (tmp_path / ".orch" / "secrets").mkdir(parents=True)
    (tmp_path / ".orch" / "secrets" / "publish.json").write_text(
        json.dumps({"url": "https://pub.example.test"})
    )
    out = {a["name"]: a for a in data.load_links(tmp_path, "orch")["apps"]}
    assert out["travel"]["copy"] is True and out["travel"]["link"] == "https://travel.example.org"
    assert out["travel"]["url"] == "https://travel.example.org"
    assert out["keyed"]["copy"] is True and out["keyed"]["link"] == f"https://keyed.example.org/?token={tok}"
    assert out["inside"]["copy"] is True and out["inside"]["link"] == "https://inside.example.org"
    assert out["inside"]["reach"] == "private"
    assert out["inside-keyed"]["copy"] is True
    assert out["inside-keyed"]["link"] == f"https://inkey.example.org/?token={tok}"
    bad = ("pathy", "plain-http", "no-token", "other-host")
    for name in (*bad, "inside-no-token", "inside-pathy", "inside-http", "inside-other"):
        assert out[name]["copy"] is False and out[name]["link"] is None, name


def test_installs_as_an_app(server):
    """ORCH-4388: the page names a web app description, so a browser can put the dashboard in the Dock, the Start
    menu or on the home screen as its own window with the orch icon."""
    import http.client

    page = get(server + "/")[1].decode()
    assert '<link rel="manifest" href="manifest.webmanifest" crossorigin="use-credentials">' in page
    assert 'name="apple-mobile-web-app-capable" content="yes"' in page
    port = int(server.rsplit(":", 1)[1])
    c = http.client.HTTPConnection("127.0.0.1", port)
    c.request("GET", "/manifest.webmanifest")
    r = c.getresponse()
    m = json.loads(r.read())
    assert r.status == 200 and r.getheader("Content-Type") == "application/manifest+json"
    assert m["display"] == "standalone" and m["start_url"] == "/" and m["scope"] == "/"
    sizes = {(i["sizes"], i["purpose"]) for i in m["icons"]}
    assert {("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")} <= sizes
    for i in m["icons"]:
        assert get(server + "/" + i["src"])[0] == 200, i["src"]


def test_each_workspace_app_has_its_own_name(ws, server):
    """ORCH-4388 (owner q1): the installed app carries the workspace's name, so several workspaces in the Dock or
    on the home screen can be told apart; the home-screen title of the page says the same. Never kept by the
    browser: a renamed workspace shows on the next install."""
    import http.client

    port = int(server.rsplit(":", 1)[1])
    c = http.client.HTTPConnection("127.0.0.1", port)
    c.request("GET", "/manifest.webmanifest")
    r = c.getresponse()
    m = json.loads(r.read())
    assert m["name"] == f"orch · {ws.name}" and m["short_name"] == ws.name
    assert r.getheader("Cache-Control") == "no-store"
    page = get(server + "/")[1].decode()
    assert f'name="apple-mobile-web-app-title" content="{ws.name}"' in page


def test_app_name_is_the_workspace_name_and_safe(tmp_path):
    """The [workspace] name wins over the folder; a name that is no text is never put in the page as markup."""
    from orch_dashboard.server import app_manifest, app_name, named_page

    assert app_name(tmp_path) == tmp_path.name
    m = json.loads(app_manifest("Marketing"))
    assert m["name"] == "orch · Marketing" and m["short_name"] == "Marketing" and m["display"] == "standalone"
    assert json.loads(app_manifest(""))["name"] == "orch"
    page = named_page(b'<meta name="apple-mobile-web-app-title" content="orch">', '<b>"x"')
    assert page == b'<meta name="apple-mobile-web-app-title" content="&lt;b&gt;&quot;x&quot;">'


def test_app_name_without_orch_is_the_folder(tmp_path, monkeypatch):
    """A stand-alone dashboard (dashboard service) has no orch module: the app is named after the folder and the
    page still loads (CI light, ORCH-4388)."""
    import builtins

    from orch_dashboard.server import app_name

    real = builtins.__import__

    def no_orch(name, *a, **k):
        if name == "orch" or name.startswith("orch."):
            raise ModuleNotFoundError("No module named 'orch'")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_orch)
    assert app_name(tmp_path) == tmp_path.name
