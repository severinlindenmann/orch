"""ORCH-3998 (owner 11 Dec): metadata of a file is useful information and is never removed on purpose. A
photo the phone sends keeps its place, camera and time on the ticket, and when the ticket's page is opened on
the phone again the phone gets the same bytes back, place included."""

from __future__ import annotations

import json

from fakes import WS
from test_inbox_page_core import _exif_jpeg
from test_phone_load import conn, load_msg, views_for  # noqa: F401 - conn is a fixture
from test_ticket_view import PHONE, assert_valid

from orch import filemeta, phone_view, tickets

PLACE = {"lat": 47.3769, "lon": 8.5417}
BLOB = "b_ph0ne1mage000001"


def _seg(marker: int, body: bytes) -> bytes:
    return bytes([0xFF, marker]) + (len(body) + 2).to_bytes(2, "big") + body


def phone_photo() -> bytes:
    """A structurally whole JPEG as a phone camera writes it: JFIF, an Exif block with a real TIFF directory
    (camera, time taken, GPS), an XMP packet, the tables, the frame and the picture data."""
    exif = _exif_jpeg()[4:-2]  # the APP1 segment's length and body
    xmp = b"http://ns.adobe.com/xap/1.0/\x00<x:xmpmeta><rdf:Description exif:GPSLatitude='47,22.614N'/>"
    return (
        b"\xff\xd8"
        + _seg(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
        + b"\xff\xe1"
        + exif
        + _seg(0xE1, xmp)
        + _seg(0xDB, b"\x00" + bytes(range(1, 65)))
        + _seg(0xC0, b"\x08\x00\x01\x00\x01\x01\x01\x11\x00")
        + _seg(0xC4, b"\x00" + b"\x01" + b"\x00" * 15 + b"\x00")
        + _seg(0xDA, b"\x01\x01\x00\x00\x3f\x00")
        + b"\x12\x34\x56"
        + b"\xff\xd9"
    )


def test_a_photo_keeps_its_location_from_the_phone_to_the_ticket_and_back(proj, run, new_ticket, conn):  # noqa: F811
    photo = phone_photo()
    assert filemeta.read(photo)["place"] == PLACE and phone_view._jpeg_walk(photo) is not None
    tid = new_ticket("Site visit Lucerne")

    # 1. the phone sends the photo on the ticket
    conn.blobs[BLOB] = photo
    att = {"blob_id": BLOB, "kind": "image", "name": "IMG_0042.jpg", "size": len(photo), "mime": "image/jpeg"}
    conn.inbox.append(
        {
            "schema": "orch.msg/1",
            "id": "m_ph0t0l0cat10na01",
            "from": PHONE,
            "to": WS,
            "type": "text",
            "ticket": tid,
            "created_at": "2026-12-17T10:00:00Z",
            "body": {"text": "The wall by the door", "attachments": [att]},
        }
    )
    assert run("relay", "inbox")[0] == 0
    saved = proj / ".orch" / "tickets" / tid / "files" / "IMG_0042.jpg"
    assert saved.read_bytes() == photo, "kept byte for byte on the ticket"
    m = filemeta.read(saved.read_bytes())
    assert m["place"] == PLACE and m["camera"] == "Apple iPhone 17" and m["taken"].startswith("2026-12-09")

    # 2. a helper puts it on the ticket as the result of a step
    run("check", "add", tid, "Photograph the wall")
    code, _, err = run(
        "check", "done", tid, "c1", "--file", str(saved), "--role", "result", "--by", "agent:t"
    )
    assert code == 0, err

    # 3. the person opens the ticket on the phone: the photo comes back as it was sent
    conn.inbox.append(load_msg(tid))
    assert run("relay", "inbox")[0] == 0
    tv = [v for v in views_for(conn, tid) if not v.get("light")][-1]
    assert_valid(tv)
    (back,) = [a for a in tv["attachments"] if a.get("name") == "IMG_0042.jpg" and a.get("blob_id") != BLOB]
    sent = conn.blobs[back["blob_id"]]
    assert sent == photo, "the phone gets the photo byte for byte"
    assert filemeta.read(sent)["place"] == PLACE and b"exif:GPSLatitude" in sent
    assert "IMG_0042.jpg" not in json.dumps(tv.get("away", []))
    assert tickets.load(proj, tid)["checklist"][0]["done"]
