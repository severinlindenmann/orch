"""ORCH-4002: what the Inbox page needs from the core.

File details (time taken, camera, place) read from the kept original; Undo of a put (back into the Inbox);
per-source decisions ("You accepted 41 of 44") and the switch per source; the waiting count.
"""

from __future__ import annotations

import json
import struct

import pytest

from orch import config, filemeta, inbox_drop, inbox_sorted, inbox_suggest, tickets
from orch.errors import Refused

ME = "human:tester"


def _exif_jpeg(order: str = "<", south: bool = False) -> bytes:
    """A small JPEG whose APP1 holds a real TIFF block: Make, Model, DateTimeOriginal, OffsetTime, GPS."""
    bo = order
    head = b"II*\x00" if bo == "<" else b"MM\x00*"

    def ifd(entries, base, extra_at):
        # entries: [(tag, type, count, raw bytes)]; values over 4 bytes go after the directory
        out, data = struct.pack(bo + "H", len(entries)), b""
        at = extra_at
        for tag, typ, cnt, raw in entries:
            if len(raw) <= 4:
                out += struct.pack(bo + "HHI", tag, typ, cnt) + raw.ljust(4, b"\x00")
            else:
                out += struct.pack(bo + "HHII", tag, typ, cnt, at)
                data += raw
                at += len(raw)
        return out + struct.pack(bo + "I", 0), data

    def rat(*vals):
        return b"".join(struct.pack(bo + "II", a, b) for a, b in vals)

    make, model = b"Apple\x00", b"iPhone 17\x00"
    # layout: header(8) | top ifd | top data | exif ifd | exif data | gps ifd | gps data
    top_n, exif_n, gps_n = 4, 2, 4
    top_at = 8
    top_len = 2 + 12 * top_n + 4
    top_data_at = top_at + top_len
    top_data_len = len(make) + len(model)
    exif_at = top_data_at + top_data_len
    exif_len = 2 + 12 * exif_n + 4
    exif_data_at = exif_at + exif_len
    taken, off = b"2026:12:09 14:02:11\x00", b"+01:00\x00"
    gps_at = exif_data_at + len(taken) + len(off)
    gps_len = 2 + 12 * gps_n + 4
    gps_data_at = gps_at + gps_len
    top, top_data = ifd(
        [
            (0x010F, 2, len(make), make),
            (0x0110, 2, len(model), model),
            (0x8769, 4, 1, struct.pack(bo + "I", exif_at)),
            (0x8825, 4, 1, struct.pack(bo + "I", gps_at)),
        ],
        0,
        top_data_at,
    )
    exif, exif_data = ifd([(0x9003, 2, len(taken), taken), (0x9011, 2, len(off), off)], 0, exif_data_at)
    gps, gps_data = ifd(
        [
            (1, 2, 2, b"S\x00" if south else b"N\x00"),
            (2, 5, 3, rat((47, 1), (22, 1), (3684, 100))),
            (3, 2, 2, b"E\x00"),
            (4, 5, 3, rat((8, 1), (32, 1), (3012, 100))),
        ],
        0,
        gps_data_at,
    )
    tiff = head + struct.pack(bo + "I", 8) + top + top_data + exif + exif_data + gps + gps_data
    app1 = b"Exif\x00\x00" + tiff
    return b"\xff\xd8\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + b"\xff\xd9"


@pytest.mark.parametrize("order", ["<", ">"])
def test_file_details_are_read_from_the_exif_block(order):
    m = filemeta.read(_exif_jpeg(order))
    assert m["taken"] == "2026-12-09T14:02:11+01:00"
    assert m["camera"] == "Apple iPhone 17"
    assert m["place"] == {"lat": 47.3769, "lon": 8.5417}
    assert filemeta.read(_exif_jpeg(order, south=True))["place"]["lat"] == -47.3769


def test_odd_or_missing_exif_gives_no_fields_never_an_error():
    assert filemeta.read(b"\xff\xd8\xff\xd9") == {}
    assert filemeta.read(b"Exif\x00\x00II*\x00\xff\xff\xff\xff") == {}
    raw = bytearray(_exif_jpeg())
    for cut in range(10, len(raw), 7):  # every truncation still reads without raising
        filemeta.read(bytes(raw[:cut]))


