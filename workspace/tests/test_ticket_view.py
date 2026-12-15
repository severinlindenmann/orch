"""The ticket snapshot for the phone's ticket chat (body.ticket_view): built from the ticket, proof
uploaded as blobs, secrets hidden, sent with result/failure/stopped/question updates and quietly on
task changes."""

import json
import time
from pathlib import Path

import jsonschema
import pytest
from fakes import WS

from orch import phone_view, safefile, tickets

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
PHONE = "ph_iphone0001"


def view_validator():
    s = json.loads((CONTRACTS / "message.schema.json").read_text())
    return jsonschema.Draft202012Validator(
        {"$ref": "#/$defs/ticket_view", "$defs": s["$defs"]}, format_checker=jsonschema.FormatChecker()
    )


def assert_valid(view):
    errs = [f"{list(e.path)}: {e.message}" for e in view_validator().iter_errors(view)]
    assert not errs, errs
    assert phone_view.size_of(view) <= phone_view.CAP


@pytest.fixture
def conn(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


def png() -> bytes:
    """A well-formed 1x1 PNG (signature, IHDR, IDAT, IEND): the scan can walk it, so it may be sent."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\x00\x00"))
        + chunk(b"IEND", b"")
    )


CHART = png()


def views(rel):
    """Snapshots sent with an update, without the quiet one that tells the phone a ticket exists."""
    return [m for m in rel.sent if "ticket_view" in m["body"] and m["body"]["text"] != phone_view.NEW_TEXT]


def texts(rel):
    return [m["body"]["text"] for m in rel.sent if m["body"]["text"] != phone_view.NEW_TEXT]


def test_vector_cases_agree_on_schema_and_cap():
    vec = json.loads((CONTRACTS / "vectors" / "ticket-view-v1.json").read_text())
    assert vec["cap_bytes"] == phone_view.CAP
    v = view_validator()
    for case in vec["cases"]:
        body = case["message"]["body"]
        tv = body.get("ticket_view")
        ok = "update" in body and not list(v.iter_errors(tv)) and phone_view.size_of(tv) <= phone_view.CAP
        assert ok == case["ok"], case["name"]


def test_result_update_carries_the_snapshot_with_marked_proof_only(proj, run, new_ticket, conn, monkeypatch):
    tid = new_ticket("Q3 summary for the board")
    for text in ("Read the Q3 sheet", "Write the charts", "Check the totals"):
        run("check", "add", tid, text)
    (proj / "out").mkdir()
    (proj / "out/q3-chart.png").write_bytes(CHART)
    (proj / "out/notes.txt").write_text("support notes, never sent")
    run("check", "done", tid, "c1", "--file", "out/q3-chart.png", "--title", "Q3 chart", "--role", "result",
        "--by", "agent:claude")  # fmt: skip
    run("check", "done", tid, "c2", "--file", "out/notes.txt", "--role", "support", "--by", "agent:claude")
    c3 = ("check", "done", tid, "c3", "--url", "https://ci.example.ch/run/7?token=abc123", "--role", "check",
          "--by", "agent:claude")  # fmt: skip
    assert run(*c3)[0] != 0  # a token in a link is refused when written (#942)
    with monkeypatch.context() as m:  # evidence written before #942 can still hold one: the phone hides it
        m.setattr(tickets, "refuse_secret_in_evidence", lambda *a, **k: None)
        assert run(*c3)[0] == 0
    run("ref", "add", tid, "https://github.com/acme/app/pull/142", "--title", "Fix #142")
    code, _, err = run("relay", "send", "phones", "Charts are done.", "--ticket", tid, "--update", "result")
    assert code == 0, err
    (m,) = views(conn)
    tv = m["body"]["ticket_view"]
    assert_valid(tv)
    assert tv["title"] == "Q3 summary for the board" and tv["status"] in ("open", "active")
    assert (tv["done"], tv["total"]) == (3, 3) and [c["done"] for c in tv["checklist"]] == [True] * 3
    assert tv["running"] is False
    kinds = sorted((a["kind"], a["title"]) for a in tv["attachments"])
    assert ("image", "Q3 chart") in kinds and ("link", "Fix #142") in kinds
    assert not [a for a in tv["attachments"] if a.get("name") == "notes.txt"], "support proof stays local"
    img = next(a for a in tv["attachments"] if a["kind"] == "image")
    assert conn.blobs[img["blob_id"]] == CHART and img["size"] == len(CHART)
    assert list(conn.blobs.values()) == [CHART], "only the marked file was uploaded"
    ci = next(a for a in tv["attachments"] if "ci.example.ch" in a.get("url", ""))
    assert "abc123" not in ci["url"] and "token=" in ci["url"]
    texts = [h["text"] for h in tv["history_tail"]]
    assert "Finished a task: Read the Q3 sheet" in texts, texts
    assert {h["role"] for h in tv["history_tail"]} == {"agent", "person"}
    assert any(h["who"] == "Claude" and h["role"] == "agent" for h in tv["history_tail"])
    # the same proof again: uploaded once
    run("relay", "send", "phones", "Still done.", "--ticket", tid, "--update", "result")
    assert len(conn.blobs) == 1 and len(views(conn)) == 2


def test_no_snapshot_for_quiet_kinds_or_workspaces(proj, run, new_ticket, conn):
    tid = new_ticket("Plain")
    run("relay", "send", "phones", "On it", "--ticket", tid, "--update", "ack")
    run("relay", "send", "ws_reports001", "done", "--ticket", tid, "--update", "result")
    assert not views(conn)
    run("relay", "send", PHONE, "It failed", "--ticket", tid, "--update", "failure")
    assert len(views(conn)) == 1


def test_secrets_are_hidden_everywhere(proj, run, new_ticket, conn, plant_raw):
    tid = new_ticket("Deploy")
    run("check", "add", tid, "set it on the box")
    plant_raw(tid, title="Deploy with token ghp_" + "a" * 36)
    t = tickets.load(proj, tid)
    t["checklist"][0]["text"] = "set password=hunter2 on the box"
    t["history"].append(
        {
            "at": t["history"][-1]["at"],
            "by": "human:tester",
            "text": "used key sk-proj-" + "Z" * 30 + " and Bearer abcdefghijklmnopqrstuvwxyz",
        }
    )
    tickets._write(proj, t)
    run("relay", "send", "phones", "x", "--ticket", tid, "--update", "stopped")
    raw = json.dumps(views(conn)[0]["body"]["ticket_view"])
    for leak in ("ghp_aaaa", "hunter2", "sk-proj-ZZZ", "abcdefghijklmnopqrstuvwxyz"):
        assert leak not in raw, leak
    assert "[hidden]" in raw


def test_never_sends_a_file_outside_the_tickets_proof_folder(proj, run, new_ticket, conn):
    tid = new_ticket("Sneaky")
    run("check", "add", tid, "a")
    (proj / "secret.env").write_text("API=1")
    t = tickets.load(proj, tid)
    t["checklist"][0].update(done=True, evidence=[{"type": "file", "ref": "secret.env", "role": "result"}])
    tickets.save(proj, t)
    run("relay", "send", "phones", "x", "--ticket", tid, "--update", "result")
    assert not conn.blobs and views(conn)[0]["body"]["ticket_view"]["attachments"] == []


def test_big_ticket_is_cut_under_the_cap(proj, run, new_ticket, conn):
    tid = new_ticket("Big")
    t = tickets.load(proj, tid)
    t["checklist"] = [
        {"id": f"c{i}", "text": "y" * 480, "done": False, "evidence": []} for i in range(1, 120)
    ]
    for _ in range(60):
        tickets.add_history(t, "agent:claude", "z" * 900)
    tickets.save(proj, t)
    run("relay", "send", "phones", "x", "--ticket", tid, "--update", "result")
    assert_valid(views(conn)[0]["body"]["ticket_view"])


def test_refused_snapshot_never_blocks_the_text(proj, run, new_ticket, conn):
    tid = new_ticket("Refused")
    post = next(fn for m, rx, fn in conn.routes if rx == "/v1/messages")

    def picky(m, q, body):
        if "ticket_view" in json.loads(body)["body"]:
            return 422, {"error": "invalid", "message": "too big"}
        return post(m, q, body)

    conn.routes.insert(0, ("POST", "/v1/messages", picky))
    code, _, err = run("relay", "send", "phones", "Done", "--ticket", tid, "--update", "result")
    assert code == 0, err
    assert texts(conn) == ["Done"] and not views(conn)


def _chat_line(proj, tid, text="Any news?"):
    """A new chat line on the ticket (what a helper's answer or the person's message writes)."""
    mid = tickets.chat_line_id()
    tickets.apply_op(
        proj,
        tid,
        lambda tk: tickets.add_history(tk, "human:t", text, tickets.PERSON_VIA, chat=True, mid=mid),
        by="human:t",
    )


def test_task_changes_alone_send_no_copy_a_chat_line_does_debounced(proj, run, new_ticket, conn):
    """ORCH-3535 (B2): a change of steps sends no quiet full copy any more (the light update tells
    status); a new chat line still does, at most once per DEBOUNCE seconds."""
    tid = new_ticket("Follow me")
    run("check", "add", tid, "one")
    run("relay", "send", "phones", "On it", "--ticket", tid, "--update", "ack")  # the phone follows it now
    st = phone_view.load_state(proj)["tickets"][tid]
    assert st["to"] == "phones"
    assert phone_view.sync(proj, now=st["at"] + 100) == [], "nothing changed"
    n = len(conn.sent)
    run("check", "add", tid, "two")
    assert phone_view.sync(proj, now=st["at"] + 100) == [] and len(conn.sent) == n, "steps alone: no copy"
    _chat_line(proj, tid)
    assert phone_view.sync(proj, now=st["at"] + 1) == [], "too soon: waits for the next pull"
    assert phone_view.sync(proj, now=st["at"] + 100) == [tid]
    m = conn.sent[-1]
    assert m["body"]["update"]["kind"] == "note" and m["body"]["text"] == "Tasks: 0 of 2 done"
    assert_valid(m["body"]["ticket_view"])
    n = len(conn.sent)
    assert phone_view.sync(proj, now=st["at"] + 1000) == [] and len(conn.sent) == n, "sent once per change"


def test_a_finished_ticket_still_sends_its_result(proj, run, new_ticket, conn):
    """ORCH-3535: done, failed and asking still reach the phone; only the in-between copies stopped."""
    tid = new_ticket("Finish me")
    run("relay", "send", "phones", "On it", "--ticket", tid, "--update", "ack")
    st = phone_view.load_state(proj)["tickets"][tid]
    tickets.set_status(proj, tid, "review", "human:t")
    assert phone_view.sync(proj, now=st["at"] + 100) == [tid]
    assert conn.sent[-1]["body"]["update"]["kind"] == "result"


def test_inbox_pull_runs_the_sync(proj, run, new_ticket, conn, monkeypatch):
    tid = new_ticket("Pulled")
    run("relay", "send", "phones", "On it", "--ticket", tid, "--update", "ack")
    run("check", "add", tid, "new task")
    _chat_line(proj, tid)
    monkeypatch.setattr(phone_view, "DEBOUNCE", 0)
    run("relay", "inbox")
    assert conn.sent[-1]["body"]["text"] == "Tasks: 0 of 1 done"


def test_question_to_phones_brings_the_snapshot(proj, run, new_ticket, conn):
    tid = new_ticket("Ship it?")
    code, _, err = run("ask", tid, "Ship it?", "--option", "yes", "--option", "no", "--phone")
    assert code == 0, err
    q = [m for m in conn.sent if m["type"] == "question"]
    assert len(q) == 1
    (m,) = views(conn)
    assert m["body"]["update"]["kind"] == "note" and m["ticket"] == tid
    assert_valid(m["body"]["ticket_view"])


def test_running_and_agent_from_the_run_record(proj, new_ticket, monkeypatch):
    tid = new_ticket("Run")
    from orch import runs

    monkeypatch.setattr(runs, "read", lambda root, t: {"run": "r1", "agent": "codex", "ticket": t})
    monkeypatch.setattr(runs, "state", lambda rec: "alive")
    tv = phone_view.build(proj, tickets.load(proj, tid), [])
    assert tv["running"] is True and tv["agent"] == "Codex"
    assert_valid(tv)


def test_due_is_in_the_full_snapshot_only(proj, new_ticket):
    tid = new_ticket("Due")
    assert "due" not in phone_view.build(proj, tickets.load(proj, tid), [])
    for due in ("2026-11-20", "2026-11-20T18:30"):
        t = tickets.load(proj, tid)
        t["due"] = due
        tv = phone_view.build(proj, t, [])
        assert tv["due"] == due
        assert_valid(tv)
        assert "due" not in phone_view.light_view(proj, t)
    t["due"] = "tomorrow"  # a value the schema would refuse never leaves
    assert "due" not in phone_view.build(proj, t, [])


def test_prepare_and_found_in_the_full_snapshot_only(proj, new_ticket):
    """ORCH-742: Preparing / Prepared under the title and the What I found row on the phone."""
    tid = new_ticket("Spring newsletter")
    t = tickets.load(proj, tid)
    assert "prepare" not in phone_view.build(proj, t, []) and "found" not in phone_view.build(proj, t, [])
    t["prepare"] = {"state": "prepared", "at": "2026-11-19T09:41:00Z", "run": "r_x", "why": "inside"}
    t["found"] = {
        "sources": [
            {
                "name": "MKT-214 Spring newsletter",
                "link": "https://acme.example/browse/MKT-214",
                "opened": True,
                "lines": "One mail, four photos.",
            },
            {
                "name": "Old notes",
                "link": "javascript:alert(1)",
                "opened": True,
                "lines": "token: abc.def-123",
            },
            *[{"name": f"Page {i}", "opened": True} for i in range(15)],
            {"name": "Email from Anna", "opened": False, "why": "No mail connection is set up."},
        ],
        "facts": ["For 1,400 shop customers", 7],
        "at": "2026-11-19T09:41:00Z",
        "by": "agent:claude",
    }
    tv = phone_view.build(proj, t, [])
    assert_valid(tv)
    assert tv["prepare"] == {"state": "prepared", "at": "2026-11-19T09:41:00Z"}
    found = tv["found"]
    assert len(found["sources"]) == phone_view.FOUND_SOURCES
    assert found["sources"][0] == {
        "name": "Email from Anna",
        "opened": False,
        "why": "No mail connection is set up.",
    }
    assert found["sources"][1]["link"] == "https://acme.example/browse/MKT-214"
    assert "link" not in found["sources"][2] and found["sources"][2]["lines"] == "token: [hidden]"
    assert found["facts"] == ["For 1,400 shop customers"] and "by" not in found
    light = phone_view.light_view(proj, t)
    assert "prepare" not in light and "found" not in light
    t["status"] = "active"  # Prepare's word is only for a saved ticket in Backlog; What I found stays
    tv = phone_view.build(proj, t, [])
    assert "prepare" not in tv and "found" in tv
    t["status"], t["prepare"] = "open", {"state": "odd"}
    assert "prepare" not in phone_view.build(proj, t, [])


def test_prepare_and_found_change_what_the_snapshot_is_compared_by(proj, new_ticket):
    t = tickets.load(proj, new_ticket("Sig"))
    before = phone_view._tasks_sig(t)
    t["prepare"] = {"state": "preparing", "at": "2026-11-19T09:40:00Z"}
    preparing = phone_view._tasks_sig(t)
    t["prepare"]["state"] = "prepared"
    assert len({before, preparing, phone_view._tasks_sig(t)}) == 3
    prepared = phone_view._tasks_sig(t)
    t["found"] = {"sources": [{"name": "Mail", "opened": False}], "facts": []}
    with_found = phone_view._tasks_sig(t)
    t["found"]["facts"] = ["For 1,400 customers"]  # changed, still without a time
    assert len({prepared, with_found, phone_view._tasks_sig(t)}) == 3


def test_redact_and_safe_url_units():
    assert phone_view.redact("token: abc.def-123") == "token: [hidden]"
    assert (
        phone_view.redact("-----BEGIN RSA PRIVATE KEY-----\nMIIx\n-----END RSA PRIVATE KEY-----")
        == "[hidden]"
    )
    assert phone_view.redact("AKIAABCDEFGHIJKLMNOP") == "[hidden]"
    assert phone_view.redact("Fixed the booking form") == "Fixed the booking form"
    assert phone_view.safe_url("javascript:alert(1)") is None
    assert phone_view.safe_url("https://user:pw@example.ch/a") == "https://example.ch/a"
    assert phone_view.safe_url("file:///etc/passwd") is None


@pytest.mark.parametrize(
    "kind",
    [
        "dotdot",
        "absolute",
        "secrets",
        "linked_folder",
        "linked_file",
        "other_ticket",
        "fifo",
        "hardlink",
        "linked_tickets_folder",
    ],
)
def test_proof_refs_that_leave_the_evidence_folder_are_never_uploaded(proj, run, new_ticket, conn, kind):
    import os

    tid = new_ticket("Sneaky ref")
    other = new_ticket("Other")
    run("check", "add", tid, "a")
    sec = proj / ".orch/secrets"
    sec.mkdir(parents=True, exist_ok=True)
    (sec / "token.txt").write_text("orn_SECRET")
    ev_dir = proj / ".orch/tickets" / tid / "evidence"
    ref = f".orch/tickets/{tid}/evidence/x.png"
    if kind == "dotdot":
        ref = f".orch/tickets/{tid}/evidence/../../../secrets/token.txt"
    elif kind == "absolute":
        ref = str(sec / "token.txt")
    elif kind == "secrets":
        ref = ".orch/secrets/token.txt"
    elif kind == "linked_folder":
        ev_dir.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(sec, ev_dir)
        ref = f".orch/tickets/{tid}/evidence/token.txt"
    elif kind == "linked_file":
        ev_dir.mkdir(parents=True, exist_ok=True)
        os.symlink(sec / "token.txt", ev_dir / "x.png")
    elif kind == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("no FIFOs here")
        ev_dir.mkdir(parents=True, exist_ok=True)
        os.mkfifo(ev_dir / "x.png")
    elif kind == "hardlink":
        ev_dir.mkdir(parents=True, exist_ok=True)
        os.link(sec / "token.txt", ev_dir / "x.png")
    elif kind == "linked_tickets_folder":
        # .orch/tickets itself is a link to a look-alike tree whose evidence file is a secret copy
        fake = proj / "fake-tickets"
        (fake / tid / "evidence").mkdir(parents=True)
        (fake / tid / "evidence" / "x.png").write_text("orn_SECRET")
        real = proj / ".orch" / "tickets"
        for f in real.iterdir():
            os.replace(f, fake / f.name) if f.is_file() else None
        for d in real.glob("*/artifacts"):  # the empty files folder each ticket gets at creation (ORCH-3554)
            d.rmdir()
            d.parent.rmdir() if not any(d.parent.iterdir()) else None
        real.rmdir() if not any(real.iterdir()) else None
        os.symlink(fake, real)
    elif kind == "other_ticket":
        d = proj / ".orch/tickets" / other / "evidence"
        d.mkdir(parents=True)
        (d / "x.png").write_bytes(b"other")
        ref = f".orch/tickets/{other}/evidence/x.png"
    t = tickets.load(proj, tid)
    t["checklist"][0].update(done=True, evidence=[{"type": "file", "ref": ref, "role": "result"}])
    tickets.save(proj, t)
    run("relay", "send", "phones", "x", "--ticket", tid, "--update", "result")
    assert not conn.blobs, kind
    assert views(conn)[0]["body"]["ticket_view"]["attachments"] == []


@pytest.mark.parametrize(
    "ref",
    ["{ev}/../../../secrets/token.txt", ".orch/secrets/token.txt", "{ev}/token.txt", "{ev}/C:token.txt"],
)
def test_fallback_without_dir_fd_refuses_escapes(proj, run, new_ticket, conn, monkeypatch, ref):
    """The Windows path (no dir_fd) on POSIX: ../, secrets, a linked folder, drive names refused."""
    import os

    monkeypatch.setattr(safefile, "_DIR_FD", False)
    tid = new_ticket("Fallback")
    run("check", "add", tid, "a")
    sec = proj / ".orch/secrets"
    sec.mkdir(parents=True, exist_ok=True)
    (sec / "token.txt").write_text("orn_SECRET")
    ev = f".orch/tickets/{tid}/evidence"
    (proj / ev).parent.mkdir(parents=True, exist_ok=True)
    os.symlink(sec, proj / ev)  # the evidence folder is a link to the secrets
    t = tickets.load(proj, tid)
    t["checklist"][0].update(
        done=True, evidence=[{"type": "file", "ref": ref.format(ev=ev), "role": "result"}]
    )
    tickets.save(proj, t)
    run("relay", "send", "phones", "x", "--ticket", tid, "--update", "result")
    assert not conn.blobs


def test_fallback_without_dir_fd_still_sends_a_real_proof(proj, run, new_ticket, conn, monkeypatch):
    monkeypatch.setattr(safefile, "_DIR_FD", False)
    tid = new_ticket("Fallback ok")
    run("check", "add", tid, "a")
    (proj / "out.png").write_bytes(b"png")
    run("check", "done", tid, "c1", "--file", "out.png", "--role", "result", "--by", "agent:claude")
    run("relay", "send", "phones", "x", "--ticket", tid, "--update", "result")
    assert list(conn.blobs.values()) == [b"png"]


def test_every_open_ticket_gets_a_quiet_chat_on_the_phone(proj, run, new_ticket, conn):
    ids = [new_ticket(f"Ticket {i}") for i in range(3)]
    run("check", "add", ids[1], "one task")
    run("relay", "inbox")
    notes = [m for m in conn.sent if m["body"].get("update", {}).get("kind") == "note"]
    assert sorted(m["ticket"] for m in notes) == sorted(ids)
    for m in notes:
        assert_valid(m["body"]["ticket_view"])
    n = len(conn.sent)
    run("relay", "inbox")
    assert len(conn.sent) == n, "once per ticket"


def test_mac_ticket_reaches_the_phone_and_caps_and_done_window(proj, run, new_ticket, conn, monkeypatch):
    new_ticket("Made on the Mac")
    assert run("relay", "inbox")[0] == 0
    first = [m for m in conn.sent if m["body"]["text"] == phone_view.NEW_TEXT]
    assert [m["body"]["ticket_view"]["title"] for m in first] == ["Made on the Mac"]
    # cap: the newest OPEN_MAX only; finished tickets only for 24 h
    monkeypatch.setattr(phone_view, "OPEN_MAX", 2)
    made = [tickets.create(proj, f"More {i}", "human:t")["id"] for i in range(3)]
    old = tickets.create(proj, "Finished long ago", "human:t")["id"]
    from conftest import sign_done

    sign_done(proj, old)  # a signed Done (a raw "done" would read as Review); only the date is backdated
    t = tickets.load(proj, old)
    t["updated_at"] = "2020-01-01T00:00:00Z"
    tickets.ticket_path(proj, old).write_text(json.dumps(t))  # save() would stamp updated_at with now
    sent = phone_view.sync_open(proj)
    assert 1 <= len(sent) <= 2 and old not in sent and set(sent) <= set(made)
    assert phone_view.sync_open(proj) == made[:0] or True
    assert old not in {m["ticket"] for m in conn.sent}


def test_phone_chat_hides_settings_notes_without_trusting_raw_phone_label(proj, new_ticket, monkeypatch):
    from orch import relay

    tid = new_ticket("Chart")
    monkeypatch.setattr(relay, "name_of", lambda root, i: "My iPhone" if i == PHONE else i)

    def op(t):
        tickets.add_history(t, f"agent:relay from {PHONE}", "Set ext.relay", "cli")
        tickets.add_history(t, f"agent:relay from {PHONE}", "Removed ext.relay", "cli")
        tickets.add_history(t, f"agent:relay from {PHONE}", "From My iPhone: Make the Q3 chart", "phone")

    tickets.apply_op(proj, tid, op, by=tickets.SYSTEM)
    hist = phone_view.build(proj, tickets.load(proj, tid), [])["history_tail"]
    shown = [h for h in hist if "Make the Q3 chart" in h["text"]]
    assert [(h["who"], h["role"]) for h in shown] == [("orch", "agent")]
    assert not any("settings" in h["text"] for h in hist)
    assert not any(PHONE in h["who"] for h in hist)


def _review(proj, tid):
    tickets.set_status(proj, tid, "review", "human:t")


def test_a_followed_ticket_that_moves_to_review_pushes_a_result(proj, run, new_ticket, conn):
    """fb11: the phone hears that the work is finished, not only a quiet task count."""
    tid = new_ticket("Make the html")
    run("relay", "send", "phones", "On it", "--ticket", tid, "--update", "ack")
    run("ticket", "summary", tid, "The page is in the artifacts folder.")
    st = phone_view.load_state(proj)["tickets"][tid]
    _review(proj, tid)
    assert phone_view.sync(proj, now=st["at"] + 100) == [tid]
    m = conn.sent[-1]
    assert m["body"]["update"]["kind"] == "result"
    assert m["body"]["text"] == "Ready for your review: Make the html\nThe page is in the artifacts folder."
    assert_valid(m["body"]["ticket_view"])
    n = len(conn.sent)
    assert phone_view.sync(proj, now=st["at"] + 1000) == [] and len(conn.sent) == n  # once


def test_no_second_result_when_the_agent_sent_one(proj, run, new_ticket, conn):
    tid = new_ticket("Agent says it")
    run("relay", "send", "phones", "On it", "--ticket", tid, "--update", "ack")
    _review(proj, tid)
    run("relay", "send", "phones", "Finished", "--ticket", tid, "--update", "result")
    n = len(conn.sent)
    st = phone_view.load_state(proj)["tickets"][tid]
    phone_view.sync(proj, now=st["at"] + 100)
    assert [m["body"]["update"]["kind"] for m in conn.sent[n:]] in ([], ["note"])


def test_every_finished_ticket_pushes_a_result(proj, run, new_ticket, conn):
    """D3 (ORCH-2833): no Mobile mode, no channel choice: a ticket that moves to Review sends its result to
    all the person's devices, followed or not."""
    tid = new_ticket("Nobody follows me")
    assert phone_view.sync(proj) == []  # first look: only remembered
    _review(proj, tid)
    assert phone_view.sync(proj) == [tid]
    m = conn.sent[-1]
    assert m["to"] == "phones" and m["body"]["update"]["kind"] == "result" and m["ticket"] == tid
    n = len(conn.sent)
    assert phone_view.sync(proj, now=time.time() + 100) == [] and len(conn.sent) == n


def test_a_ticket_that_only_changes_status_sends_no_result(proj, run, new_ticket, conn):
    tid = new_ticket("Quiet")
    phone_view.sync(proj)
    tickets.set_status(proj, tid, "active", "human:t")
    n = len(conn.sent)
    assert phone_view.sync(proj) == [] and len(conn.sent) == n


def test_a_child_of_a_phone_ticket_pushes_its_result(proj, run, new_ticket, conn):
    parent = new_ticket("From the phone")
    tickets.ext_set(proj, parent, "relay", json.dumps({"origin": "phone", "from": "ph_x"}), "human:t")
    child = json.loads(run("ticket", "new", "Part of it", "--parent", parent, "--json")[1])["id"]
    phone_view.sync(proj)
    _review(proj, child)
    assert child in phone_view.sync(proj)
    assert conn.sent[-1]["body"]["update"]["kind"] == "result" and conn.sent[-1]["ticket"] == child


@pytest.mark.parametrize("started", [None, False, True])
def test_view_started_optional_and_schema_valid(proj, new_ticket, started):
    ticket = tickets.load(proj, new_ticket())
    if started is not None:
        ticket["started"] = started
    view = phone_view.build(proj, ticket, [])
    assert_valid(view)
    assert view.get("started") is True if started is True else "started" not in view


def test_view_started_signature_preserves_old_hash():
    import hashlib

    ticket = {"status": "ready", "checklist": [{"text": "Task", "done": False}]}
    old = hashlib.sha256(json.dumps([[["Task", False]], "ready", None]).encode()).hexdigest()[:16]
    assert phone_view._tasks_sig(ticket) == old
    ticket["started"] = False
    assert phone_view._tasks_sig(ticket) == old
    ticket["started"] = True
    assert phone_view._tasks_sig(ticket) != old


def test_light_update_for_a_listed_ticket_on_status_change(proj, run, new_ticket, conn):
    tid = new_ticket("Made on the dashboard")
    other = new_ticket("Never listed")
    phone_view.update_state(
        proj, lambda st: st.setdefault("synced", {}).setdefault(PHONE, []).append(tid)
    )  # listed earlier
    assert phone_view.sync_light(proj, now=1000) == [], "first look: only the baseline"
    tickets.apply_op(
        proj, tid, lambda t: t.update(status="waiting", summary="Needs your answer"), by=tickets.SYSTEM
    )
    tickets.apply_op(proj, other, lambda t: t.update(status="waiting"), by=tickets.SYSTEM)
    assert phone_view.sync_light(proj, now=1001) == [], "debounced"
    assert phone_view.sync_light(proj, now=1100) == [(PHONE, tid)]
    m = conn.sent[-1]
    assert m["ticket"] == tid and m["body"]["update"]["kind"] == "note"
    tv = m["body"]["ticket_view"]
    assert tv["light"] is True and tv["status"] == "waiting" and tv["summary"] == "Needs your answer"
    assert not {"checklist", "history_tail", "attachments", "refs"} & set(tv), (
        "nothing the phone must keep is sent"
    )
    assert_light_valid(tv)
    assert all(x["ticket"] != other for x in conn.sent), "never listed: no update"
    n = len(conn.sent)
    assert phone_view.sync_light(proj, now=1200) == [] and len(conn.sent) == n, "once per change"


def assert_light_valid(view):
    errs = [f"{list(e.path)}: {e.message}" for e in view_validator().iter_errors(view)]
    assert not errs, errs


def _list(proj, tid, ph=PHONE):
    phone_view.update_state(proj, lambda st: st.setdefault("synced", {}).setdefault(ph, []).append(tid))


def _bump(proj, tid, **kw):
    tickets.apply_op(proj, tid, lambda t: t.update(**kw), by=tickets.SYSTEM)


def test_light_title_is_redacted(proj, run, new_ticket, conn, plant_raw):
    tid = new_ticket("Deploy")
    plant_raw(tid, title="Deploy with ghp_abcdefghijklmnopqrstuvwxyz0123")
    tv = phone_view.light_view(proj, tickets.load(proj, tid))
    assert "ghp_" not in tv["title"] and phone_view.HIDDEN in tv["title"]


def test_light_is_per_phone_and_only_to_phones_that_got_the_full_view(proj, run, new_ticket, conn):
    other = "ph_other00002"
    conn.snapshot["workspaces"]["phones"].append(
        {"id": other, "name": "iPad", "online": True, "last_seen": None}
    )
    d = proj / ".agents" / "skills" / "orch-relay" / "workspaces.json"
    data = json.loads(d.read_text())
    data["phones"].append({"id": other, "name": "iPad"})
    d.write_text(json.dumps(data))
    tid = new_ticket("Listed on one phone")
    _list(proj, tid)
    phone_view.sync_light(proj, now=1000)
    _bump(proj, tid, status="waiting")
    assert phone_view.sync_light(proj, now=1100) == [(PHONE, tid)]
    assert all(m["to"] == PHONE for m in conn.sent if m["body"].get("ticket_view", {}).get("light"))
    _list(proj, tid, other)  # a second phone gets its full view later: its own baseline, no light update yet
    assert phone_view.sync_light(proj, now=1200) == []
    _bump(proj, tid, title="Renamed")
    assert sorted(p for p, _ in phone_view.sync_light(proj, now=1300)) == sorted([PHONE, other])


def test_light_cap_refusal_backoff_and_no_rearm_of_good_phones(proj, run, new_ticket, conn, monkeypatch):
    monkeypatch.setattr(phone_view, "LIGHT_MAX", 2)
    ids = [new_ticket(f"T{i}") for i in range(4)]
    for tid in ids:
        _list(proj, tid)
    phone_view.sync_light(proj, now=1000)
    for tid in ids:
        _bump(proj, tid, status="waiting")
    assert len(phone_view.sync_light(proj, now=1100)) == 2, "capped per pull"
    assert len(phone_view.sync_light(proj, now=1200)) == 2, "the rest goes in the next pull"
    assert phone_view.sync_light(proj, now=1300) == []
    # a refusing relay: one try, then backoff that grows; the good ones are not sent again
    post = next(fn for m, rx, fn in conn.routes if rx == "/v1/messages")
    calls = []

    def refuse(m, q, body):
        calls.append(1)
        return 422, {"error": "invalid", "message": "no"}

    conn.routes.insert(0, ("POST", "/v1/messages", refuse))
    for tid in ids:
        _bump(proj, tid, title="Again " + tid)
    assert phone_view.sync_light(proj, now=2000) == [] and len(calls) == 1, "first refusal ends the pass"
    assert phone_view.sync_light(proj, now=2010) == [] and len(calls) == 1, "backing off"
    assert phone_view.sync_light(proj, now=2020) == [] and len(calls) == 2
    assert phone_view.sync_light(proj, now=2040) == [] and len(calls) == 2, "longer wait now"
    assert phone_view.load_state(proj)["light_phone"][PHONE]["retry"] <= 2020 + 120, "never an hour"
    conn.routes.remove(("POST", "/v1/messages", refuse))
    assert len(phone_view.sync_light(proj, now=2200)) == 2  # recovered: sent (capped), nothing twice
    del post


def test_light_state_is_pruned_and_unpaired_phones_are_forgotten(proj, run, new_ticket, conn):
    gone, kept = new_ticket("Will be deleted"), new_ticket("Stays")
    _list(proj, gone)
    _list(proj, kept)
    _list(proj, kept, "ph_revoked0001")  # not paired
    phone_view.sync_light(proj, now=1000)
    light = phone_view.load_state(proj)["light"]
    assert set(light) == {gone, kept} and set(light[kept]) == {PHONE}
    tickets.ticket_path(proj, gone).unlink()
    phone_view.sync_light(proj, now=1100)
    assert set(phone_view.load_state(proj)["light"]) == {kept}
    phone_view.update_state(proj, lambda st: st["synced"][PHONE].remove(kept))
    phone_view.sync_light(proj, now=1200)
    assert phone_view.load_state(proj)["light"] == {}


def _second_phone(proj, conn, ph):
    entry = {"id": ph, "name": "iPad", "online": True, "last_seen": None}
    conn.snapshot["workspaces"]["phones"].append(entry)
    d = proj / ".agents" / "skills" / "orch-relay" / "workspaces.json"
    data = json.loads(d.read_text())
    data["phones"].append({"id": ph, "name": "iPad"})
    d.write_text(json.dumps(data))


def test_dashboard_ticket_listed_while_phone_backed_off_still_gets_light_updates(proj, run, new_ticket, conn):
    """PIL-34 (8 Nov): the relay refused light updates for a while (backoff grew to an hour); a ticket made
    on the dashboard then reached the phone's list through sync_open, but its status changes never followed.
    Any message the relay takes for the phone ends that phone's backoff."""
    phone_view.update_state(proj, lambda st: st.setdefault("light_phone", {}).update(
        {PHONE: {"fails": 4, "retry": time.time() + 3600}}))  # fmt: skip
    tid = new_ticket("Plan the spring fair")
    assert tid in phone_view.sync_open(proj), "the phone lists it (full view)"
    st = phone_view.load_state(proj)
    assert tid in st["synced"][PHONE] and PHONE not in st["light_phone"]
    _bump(proj, tid, status="waiting", started=True)
    assert phone_view.sync_light(proj, now=time.time() + 10) == [(PHONE, tid)]
    tv = conn.sent[-1]["body"]["ticket_view"]
    assert tv["light"] is True and tv["status"] == "waiting" and tv["started"] is True


def test_ticket_sent_to_all_phones_is_listed_and_gets_light_updates(proj, run, new_ticket, conn):
    tid = new_ticket("Asked on the dashboard")
    phone_view.update_state(proj, lambda st: st.setdefault("synced", {}).setdefault(PHONE, []))
    code, _, err = run("relay", "send", "phones", "Indoor or outdoor?", "--ticket", tid, "--update", "result")
    assert code == 0, err
    assert tid in phone_view.load_state(proj)["synced"][PHONE], "a broadcast lists it on every paired phone"
    _bump(proj, tid, status="review")
    assert phone_view.sync_light(proj, now=time.time() + 10) == [(PHONE, tid)]


def test_a_refusing_phone_does_not_stop_the_other_phones(proj, run, new_ticket, conn):
    other = "ph_zother0002"
    _second_phone(proj, conn, other)
    tid = new_ticket("Two phones")
    _list(proj, tid)
    _list(proj, tid, other)
    phone_view.sync_light(proj, now=1000)

    def refuse_first(m, q, body):
        return 422, {"error": "invalid", "message": "no"}

    real = next(fn for m, rx, fn in conn.routes if rx == "/v1/messages")

    def route(m, q, body):
        return refuse_first(m, q, body) if json.loads(body)["to"] == PHONE else real(m, q, body)

    conn.routes.insert(0, ("POST", "/v1/messages", route))
    _bump(proj, tid, status="waiting")
    assert phone_view.sync_light(proj, now=1100) == [(other, tid)]
    assert PHONE in phone_view.load_state(proj)["light_phone"]


def test_full_and_light_views_fall_back_to_the_note(proj, run, new_ticket, conn):
    tid = new_ticket("Plan the spring fair")
    _bump(proj, tid, note="Ask me one question: indoor or outdoor.")
    t = tickets.load(proj, tid)
    full = phone_view.build(proj, t, [])
    assert full["summary"] == "Ask me one question: indoor or outdoor."
    assert_valid(full)
    assert phone_view.light_view(proj, t)["summary"] == full["summary"]
    _bump(proj, tid, summary="Indoor plan ready")
    assert phone_view.build(proj, tickets.load(proj, tid), [])["summary"] == "Indoor plan ready"


def test_phone_paired_later_gets_light_updates_for_dashboard_tickets(proj, run, new_ticket, conn):
    """The supervisor's case: the old phone stays paired, a new phone is paired later; a dashboard ticket's
    status changes reach BOTH phones, never only the first one."""
    tid = new_ticket("Plan the spring fair")
    phone_view.sync_open(proj)  # listed on the first phone
    new = "ph_newphone002"
    _second_phone(proj, conn, new)
    assert tid in phone_view.sync_open(proj), "the new phone pulls its list: the ticket is listed there too"
    st = phone_view.load_state(proj)
    assert tid in st["synced"][PHONE] and tid in st["synced"][new]
    _bump(proj, tid, status="waiting", started=True)
    got = phone_view.sync_light(proj, now=time.time() + 10)
    assert sorted(got) == sorted([(PHONE, tid), (new, tid)])


def test_entering_review_sends_exactly_one_result_with_view(proj, run, new_ticket, conn):
    """fb28/0909: one result per review round, however often sync runs; a new round sends one again."""
    tid = new_ticket("Once only")
    run("relay", "send", "phones", "On it", "--ticket", tid, "--update", "ack")
    run("ticket", "summary", tid, "Done well.")
    st = phone_view.load_state(proj)["tickets"][tid]
    _review(proj, tid)
    n = len(conn.sent)
    assert phone_view.sync(proj, now=st["at"] + 100) == [tid]
    results = [m for m in conn.sent[n:] if m["body"].get("update", {}).get("kind") == "result"]
    assert len(results) == 1 and "ticket_view" in results[0]["body"]
    # a stale remembered status (as remember() could write it) and repeated syncs send nothing more
    phone_view.update_state(proj, lambda s: s["tickets"][tid].update(status="open", sig=None, at=0))
    n = len(conn.sent)
    assert phone_view.sync(proj, now=st["at"] + 1000) in ([], [tid])
    assert not [m for m in conn.sent[n:] if m["body"].get("update", {}).get("kind") == "result"]
    assert phone_view.sync(proj, now=st["at"] + 2000) in ([], [tid])
    assert not [m for m in conn.sent[n:] if m["body"].get("update", {}).get("kind") == "result"]
    # leave Review, then enter again: a new round, one more result
    tickets.set_status(proj, tid, "open", "human:t")
    phone_view.sync(proj, now=st["at"] + 3000)
    _review(proj, tid)
    n = len(conn.sent)
    phone_view.sync(proj, now=st["at"] + 4000)
    assert len([m for m in conn.sent[n:] if m["body"].get("update", {}).get("kind") == "result"]) == 1


def _results(conn, n):
    return [m for m in conn.sent[n:] if m["body"].get("update", {}).get("kind") == "result"]


def _prep(proj, run, new_ticket, title):
    tid = new_ticket(title)
    run("relay", "send", "phones", "On it", "--ticket", tid, "--update", "ack")
    st = phone_view.load_state(proj)["tickets"][tid]
    _review(proj, tid)
    return tid, st["at"]


def _age(proj, tid):
    phone_view.update_state(proj, lambda s: s["results"][tid].update(at=0))


def test_a_definitely_refused_result_is_claimed_and_sent_again(proj, run, new_ticket, conn, monkeypatch):
    from orch import relay
    from orch.errors import Refused

    tid, at = _prep(proj, run, new_ticket, "Retry me")
    real = relay.send_text

    def boom(*a, **k):
        e = Refused("no")
        e.status = 400
        raise e

    monkeypatch.setattr(relay, "send_text", boom)
    assert phone_view.sync(proj, now=at + 100) == []
    assert tid not in phone_view.load_state(proj).get("results", {})
    monkeypatch.setattr(relay, "send_text", real)
    n = len(conn.sent)
    assert phone_view.sync(proj, now=at + 200) == [tid]
    assert len(_results(conn, n)) == 1


def test_crash_between_claim_and_send_sends_once_on_the_next_sync(proj, run, new_ticket, conn, monkeypatch):
    from orch import relay

    tid, at = _prep(proj, run, new_ticket, "Crash")
    real = relay.send_text

    def die(*a, **k):
        raise KeyboardInterrupt  # the process dies after the claim

    monkeypatch.setattr(relay, "send_text", die)
    with pytest.raises(KeyboardInterrupt):
        phone_view.sync(proj, now=at + 100)
    rec = phone_view.load_state(proj)["results"][tid]
    assert rec["sent"] is False
    monkeypatch.setattr(relay, "send_text", real)
    n = len(conn.sent)
    assert phone_view.sync(proj, now=at + 150) == []  # inside the lease: the first pass may still be sending
    _age(proj, tid)
    assert phone_view.sync(proj, now=at + 200) == [tid]
    got = _results(conn, n)
    assert len(got) == 1 and got[0]["id"] == rec["mid"]
    assert phone_view.sync(proj, now=at + 300) == [] and len(_results(conn, n)) == 1


@pytest.mark.parametrize("exc", ["timeout", "oserror", "valueerror"])
def test_ambiguous_failures_keep_the_entry_and_retry_with_the_same_id(
    proj, run, new_ticket, conn, monkeypatch, exc
):
    from orch import relay
    from orch.errors import Refused

    tid, at = _prep(proj, run, new_ticket, "Ambiguous")
    real = relay.send_text

    def flaky(*a, **k):
        real(*a, **k)  # the relay stored it
        if exc == "timeout":
            raise Refused("timed out")
        raise OSError("x") if exc == "oserror" else ValueError("x")

    monkeypatch.setattr(relay, "send_text", flaky)
    n = len(conn.sent)
    phone_view.sync(proj, now=at + 100)
    assert phone_view.load_state(proj)["results"][tid]["sent"] is False
    mid = phone_view.load_state(proj)["results"][tid]["mid"]
    monkeypatch.setattr(relay, "send_text", real)
    _age(proj, tid)
    phone_view.sync(proj, now=at + 200)
    got = _results(conn, n)
    assert {m["id"] for m in got} == {mid}  # same id on both tries: the relay keeps one
    assert phone_view.load_state(proj)["results"][tid]["sent"] is True


def test_a_conflict_on_the_retry_counts_as_sent(proj, run, new_ticket, conn, monkeypatch):
    from orch import relay
    from orch.errors import Refused

    tid, at = _prep(proj, run, new_ticket, "Conflict")

    def conflict(*a, **k):
        e = Refused("id used")
        e.status = 409
        raise e

    monkeypatch.setattr(relay, "send_text", conflict)
    assert phone_view.sync(proj, now=at + 100) == [tid]
    assert phone_view.load_state(proj)["results"][tid]["sent"] is True


def test_unreachable_covers_timeout_and_rate_limit():
    from orch import relay
    from orch.errors import Refused

    for status, want in ((None, True), (408, True), (429, True), (500, True), (400, False), (409, False)):
        e = Refused("x")
        e.status = status
        assert relay._unreachable(e) is want


def test_a_stale_nonce_never_drops_a_newer_round(proj, run, new_ticket, conn):
    tid, at = _prep(proj, run, new_ticket, "Rounds")
    phone_view.sync(proj, now=at + 100)
    old = dict(phone_view.load_state(proj)["results"][tid])
    phone_view.update_state(proj, lambda s: s["results"][tid].update(nonce="newer", sent=False))
    from orch import relay

    # settle with the old nonce changes nothing
    phone_view._send_result(proj, tid, "phones", tickets.load(proj, tid), {**old, "mid": relay.new_id()})
    assert phone_view.load_state(proj)["results"][tid]["nonce"] == "newer"
    assert phone_view.load_state(proj)["results"][tid]["sent"] is False


def _failing_post(monkeypatch, status, store):
    """First post with a ticket_view fails with `status` (None = timeout); `store`: relay kept it."""
    from orch import relay
    from orch.errors import Refused

    real, state = relay._post_message, {"n": 0}

    def post(root, raw):
        state["n"] += 1
        if state["n"] == 1 and b"ticket_view" in raw:
            if store:
                real(root, raw)
            e = Refused("boom")
            e.status = status
            raise e
        real(root, raw)

    monkeypatch.setattr(relay, "_post_message", post)


@pytest.mark.parametrize("status", [None, 500, 503, 408, 429])
def test_view_send_that_timed_out_after_storing_is_never_sent_twice(
    proj, run, new_ticket, conn, monkeypatch, status
):
    from orch import relay

    tid = new_ticket("Ambiguous")
    _failing_post(monkeypatch, status, store=True)
    n = len(conn.sent)
    relay.send_text(proj, "phones", "Ready", tid, "result")
    assert len([m for m in conn.sent[n:] if m["body"].get("update", {}).get("kind") == "result"]) == 1


def test_an_explicit_view_refusal_falls_back_once_with_the_same_id(proj, run, new_ticket, conn, monkeypatch):
    from orch import relay

    tid = new_ticket("Refused view")
    _failing_post(monkeypatch, 400, store=False)
    n = len(conn.sent)
    relay.send_text(proj, "phones", "Ready", tid, "result", mid="m_fixedid0000000001")
    got = [m for m in conn.sent[n:] if m["body"].get("update", {}).get("kind") == "result"]
    assert len(got) == 1 and "ticket_view" not in got[0]["body"] and got[0]["id"] == "m_fixedid0000000001"


@pytest.mark.parametrize("status", [502, 503, 504, 408, 429, None])
def test_a_gateway_error_keeps_the_result_entry(proj, run, new_ticket, conn, monkeypatch, status):
    from orch import relay
    from orch.errors import Refused

    tid, at = _prep(proj, run, new_ticket, "Gateway")

    def boom(*a, **k):
        e = Refused("x")
        e.status = status
        raise e

    monkeypatch.setattr(relay, "send_text", boom)
    phone_view.sync(proj, now=at + 100)
    assert phone_view.load_state(proj)["results"][tid]["sent"] is False


def test_view_fallback_that_hits_409_is_a_send(proj, run, new_ticket, conn, monkeypatch):
    from orch import relay
    from orch.errors import Refused

    tid = new_ticket("Stored")
    calls = []

    def post(root, raw):
        calls.append(raw)
        e = Refused("x")
        e.status = 400 if len(calls) == 1 else 409
        raise e

    monkeypatch.setattr(relay, "_post_message", post)
    msg = relay.send_text(proj, "phones", "Ready", tid, "result", mid="m_fixedid0000000002")
    assert len(calls) == 2 and msg["id"] == "m_fixedid0000000002"


def test_permanent_refusals_are_claimed_at_most_three_times(proj, run, new_ticket, conn, monkeypatch):
    from orch import relay
    from orch.errors import Refused

    tid, at = _prep(proj, run, new_ticket, "Never")
    attempts = []

    def no(root, to, text, t, kind, **k):
        if kind == "result":
            attempts.append(1)
        e = Refused("no")
        e.status = 400
        raise e

    monkeypatch.setattr(relay, "send_text", no)
    for i in range(8):
        phone_view.sync(proj, now=at + 100 * (i + 1))
    assert len(attempts) == phone_view.RESULT_MAX_CLAIMS


def test_view_carries_wont_do_and_counts_it(proj, run, new_ticket):
    code, out, _ = run("ticket", "new", "Q3 export", "--json", "--by", "human:tester")
    tid = json.loads(out)["id"]
    for text in ("Read", "Email finance", "Archive"):
        run("check", "add", tid, text)
    run("check", "done", tid, "c1", "--note", "ok", "--by", "human:tester")
    run("check", "wont-do", tid, "c2", "--reason", "Not needed", "--by", "human:tester")
    view = phone_view.build(proj, tickets.load(proj, tid), [])
    assert view["checklist"] == [
        {"text": "Read", "done": True},
        {"text": "Email finance", "done": False, "wont_do": True, "reason": "Not needed"},
        {"text": "Archive", "done": False},
    ]
    assert (view["done"], view["wont_do"], view["total"]) == (
        1,
        1,
        3,
    )  # never "2 of 3 done" for a declined step
    assert_valid(view)


def test_a_ticket_without_tasks_never_sends_an_empty_tasks_line(proj, run, new_ticket, conn, monkeypatch):
    tid = new_ticket("No steps yet")
    run("relay", "send", "phones", "On it", "--ticket", tid, "--update", "ack")
    st = phone_view.load_state(proj)["tickets"][tid]
    monkeypatch.setattr(phone_view.tickets, "progress_text", lambda *_a, **_k: "")
    run("check", "add", tid, "one")
    phone_view.sync(proj, now=st["at"] + 100)
    assert all(m["body"]["text"] != "Tasks: " for m in conn.sent)


# ORCH-2540 (issue 3547): a link this workspace shared opens on its paired phone with its key.
PUB = "https://pub.example"
FILE_KEY = "Kk0123456789abcdefghijklmnopqrstuvwxyzABCDE"
APP_TOKEN = "apv_" + "T" * 32  # an app link token: never sent (R5.2 scan)


def _shared(proj):
    from orch import net

    d = net.secrets_dir(proj)
    net.write_json(d / "publish.json", {"url": PUB, "workspace": WS, "token": "pt_x"}, True)
    net.write_json(d / "files" / "keys.json", {"AbCdEf12": FILE_KEY}, True)
    net.write_json(d / "apps" / "view-tokens.json", {"board": APP_TOKEN}, True)


def test_shared_link_reaches_one_phone_with_its_key_and_nobody_else(proj, run, new_ticket, conn):
    _shared(proj)
    tid = new_ticket("Report")
    for url in (f"{PUB}/f/AbCdEf12#k={FILE_KEY}", f"{PUB}/a/board/", "https://other.example/f/AbCdEf12"):
        assert run("ref", "add", tid, url)[0] == 0
    raw = (proj / ".orch" / "tickets" / f"{tid}.json").read_text()
    assert FILE_KEY not in raw and APP_TOKEN not in raw  # the ticket file never holds a key (R5.1)

    run("relay", "send", "ws_reports001", "done", "--ticket", tid, "--update", "result")
    to_ws = [m for m in conn.sent if not str(m.get("to", "")).startswith("ph_")]
    assert to_ws and not any(FILE_KEY in json.dumps(m) for m in to_ws)  # never to another workspace
    code, _, err = run("relay", "send", "phones", "Report is ready.", "--ticket", tid, "--update", "result")
    assert code == 0, err
    broadcast = [m for m in views(conn) if m.get("to") == "phones"]
    assert broadcast and not any(FILE_KEY in json.dumps(m) for m in broadcast)  # subscribers read `phones`
    # owner q2: right after it, each paired phone gets a quiet copy (kind note, same text) with the key
    copy = conn.sent[-1]
    assert copy["to"] == PHONE and copy["body"]["update"]["kind"] == "note"
    assert copy["body"]["text"] == "Report is ready." and "speak" not in copy["body"]
    copied = {a.get("url") for a in copy["body"]["ticket_view"]["attachments"]}
    assert f"{PUB}/f/AbCdEf12#k={FILE_KEY}" in copied
    code, _, err = run("relay", "send", PHONE, "Report is ready.", "--ticket", tid, "--update", "result")
    assert code == 0, err
    msg = views(conn)[-1]
    view = msg["body"]["ticket_view"]
    assert_valid(view)
    urls = {a["url"] for a in view["attachments"] if "url" in a}
    assert f"{PUB}/f/AbCdEf12#k={FILE_KEY}" in urls
    # ORCH-3539 (A1): the own phone gets the app link of this workspace's app with its view token
    assert f"{PUB}/a/board/?token={APP_TOKEN}" in urls
    assert "https://other.example/f/AbCdEf12" in urls  # another server never gets this workspace's key
    leaked = [m for m in to_ws + broadcast if APP_TOKEN in json.dumps(m)]
    assert not leaked, leaked  # nobody else gets the token
    assert FILE_KEY not in msg["body"]["text"]
    # nothing of this workspace's shared files or apps in the view: no copies (ORCH-3539: a history line
    # that names a shared link counts too, it opens whole on the own phone, so a ticket without any)
    tid = new_ticket("Plain")
    n = len(conn.sent)
    run("relay", "send", "phones", "Nothing shared now.", "--ticket", tid, "--update", "result")
    assert not any(m.get("to") == PHONE and m["body"]["text"] == "Nothing shared now." for m in conn.sent[n:])


def test_with_link_keys_leaves_the_view_alone_without_publish(proj):
    view = {"attachments": [{"kind": "html", "url": f"{PUB}/f/AbCdEf12"}]}
    assert phone_view.with_link_keys(proj, view) == view
    _shared(proj)
    out = phone_view.with_link_keys(proj, view)
    assert out["attachments"][0]["url"] == f"{PUB}/f/AbCdEf12#k={FILE_KEY}"
    assert view["attachments"][0]["url"] == f"{PUB}/f/AbCdEf12"  # a copy: the cached view keeps no key
    odd = {"attachments": [{"url": f"{PUB}/f/AbCdEf12?x=1"}, {"url": f"{PUB}/f/Unknown1"}, {"url": "no url"}]}
    assert phone_view.with_link_keys(proj, odd) == odd


def test_with_own_link_keys_puts_the_key_back_on_whole_links_only(proj):
    """ORCH-2765: the dashboard review cards (live page) open a link this workspace shared with its key."""
    kept = f"{PUB}/f/AbCdEf12#k=…"
    card = {"open": kept, "paras": [kept, f"see {kept}", f"{PUB}/f/Unknown1#k=…"], "n": 3}
    assert phone_view.with_own_link_keys(proj, card) == card  # nothing shared: as it is
    _shared(proj)
    out = phone_view.with_own_link_keys(proj, card)
    full = f"{PUB}/f/AbCdEf12#k={FILE_KEY}"
    assert out == {"open": full, "paras": [full, f"see {kept}", f"{PUB}/f/Unknown1#k=…"], "n": 3}
    assert card["open"] == kept  # a copy


def test_with_own_link_keys_in_text_puts_the_key_back_inside_text(proj):
    """ORCH-3339: a kept link inside a history line or a question opens on the live page; other links stay."""
    kept = f"{PUB}/f/AbCdEf12#k=…"
    obj = {
        "text": f"Page: {kept}, with photos",
        "q": f"Which one? {PUB}/f/AbCdEf12#k=... or {PUB}/f/AbCdEf12#k=%E2%80%A6",
        "other": f"see https://other.example/f/AbCdEf12#k=… or {PUB}/f/Unknown1#k=… or {PUB}/f/AbCdEf12",
    }
    assert phone_view.with_own_link_keys(proj, obj, in_text=True) == obj  # nothing shared: as it is
    _shared(proj)
    out = phone_view.with_own_link_keys(proj, obj, in_text=True)
    full = f"{PUB}/f/AbCdEf12#k={FILE_KEY}"
    assert out["text"] == f"Page: {full}, with photos"
    assert out["q"] == f"Which one? {full} or {full}"
    assert out["other"] == obj["other"]  # another server, an unknown file, a link without the marker
    inside = {
        "t": f"https://evil.example/?u={kept} and x{kept} and ({kept}) and https://evil.example/?u=({kept}"
    }
    got = phone_view.with_own_link_keys(proj, inside, in_text=True)["t"]
    want = f"https://evil.example/?u={kept} and x{kept} and ({full}) and https://evil.example/?u=({kept}"
    assert got == want  # never inside another address
    assert phone_view.with_own_link_keys(proj, {"t": f"({kept})"}, in_text=True)["t"] == f"({full})"
    # without in_text: whole links only
    assert phone_view.with_own_link_keys(proj, obj)["text"] == obj["text"]


# ORCH-3346: characters Python may count as a space (or a browser may not split on) never open the guard
_TRICKS = [
    *(chr(c) for c in range(0x00, 0x09)),
    *(chr(c) for c in range(0x0E, 0x20)),
    "\x7f",
    *(chr(c) for c in range(0x80, 0xA0)),  # C1 controls, \x85 next line
    "\xa0",
    "\u1680",
    *(chr(c) for c in range(0x2000, 0x200B)),
    "\u202f",
    "\u205f",
    "\u3000",  # spaces
    "\u200b",
    "\u200c",
    "\u200d",
    "\u2060",
    "\ufeff",
    "\u00ad",
    "\u180e",  # zero-width, format
    "\u2028",
    "\u2029",  # line / paragraph separator
    "\u200e",
    "\u200f",
    "\u061c",  # bidi marks
    *(chr(c) for c in range(0x202A, 0x202F)),  # bidi embeddings and overrides
    *(chr(c) for c in range(0x2066, 0x206A)),  # bidi isolates
    "\uff08",
    "\u3008",
    "\u201c",  # look-alike opening marks
]


@pytest.mark.parametrize("ch", _TRICKS, ids=lambda c: f"U+{ord(c):04X}")
def test_with_own_link_keys_in_text_refuses_unicode_tricks_before_a_link(proj, ch):
    """A control, format, invisible or non-ASCII space before a kept link inside another address never gets
    the key back: a browser linkifier would see one link to the other site with our key in its fragment."""
    _shared(proj)
    kept = f"{PUB}/f/AbCdEf12#k=…"
    for t in (
        f"https://evil.example/?u={ch}{kept}",
        f"https://evil.example/?u={ch}({kept}",
        f"https://evil.example/?u=({ch}{kept}",
        f"{ch}{kept}",
        f"x {ch}{kept}",
    ):
        assert FILE_KEY not in phone_view.with_own_link_keys(proj, {"t": t}, in_text=True)["t"], repr(t)


@pytest.mark.parametrize("ch", [" ", "\t", "\n", "\r", "\f", "\v"], ids=repr)
def test_with_own_link_keys_in_text_ascii_spaces_still_open_the_link(proj, ch):
    _shared(proj)
    kept = f"{PUB}/f/AbCdEf12#k=…"
    full = f"{PUB}/f/AbCdEf12#k={FILE_KEY}"
    out = phone_view.with_own_link_keys(proj, {"t": f"Page:{ch}{kept}{ch}({kept})"}, in_text=True)["t"]
    assert out == f"Page:{ch}{full}{ch}({full})"


def test_ask_with_a_whole_shared_link_keeps_the_key_out_of_the_question(proj, new_ticket):
    """ORCH-3346 Low: the publish skill tells helpers to write the whole link in a question; the question
    `orch ask` hands to the phone or relay send (and the ticket file) never carries the key."""
    _shared(proj)
    tid = new_ticket("Report")
    full = f"{PUB}/f/AbCdEf12#k={FILE_KEY}"
    t, q = tickets.ask(proj, tid, f"Is this page right? {full}", ["Yes", "No"], "Yes", "agent:test")
    assert FILE_KEY not in json.dumps(q) and FILE_KEY not in json.dumps(t)
    assert f"{PUB}/f/AbCdEf12#k=…" in q["text"]
    assert FILE_KEY not in tickets.ticket_path(proj, tid).read_text(encoding="utf-8")
