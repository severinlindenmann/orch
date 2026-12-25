"""Sharing a problem report with the relay and picking shared ones up (contracts/relay-api.md, Problems)."""

import hashlib
import io
import json
import os
import tarfile
import time
from pathlib import Path

import pytest
from diag_fixtures import reset_diag, stuck
from fakes import WS

from orch import diag_report, relay_problems, tickets
from orch.errors import Refused

PID = "pb_" + "a" * 16


@pytest.fixture
def proj(proj, monkeypatch):
    (proj / ".orch").mkdir(exist_ok=True)
    reset_diag(monkeypatch)
    # Fixed ticket ids: a random id such as t_u472pw or t_5y4pin reads as a "pw:"/"pin:" label in the
    # report's SUMMARY.md line "- t_u472pw: Working for 1800 s", so the share was refused for SUMMARY.md
    # instead of the file under test (about 1 in 600 ids; ORCH-56, release 27 macOS CI).
    ids = iter(f"t_r{n:05d}" for n in range(1, 100000))
    monkeypatch.setattr(tickets, "new_id", lambda root: next(ids))
    return proj


@pytest.fixture
def srv(rel, run):
    """The fake relay with the Problems routes: one stored problem list, `reader` says whether this workspace
    may pick problems up."""
    rel.problems, rel.reader = [], True

    def share(m, q, body):
        req = json.loads(body)
        if req["blob_id"] not in rel.blobs or len(rel.blobs[req["blob_id"]]) != req["size"]:
            return 404, {"error": "not_found", "message": "No such file."}
        for p in rel.problems:
            if p["ref"] == req["ref"] and p["from"] == WS:
                return 200, {"id": p["id"]}
        pid = "pb_" + hashlib.sha256(req["ref"].encode()).hexdigest()[:16]
        rel.problems.append(
            {**req, "id": pid, "from": WS, "from_name": "Pilatus", "status": "new", "taken_by": None}
            | {"shared_at": "2026-11-16T12:00:00Z"}
        )
        return 201, {"id": pid}

    def guard(fn):
        def inner(m, q, b):
            if not rel.reader:
                return 403, {
                    "error": "forbidden",
                    "message": "The admin has not let this workspace pick problems up.",
                }
            return fn(m, q, b)

        return inner

    def one(m):
        return next((p for p in rel.problems if p["id"] == m.group(1)), None)

    def status(m, q, body):
        p = one(m)
        p["status"] = json.loads(body)["status"]
        p["taken_by"] = WS if p["status"] != "new" else None
        return 200, p

    rel.route("POST", "/v1/problems", share)
    rel.route(
        "GET",
        "/v1/problems",
        guard(
            lambda m, q, b: (
                200,
                {
                    "items": [p for p in rel.problems if q.get("status", ["new"])[0] in ("all", p["status"])],
                    "next": None,
                },
            )
        ),
    )
    rel.route(
        "GET",
        r"/v1/problems/(pb_[a-z0-9]+)/file",
        guard(lambda m, q, b: (200, None, rel.blobs[one(m)["blob_id"]])),
    )
    rel.route("POST", r"/v1/problems/(pb_[a-z0-9]+)/status", guard(status))
    rel.route(
        "GET",
        r"/v1/problems/(pb_[a-z0-9]+)",
        guard(lambda m, q, b: (200, one(m)) if one(m) else (404, {"error": "not_found", "message": "no"})),
    )
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


def names(data: bytes) -> list[str]:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as t:
        return sorted(m.name for m in t)


def make(proj, **kw):
    tid = stuck(proj, title="Send the newsletter")
    return diag_report.make(proj, ticket=tid, note="stuck since 10:00", expected="it is sent", **kw)


def test_report_takes_more_details_and_added_files(proj):
    made = make(
        proj,
        more="It worked yesterday.\nSecond line.",
        files=[("../../shot one.png", b"\x89PNG\x00\xff"), ("shot one.png", b"two"), (".env", b"x")],
    )
    f = Path(made["path"])
    assert (f / "attachments" / "shot one.png").read_bytes() == b"\x89PNG\x00\xff"
    assert (f / "attachments" / "shot one-2.png").read_bytes() == b"two"
    assert (f / "attachments" / "env").read_bytes() == b"x"
    assert sorted(p.name for p in (f / "attachments").iterdir()) == ["env", "shot one-2.png", "shot one.png"]
    man = json.loads((f / "manifest.json").read_text())
    assert man["more"].startswith("It worked yesterday.") and man["expected"] == "it is sent"
    assert [a["name"] for a in man["attachments"]] == ["shot one.png", "shot one-2.png", "env"]
    assert "attachments/shot one.png" in man["files"]
    text = (f / "SUMMARY.md").read_text()
    assert "## More details from the person" in text and "- shot one-2.png" in text


def test_report_refuses_too_many_or_too_big_added_files(proj):
    with pytest.raises(Refused, match="at most 10"):
        make(proj, files=[(f"f{i}", b"x") for i in range(11)])
    with pytest.raises(Refused, match="bigger than 8 MB"):
        make(proj, files=[("big.bin", bytes(diag_report.ATTACH_FILE_BYTES + 1))])
    assert not list(diag_report.reports_dir(proj).glob("r-*"))