def test_many_false_markers_are_cheap():
    import time

    junk = b"Exif\x00\x00XXXX" * 2_000_000  # 20 MB of markers without a header
    t0 = time.monotonic()
    assert filemeta.read(junk) == {}
    assert time.monotonic() - t0 < 2


def test_the_list_shows_file_details_and_keeps_the_file_byte_for_byte(proj):
    raw = _exif_jpeg()
    d = inbox_drop.drop(proj, [("kitchen.jpg", raw)], by=ME)
    mid = d["items"][0]["id"]
    item = inbox_drop.listing(proj)["groups"][0]["items"][0]
    assert item["files"][0]["meta"]["camera"] == "Apple iPhone 17"
    assert (inbox_drop.files_dir(proj, mid) / "kitchen.jpg").read_bytes() == raw
    # the details cache sits beside the file but is never listed, served or put on a ticket
    assert (inbox_drop.files_dir(proj, mid) / filemeta.CACHE).is_file()
    with pytest.raises(Refused):
        inbox_drop.file_info(proj, mid, filemeta.CACHE)
    tid = tickets.create(proj, "Kitchen", ME)["id"]
    r = inbox_drop.put(proj, [mid], tid, how="person", by=ME)
    assert r["files"] == ["kitchen.jpg"]


def test_back_to_inbox_undoes_a_put_and_the_item_can_go_again(proj):
    tid = tickets.create(proj, "Kitchen", ME)["id"]
    d = inbox_drop.drop(proj, [("a.txt", b"one")], text="kitchen", by=ME)
    inbox_drop.put(proj, [d["batch"]], tid, how="person", by=ME)
    assert inbox_drop.waiting_count(proj) == 0
    r = inbox_drop.back_to_inbox(proj, [d["batch"]], by=ME)
    assert len(r["back"]) == 2 and inbox_drop.waiting_count(proj) == 2
    hist = [h["text"] for h in tickets.load(proj, tid)["history"]]
    assert any("taken back into the Inbox" in x for x in hist)
    again = inbox_drop.put(proj, [d["batch"]], tid, how="person", by=ME)
    assert len(again["put"]) == 2, "taken back items can be put on the same ticket again"


def _files(proj, tid):
    return {f["name"]: (proj / f["path"]).read_bytes() for f in tickets.artifacts_list(proj, tid)}


def _drop_on(proj, tid, *files):
    d = inbox_drop.drop(proj, list(files), by=ME)
    inbox_drop.put(proj, [d["batch"]], tid, how="person", by=ME, to_closed=True)
    return d["batch"]


@pytest.mark.parametrize("closed", [False, True])
def test_undo_takes_the_files_off_and_adding_again_gives_one_copy(proj, closed):
    """ORCH-5453: also on a closed ticket, which stays closed."""
    tid = tickets.create(proj, "Kitchen", ME)["id"]
    if closed:
        tickets.set_status(proj, tid, "dropped", ME)
    batch = _drop_on(proj, tid, ("a.txt", b"one"), ("b.txt", b"two"))
    assert set(_files(proj, tid)) == {"a.txt", "b.txt"}
    r = inbox_drop.back_to_inbox(proj, [batch], by=ME)
    assert _files(proj, tid) == {} and r["files_kept"] == []
    inbox_drop.delete(proj, [batch], by=ME)  # the ticket page's Undo does both
    _drop_on(proj, tid, ("a.txt", b"one"), ("b.txt", b"two"))
    assert set(_files(proj, tid)) == {"a.txt", "b.txt"}
    assert (tickets.load(proj, tid)["status"] == "dropped") is closed


