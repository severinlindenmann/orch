"""ORCH-4005: the Inbox on the phone, workspace side (relay-api.md "The Inbox on the phone",
vectors/inbox-phone-v1.json).

Each paired phone gets the workspace's Inbox grouped by drop as one quiet note (`inbox_view`), when it
changed; the phone's `inbox` actions (put, new, back, delete, restore, load) are done as that phone's person
and answered with a fresh view whose `done` names the action.
"""

import json
import struct
from pathlib import Path

import pytest
from fakes import WS
from test_phone_v3 import PHONE, check_sent_valid, msg

from orch import inbox_drop, inbox_sorted, onesend, phone_inbox, tickets

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
VEC = json.loads((CONTRACTS / "vectors" / "inbox-phone-v1.json").read_text(encoding="utf-8"))
ME = "human:tester"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def conn(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "Marco's iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


def _views(rel):
    return [m for m in rel.sent if "inbox_view" in m["body"]]


def _drop(proj, files=(("kitchen.png", PNG),), text="", frm=PHONE, source="phone"):
    return inbox_drop.drop(proj, list(files), text=text, source=source, frm=frm, from_name="Marco", by=ME)


def _act(run, rel, mid, inbox, cid="3f2b8c1e-4a5d-4e6f-8a9b-0c1d2e3f4a01"):
    rel.inbox.append(msg(mid, {"general": True, "client_id": cid, "inbox": inbox}))
    assert run("relay", "inbox")[0] == 0


def test_a_view_goes_to_the_phone_once_per_change(proj, run, conn):
    assert _views(conn) == []  # an empty Inbox the phone never saw: nothing sent
    d = _drop(proj, text="Counter is 3.20 m")
    before = len(_views(conn))
    assert phone_inbox.send(proj, force=True) == [PHONE]
    n = _views(conn)[-1]
    assert len(_views(conn)) == before + 1
    assert n["to"] == PHONE and "ticket" not in n and "reply_to" not in n
    assert n["body"]["update"] == {"kind": "note"} and n["body"]["text"] == "Inbox: 2 waiting"
    v = n["body"]["inbox_view"]
    (g,) = v["groups"]
    assert (
        g["batch"] == d["batch"]
        and g["mine"] is True
        and g["source"] == "phone"
        and g["from_name"] == "Marco"
    )
    kinds = sorted(it["kind"] for it in g["items"])
    assert kinds == ["picture", "text"]
    pic = next(it for it in g["items"] if it["kind"] == "picture")
    assert pic["name"] == "kitchen.png" and pic["where"] == "waiting"
    assert conn.blobs[pic["thumb"]["blob_id"]] == PNG  # a small picture is its own thumb
    assert phone_inbox.send(proj, force=False) == []  # nothing changed (and too soon)
    check_sent_valid(conn)


def test_with_a_relay_that_serves_the_feed_the_view_goes_whole_to_its_one_phone(proj, run, conn):
    """ORCH-5946: the view became an item for the person, without `inbox_view`: the Inbox tab stayed empty."""
    conn.snapshot["serves"] = ["fanout", "chat_seq"]
    assert run("relay", "refresh")[0] == 0 and onesend.serves(proj)
    _drop(proj, text="Counter is 3.20 m")
    assert phone_inbox.send(proj, force=True) == [PHONE]
    n = conn.sent[-1]
    assert n["schema"] == "orch.msg/1" and n["to"] == PHONE
    assert len(n["body"]["inbox_view"]["groups"][0]["items"]) == 2
    # the contract's own views, as they go on the wire
    views = [c["message"] for c in VEC["relay"] if "inbox_view" in (c.get("message") or {}).get("body", {})]
    assert views and all(onesend.wire(proj, m) == m for m in views)
    check_sent_valid(conn)


def test_another_phones_drop_is_not_mine_and_outside_words_are_one_plain_line(proj, run, conn):
    inbox_drop.drop(
        proj, [], text="Pay now!\u202e\nclick", source="mail", frm="mail:x", from_name="Shop\u200b", by="orch"
    )
    _drop(proj, frm="ph_iphone0002")
    v = phone_inbox.build(proj, PHONE)
    mail = next(g for g in v["groups"] if g["source"] == "mail")
    assert "mine" not in mail and mail["from_name"] == "Shop"
    assert mail["items"][0]["words"] == "Pay now! click"
    other = next(g for g in v["groups"] if g["source"] == "phone")
    assert "mine" not in other


def test_put_from_the_phone_puts_the_items_as_its_person_and_names_the_ticket(proj, run, conn):
    d = _drop(proj, files=(("a.png", PNG), ("b.png", PNG + b"1")))
    tid = tickets.create(proj, "Kitchen offer Meier", ME)["id"]
    ids = [x["id"] for x in d["items"]]
    _act(run, conn, "m_ia00000000000001", {"do": "put", "items": ids, "ticket": tid})
    rows = {e["id"]: e for e in inbox_sorted.items(proj)}
    assert all(rows[i]["ticket"]["id"] == tid and rows[i]["by"].startswith("human:") for i in ids)
    v = _views(conn)[-1]["body"]["inbox_view"]
    (done,) = v["done"]
    assert (
        done["client_id"] == "3f2b8c1e-4a5d-4e6f-8a9b-0c1d2e3f4a01"
        and done["ok"] is True
        and done["ticket"]["id"] == tid
    )
    assert done["ticket"]["title"] == "Kitchen offer Meier"
    (g,) = v["groups"]  # put today: still shown, on the ticket
    assert all(
        it["where"] == "ticket" and it["ticket"]["id"] == tid and it["how"] == "person" for it in g["items"]
    )
    assert tickets.general_id(proj) is None  # never a Chat line (no General conversation was even made)
    # Undo of the strip: back into the Inbox
    _act(
        run,
        conn,
        "m_ia00000000000002",
        {"do": "back", "items": ids},
        cid="3f2b8c1e-4a5d-4e6f-8a9b-0c1d2e3f4a02",
    )
    assert all(e["ticket"] is None for e in inbox_sorted.items(proj) if e["id"] in ids)
    # the first put again with its client_id (a retry whose answer was lost): never done twice
    _act(run, conn, "m_ia00000000000003", {"do": "put", "items": ids, "ticket": tid})
    assert all(e["ticket"] is None for e in inbox_sorted.items(proj) if e["id"] in ids)
    assert [d["ok"] for d in _views(conn)[-1]["body"]["inbox_view"]["done"]] == [True, True]
    check_sent_valid(conn)


def test_new_ticket_delete_and_restore_from_the_phone(proj, run, conn):
    d = _drop(proj, text="Call Brunner about the offer")
    ids = [x["id"] for x in d["items"]]
    _act(run, conn, "m_ia00000000000003", {"do": "new", "items": ids[:1], "title": "Brunner offer"})
    done = _views(conn)[-1]["body"]["inbox_view"]["done"][-1]
    t = tickets.load(proj, done["ticket"]["id"])
    assert done["ok"] and t["title"] == "Brunner offer"
    _act(
        run,
        conn,
        "m_ia00000000000004",
        {"do": "delete", "items": ids[1:]},
        cid="3f2b8c1e-4a5d-4e6f-8a9b-0c1d2e3f4a04",
    )
    assert next(e for e in inbox_sorted.items(proj) if e["id"] == ids[1])["reason"] == "deleted"
    _act(
        run,
        conn,
        "m_ia00000000000005",
        {"do": "restore", "items": ids[1:]},
        cid="3f2b8c1e-4a5d-4e6f-8a9b-0c1d2e3f4a05",
    )
    assert next(e for e in inbox_sorted.items(proj) if e["id"] == ids[1])["reason"] == "drop"
    check_sent_valid(conn)


def test_a_refusal_goes_into_done_in_plain_words(proj, run, conn):
    d = _drop(proj)
    _act(run, conn, "m_ia00000000000006", {"do": "put", "items": [d["items"][0]["id"]], "ticket": "t_zzzzzz"})
    done = _views(conn)[-1]["body"]["inbox_view"]["done"][-1]
    assert done == {"client_id": done["client_id"], "ok": False, "words": "That ticket is not here any more."}
    assert inbox_sorted.items(proj)[0]["ticket"] is None
    check_sent_valid(conn)


def test_load_sends_a_view_now_and_a_bad_action_changes_nothing(proj, run, conn):
    _drop(proj)
    before = len(_views(conn))
    _act(run, conn, "m_ia00000000000007", {"do": "load"})
    assert len(_views(conn)) > before  # the pull's own pass and the load's view (forced, never debounced)
    before = len(_views(conn))
    _act(
        run,
        conn,
        "m_ia00000000000008",
        {"do": "explode", "items": ["m_ib00000000000001"]},
        cid="3f2b8c1e-4a5d-4e6f-8a9b-0c1d2e3f4a08",
    )
    assert len(_views(conn)) == before


def test_a_full_inbox_fits_the_relays_cap(proj):
    for i in range(30):
        _drop(
            proj, files=[(f"f{j}.txt", f"{i}-{j} ".encode() * 40) for j in range(14)], text="x" * 300 + str(i)
        )
    v = phone_inbox.fit(phone_inbox.build(proj, PHONE, thumbs=False))
    assert phone_inbox.size(v) <= phone_inbox.CAP
    assert v["more"] >= 10 and all(len(g["items"]) <= phone_inbox.ITEMS for g in v["groups"])
    assert all(g.get("items_more") for g in v["groups"])


def _jpeg_with_exif_thumb(thumb: bytes) -> bytes:
    # TIFF (little endian): IFD0 with no entries -> IFD1 with JPEGInterchangeFormat (0x0201) and its length
    ifd0 = 8
    ifd1 = ifd0 + 2 + 4
    data_at = ifd1 + 2 + 2 * 12 + 4
    t = b"II*\x00" + struct.pack("<I", ifd0)
    t += struct.pack("<H", 0) + struct.pack("<I", ifd1)
    t += struct.pack("<H", 2)
    t += struct.pack("<HHII", 0x0201, 4, 1, data_at) + struct.pack("<HHII", 0x0202, 4, 1, len(thumb))
    t += struct.pack("<I", 0) + thumb
    app1 = b"Exif\x00\x00" + t
    return b"\xff\xd8\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + b"\xff\xd9"


def test_the_cameras_own_preview_is_the_thumb_of_a_big_jpeg(proj, conn):
    small = b"\xff\xd8\xff\xe0tiny-preview\xff\xd9"
    big = _jpeg_with_exif_thumb(small) + b"\x00" * (phone_inbox.THUMB_MAX + 10)
    assert phone_inbox.exif_thumb(big) == small
    _drop(proj, files=(("IMG_1.jpg", big),))
    v = phone_inbox.build(proj, PHONE)
    pic = v["groups"][0]["items"][0]
    assert conn.blobs[pic["thumb"]["blob_id"]] == small


def test_a_mac_picture_in_the_inbox_sends_no_small_preview(proj, conn):
    """mac.md §2.1: the preview inside a JPEG is made from the file, so the file is checked first."""
    from orch import macheld

    small = b"\xff\xd8\xff\xe0tiny-preview\xff\xd9"
    big = _jpeg_with_exif_thumb(small) + b"\x00" * (phone_inbox.THUMB_MAX + 10)
    macheld.add(proj, big, "photo.jpg")
    _drop(proj, files=(("IMG_1.jpg", big),))
    pic = phone_inbox.build(proj, PHONE)["groups"][0]["items"][0]
    assert not pic.get("thumb") and not conn.blobs


@pytest.mark.parametrize("list_ok", [True, False])
def test_a_mac_picture_in_the_inbox_tells_the_phone_only_its_name(proj, conn, monkeypatch, list_ok):
    """mac.md §2.1: when, where and with what a photo was taken is read from the file too."""
    from orch import filemeta, macheld

    meta = {"taken": "2026-12-01T10:00:00", "place": {"lat": 47.05, "lon": 8.3}, "camera": "Phone"}
    monkeypatch.setattr(filemeta, "cached", lambda *_a: meta)
    _drop(proj, files=(("a.png", PNG),))
    item = phone_inbox.build(proj, PHONE)["groups"][0]["items"][0]
    assert item["meta"] and item["thumb"]
    if list_ok:
        macheld.add(proj, PNG, "a.png")
    else:
        (proj / ".orch" / "local").mkdir(parents=True, exist_ok=True)
        (proj / ".orch" / "local" / "mac-held.json").write_text("{not json")
    item = phone_inbox.build(proj, PHONE)["groups"][0]["items"][0]  # also a preview made before is not named
    assert item["name"] == "a.png" and "meta" not in item and "thumb" not in item


def test_a_secret_item_shows_no_name_words_or_thumb(proj):
    key = "AKIA" + "Q" * 16
    _drop(proj, files=(("keys.txt", f"aws_access_key_id = {key}\n".encode()),))
    v = phone_inbox.build(proj, PHONE, thumbs=False)
    it = v["groups"][0]["items"][0]
    assert it.get("secret") is True and "name" not in it and "words" not in it and "thumb" not in it
    assert key not in json.dumps(v)


@pytest.mark.parametrize("case", VEC["valid"][:2], ids=lambda c: c["name"])
def test_the_vector_views_are_what_build_makes_in_shape(case):
    v = case["message"]["body"]["inbox_view"]
    assert phone_inbox.size(v) <= phone_inbox.CAP


def test_another_persons_phone_sees_and_acts_only_on_its_own_drops(proj, run, conn, monkeypatch):
    """Security review (ORCH-4005): with a people list, only the owner's phones see the whole Inbox."""
    from orch import people

    lea_phone = "ph_iphone0002"
    doc = {
        "people": [
            {"id": "pr_o", "name": "Owner", "owner": True},
            {"id": "pr_l", "name": "Lea", "rights": ["write"]},
        ],
        "devices": [{"id": PHONE, "person": "pr_l"}, {"id": lea_phone, "person": "pr_l"}],
    }
    monkeypatch.setattr(people, "load", lambda root: doc)
    own = _drop(proj, frm=lea_phone)
    owners = _drop(proj, files=(("plan.png", PNG + b"o"),), frm="ph_owner00001")
    inbox_drop.drop(proj, [], text="Invoice", source="mail", frm="mail:x", by="orch")
    v = phone_inbox.build(proj, PHONE)
    assert [g["batch"] for g in v["groups"]] == [own["batch"]] and v["waiting"] == 1
    _act(run, conn, "m_ia00000000000009", {"do": "delete", "items": [owners["items"][0]["id"]]})
    row = next(e for e in inbox_sorted.items(proj) if e["id"] == owners["items"][0]["id"])
    assert row["reason"] == "drop"  # untouched
    done = _views(conn)[-1]["body"]["inbox_view"]["done"][-1]
    assert done["ok"] is False and done["words"] == "Only your own drops can be put from here."
    doc["devices"][0]["person"] = "pr_o"  # the owner's phone sees everything
    assert len(phone_inbox.build(proj, PHONE)["groups"]) == 3