def test_report_command_adds_files(proj, run):
    (proj / "note.txt").write_text("hello")
    code, out, err = run("diag", "report", "--more", "extra words", "--file", "note.txt", "--json")
    assert code == 0, err
    f = Path(json.loads(out.splitlines()[0])["path"])
    assert (f / "attachments" / "note.txt").read_text() == "hello"
    code, _, err = run("diag", "report", "--file", "missing.txt")
    assert code == 2 and "is not a file" in err


@pytest.fixture
def person(monkeypatch):
    """The command is run by a person at a terminal (the test session itself may run under a helper)."""
    monkeypatch.setattr(tickets, "_helper_tool", lambda: None)
    monkeypatch.setattr(tickets, "attended", lambda: True)


@pytest.fixture
def helper(monkeypatch):
    monkeypatch.setattr(tickets, "_helper_tool", lambda: "fake")


def test_share_sends_the_whole_folder_once(proj, run, srv, person):
    made = make(proj, files=[("shot.png", b"\x89PNG")])
    ref = made["ref"]
    code, out, err = run("relay", "problem", "share", ref, "--dry-run", "--with-pictures")
    assert code == 0 and "Nothing was sent" in out and "1 added file" in out and not srv.problems
    code, out, err = run("relay", "problem", "share", ref, "--with-pictures")
    assert code == 0, err
    assert f"Shared report {ref}" in out
    p = srv.problems[0]
    got = names(srv.blobs[p["blob_id"]])
    assert (
        f"{ref}/SUMMARY.md" in got and f"{ref}/attachments/shot.png" in got and f"{ref}/manifest.json" in got
    )
    assert all(n.startswith(ref + "/") for n in got) and p["files"] == len(got) and p["attachments"] == 1
    assert (
        p["note"] == "stuck since 10:00"
        and p["expected"] == "it is sent"
        and p["summary"].startswith("# Diag")
    )
    assert relay_problems.shared(proj, ref)["id"] == p["id"]
    # again: the relay keeps one, and the note about where it went never travels
    assert run("relay", "problem", "share", ref)[0] == 0 and len(srv.problems) == 1
    assert f"{ref}/shared.json" not in names(srv.blobs[srv.problems[0]["blob_id"]])


def test_share_refuses_what_is_not_a_report(proj, run, srv):
    assert run("relay", "problem", "share", "../../etc")[0] == 2
    assert run("relay", "problem", "share", "r-1116-1200-nope")[0] == 2
    made = diag_report.make(proj, kind="i", window_s=900)
    assert run("relay", "problem", "share", made["ref"])[0] == 2 and not srv.problems


def test_share_is_stopped_by_a_secret_in_an_added_file(proj, run, srv):
    key = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    made = make(proj, files=[("notes.txt", f"token {key}\n".encode())])
    code, _, err = run("relay", "problem", "share", made["ref"])
    assert code == 2 and "nothing was sent" in err and key not in err and not srv.problems and not srv.blobs


def test_share_is_stopped_by_a_secret_hidden_behind_a_field_named_twice(proj, run, srv):
    key = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    made = make(proj, more="fine")
    man = Path(made["path"]) / "manifest.json"
    text = man.read_text()
    man.write_text('{"more": "' + key + '", ' + text.lstrip()[1:])
    code, _, err = run("relay", "problem", "share", made["ref"])
    assert code == 2 and key not in err and not srv.problems and not srv.blobs


def test_share_needs_a_relay(proj, run):
    made = make(proj)
    code, _, err = run("relay", "problem", "share", made["ref"])
    assert code == 2


def test_a_workspace_that_shares_and_picks_up_keeps_one_report(proj, run, srv):
    """ORCH-86: the problem this workspace shared comes back in its own list. It is marked as its own, and
    picking it up gives the report it already has: no second copy, so no second ticket."""
    made = make(proj, files=[("shot.png", b"\x89PNG")])
    ref = made["ref"]
    assert run("relay", "problem", "share", ref)[0] == 0
    pid = srv.problems[0]["id"]
    code, out, _ = run("relay", "problem", "list")
    assert code == 0 and pid in out and "stuck since 10:00" in out and "(shared from here)" in out
    item = json.loads(run("relay", "problem", "list", "--json")[1])[0]
    assert item["mine"] is True and item["report"] == ref
    code, out, err = run("relay", "problem", "get", pid, "--json")
    assert code == 0, err
    got = json.loads(out)
    assert got["ref"] == ref and got["mine"] is True and got["new"] is False
    assert sorted(p.name for p in diag_report.reports_dir(proj).iterdir()) == [ref]
    assert not (Path(got["path"]) / "from.json").exists()
    assert srv.problems[0]["status"] == "taken"  # taken by the workspace that already works on it
    code, out, _ = run("relay", "problem", "get", pid)
    assert code == 0 and "shared from here" in out and "another computer" not in out
    assert "now taken by this workspace" in out and f"orch relay problem back {pid}" in out  # ORCH-932
    assert run("relay", "problem", "back", pid)[0] == 0 and srv.problems[0]["status"] == "new"
    code, out, _ = run("relay", "problem", "get", pid, "--look")  # opens it, leaves it for the others
    assert code == 0 and "shared from here" in out and "now taken" not in out
    assert srv.problems[0]["status"] == "new"
    assert run("relay", "problem", "get", pid)[0] == 0
    assert run("relay", "problem", "done", pid)[0] == 0 and srv.problems[0]["status"] == "done"