def test_dropping_a_deleted_item_again_brings_it_back_and_a_retry_does_not(proj):
    d = inbox_drop.drop(proj, [("a.txt", b"one")], by=ME, batch="b_first00")
    inbox_drop.delete(proj, [d["batch"]], by=ME)
    r = inbox_drop.drop(proj, [("other name.txt", b"one")], by=ME, batch="b_second0")
    assert r["items"][0]["id"] == d["items"][0]["id"]
    row = inbox_drop.listing(proj)["groups"][0]
    assert row["batch"] == "b_second0" and row["items"][0]["files"][0]["name"] == "other name.txt"
    again = [("other name.txt", b"one")]
    inbox_drop.drop(proj, again, by=ME, batch="b_third00")  # it waits: the newest group has it
    assert [g["batch"] for g in inbox_drop.listing(proj)["groups"]] == ["b_third00"]
    inbox_drop.drop(proj, [("a.txt", b"one")], by=ME, batch="b_fourth0")
    assert {g["batch"] for g in inbox_drop.listing(proj)["groups"]} == {"b_third00", "b_fourth0"}  # ORCH-6731
    inbox_drop.delete(proj, ["b_fourth0"], by=ME)

    for source, batch in (("webhook", "b_hook0000"), ("phone", "b_phone000")):  # one message once more
        kw = {"source": source, "frm": "x", "by": "orch", "batch": batch}
        x = inbox_drop.drop(proj, [("w.txt", source.encode())], **kw)
        inbox_drop.delete(proj, [x["batch"]], by=ME)
        inbox_drop.drop(proj, [("w.txt", source.encode())], **kw)
        assert inbox_drop.waiting_count(proj) == 1


def test_undo_leaves_a_file_that_was_there_before(proj):
    tid = tickets.create(proj, "Kitchen", ME)["id"]
    tickets.attach(proj, tid, "a.txt", b"one", ME)  # the same name and the same bytes
    batch = _drop_on(proj, tid, ("a.txt", b"one"))
    assert set(_files(proj, tid)) == {"a.txt", "a (2).txt"}
    inbox_drop.back_to_inbox(proj, [batch], by=ME)
    assert _files(proj, tid) == {"a.txt": b"one"}


@pytest.mark.parametrize(
    "use",
    [
        {"checklist": [{"text": "Read a.txt"}]},
        {"checklist": [{"text": "x", "evidence": [{"type": "file", "source": "artifacts/a.txt"}]}]},
        {"questions": [{"text": "Which?", "card": {"files": [{"ref": "artifacts/a.txt"}]}}]},
        {"summary": "The numbers are in A.TXT."},
        {"note": "See artifacts/a.txt"},
    ],
)
def test_a_file_the_work_names_is_in_use(use):
    assert tickets.names_file(use, "a.txt")


def test_other_names_and_the_request_do_not_use_the_file():
    other = {
        "title": "Read a.txt",
        "note": "a.txt comes later",
        "history": [{"text": "Attached a.txt"}],
        "summary": "data.txt, a.txt.bak and a (2).txt are done",
    }
    assert not tickets.names_file(other, "a.txt")
    assert tickets.names_file({"refs": [{"url": "artifacts/my%20plan.txt"}]}, "my plan.txt")


def test_undo_keeps_a_file_used_as_evidence_or_changed_since(proj):
    tid = tickets.create(proj, "Kitchen", ME)["id"]
    batch = _drop_on(proj, tid, ("a.txt", b"one"), ("b.txt", b"two"), ("c.txt", b"three"))
    tickets.artifacts_path(proj, tid).joinpath("b.txt").write_bytes(b"two, edited")

    def use(tk):
        tk["summary"] = "The offer is in a.txt."

    tickets.apply_op(proj, tid, use, by=ME)
    r = inbox_drop.back_to_inbox(proj, [batch], by=ME)
    assert _files(proj, tid) == {"a.txt": b"one", "b.txt": b"two, edited"}
    assert sorted(r["files_kept"]) == ["a.txt", "b.txt"]
    assert "Still on the ticket" in tickets.load(proj, tid)["history"][-1]["text"]


def test_only_a_person_takes_back_and_only_what_is_on_a_ticket(proj):
    d = inbox_drop.drop(proj, text="waiting", by=ME)
    with pytest.raises(Refused, match="is on a ticket|not on a ticket"):
        inbox_drop.back_to_inbox(proj, [d["batch"]], by=ME)
    with pytest.raises(Refused, match="Only a person"):
        inbox_drop.back_to_inbox(proj, [d["batch"]], by="agent:claude")


def _guess_put(proj, monkeypatch, tid, text):
    key = tickets.load(proj, tid)["key"]
    monkeypatch.setattr(
        inbox_suggest, "ask", lambda root, t: (json.dumps({"ticket": key, "score": 95, "why": "x"}), 0.0)
    )
    d = inbox_drop.drop(proj, text=text, by=ME)
    inbox_suggest.run(proj)
    return d["items"][0]["id"]


