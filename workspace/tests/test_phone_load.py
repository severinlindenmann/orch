"""Load on open (ORCH-3541, B1): the phone gets light rows (titles first); when the person opens a ticket the
phone sends body.load and the workspace answers with the full page: the files meant for the phone, every
other file listed as On the computer only (ticket_view.away)."""

import json
import struct
import time
import zlib

import pytest
from fakes import WS
from test_ticket_view import CHART, PHONE, _second_phone, assert_valid

from orch import phone_view, tickets

M_LOAD = "m_l0adt1cket000a01"


@pytest.fixture
def conn(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


def load_msg(tid, mid=M_LOAD, **kw):
    return {
        "schema": "orch.msg/1",
        "id": mid,
        "from": PHONE,
        "to": WS,
        "type": "text",
        "ticket": tid,
        "created_at": "2026-12-09T10:00:00Z",
        "body": {"load": True, "client_id": "3d2c1b0a-9e8f-4a7b-8c6d-5e4f3a2b1c0d"},
        **kw,
    }


def artifact(proj, tid, name, data: bytes):
    p = proj / ".orch" / "tickets" / tid / "artifacts" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def png_with_text() -> bytes:
    """A 2x1 PNG (not CHART) with a tEXt chunk (what screenshot tools write): not clean as it is."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    ihdr = struct.pack(">IIBBBBB", 2, 1, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"tEXt", b"Software\x00shot")
        + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00"))
        + chunk(b"IEND", b"")
    )


def views_for(conn, tid):
    return [
        m["body"]["ticket_view"] for m in conn.sent if m.get("ticket") == tid and "ticket_view" in m["body"]
    ]


def test_open_tickets_reach_the_phone_as_light_rows_first(proj, new_ticket, conn):
    tid = new_ticket("Plan the spring fair")
    artifact(proj, tid, "chart.png", CHART)
    assert tid in phone_view.sync_open(proj)
    (tv,) = views_for(conn, tid)
    assert tv["light"] is True and tv["title"] == "Plan the spring fair"
    assert "attachments" not in tv and "checklist" not in tv, "titles first: no page, no files"
    assert_valid(tv)


def test_a_ticket_with_a_stored_value_never_keeps_older_ones_off_the_phone(
    proj, new_ticket, conn, monkeypatch
):
    """ORCH-3993: a stored key value in its text refuses its light row; it waits, the older one is listed."""
    from orch.errors import Refused

    older = new_ticket("Plan the spring fair")
    newer = new_ticket("Token in the title")
    t = tickets.load(proj, older)
    t["created_at"] = "2026-12-01T09:00:00Z"  # clearly older: the newer one is tried first
    tickets.save(proj, t)
    real = phone_view.light_view

    def light(root, t):
        if t["id"] == newer:
            raise Refused("A stored key value is in this ticket's text, so no light update was sent.")
        return real(root, t)

    monkeypatch.setattr(phone_view, "light_view", light)
    sent = phone_view.sync_open(proj)
    assert older in sent and newer not in sent
    assert views_for(conn, older) and not views_for(conn, newer)


def jpeg_with_exif() -> bytes:
    """A structurally plain JPEG with an APP1 Exif segment holding a location (what a phone camera writes)."""

    def seg(marker: int, body: bytes) -> bytes:
        return bytes([0xFF, marker]) + (len(body) + 2).to_bytes(2, "big") + body

    return (
        b"\xff\xd8"
        + seg(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
        + seg(0xE1, b"Exif\x00\x00GPSLatitude 47.0502 GPSLongitude 8.3093")
        + seg(0xDB, b"\x00" + bytes(range(1, 65)))
        + seg(0xC0, b"\x08\x00\x01\x00\x01\x01\x01\x11\x00")
        + seg(0xC4, b"\x00" + b"\x01" + b"\x00" * 15 + b"\x00")
        + seg(0xDA, b"\x01\x01\x00\x00\x3f\x00")
        + b"\x12\x34\x56"
        + b"\xff\xd9"
    )


def proof(proj, run, tid, step, name, data: bytes, role: str):
    run("check", "add", tid, f"Step {step}")
    (proj / "out").mkdir(exist_ok=True)
    (proj / "out" / name).write_bytes(data)
    code, _, err = run(
        "check", "done", tid, f"c{step}", "--file", f"out/{name}", "--role", role, "--by", "agent:t"
    )
    assert code == 0, err


def test_load_sends_the_files_meant_for_the_phone_and_lists_the_rest(proj, run, new_ticket, conn):
    tid = new_ticket("Quarterly numbers")
    artifact(proj, tid, "chart.png", CHART)
    artifact(proj, tid, "shot.png", png_with_text())  # sent as it is, with its text chunk
    artifact(proj, tid, "page.html", b"<html><body>Report</body></html>")
    artifact(proj, tid, "offer.pdf", b"%PDF-1.7\n1 0 obj\n")  # named: a PDF goes too (ORCH-5925)
    artifact(proj, tid, "store.kdbx", b"\x03\xd9\xa2\x9a\x00\xff")  # named, but no kind the phone may get
    artifact(proj, tid, "customers.csv", b"name,phone\nAnna Muster,079 000 00 00\n")  # not named: stays
    run("ticket", "summary", tid, "See chart.png, shot.png, page.html, offer.pdf and store.kdbx")
    proof(proj, run, tid, 1, "totals.txt", b"Q3 total 1200", "result")
    proof(proj, run, tid, 2, "debug-log.txt", b"internal notes, not for the phone", "support")
    conn.inbox.append(load_msg(tid))
    assert run("relay", "inbox")[0] == 0
    full = [v for v in views_for(conn, tid) if not v.get("light")]
    assert full, "the load is answered with the full page in the same pull"
    tv = full[-1]
    assert_valid(tv)
    names = {a["name"] for a in tv["attachments"] if a["kind"] in ("image", "file")}
    assert names == {"chart.png", "shot.png", "page.html", "offer.pdf", "totals.txt"}
    assert [(a["name"], a["why"]) for a in tv["away"]] == [
        ("store.kdbx", "unreadable"),
        ("debug-log.txt", "local"),
        ("customers.csv", "local"),
    ]
    assert tv["files_total"] == 8
    sent = list(conn.blobs.values())
    assert not [b for b in sent if b"Anna Muster" in b or b"internal notes" in b], "never uploaded"
    shot = next(a for a in tv["attachments"] if a["name"] == "shot.png")
    assert conn.blobs[shot["blob_id"]] == png_with_text(), "the phone gets the PNG with its metadata"
    # never a chat line, never an ack, no ticket made
    assert not [m for m in conn.sent if m.get("reply_to") == M_LOAD]
    assert len(tickets.list_all(proj)) == 1
    assert "load" not in json.dumps(tickets.load(proj, tid).get("history", []))


def test_a_photo_goes_with_its_location(proj, run, new_ticket, conn):
    """Owner 11 Dec (ORCH-3998): metadata is kept; the phone gets the photo byte for byte, with its place."""
    data = jpeg_with_exif()
    assert phone_view._jpeg_walk(data) is not None
    tid = new_ticket("Site visit")
    proof(proj, run, tid, 1, "site.jpg", data, "result")  # a photo goes as proof (the evidence photo rule)
    conn.inbox.append(load_msg(tid))
    assert run("relay", "inbox")[0] == 0
    tv = [v for v in views_for(conn, tid) if not v.get("light")][-1]
    (photo,) = [a for a in tv["attachments"] if a.get("name") == "site.jpg"]
    assert conn.blobs[photo["blob_id"]] == data and b"GPSLatitude 47.0502" in data


def test_a_jpeg_artifact_goes_to_the_own_phones_and_never_into_a_shared_page(proj, run, new_ticket, conn):
    """ORCH-3689 kept a named JPEG here because the check can't read it whole. Since the owner's pick (25 Dec)
    (ORCH-5924) it goes to the person's own phones; a page for anyone else still refuses it."""
    data = jpeg_with_exif()
    tid = new_ticket("Site visit")
    artifact(proj, tid, "site.jpg", data)
    run("ticket", "summary", tid, "Photo in site.jpg")
    shared = phone_view.attachments(proj, tickets.load(proj, tid), phone_view.load_state(proj))
    assert not [a for a in shared if a.get("name") == "site.jpg"]
    conn.inbox.append(load_msg(tid))
    assert run("relay", "inbox")[0] == 0
    tv = [v for v in views_for(conn, tid) if not v.get("light")][-1]
    assert [a["name"] for a in tv["attachments"]] == ["site.jpg"] and not tv.get("away")


def test_proof_and_artifacts_share_one_budget(proj, run, new_ticket, conn, monkeypatch):
    monkeypatch.setattr(phone_view, "ARTIFACT_BYTES", 120)
    tid = new_ticket("Big proof")
    proof(proj, run, tid, 1, "a.txt", b"a" * 80, "result")
    proof(proj, run, tid, 2, "b.txt", b"b" * 80, "result")
    artifact(proj, tid, "notes.txt", b"c" * 30)
    run("ticket", "summary", tid, "Notes in notes.txt")
    phone_view.sync_open(proj)
    phone_view.queue_load(proj, tid, PHONE, M_LOAD)
    assert phone_view.sync_loads(proj) == [tid]
    tv = [v for v in views_for(conn, tid) if not v.get("light")][-1]
    names = sorted(a["name"] for a in tv["attachments"] if "blob_id" in a)
    assert len(names) == 2 and "notes.txt" in names, names  # 80 + 30 fit in 120; the second 80 does not
    assert [a["why"] for a in tv["away"]] == ["size"]


def test_load_of_an_unknown_ticket_or_from_an_unpaired_phone_sends_nothing(proj, run, new_ticket, conn):
    conn.inbox.append(load_msg("t_n0suchtk"))
    run("relay", "inbox")
    assert not [m for m in conn.sent if m.get("ticket") == "t_n0suchtk"]
    tid = new_ticket("Mine")
    phone_view.queue_load(proj, tid, "ph_strangr001", "m_x")
    assert phone_view.sync_loads(proj) == []
    hidden = tickets.create(proj, "Never listed on the phone", "human:t")["id"]
    phone_view.queue_load(proj, hidden, PHONE, "m_y")
    assert phone_view.sync_loads(proj) == [], "only a ticket this workspace already listed on that phone"
    assert phone_view.load_state(proj).get("loads") == [], "answered or dropped, never kept"


def test_loads_are_capped_per_pull_and_old_ones_dropped(proj, new_ticket, conn, monkeypatch):
    monkeypatch.setattr(phone_view, "LOAD_MAX", 2)
    ids = [new_ticket(f"T{i}") for i in range(3)]
    phone_view.sync_open(proj)  # listed on the phone: only those may be loaded
    for i, tid in enumerate(ids):
        phone_view.queue_load(proj, tid, PHONE, f"m_{i}")
    assert len(phone_view.sync_loads(proj)) == 2
    assert [x["ticket"] for x in phone_view.load_state(proj)["loads"]] == [ids[2]]
    assert phone_view.sync_loads(proj, now=time.time() + phone_view.LOAD_AGE + 5) == []
    assert phone_view.load_state(proj)["loads"] == []


def test_two_phones_asking_for_one_ticket_both_get_it(proj, new_ticket, conn):
    other = "ph_zother0002"
    _second_phone(proj, conn, other)
    tid = new_ticket("Shared")
    phone_view.sync_open(proj)
    phone_view.queue_load(proj, tid, PHONE, "m_1")
    phone_view.queue_load(proj, tid, other, "m_2")
    assert phone_view.sync_loads(proj) == [tid, tid]


def test_the_same_ticket_asked_twice_is_answered_once(proj, new_ticket, conn):
    tid = new_ticket("Twice")
    phone_view.sync_open(proj)
    phone_view.queue_load(proj, tid, PHONE, "m_1")
    phone_view.queue_load(proj, tid, PHONE, "m_2")
    assert phone_view.sync_loads(proj) == [tid]


def test_two_loads_within_30_s_build_the_page_once(proj, new_ticket, conn, monkeypatch):
    """ORCH-3689: every load read and scanned up to 50 files / 20 MB again; the once-a-minute limit was only
    on the phone. The same ticket to the same phone within LOAD_COOLDOWN is answered without a rebuild."""
    other = "ph_zother0002"
    _second_phone(proj, conn, other)
    tid = new_ticket("Twice")
    phone_view.sync_open(proj)
    builds = []
    real = phone_view.view_for
    monkeypatch.setattr(phone_view, "view_for", lambda *a, **k: builds.append(a[1]) or real(*a, **k))
    t0 = time.time()
    phone_view.queue_load(proj, tid, PHONE, "m_1")
    assert phone_view.sync_loads(proj, now=t0) == [tid]
    # the cooldown runs from when the page went (now + the build time, which is seconds on a slow Windows
    # runner): the later pulls count from that stamp, not from t0
    t0 = phone_view.load_state(proj)["load_sent"][f"{tid} {PHONE}"][0]
    phone_view.queue_load(proj, tid, PHONE, "m_2")
    assert phone_view.sync_loads(proj, now=t0 + 10) == []
    assert builds == [tid], "built once"
    assert phone_view.load_state(proj)["loads"] == [], "the second ask is answered, never kept"
    phone_view.queue_load(proj, tid, other, "m_3")  # another phone is not held back
    assert phone_view.sync_loads(proj, now=t0 + 12) == [tid]
    phone_view.queue_load(proj, tid, PHONE, "m_4")  # after the cooldown it is built again
    assert phone_view.sync_loads(proj, now=t0 + phone_view.LOAD_COOLDOWN + 1) == [tid]
    assert builds == [tid, tid, tid]
    tickets.log(proj, tid, "A new line", "agent:t")  # the ticket changed: the page is no longer the newest
    phone_view.queue_load(proj, tid, PHONE, "m_5")
    assert phone_view.sync_loads(proj, now=t0 + phone_view.LOAD_COOLDOWN + 5) == [tid]
    assert len(builds) == 4
    assert set(phone_view.load_state(proj)["load_sent"]) == {f"{tid} {PHONE}", f"{tid} {other}"}


def test_away_rows_go_before_the_page_when_it_is_too_big(proj, new_ticket, monkeypatch):
    monkeypatch.setattr(phone_view, "BUDGET", 4000)
    tid = new_ticket("Many files")
    t = tickets.load(proj, tid)
    away = [{"name": f"file-{i:03d}-{'x' * 200}.pdf", "why": "kind"} for i in range(50)]
    view = phone_view.build(proj, t, [], extra={"away": away, "files_total": 50})
    assert phone_view.size_of(view) <= phone_view.BUDGET
    assert view["files_total"] == 50 and len(view["away"]) < 50
    assert_valid(view)


def test_a_load_whose_blob_the_relay_lost_uploads_again_and_never_blocks_the_next(proj, new_ticket, conn):
    """ORCH-3994: a 404 for a missing blob forgot nothing and broke the loop, so the same load was refused
    every pull and the loads behind it waited; now the blob goes up again, and a clear refusal is answered."""
    tid = new_ticket("Chart")
    artifact(proj, tid, "chart.png", CHART)
    other = new_ticket("Other")
    phone_view.sync_open(proj)
    phone_view.view_for(proj, tid, full=True)  # the blob is cached
    conn.blobs.clear()  # the relay expired it
    post = next(fn for m, rx, fn in conn.routes if rx == "/v1/messages")

    def strict(m, q, body):
        b = json.loads(body)
        view = b["body"].get("ticket_view") or {}
        if b.get("ticket") == other and not view.get("light"):
            return 400, {"error": "bad_request", "message": "Not accepted."}
        if any(a.get("blob_id") and a["blob_id"] not in conn.blobs for a in view.get("attachments", [])):
            return 404, {"error": "not_found", "message": "Upload the attachment first (POST /v1/blobs)"}
        return post(m, q, body)

    conn.routes.insert(0, ("POST", "/v1/messages", strict))
    phone_view.queue_load(proj, other, PHONE, "m_1")  # refused for good: the next load still goes
    phone_view.queue_load(proj, tid, PHONE, "m_2")
    assert phone_view.sync_loads(proj) == [tid]
    tv = [v for v in views_for(conn, tid) if not v.get("light")][-1]
    assert [a["blob_id"] for a in tv["attachments"] if a.get("blob_id")] == list(conn.blobs)
    assert phone_view.load_state(proj)["loads"] == [], "both answered"


def test_light_updates_read_only_open_and_recent_tickets(proj, new_ticket, conn, monkeypatch):
    """ORCH-3994: `synced` keeps every ticket ever listed; a pull read each of them (and its run record)."""
    old = new_ticket("Long done")
    live = new_ticket("Open")
    phone_view.sync_open(proj)
    t = tickets.load(proj, old)
    t["status"] = "done"
    tickets.save(proj, t)
    read = []
    real = phone_view.ticketindex.load
    monkeypatch.setattr(phone_view.ticketindex, "load", lambda root, ids: read.extend(ids) or real(root, ids))
    phone_view.sync_light(proj, now=time.time() + 3 * 86400)  # done 3 days ago
    assert live in read and old not in read
    assert phone_view._loadable(proj, phone_view.load_state(proj), old, PHONE), "an old one still loads"


def test_the_listener_answers_a_load_itself_and_wakes_no_pass(proj, run, new_ticket, conn):
    """`orch relay inbox --since` is what waits for the relay. A ticket opened on the phone is answered there,
    not by the next automation pass (often half a minute later; the phone gives up after 30 seconds)."""
    tid = new_ticket("Plan the spring fair")
    phone_view.sync_open(proj)
    conn.inbox.append(load_msg(tid))
    code, out, err = run("relay", "inbox", "--since", "0", "--wait", "0", "--json")
    assert code == 0, err
    assert [v for v in views_for(conn, tid) if not v.get("light")], "the full page went out in the same call"
    data = json.loads(out)
    data = data.get("data", data)
    assert [(i["id"], i["seen"]) for i in data["items"]] == [(M_LOAD, True)], "nothing left for a pass to do"
    before = len(views_for(conn, tid))
    assert run("relay", "inbox")[0] == 0
    assert len(views_for(conn, tid)) == before, "answered once"


def test_the_listener_leaves_every_other_message_to_the_pass(proj, run, new_ticket, conn):
    tid = new_ticket("Plan the spring fair")
    phone_view.sync_open(proj)
    text = load_msg(tid, mid="m_t3xtt1cket00a001")
    text["body"] = {"text": "How far is it?", "client_id": "3d2c1b0a-9e8f-4a7b-8c6d-5e4f3a2b1c0e"}
    conn.inbox += [text, load_msg(tid)]
    code, out, err = run("relay", "inbox", "--since", "0", "--wait", "0", "--json")
    assert code == 0, err
    data = json.loads(out)
    data = data.get("data", data)
    assert {i["id"]: i["seen"] for i in data["items"]} == {text["id"]: False, M_LOAD: True}


def test_a_load_the_listener_could_not_take_waits_for_the_pass(proj, run, new_ticket, conn, monkeypatch):
    from orch import relay
    from orch.errors import Refused

    tid = new_ticket("Plan the spring fair")
    phone_view.sync_open(proj)
    conn.inbox.append(load_msg(tid))
    real = relay._phone_text

    def busy(*a, **kw):
        raise Refused("busy right now")

    monkeypatch.setattr(relay, "_phone_text", busy)
    assert run("relay", "inbox", "--since", "0", "--wait", "0")[0] == 0
    assert not [v for v in views_for(conn, tid) if not v.get("light")]
    monkeypatch.setattr(relay, "_phone_text", real)
    assert run("relay", "inbox")[0] == 0
    assert [v for v in views_for(conn, tid) if not v.get("light")], "nothing is lost"


def test_several_tickets_opened_in_a_row_are_answered_by_one_wait(proj, run, new_ticket, conn, monkeypatch):
    """The work before each wait takes seconds with 10,000 tickets: a wait that only brought a load goes on
    listening. Any other message still ends it at once."""
    from orch import relay

    a, b = new_ticket("Plan the spring fair"), new_ticket("Order the flowers")
    phone_view.sync_open(proj)
    text = load_msg(a, mid="m_t3xtt1cket00a001")
    text["body"] = {"text": "How far is it?", "client_id": "3d2c1b0a-9e8f-4a7b-8c6d-5e4f3a2b1c0e"}
    coming = [load_msg(a), load_msg(b, mid="m_l0adt1cket000b02"), text, load_msg(a, mid="m_l0adt1cket000a03")]
    waits, before = [], []
    real_pull, real_sync = relay._pull, relay.sync_phone_views

    def pull(root, wait):
        if not wait:  # the looks between the steps before the wait (ORCH-5826)
            return [], {}
        waits.append(wait)
        conn.inbox.append(coming.pop(0))
        return real_pull(root, 0)

    monkeypatch.setattr(relay, "_pull", pull)
    monkeypatch.setattr(relay, "sync_phone_views", lambda root, *a: before.append(1) or real_sync(root, *a))
    got = relay.since(proj, 0, 30)
    assert len(waits) == 3 and len(coming) == 1, "two opens, then the text ends the wait"
    assert before == [1], "the work before the wait ran once"
    assert 0 < waits[2] <= waits[1] <= waits[0] == 30, "never longer than it was asked to wait"
    assert [i["seen"] for i in got["items"]] == [True, True, False]
    for tid in (a, b):
        assert [v for v in views_for(conn, tid) if not v.get("light")]


# ---- a tap on a name fetches that one file (ORCH-5924, ORCH-5925) ----

KINDS = {
    "offer.pdf": b"%PDF-1.7\n1 0 obj\n\xff\xfe",
    "walk.mp4": b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom\xff\xfe\x00",
    "walk.webm": b"\x1aE\xdf\xa3\x9fB\x86\x81\x01B\x82\x84webmB\x87\x81\x04\xff\xfe\x00",
    "memo.m4a": b"\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00M4A \xff\xfe\x00",
    "song.mp3": b"ID3\x04\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x00",
    "prices.xlsx": b"PK\x05\x06" + b"\x00" * 18,
    "pack.zip": b"PK\x05\x06" + b"\x00" * 18,
}


def full_pages(conn, tid):
    return [v for v in views_for(conn, tid) if not v.get("light")]


def tap(proj, conn, tid, name, mid="m_tap1", **row):
    """The phone asks for one file of its page; the page that answers."""
    phone_view.queue_load(proj, tid, PHONE, mid, {"name": name, **row})
    assert phone_view.sync_loads(proj) == [tid]
    return full_pages(conn, tid)[-1]


@pytest.mark.parametrize("name,data", [("shot.png", png_with_text()), ("site.jpg", jpeg_with_exif())])
def test_a_tap_on_a_picture_name_fetches_only_that_picture(proj, run, new_ticket, conn, name, data):
    tid = new_ticket("New start page")
    proof(proj, run, tid, 1, name, data, "support")
    proof(proj, run, tid, 2, "other.png", CHART, "support")
    phone_view.sync_open(proj)
    conn.inbox.append(load_msg(tid))
    assert run("relay", "inbox")[0] == 0
    page = full_pages(conn, tid)[-1]
    row = next(a for a in page["away"] if a["name"] == name)
    assert row["why"] == "local" and conn.blobs == {}, "nothing leaves the computer before the tap"
    before = len(conn.sent)
    ask = load_msg(tid, "m_l0adt1cket000a02")
    ask["body"]["load_file"] = {"name": name, "at": row["at"]}
    conn.inbox.append(ask)
    assert run("relay", "inbox")[0] == 0
    page = full_pages(conn, tid)[-1]
    assert_valid(page)
    (a,) = page["attachments"]
    assert a["name"] == name and a["kind"] == "image" and conn.blobs[a["blob_id"]] == data
    assert list(conn.blobs.values()) == [data], "that one picture and nothing else"
    assert [x["name"] for x in page["away"]] == ["other.png"]
    new = conn.sent[before:]
    assert [m["body"]["update"]["kind"] for m in new] == ["note"], "one quiet answer, never a notification"
    assert name not in json.dumps(tickets.load(proj, tid)["history"][-1]), "no line on the ticket"


def test_a_fetched_file_stays_on_the_page_and_a_shared_page_never_has_it(proj, run, new_ticket, conn):
    tid = new_ticket("Start page")
    artifact(proj, tid, "shot.png", png_with_text())
    phone_view.sync_open(proj)
    tap(proj, conn, tid, "shot.png")
    tickets.log(proj, tid, "A new line", "agent:t")
    phone_view.queue_load(proj, tid, PHONE, "m_2")
    assert phone_view.sync_loads(proj) == [tid]
    page = full_pages(conn, tid)[-1]
    assert [a["name"] for a in page["attachments"]] == ["shot.png"] and not page.get("away")
    assert phone_view.view_for(proj, tid)["attachments"] == [], "a page for a group has only its own files"
    assert phone_view.view_for(proj, tid, full=True)["attachments"] == []


@pytest.mark.parametrize("name", KINDS)
def test_every_kind_reaches_the_own_phone_on_a_tap(proj, new_ticket, conn, name):
    tid = new_ticket("Offer")
    artifact(proj, tid, name, KINDS[name])
    phone_view.sync_open(proj)
    page = tap(proj, conn, tid, name)
    assert_valid(page)
    (a,) = page["attachments"]
    assert a["name"] == name and a["kind"] == "file" and conn.blobs[a["blob_id"]] == KINDS[name]


@pytest.mark.parametrize("name", KINDS)
def test_a_result_of_every_kind_goes_to_the_own_phones_only(proj, run, new_ticket, conn, name):
    from orch import relay

    tid = new_ticket("Offer")
    proof(proj, run, tid, 1, name, KINDS[name], "result")
    assert phone_view.view_for(proj, tid)["attachments"] == [], "a group or another workspace never gets it"
    assert conn.blobs == {}
    relay.send_text(proj, "phones", "Done", tid, "result")
    assert full_pages(conn, tid)[-1]["attachments"] == [], "a relay whose subscribers read it too: not sent"
    assert conn.blobs == {}
    relay.send_text(proj, PHONE, "Done", tid, "result")
    (a,) = full_pages(conn, tid)[-1]["attachments"]
    assert a["name"] == name and conn.blobs[a["blob_id"]] == KINDS[name]


def test_what_may_not_go_is_named_with_the_reason(proj, new_ticket, conn, monkeypatch):
    tid = new_ticket("Mixed")
    fake = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    artifact(proj, tid, "leak.pdf", b"%PDF-1.7\n" + fake.encode() + b"\n\xff")
    artifact(proj, tid, "keys.p12", b"\x30\x82\x00\xff\xfe")
    artifact(proj, tid, "long.mp4", KINDS["walk.mp4"] * 9)
    phone_view.sync_open(proj)
    assert tap(proj, conn, tid, "leak.pdf", "m_1")["away"][0] | {"at": ""} == {
        "name": "leak.pdf", "why": "secret", "at": "", "size": len(fake) + 11,
    }  # fmt: skip
    assert tap(proj, conn, tid, "keys.p12", "m_2")["away"][0]["why"] == "unreadable"
    monkeypatch.setattr(tickets, "MAX_PROOF_BYTES", 64)
    page = tap(proj, conn, tid, "long.mp4", "m_3")
    assert (page["away"][0]["name"], page["away"][0]["why"]) == ("long.mp4", "size")
    assert page["attachments"] == [] and conn.blobs == {}
    assert_valid(page)


def test_a_big_video_waits_for_the_tap(proj, run, new_ticket, conn, monkeypatch):
    monkeypatch.setattr(phone_view, "EAGER_MAX", 8)
    tid = new_ticket("Walk")
    proof(proj, run, tid, 1, "walk.mp4", KINDS["walk.mp4"], "result")
    phone_view.sync_open(proj)
    assert phone_view.view_for(proj, tid, own=True)["attachments"] == [] and conn.blobs == {}
    phone_view.queue_load(proj, tid, PHONE, "m_1")
    phone_view.sync_loads(proj)
    assert [a["why"] for a in full_pages(conn, tid)[-1]["away"]] == ["size"]
    page = tap(proj, conn, tid, "walk.mp4")
    assert [a["name"] for a in page["attachments"]] == ["walk.mp4"] and not page.get("away")


def test_a_tap_never_reaches_outside_the_tickets_files(proj, new_ticket, conn):
    tid = new_ticket("Mine")
    artifact(proj, tid, "shot.png", CHART)
    phone_view.sync_open(proj)
    for i, name in enumerate(("../ticket.json", "/etc/hosts", "evidence/x", "other.png")):
        page = tap(proj, conn, tid, name, f"m_{i}")
        assert page["attachments"] == [] and [a["name"] for a in page["away"]] == ["shot.png"]
    assert conn.blobs == {} and not phone_view.load_state(proj).get("asked")
    for bad in ("x", {"name": ""}, {"name": 3}, {"name": "a" * 256}):  # no file: the plain page
        phone_view.queue_load(proj, tid, PHONE, "m_b", bad)
        assert "file" not in phone_view.load_state(proj)["loads"][-1]


def test_two_files_of_one_name_are_told_apart_by_their_time(proj, new_ticket, conn):
    tid = new_ticket("Twins")
    artifact(proj, tid, "shot.png", CHART)
    p = proj / ".orch" / "tickets" / tid / "evidence" / "shot.png"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(png_with_text())
    t = tickets.load(proj, tid)
    ref = f".orch/tickets/{tid}/evidence/shot.png"
    ev = {"type": "file", "ref": ref, "at": "2026-12-01T09:00:00Z", "by": "agent:t"}
    t["checklist"] = [{"id": "c1", "text": "Shot", "done": True, "evidence": [ev]}]
    tickets.save(proj, t)
    phone_view.sync_open(proj)
    page = tap(proj, conn, tid, "shot.png", at="2026-12-01T09:00:00Z")
    assert [conn.blobs[a["blob_id"]] for a in page["attachments"]] == [png_with_text()]


def test_a_key_under_another_name_stays_on_the_computer(proj, new_ticket, conn):
    """Only what the extension says goes: a raw key called slides or a key store called PDF is neither."""
    tid = new_ticket("Names")
    der = b"\x30\x82\x04\xa3\x02\x01\x00\x02\x82\x01\x01\x00\xff\xfe" + bytes(range(256))
    names = ("server.key", "cert.pdf", "store.zip", "memo.mp3", "walk.mp4", "walk.webm", "shot.heic")
    for i, name in enumerate(names):
        artifact(proj, tid, name, der)
        phone_view.sync_open(proj)
        page = tap(proj, conn, tid, name, f"m_{i}")
        assert next(a["why"] for a in page["away"] if a["name"] == name) == "unreadable", name
        assert page["attachments"] == [], name
    assert conn.blobs == {}


def test_only_a_webm_goes_under_the_webm_name():
    """The EBML start alone is not enough: a Matroska file called .webm stays."""
    matroska = KINDS["walk.webm"].replace(b"\x84webm", b"\x88matroska")
    assert phone_view._own_kind(KINDS["walk.webm"], "walk.webm")
    assert not phone_view._own_kind(matroska, "walk.webm")


def test_a_fetched_video_is_checked_once_not_for_every_page(proj, new_ticket, conn, monkeypatch):
    from orch import relay

    tid = new_ticket("Walk")
    artifact(proj, tid, "walk.mp4", KINDS["walk.mp4"])
    phone_view.sync_open(proj)
    reads, real = [], relay.scan_blob
    monkeypatch.setattr(
        relay, "scan_blob", lambda data, *a, **k: reads.append(len(data)) or real(data, *a, **k)
    )
    tap(proj, conn, tid, "walk.mp4")
    assert len(reads) == 1
    tickets.log(proj, tid, "A new line", "agent:t")
    phone_view.queue_load(proj, tid, PHONE, "m_2")
    assert phone_view.sync_loads(proj) == [tid]
    assert [a["name"] for a in full_pages(conn, tid)[-1]["attachments"]] == ["walk.mp4"] and len(reads) == 1
    assert phone_view.view_for(proj, tid, full=True)["attachments"] == [], (
        "a page for others is not helped by it"
    )


def test_nothing_unreadable_goes_while_the_stored_keys_can_not_be_read(proj, new_ticket, conn, monkeypatch):
    from orch import phone_results

    root_ok = phone_view._scan_verdict(proj, KINDS["walk.mp4"], "walk.mp4", own=True)
    monkeypatch.setattr(phone_results, "value_hider", lambda root: None)
    assert (root_ok, phone_view._scan_verdict(proj, KINDS["walk.mp4"], "walk.mp4", own=True)) == (
        "ok",
        "unknown",
    )


def test_a_locked_file_in_a_zip_never_hides_the_next_one(proj, new_ticket, conn):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("a.txt", "locked")
        z.writestr("b.txt", "token = ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8")
    data = bytearray(buf.getvalue())
    data[data.index(b"PK\x01\x02") + 8] |= 1  # the first file says it is encrypted
    data[6] |= 1
    assert phone_view._scan_verdict(proj, bytes(data), "pack.zip", own=True) == "secret"


def test_a_text_called_pdf_still_passes_the_check_on_the_way_out(proj, new_ticket, conn, monkeypatch):
    from orch import relay

    tid = new_ticket("Text")
    artifact(proj, tid, "words.pdf", b"only words")
    phone_view.sync_open(proj)
    out, real = [], relay._api
    monkeypatch.setattr(
        relay, "_api", lambda root, m, path, *a, **k: out.append(path) or real(root, m, path, *a, **k)
    )
    tap(proj, conn, tid, "words.pdf")
    assert ("/v1/blobs" in out) == bool(conn.blobs), "no short cut for a file that is not what its name says"


def test_broken_files_in_a_zip_use_up_the_unpack_budget():
    import io
    import zipfile

    from orch import secretscan

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(4):
            z.writestr(f"{i}.txt", b"x" * 200_000)
    data = bytearray(buf.getvalue())
    at = -1
    while (at := data.find(b"PK\x01\x02", at + 1)) >= 0:
        data[at + 16] ^= 1  # a wrong checksum: read to the end, then refused
    with pytest.raises(OverflowError):
        list(secretscan._unpacked(bytes(data), [450_000]))


def test_a_wrong_checksum_in_a_zip_hides_nothing(proj):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("b.txt", "token = ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8")
    data = bytearray(buf.getvalue())
    data[data.index(b"PK\x01\x02") + 16] ^= 1
    assert phone_view._scan_verdict(proj, bytes(data), "pack.zip", own=True) == "secret"


def test_a_part_of_a_zip_that_breaks_off_is_still_read(proj):
    """The words in front of the broken place are readable for whoever gets the file: they are checked."""
    import struct
    import zlib

    pack = zlib.compressobj(9, zlib.DEFLATED, -15)
    body = pack.compress(b"token = ghp_a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8\n" + b"plain words\n" * 40)
    body += pack.flush(zlib.Z_FULL_FLUSH) + b"\xff" * 40  # then a block no reader knows
    head = struct.pack("<5H3I2H", 20, 0, 8, 0, 0, 0, len(body), 9000, 5, 0)
    data = b"PK\x03\x04" + head + b"a.txt" + body
    index = b"PK\x01\x02" + struct.pack("<H", 20) + head + struct.pack("<3H2I", 0, 0, 0, 0, 0) + b"a.txt"
    data += index + b"PK\x05\x06" + struct.pack("<4H2IH", 0, 0, 1, 1, len(index), len(data), 0)
    assert phone_view._scan_verdict(proj, data, "pack.zip", own=True) == "secret"


def test_a_key_saved_later_is_looked_for_in_a_file_that_already_went(proj, new_ticket, conn, monkeypatch):
    from orch import keystore

    tid = new_ticket("Offer")
    word = "Zephyr-Quill-4417"
    artifact(proj, tid, "offer.pdf", b"%PDF-1.7\n" + word.encode() + b"\n\xff\xfe")
    phone_view.sync_open(proj)
    assert [a["name"] for a in tap(proj, conn, tid, "offer.pdf")["attachments"]] == ["offer.pdf"]
    real = keystore.all_needles
    monkeypatch.setattr(keystore, "all_needles", lambda root: {**real(root), "LATER": word})
    tickets.log(proj, tid, "A new line", "agent:t")
    phone_view.queue_load(proj, tid, PHONE, "m_2")
    assert phone_view.sync_loads(proj) == [tid]
    page = full_pages(conn, tid)[-1]
    assert page["attachments"] == [] and [a["why"] for a in page["away"]] == ["secret"]
    assert word not in json.dumps(phone_view.load_state(proj))