def test_own_problem_without_its_report_here_is_fetched_but_marked_mine(proj, run, srv):
    """The report folder was deleted here (or shared from another computer of this workspace): it is
    fetched, and still marked as this workspace's own."""
    made = make(proj)
    assert run("relay", "problem", "share", made["ref"])[0] == 0
    pid = srv.problems[0]["id"]
    (Path(made["path"]) / "shared.json").unlink()
    item = json.loads(run("relay", "problem", "list", "--json")[1])[0]
    assert item["mine"] is True and "report" not in item
    got = json.loads(run("relay", "problem", "get", pid, "--json")[1])
    assert got["mine"] is True and got["new"] is True and got["ref"] == made["ref"] + "-2"


def test_pick_up_fetches_into_the_reports_folder(proj, run, srv, tmp_path):
    data = make(proj, files=[("shot.png", b"\x89PNG")])
    ref = data["ref"]
    relay_problems.share(proj, ref, looked=True)
    pid = srv.problems[0]["id"]
    srv.problems[0]["from"] = "ws_other00001"  # shared by another workspace
    (Path(data["path"]) / "shared.json").unlink()
    code, out, _ = run("relay", "problem", "list")
    assert code == 0 and pid in out and "stuck since 10:00" in out and "shared from here" not in out
    code, out, err = run("relay", "problem", "get", pid, "--json")
    assert code == 0, err
    got = json.loads(out)
    f = Path(got["path"])
    assert (
        f.parent == diag_report.reports_dir(proj) and f.name == f"{ref}-2"
    )  # a report of the same name here keeps its folder
    assert got["mine"] is False and "another computer" in run("relay", "problem", "get", pid)[1]
    assert (f / "attachments" / "shot.png").read_bytes() == b"\x89PNG"
    assert json.loads((f / "from.json").read_text())["id"] == pid
    assert srv.problems[0]["status"] == "taken"
    # a second get gives the same folder
    assert json.loads(run("relay", "problem", "get", pid, "--json")[1])["ref"] == f.name
    assert run("relay", "problem", "done", pid)[0] == 0 and srv.problems[0]["status"] == "done"
    assert run("relay", "problem", "back", pid)[0] == 0 and srv.problems[0]["status"] == "new"


def test_pick_up_is_refused_when_the_admin_did_not_allow_it(proj, run, srv):
    srv.reader = False
    code, _, err = run("relay", "problem", "list")
    assert code == 2 and "pick problems up" in err


def bad_tar(members) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for info, data in members:
            t.addfile(info, io.BytesIO(data) if data is not None else None)
    return buf.getvalue()