def test_taking_back_a_guess_counts_as_not_accepted(proj, monkeypatch):
    tid = tickets.create(proj, "Kitchen offer Meier", ME)["id"]
    config.set_sort_mode(proj, "suggest")
    config.set_sort_on(proj, "computer")
    mid = _guess_put(proj, monkeypatch, tid, "tiles for the kitchen offer meier")
    e = next(x for x in inbox_sorted.items(proj) if x["id"] == mid)
    assert e["reason"] == "guess"
    assert inbox_drop.listing(proj, "put")["counts"]["put_by_itself_today"] == 1
    inbox_drop.back_to_inbox(proj, [mid], by=ME)
    dec = inbox_drop.listing(proj)["decisions"]
    assert dec["computer"] == {"decided": 1, "accepted": 0}


def test_accepting_a_proposal_counts(proj, monkeypatch):
    tid = tickets.create(proj, "Kitchen offer Meier", ME)["id"]
    config.set_sort_mode(proj, "suggest")  # proposals only: computer is not in sort_on
    mid = _guess_put(proj, monkeypatch, tid, "grout for the kitchen offer meier")
    inbox_drop.put(proj, [mid], tid, how="person", by=ME)
    assert inbox_drop.listing(proj)["decisions"]["computer"] == {"decided": 1, "accepted": 1}


def test_a_person_turns_any_source_on_at_once(proj):
    """ORCH-4547: no 30 decisions first, for sources from outside too; still a person only."""
    assert inbox_drop.listing(proj)["decisions"] == {} and config.sort_on(proj) == []
    with pytest.raises(Refused, match="Only a person"):
        inbox_drop.set_sort(proj, ["mail"], True, 80, by="agent:claude")
    assert inbox_drop.set_sort(proj, ["mail"], True, 90, by=ME)["outside"] is True
    assert config.sort_on(proj) == ["mail"]
    assert config.sort_sure_all(proj)["by_source"] == {}, "only a booking code counts: no level is kept"
    assert inbox_drop.set_sort(proj, ["phone"], True, None, by=ME)["outside"] is False
    with pytest.raises(Refused, match="Only a person"):
        inbox_drop.set_sort(proj, ["phone"], False, None, by="agent:claude")
    r = inbox_drop.set_sort(proj, ["phone"], False, None, by=ME)
    assert r["on"] is False and "phone" not in config.sort_on(proj)
    r = inbox_drop.set_sort(proj, ["tool", "workspace"], True, 70, by=ME)
    assert set(config.sort_on(proj)) >= {"tool", "workspace"}
    assert config.sort_sure(proj, "workspace") == 70 and config.sort_sure(proj, "phone") == 80
    assert config.sort_mode(proj) == "suggest"
    inbox_drop.set_sort(proj, ["tool"], False, None, by=ME)
    assert "tool" not in config.sort_on(proj) and "workspace" in config.sort_on(proj)


def test_cli_back_and_sort(proj, run):
    tid = tickets.create(proj, "Shop", ME)["id"]
    code, out, _ = run("inbox", "drop", "--text", "for the shop", "--json")
    mid = json.loads(out)["items"][0]["id"]
    assert run("inbox", "put", mid, tid)[0] == 0
    code, out, _ = run("inbox", "back", mid, "--json")
    assert code == 0 and json.loads(out)["back"] == [mid]
    code, out, _ = run("inbox", "sort", "phone", "on")
    assert code == 0 and "faked" not in out
    assert run("inbox", "sort", "phone", "off")[0] == 0
    code, out, _ = run("inbox", "sort", "mail", "on", "--sure", "70")
    assert code == 0 and "only a clear booking code" in out and "% sure" not in out
    assert inbox_drop.OUTSIDE_NOTE in out
    code, out, _ = run("inbox", "sort", "tool", "workspace", "on", "--sure", "70")
    assert code == 0 and "at least 70% sure; only a clear booking code for tool" in out
    code, out, _ = run("inbox", "sort", "mail", "off")
    assert code == 0 and "faked" not in out
