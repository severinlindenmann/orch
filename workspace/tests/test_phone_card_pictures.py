"""ORCH-3205: the pictures of a Review card reach the phone like the Review page shows them. A report had 15
choice-card pictures held back by the phone secret check (only plain PNGs passed it): a JPEG now gets the
photo check proof photos get, a PNG keeps its metadata (ORCH-3998), `orch ask` warns at once about a
picture that still will not go, and the question keeps how many did not (the Review page says it)."""

import hashlib
import json
import zlib

from test_phone_cards import _chunk, card_questions, conn, png  # noqa: F401 - conn is a fixture

from orch import phone_view, review, tickets


def jpeg(extra: bytes = b"") -> bytes:
    """A structurally plain JPEG (what _jpeg_walk accepts); `extra` goes in before the frame."""
    seg = lambda m, body: b"\xff" + bytes([m]) + (len(body) + 2).to_bytes(2, "big") + body  # noqa: E731
    return (
        b"\xff\xd8"
        + seg(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
        + extra
        + seg(0xDB, b"\x00" + bytes(range(64)))
        + seg(0xC0, b"\x08\x00\x01\x00\x01\x01\x01\x11\x00")
        + seg(0xC4, b"\x00" + bytes(16) + b"\x00")
        + seg(0xDA, b"\x01\x01\x00\x00\x3f\x00")
        + b"\x12\x34\x56"
        + b"\xff\xd9"
    )


def gif() -> bytes:
    return b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"


def choice(proj, tid, files: dict[str, bytes]):
    """A --choose card with one picture per option, asked the way orch ask stores it."""
    for name, data in files.items():
        (proj / name).write_bytes(data)
    opts = [
        {"id": chr(65 + i), "title": f"Draft {i}", "preview": {"type": "img", "src": name}}
        for i, name in enumerate(files)
    ]
    card = {"kind": "choice", "title": "Pick a draft", "then": "The helper builds it.",
            "preview": {"type": "options", "options": opts}}  # fmt: skip
    c, shown = review.prepare_card(proj, tid, card)
    _, q = tickets.ask(proj, tid, "Pick a draft", [o["id"] for o in opts], None, "agent:claude",
                       card=c, shown=shown)  # fmt: skip
    return q


def stored(proj, tid, qid):
    return next(x for x in tickets.load(proj, tid)["questions"] if x["id"] == qid)


def test_jpeg_option_pictures_reach_the_phone(proj, new_ticket, conn):  # noqa: F811
    tid = new_ticket()
    a, b = jpeg(), jpeg(b"\xff\xe1\x00\x08Exif\x00\x00")
    q = choice(proj, tid, {"a.jpg": a, "b.jpeg": b})
    assert phone_view.sync_cards(proj) == [f"{tid}:{q['id']}"]
    (m,) = card_questions(conn)
    opts = m["body"]["card"]["preview"]["options"]
    assert [o["preview"]["src"] for o in opts] == [{"file": 0}, {"file": 1}]
    assert [f["mime"] for f in m["body"]["card_files"]] == ["image/jpeg", "image/jpeg"]
    assert "phone_missing" not in stored(proj, tid, q["id"])


def test_a_png_goes_with_its_metadata(proj, new_ticket, conn):  # noqa: F811
    """ORCH-3998: the colour profile and text chunks are read by the scan and sent, never dropped."""
    tid = new_ticket()
    plain = png(3)
    head, iend = plain[:-12], plain[-12:]
    profile = b"Display P3\x00\x00" + zlib.compress(b"profile bytes")
    fancy = head + _chunk(b"iCCP", profile) + _chunk(b"tEXt", b"Software\x00shot") + iend
    assert phone_view._image_clean(fancy)
    behind = fancy + b"PK\x03\x04 something behind the picture"
    q = choice(proj, tid, {"a.png": fancy, "b.png": behind})
    assert phone_view.sync_cards(proj) == [f"{tid}:{q['id']}"]
    (m,) = card_questions(conn)
    (f0,) = m["body"]["card_files"]
    assert conn.blobs[f0["blob_id"]] == fancy  # the file as it is, every chunk kept
    assert f0["size"] == len(fancy) and f0["sha256"] == hashlib.sha256(fancy).hexdigest()
    assert stored(proj, tid, q["id"])["phone_missing"] == 1  # data behind IEND: held back, never cut off


def test_a_png_the_scan_can_not_read_whole_is_not_clean():
    plain = png(5)
    assert phone_view._image_clean(plain)
    odd = plain[:-12] + _chunk(b"ABCD", b"x") + plain[-12:]  # an unknown critical chunk
    assert not phone_view._image_clean(odd)
    assert not phone_view._image_clean(plain[:-6])  # no whole IEND
    assert not phone_view._image_clean(gif())
    animated = plain[:-12] + _chunk(b"acTL", bytes(8)) + plain[-12:]
    assert not phone_view._image_clean(animated)


def test_a_jpeg_with_an_archive_in_its_metadata_is_held_back():
    packed = jpeg(b"\xff\xe1\x00\x10PK\x03\x04 zipped!!!")  # a zip inside the APP1 segment
    assert phone_view._jpeg_walk(packed) is not None
    assert phone_view._photo_verdict(packed) == "unknown"
    assert phone_view._photo_verdict(jpeg()) == "ok"


def test_a_picture_that_still_can_not_go_is_counted_and_said(proj, run, new_ticket, conn):  # noqa: F811
    tid = new_ticket()
    q = choice(
        proj, tid, {"a.gif": gif(), "b.png": png(6), "c.jpg": jpeg(b"\xff\xe1\x00\x10PK\x03\x04 zipped!!!")}
    )
    t = tickets.load(proj, tid)
    problems = phone_view.card_phone_problems(proj, tid, q["card"], q["shown"])
    assert [p.split(" ", 1)[0] for p in problems] == ["a.gif", "c.jpg"]
    assert all("will not show on the phone: it can't be checked for passwords" in p for p in problems)
    phone_view.sync_cards(proj)
    (m,) = card_questions(conn)
    srcs = [o["preview"]["src"] for o in m["body"]["card"]["preview"]["options"]]
    assert srcs == [{"file": None, "why": "held_back"}, {"file": 0}, {"file": None, "why": "held_back"}]
    assert stored(proj, tid, q["id"])["phone_missing"] == 2
    (item,) = [i for i in review.stack(proj) if i["ticket"] == tid and i["key"] == q["id"]]
    assert item["phone_missing"] == 2
    log = json.dumps(tickets.load(proj, tid).get("history", []))
    assert "a.gif was not sent to the phone" in log and t["id"] == tid


def test_a_picture_from_this_mac_stays_and_is_said(proj, run, new_ticket, conn):  # noqa: F811
    """Security review ORCH-4690: the helper is told why a card's Mac picture does not show on the phone."""
    from orch import macheld

    tid = new_ticket()
    q = choice(proj, tid, {"a.png": png(8), "b.png": png(9)})
    macheld.add(proj, png(8), "mac-screenshot.png")
    (said,) = phone_view.card_phone_problems(proj, tid, q["card"], q["shown"])
    assert said.startswith("a.png will not show on the phone: it came from your Mac")
    phone_view.sync_cards(proj)
    (m,) = card_questions(conn)
    assert [f["name"] for f in m["body"]["card_files"]] == ["b.png"]
    assert png(8) not in conn.blobs.values()
    assert "a.png was not sent to the phone" in json.dumps(tickets.load(proj, tid).get("history", []))


def test_no_phone_no_warning(proj, new_ticket):
    tid = new_ticket()
    q = choice(proj, tid, {"a.gif": gif(), "b.png": png(7)})
    assert phone_view.card_phone_problems(proj, tid, q["card"], q["shown"]) == []


def test_orch_ask_warns_about_a_picture_the_phone_will_not_get(proj, run, new_ticket, conn):  # noqa: F811
    tid = new_ticket()
    (proj / "a.gif").write_bytes(gif())
    (proj / "b.png").write_bytes(png(8))
    code, out, err = run(
        "ask", tid, "Which draft?", "--choose", "Pick a draft", "--option", "A=First:a.gif",
        "--option", "B=Second:b.png", "--recommend", "B", "--then", "The helper builds it.",
    )  # fmt: skip
    assert code == 0, out + err
    assert "Warning: a.gif will not show on the phone" in out
    assert "b.png will not show" not in out


def test_mark_question_sent_keeps_and_clears_the_count(proj, new_ticket):
    tid = new_ticket()
    _, q = tickets.ask(proj, tid, "Ok?", ["Yes", "No"], None, "agent:claude")
    tickets.mark_question_sent(proj, tid, q["id"], missing=3)
    first = stored(proj, tid, q["id"])
    assert first["phone_missing"] == 3 and first["sent_at"]
    tickets.mark_question_sent(proj, tid, q["id"], missing=0)  # sent again with every picture
    again = stored(proj, tid, q["id"])
    assert "phone_missing" not in again and again["sent_at"] == first["sent_at"]
    tickets.mark_question_sent(proj, tid, q["id"])  # a plain re-send changes nothing
    assert stored(proj, tid, q["id"]) == again