@pytest.mark.parametrize("kind", ["escape", "other-top", "link", "absolute", "newline", "dot-end"])
def test_fetch_keeps_nothing_of_an_archive_that_is_not_plain_files(proj, run, srv, kind):
    ref = "r-1116-1200-ws"
    ok = tarfile.TarInfo(f"{ref}/SUMMARY.md")
    ok.size = 2
    if kind == "link":
        bad = tarfile.TarInfo(f"{ref}/x")
        bad.type, bad.linkname = tarfile.SYMTYPE, "/etc/passwd"
        members = [(ok, b"hi"), (bad, None)]
    else:
        name = {
            "escape": f"{ref}/../../evil",
            "other-top": "other/evil",
            "absolute": "/tmp/evil",
            "newline": f"{ref}/a\nb",
            "dot-end": f"{ref}/con.",
        }[kind]
        bad = tarfile.TarInfo(name)
        bad.size = 1
        members = [(ok, b"hi"), (bad, b"x")]
    data = bad_tar(members)
    srv.blobs["b_" + "0" * 16] = data
    srv.problems.append(
        {
            "id": PID,
            "ref": ref,
            "from": "ws_other00001",
            "from_name": "Other",
            "status": "new",
            "taken_by": None,
        }
        | {"blob_id": "b_" + "0" * 16, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    )
    code, _, err = run("relay", "problem", "get", PID)
    assert code == 2 and "Nothing was kept" in err
    assert not (diag_report.reports_dir(proj) / ref).exists()
    assert not (proj / "evil").exists() and not (proj.parent / "evil").exists()


def test_fetch_refuses_bytes_that_changed(proj, run, srv):
    data = bad_tar([])
    srv.blobs["b_" + "0" * 16] = data
    srv.problems.append(
        {"id": PID, "ref": "r-1116-1200-ws", "from": "ws_other00001", "status": "new", "taken_by": None}
        | {"blob_id": "b_" + "0" * 16, "size": len(data), "sha256": "0" * 64}
    )
    code, _, err = run("relay", "problem", "get", PID, "--look")
    assert code == 2 and "changed on the way" in err


def test_share_takes_the_page_picture_but_not_a_secret_in_it(proj, run, srv):
    page = "<html><body><h1>Ticket</h1><p>all good</p></body></html>"
    made = make(proj, page=page)
    assert run("relay", "problem", "share", made["ref"])[0] == 0 and len(srv.problems) == 1
    # the check reads the very bytes that are sent: text in the page and in any attribute alike
    for hidden in (
        "<p>password: hunter2-Really-Long-9981</p>",
        '<p data-note="password: hunter2-Really-Long-9981"></p>',
    ):
        bad = make(proj, page=page.replace("<p>all good</p>", hidden))
        code, _, err = run("relay", "problem", "share", bad["ref"])
        assert code == 2 and "screen/page.html" in err and len(srv.problems) == 1, hidden


def test_a_refused_send_does_not_block_the_next_report(proj, run, srv):
    """The refusal is logged with its code place (secretscan:refuse_if_secret:<line>); the next report holds
    that line and must still be sendable. A real secret next to a code place is still caught."""
    bad = make(proj, page="<p>password: hunter2-Really-Long-9981</p>")
    assert run("relay", "problem", "share", bad["ref"])[0] == 2
    # The report window starts at the new ticket's last change, which comes after the refusal, and the debug
    # log compares whole seconds: only an explicit window holds the refusal when the two fall in different
    # seconds (red on macOS and Windows CI, 21 Nov).
    nxt = make(proj, window_s=600)
    assert "refuse_if_secret" in (Path(nxt["path"]) / "errors.json").read_text()
    code, _, err = run("relay", "problem", "share", nxt["ref"])
    assert code == 0, err
    worse = make(proj)
    f = Path(worse["path"]) / "errors.json"
    f.write_text(json.dumps([{"sample_frames": ["a:b:1"], "why": "password: hunter2-Really-Long-9981"}]))
    assert run("relay", "problem", "share", worse["ref"])[0] == 2
    # a value that is labelled as a password stays caught even when it is shaped like a code place
    for text in (
        '{"why": "password: admin:hunter:1234"}',
        '[{"sample_frames": ["password=admin:hunter:1234"]}]',
    ):
        shaped = make(proj)
        (Path(shaped["path"]) / "errors.json").write_text(text)
        assert run("relay", "problem", "share", shaped["ref"])[0] == 2, text
    # a real token as one name of something shaped like a code place stays in the text and is caught
    token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    for text in (f'[{{"sample_frames": ["mod:{token}:12"]}}]', f'[{{"sample_frames": ["{token}:fn:12"]}}]'):
        tok = make(proj)
        (Path(tok["path"]) / "errors.json").write_text(text)
        assert run("relay", "problem", "share", tok["ref"])[0] == 2, text
    md = make(proj)
    (Path(md["path"]) / "SUMMARY.md").write_text("# x\n- at secretscan:refuse_if_secret:241\n")
    res = run("relay", "problem", "share", md["ref"])
    assert res[0] == 0, res
    (Path(md["path"]) / "SUMMARY.md").write_text("# x\npassword: admin:hunter:1234\n")
    (Path(md["path"]) / "shared.json").unlink()
    assert run("relay", "problem", "share", md["ref"])[0] == 2


@pytest.mark.parametrize("name", ["shared.json", "from.json"])
def test_a_fetched_report_cannot_claim_to_be_shared_from_here(proj, run, srv, name):
    """A sender's archive with its own shared.json (naming another problem) would hide that problem as
    "shared from here": such an archive is refused, and a fetched folder never counts as shared from here."""
    ref = "r-1116-1200-ws"
    members = []
    for n, data in (("SUMMARY.md", b"# x"), (name, json.dumps({"id": "pb_" + "b" * 16}).encode())):
        info = tarfile.TarInfo(f"{ref}/{n}")
        info.size = len(data)
        members.append((info, data))
    data = bad_tar(members)
    srv.blobs["b_" + "0" * 16] = data
    srv.problems.append(
        {"id": PID, "ref": ref, "from": "ws_other00001", "status": "new", "taken_by": None}
        | {"blob_id": "b_" + "0" * 16, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    )
    code, _, err = run("relay", "problem", "get", PID)
    assert code == 2 and "Nothing was kept" in err
    folder = diag_report.reports_dir(proj) / ref
    assert not folder.exists()
    folder.mkdir(parents=True)  # as an older orch would have kept it
    (folder / "from.json").write_text(json.dumps({"id": PID}))
    (folder / "shared.json").write_text(json.dumps({"id": "pb_" + "b" * 16}))
    assert relay_problems.shared_here(proj) == {}


# ------------------------------------------------------- a kind: a problem or a feature wish (ORCH-81)


def test_a_report_says_whether_it_is_a_problem_or_a_feature_wish(proj):
    wish = diag_report.make(
        proj, note="a dark look", expected="easier at night", about="feature", content=False
    )
    f = Path(wish["path"])
    man = json.loads((f / "manifest.json").read_text())
    assert (wish["about"], man["about"], man["kind"]) == ("feature", "feature", "report")
    text = (f / "SUMMARY.md").read_text()
    assert text.startswith("# Feature wish ") and "sort it first" in text
    assert "## What the person wants\na dark look" in text and "## Why it would help\neasier at night" in text
    assert json.loads((Path(make(proj)["path"]) / "manifest.json").read_text())["about"] == "problem"
    # an incident is always a problem; a made-up kind is refused before anything is written
    assert diag_report.make(proj, kind="i", window_s=900, about="feature")["about"] == "problem"
    with pytest.raises(Refused, match="problem or a feature"):
        diag_report.make(proj, about="bug")


def test_report_command_without_a_relay_keeps_both_kinds_here(proj, run):
    (proj / "shot.png").write_bytes(b"\x89PNG")
    code, out, err = run(
        "report", "problem", "the board froze", "--expected", "it updates", "--file", "shot.png"
    )
    assert code == 0, err
    assert out.startswith("Problem report r-") and "Sent" not in out and "Not sent" not in out
    code, out, err = run("report", "feature", "a dark look", "--why", "easier at night", "--json")
    assert code == 0, err
    res = json.loads(out)
    assert res["about"] == "feature" and "shared" not in res and "share_error" not in res
    man = json.loads((Path(res["path"]) / "manifest.json").read_text())
    assert man["about"] == "feature" and man["note"] == "a dark look" and man["content"] is False
    assert run("report", "feature", "  ")[0] == 2  # no words: refused, nothing written
    with pytest.raises(SystemExit):  # only problem or feature
        run("report", "bug", "x")


def test_report_command_takes_the_ticket_key(proj, run):
    tid = stuck(proj, title="Send the newsletter")
    key = tickets.load(proj, tid)["key"]
    code, out, err = run("report", "problem", "stuck", "--ticket", key, "--json")
    assert code == 0, err
    assert json.loads((Path(json.loads(out)["path"]) / "manifest.json").read_text())["scope"]["ticket"] == tid


def test_a_sent_report_never_reads_as_not_sent_because_of_what_its_checks_found():
    from orch import cli_report

    res = {"about": "problem", "ref": "r-1", "path": "/x", "problems": ["relay_refused"], "ticket": None}
    out = cli_report._text({**res, "shared": {"to": "relay.example.test", "id": "pb_1"}})
    assert "Sent to the admin of relay.example.test." in out and "Not sent" not in out
    assert "Found on this computer, noted in the report: relay_refused" in out


def test_report_command_sends_to_the_connected_relay_with_its_kind(proj, run, srv, monkeypatch):
    from orch import addons

    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}})
    code, out, err = run("report", "feature", "a dark look", "--json")
    assert code == 0, err
    res = json.loads(out)
    assert res["shared"]["id"] == srv.problems[0]["id"]
    assert srv.problems[0]["about"] == "feature" and srv.problems[0]["note"] == "a dark look"
    code, out, err = run("report", "problem", "the board froze")
    assert code == 0, err
    assert "Sent to the admin of" in out and "about" not in srv.problems[1]  # a problem sends no field
    code, out, err = run("report", "problem", "kept here", "--no-send")
    assert code == 0 and len(srv.problems) == 2
    # the list says which shared report is a wish
    srv.problems[0]["about"] = "feature"
    code, out, err = run("relay", "problem", "list")
    assert code == 0 and "feature wish: a dark look" in out


def test_report_command_keeps_the_report_when_the_send_fails(proj, run, srv, monkeypatch):
    from orch import addons

    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}})
    key = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    (proj / "notes.txt").write_text(f"token {key}\n")
    code, out, err = run("report", "problem", "it broke", "--file", "notes.txt")
    assert code == 0, err
    assert "Not sent:" in out and "orch relay problem share r-" in out and key not in out
    assert not srv.problems and len(list(diag_report.reports_dir(proj).glob("r-*"))) == 1


def test_report_command_sends_nothing_while_the_relay_is_turned_off(proj, run, srv, monkeypatch):
    from orch import addons

    monkeypatch.setattr(addons, "active", lambda root: {})
    code, out, err = run("report", "problem", "the board froze")
    assert code == 0 and "Sent" not in out and not srv.problems


PASSCODE = "Zk4pQ9-Teams-7781"
GH_TOKEN = "ghp_" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4J3i2"
CODE_PLACE = "secretscan:find:118"


def _activity(monkeypatch, events):
    from orch import diag_collect

    def fake(root, scope, now):
        return {"events": events}, []

    monkeypatch.setitem(diag_collect.COLLECTORS, "activity", fake)


def _rows(made) -> list[dict]:
    text = (Path(made["path"]) / "content" / "helper-transcript.jsonl").read_text()
    return [json.loads(line) for line in text.splitlines()]


def test_a_passcode_in_the_helper_conversation_is_hidden_and_the_report_is_sent(proj, run, srv, monkeypatch):
    """ORCH-1772: a helper that read a calendar has meeting passcodes in its conversation; every report of it
    was refused until the file was moved out by hand. The values are hidden when the report is written."""
    _activity(
        monkeypatch,
        [
            {"kind": "tool", "run": "r_1", "data": {"out": f"Meeting ID: 345 221\nPasscode: {PASSCODE}"}},
            {"kind": "tool", "run": "r_1", "data": {"out": f"token {GH_TOKEN} done", "at": CODE_PLACE}},
            {"kind": "step", "run": "r_1", "data": {"text": "read the calendar for the week"}},
        ],
    )
    made = make(proj)
    rows = _rows(made)
    text = json.dumps(rows)
    assert PASSCODE not in text and GH_TOKEN not in text and "[hidden]" in text
    assert rows[0]["hidden"] == ["a password or secret value"] and rows[1]["hidden"] == ["a GitHub token"]
    assert "Meeting ID: 345 221" in rows[0]["data"] and CODE_PLACE in rows[1]["data"]
    assert "hidden" not in rows[2] and "read the calendar" in rows[2]["data"]
    code, out, err = run("relay", "problem", "share", made["ref"])
    assert code == 0, err
    blob = srv.blobs[srv.problems[0]["blob_id"]]
    assert f"{made['ref']}/content/helper-transcript.jsonl" in names(blob)
    assert PASSCODE.encode() not in blob and GH_TOKEN.encode() not in blob


def test_a_refused_row_says_where_and_the_report_can_go_without_content(proj, run, srv, monkeypatch):
    _activity(monkeypatch, [{"kind": "step", "run": "r_1", "data": {"text": "nothing secret"}}])
    made = make(proj)
    f = Path(made["path"]) / "content" / "helper-transcript.jsonl"
    rows = [{"kind": "step", "data": "fine"}, {"kind": "tool", "data": f"token {GH_TOKEN}"}]
    f.write_text("".join(json.dumps(r) + "\n" for r in rows))
    code, _, err = run("relay", "problem", "share", made["ref"])
    assert code == 2 and not srv.problems and GH_TOKEN not in err
    assert "Row 2 of the report file content/helper-transcript.jsonl has a GitHub token" in err
    assert f"orch relay problem share {made['ref']} --without-content" in err
    code, out, _ = run("relay", "problem", "share", made["ref"], "--dry-run", "--without-content")
    assert code == 0 and "helper conversation" not in out
    code, out, err = run("relay", "problem", "share", made["ref"], "--without-content")
    assert code == 0, err
    assert "stayed here" in out
    p = srv.problems[0]
    got = names(srv.blobs[p["blob_id"]])
    assert not any("/content/" in n for n in got) and f"{made['ref']}/SUMMARY.md" in got
    assert p["summary"].endswith(relay_problems.LEFT_HERE)
    assert GH_TOKEN.encode() not in srv.blobs[p["blob_id"]]
    # a hit in the ticket text (a .json under content/) names the way out too
    other = make(proj)
    (Path(other["path"]) / "content" / "helper-transcript.jsonl").unlink()
    tf = next((Path(other["path"]) / "content").glob("ticket-*.json"))
    tf.write_text(json.dumps({"note": f"token {GH_TOKEN}"}))
    code, _, err = run("relay", "problem", "share", other["ref"])
    assert code == 2 and "--without-content" in err


def _dash_report(proj, **body):
    """The dashboard's Report a problem dialog, server side (diagapi.make_report), as the page sends it."""
    import base64
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workspace-addons" / "dashboard" / "src"))
    diagapi = pytest.importorskip("orch_dashboard.diagapi")
    tid = stuck(proj, title="Send the newsletter")
    files = [{"name": n, "data": base64.b64encode(b).decode()} for n, b in body.pop("files", [])]
    return diagapi.make_report(proj, {"ticket": tid, "note": "stuck since 10:00", "files": files, **body})


def test_dashboard_report_ticked_by_default_goes_to_the_relay(proj, srv):
    """ORCH-2434 O-03: with a relay connected the box starts ticked, so the page sends share=true."""
    code, out = _dash_report(proj, share=True)
    assert code == 200 and "share_error" not in out and out["shared"]["to"]
    assert len(srv.problems) == 1 and srv.problems[0]["ref"] == out["ref"]


def test_dashboard_report_unticked_stays_here(proj, srv):
    """ORCH-2434 O-03: the person unticked the box: the page sends no share flag and nothing leaves."""
    code, out = _dash_report(proj)
    assert code == 200 and "shared" not in out and "share_error" not in out
    assert Path(out["path"]).is_dir() and not srv.problems and not srv.blobs


def test_dashboard_report_ticked_is_still_stopped_by_a_secret(proj, srv):
    """ORCH-2434 O-03 / R5.2: ticked by default must not skip the secret check. The report stays here,
    the person sees why, nothing reaches the relay and the secret is not echoed."""
    key = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    code, out = _dash_report(proj, share=True, files=[("notes.txt", f"token {key}\n".encode())])
    assert code == 200 and "shared" not in out and "nothing was sent" in out["share_error"]
    assert key not in json.dumps(out) and Path(out["path"]).is_dir()
    assert not srv.problems and not srv.blobs


def _same_logs(*made, new=b""):
    """The same hours of log lines in each report (as reports made in a row have), plus `new` in the last."""
    for i, m in enumerate(made):
        f = Path(m["path"])
        (f / "logs").mkdir(exist_ok=True)
        (f / "record").mkdir(exist_ok=True)
        extra = new if i == len(made) - 1 else b""
        (f / "logs" / "cli.jsonl").write_bytes(b'{"ev":"a"}\n{"ev":"b"}\n' + extra)
        (f / "record" / "r1.jsonl").write_bytes(b'{"kind":"x"}\n')


def test_log_lines_shared_with_an_earlier_report_are_not_sent_again(proj, run, srv):
    """ORCH-2915: reports made in a row carry the same hours of logs; each line travels once a day."""
    first, second = make(proj), make(proj)
    _same_logs(first, second, new=b'{"ev":"c"}\n')
    assert run("relay", "problem", "share", first["ref"])[0] == 0
    code, out, _ = run("relay", "problem", "share", second["ref"], "--dry-run")
    assert code == 0 and "without the log lines shared with an earlier report" in out
    assert run("relay", "problem", "share", second["ref"])[0] == 0
    p = srv.problems[1]
    with tarfile.open(fileobj=io.BytesIO(srv.blobs[p["blob_id"]]), mode="r:") as t:
        got = {m.name.split("/", 1)[1]: t.extractfile(m).read() for m in t}
    assert got["logs/cli.jsonl"] == b'{"ev":"c"}\n'  # only the new line travels
    assert "record/r1.jsonl" not in got  # nothing new in it: not sent at all
    pid = srv.problems[0]["id"]
    assert (
        f"3 log lines in 2 files were already shared from this workspace with {first['ref']} (problem {pid})"
        in (p["summary"])
    )
    assert b"(Sent before:" in got["SUMMARY.md"] and p["files"] == len(got)
    folder = Path(second["path"])  # the report here stays whole
    assert (folder / "logs" / "cli.jsonl").read_bytes().count(b"\n") == 3
    assert b"Sent before" not in (folder / "SUMMARY.md").read_bytes()
    # the same report again: a retry, not a new problem
    assert run("relay", "problem", "share", second["ref"])[0] == 0 and len(srv.problems) == 2


def test_a_report_shared_more_than_a_day_ago_does_not_hold_lines_back(proj, run, srv):
    first, second = make(proj), make(proj)
    _same_logs(first, second)
    assert run("relay", "problem", "share", first["ref"])[0] == 0
    old = time.time() - relay_problems.SENT_WITHIN - 60
    os.utime(Path(first["path"]) / relay_problems.SHARED, (old, old))
    assert run("relay", "problem", "share", second["ref"])[0] == 0
    assert "Sent before" not in srv.problems[1]["summary"]


def _archive(srv, i) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(srv.blobs[srv.problems[i]["blob_id"]]), mode="r:") as t:
        return {m.name.split("/", 1)[1]: t.extractfile(m).read() for m in t}


def _shared_ago(made, hours):
    at = time.time() - hours * 3600
    os.utime(Path(made["path"]) / relay_problems.SHARED, (at, at))


def test_a_line_an_earlier_report_left_out_is_not_counted_as_sent_by_it(proj, run, srv):
    """ORCH-5638: A sends the line; B (23 hours later) leaves it out and names A; C comes when A is older
    than a day. B's folder still holds the line, its archive does not: C must not point to B for it."""
    a, b, c = make(proj), make(proj), make(proj)
    _same_logs(a, b, c)
    line = b'{"ev":"a"}\n'
    assert run("relay", "problem", "share", a["ref"])[0] == 0
    _shared_ago(a, 23)
    assert run("relay", "problem", "share", b["ref"])[0] == 0
    assert "logs/cli.jsonl" not in _archive(srv, 1) and a["ref"] in srv.problems[1]["summary"]
    _shared_ago(a, 25)
    _shared_ago(b, 2)
    assert run("relay", "problem", "share", c["ref"])[0] == 0
    got = _archive(srv, 2)
    assert line in got.get("logs/cli.jsonl", b"") and got["record/r1.jsonl"] == b'{"kind":"x"}\n'
    assert "Sent before" not in srv.problems[2]["summary"]
    kept = json.loads((Path(b["path"]) / relay_problems.SHARED).read_text())
    assert kept["left"] == {"logs/cli.jsonl": [[1, 2]], "record/r1.jsonl": [[1, 1]]}  # lines in the file here


def test_a_later_report_names_the_report_that_sent_each_line(proj, run, srv):
    """ORCH-5638: B sent only its new line. C leaves that one out and names B, and names A (still inside
    the day) for the lines A sent, never B for them."""
    a, b = make(proj), make(proj)
    _same_logs(a, b, new=b'{"ev":"c"}\n')
    assert run("relay", "problem", "share", a["ref"])[0] == 0
    assert run("relay", "problem", "share", b["ref"])[0] == 0
    # the same report again: its archive on the relay is still the first one, so the note stays
    assert run("relay", "problem", "share", b["ref"])[0] == 0 and len(srv.problems) == 2
    kept = json.loads((Path(b["path"]) / relay_problems.SHARED).read_text())
    assert kept["left"]["logs/cli.jsonl"] == [[1, 2]]
    c = make(proj)
    _same_logs(c, new=b'{"ev":"c"}\n{"ev":"d"}\n')
    files, note = relay_problems.payload(Path(c["path"]))
    assert dict((r, d) for r, d, _ in files)["logs/cli.jsonl"] == b'{"ev":"d"}\n'
    pa, pb = srv.problems[0]["id"], srv.problems[1]["id"]
    assert f"{a['ref']} (problem {pa})" in note and f"{b['ref']} (problem {pb})" in note
    _shared_ago(a, 25)  # A is out of the day: only the line B really sent is still held back
    files, note = relay_problems.payload(Path(c["path"]))
    assert dict((r, d) for r, d, _ in files)["logs/cli.jsonl"] == b'{"ev":"a"}\n{"ev":"b"}\n{"ev":"d"}\n'
    assert a["ref"] not in note and "1 log lines in 1 files" in note


def test_a_note_of_left_out_lines_that_cannot_be_read_sends_the_lines_again(proj, run, srv):
    a, b = make(proj), make(proj)
    _same_logs(a, b)
    assert run("relay", "problem", "share", a["ref"])[0] == 0
    f = Path(a["path"]) / relay_problems.SHARED
    f.write_text(json.dumps(json.loads(f.read_text()) | {"left": {"logs/cli.jsonl": "all"}}))
    files, _ = relay_problems.payload(Path(b["path"]))
    got = dict((r, d) for r, d, _ in files)
    assert got["logs/cli.jsonl"].count(b"\n") == 2 and "record/r1.jsonl" not in got


# ---------------------------------------------------------------- pictures nobody looked at (ORCH-3013)

# A screenshot whose pixels show a live key: the bytes hold no text the secret check can read.
SHOT = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4


def test_cannot_read_tells_pictures_and_packed_files_from_text():
    cannot = relay_problems.cannot_read
    assert cannot(SHOT) and cannot(b"\xff\xd8\xff\xe0JFIF") and cannot(b"GIF89a\x01\x00\x80")
    assert cannot(b"PK\x03\x04\x14\x00") and cannot(b"%PDF-1.7\nplain") and cannot("ü".encode("utf-16"))
    assert not cannot(b"") and not cannot("a log line\nGrüezi\n".encode()) and not cannot(b'{"a": 1}')


def test_a_picture_nobody_looked_at_stays_here_and_the_rest_is_sent(proj, run, srv, helper):
    """The leak: a screenshot with a live key in its pixels went to the relay because the secret check
    reads bytes. Now the picture stays, the report still goes, and both sides are told."""
    made = make(proj, files=[("Screenshot 06-44.png", SHOT), ("notes.txt", b"it froze at ten\n")])
    ref = made["ref"]
    code, out, _ = run("relay", "problem", "share", ref, "--dry-run")
    assert code == 0 and "1 added file(s)" in out and "Screenshot 06-44.png" in out
    assert "stays on this computer" in out and f"orch relay problem share {ref} --with-pictures" in out
    code, out, err = run("relay", "problem", "share", ref)
    assert code == 0, err
    assert "1 added picture or file (Screenshot 06-44.png) stays on this computer" in out
    p = srv.problems[0]
    blob = srv.blobs[p["blob_id"]]
    got = names(blob)
    assert f"{ref}/attachments/notes.txt" in got and not any("Screenshot" in n for n in got)
    assert SHOT not in blob and p["attachments"] == 1 and p["files"] == len(got)
    said = "Stayed on the sender's computer: 1 added picture or file orch cannot read (Screenshot 06-44.png)"
    assert said in p["summary"]
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:") as t:
        assert said in t.extractfile(f"{ref}/SUMMARY.md").read().decode()
    # the picture itself is still in the report here
    assert (Path(made["path"]) / "attachments" / "Screenshot 06-44.png").read_bytes() == SHOT


def test_a_person_who_looked_sends_the_pictures_too(proj, run, srv, person):
    made = make(proj, files=[("shot.png", SHOT)])
    ref = made["ref"]
    code, out, err = run("relay", "problem", "share", ref, "--with-pictures")
    assert code == 0, err
    assert "stay" not in out
    p = srv.problems[0]
    assert f"{ref}/attachments/shot.png" in names(srv.blobs[p["blob_id"]]) and p["attachments"] == 1
    assert "Stayed on the sender" not in p["summary"]


def test_a_helper_cannot_say_it_looked_at_the_pictures(proj, run, srv, helper, monkeypatch):
    import sys

    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    made = make(proj, files=[("shot.png", SHOT)])
    code, _, err = run("relay", "problem", "share", made["ref"], "--with-pictures")
    assert code == 2 and "Only a person can do this" in err
    assert not srv.problems and not srv.blobs


def test_report_command_keeps_a_picture_here_and_says_so(proj, run, srv, helper):
    (proj / "shot.png").write_bytes(SHOT)
    code, out, err = run("report", "problem", "the board froze", "--file", "shot.png")
    assert code == 0, err
    assert "Sent to the admin of" in out and "(shot.png) stays on this computer" in out
    assert not any("shot.png" in n for n in names(srv.blobs[srv.problems[0]["blob_id"]]))
    res = json.loads(run("report", "problem", "again", "--file", "shot.png", "--json")[1])
    assert res["stayed"] == ["shot.png"] and res["shared"]["id"]


def test_dashboard_report_sends_pictures_only_with_the_persons_tick(proj, srv):
    code, out = _dash_report(proj, share=True, files=[("shot.png", SHOT)])
    assert code == 200 and out["shared"]["to"] and out["stayed"] == ["shot.png"]
    assert not any("shot.png" in n for n in names(srv.blobs[srv.problems[0]["blob_id"]]))
    assert srv.problems[0]["attachments"] == 0
    srv.problems.clear()
    code, out = _dash_report(proj, share=True, looked=True, files=[("shot.png", SHOT)])
    assert code == 200 and out["shared"]["to"] and "stayed" not in out
    assert any(n.endswith("/attachments/shot.png") for n in names(srv.blobs[srv.problems[0]["blob_id"]]))
    code, out = _dash_report(proj, share=True, looked="yes")
    assert code == 400


def test_a_text_file_is_still_read_and_a_secret_in_it_still_stops_the_send(proj, srv):
    key = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    made = make(proj, files=[("notes.txt", f"token {key}\n".encode()), ("shot.png", SHOT)])
    for looked in (False, True):
        with pytest.raises(Refused, match="nothing was sent"):
            relay_problems.share(proj, made["ref"], looked=looked)
    assert not srv.problems and not srv.blobs


def test_a_file_from_this_mac_added_to_a_report_stays_on_the_workspace(proj):
    from orch import macheld

    shot = b"\x89PNG\r\n\x1a\n from the Mac"
    macheld.add(proj, shot)
    made = make(proj, files=[("screen.png", shot)])
    with pytest.raises(Refused, match="came from your Mac"):
        relay_problems.scan(proj, Path(made["path"]))
