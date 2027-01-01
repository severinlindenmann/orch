"""ORCH-4006: outside ways in to the Inbox (a webhook address with files, a mail, another workspace, a tool).

Every outside drop waits in the Inbox marked from outside and is note-only (never starts a helper). Its sender
may name only a ticket it is linked to: a webhook the ticket its address was made for, a tool or webhook the
tickets a person put its drops on, another workspace the tickets it sent or we wrote to it about; a mail none
(a From line can be forged). orch may propose any open ticket for a mail, webhook or tool (ORCH-4499,
test_inbox_codes). Files are kept byte for byte.
"""

from __future__ import annotations

import hashlib

import pytest
from test_relay_client import PEER, connect, msg

from orch import inbox_drop, inbox_sorted, inbox_suggest, relay, runs, tickets
from orch.errors import Refused

ME = "human:tester"
HOOK = "webhook:wh_inbox00001"
# bytes that are no UTF-8 and hold a place in their metadata: kept as they are (ORCH-3998)
PIC = b"\xff\xd8\xff\xe1\x00\x20Exif\x00\x00GPS 47.3769N 8.5417E\x80\x81\xfe\xff\xd9"


@pytest.fixture
def starts(monkeypatch):
    calls = []

    def fake(root, tid, by, **kw):
        calls.append((tid, by))
        return {"run": "r_fresh0001", "mode": "live", "resumed": False, "notes": []}

    monkeypatch.setattr(runs, "start", fake)
    return calls


def _ticket(proj, title):
    t = tickets.load(proj, tickets.create(proj, title, ME)["id"])
    t["status"] = "ready"
    tickets.save(proj, t)
    return t["id"]


def _row(proj, mid):
    return next(e for e in inbox_sorted.items(proj) if e["id"] == mid)


def _chat(proj, tid):
    return [h for h in tickets.load(proj, tid)["history"] if h.get("chat_message")]


def _hook_msg(mid, blob, data, ticket=None, text=None, **kw):
    f = {
        "blob_id": blob,
        "name": "scan 12.jpg",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "content_type": "image/jpeg",
    }
    body = {"webhook_id": "wh_inbox00001", "inbox": True, "verified": False, "file": f}
    if text:
        body["text"] = text
    return msg(mid, "webhook", body, frm=HOOK, **({"ticket": ticket} if ticket else {}), **kw)


# ------------------------------------------------------------------ trust: linked tickets only


def test_a_tool_names_a_ticket_it_is_not_linked_to_no_proposal(proj, starts):
    tid = _ticket(proj, "Invoice Meier")
    r = inbox_drop.drop(proj, [("offer.pdf", b"%PDF-1.4 x")], source="tool", frm="crm", ticket=tid, by="orch")
    assert r["not_linked"] and "proposed" not in r
    assert all("guess" not in _row(proj, x["id"]) for x in r["items"])
    assert "not linked" in inbox_drop.text_drop(r)
    assert starts == [] and not _chat(proj, tid)


def test_a_tool_a_person_linked_may_name_that_ticket(proj, starts):
    tid = _ticket(proj, "Invoice Meier X7K9P2")
    first = inbox_drop.drop(proj, text="first", source="tool", frm="crm", by="orch")
    inbox_drop.put(proj, [first["batch"]], tid, how="person", by=ME)
    assert inbox_drop.linked(proj, "tool", "crm") == {tid}
    assert inbox_drop.linked(proj, "tool", "other-tool") == set(), "links are per sender"
    r = inbox_drop.drop(
        proj, [("scan.jpg", PIC)], text="second X7K9P2", source="tool", frm="crm", ticket=tid, by="o"
    )
    e = _row(proj, r["items"][0]["id"])
    assert r["proposed"] and e["guess"]["ticket"]["id"] == tid and e["ticket"] is None
    got = inbox_drop.put(proj, [r["batch"]], tid, how="guess", by="orch")
    assert got["put"] and got["started"] == "" and "outside" in got["why_not"]
    assert starts == [], "a put from outside never starts a helper"


def test_a_mail_is_never_linked_but_may_be_proposed_any_open_ticket(proj):
    tid = _ticket(proj, "Invoice Meier")
    r = inbox_drop.drop(proj, text="Mail: invoice", source="mail", frm="a@b.example", by=ME)
    inbox_drop.put(proj, [r["batch"]], tid, how="person", by=ME)
    r2 = inbox_drop.drop(proj, text="Mail: again", source="mail", frm="a@b.example", ticket=tid, by=ME)
    assert r2["not_linked"] and inbox_drop.linked(proj, "mail", "a@b.example") == set()
    assert [t["id"] for t in inbox_suggest.reachable(proj, _row(proj, r2["items"][0]["id"]))] == [tid]


def test_a_mail_keeps_the_address_it_came_to_and_its_sender(proj):
    tid = _ticket(proj, "Trip")
    r = inbox_drop.drop(
        proj,
        text="Mail: booking",
        source="mail",
        frm="mail script",
        mail_to="Travel@Me.Example",
        mail_from="Bookings <booking@trips.example>",
        by=ME,
    )
    mid = r["items"][0]["id"]
    e = _row(proj, mid)
    assert (e["mail_to"], e["mail_from"]) == ("travel@me.example", "booking@trips.example")
    inbox_drop.put(proj, [r["batch"]], tid, how="person", by=ME)
    e = _row(proj, mid)
    assert (e["mail_to"], e["mail_from"]) == ("travel@me.example", "booking@trips.example")


def test_a_mail_with_an_address_nobody_can_read_still_arrives(proj):
    r = inbox_drop.drop(
        proj, text="Mail: x", source="mail", frm="mail script", mail_to="not an address", by=ME
    )
    assert _row(proj, r["items"][0]["id"])["mail_to"] == inbox_drop.UNREADABLE


@pytest.mark.parametrize("bad", ["a\u200bb@me.example", "\u0430nna@me.example", "a b@me.example", "a@me"])
def test_an_address_holds_plain_letters_only(bad):
    assert inbox_drop.address(bad) == ""


def test_the_gatekeeper_reads_the_addresses_and_a_verdict_never_covers_another_one(proj):
    from orch import inbox_keeper

    def mail(to):
        r = inbox_drop.drop(proj, text="Mail: z", source="mail", frm="mail script", mail_to=to, by=ME)
        return r["items"][0]["id"]

    one, two = mail("a@me.example"), mail("b@me.example")
    assert one != two and mail("a@me.example") == one
    assert "a@me.example" in inbox_keeper.text_of(proj, _row(proj, one))[0]


def test_only_a_mail_has_addresses(proj):
    with pytest.raises(Refused):
        inbox_drop.drop(proj, text="x", source="tool", frm="crm", mail_to="a@b.example", by=ME)


def test_the_cli_takes_the_two_mail_addresses(proj, run):
    rc, _, _ = run(
        "inbox",
        "drop",
        "--text",
        "Mail: y",
        "--from",
        "mail script",
        "--source",
        "mail",
        "--mail-to",
        "a@me.example",
        "--mail-from",
        "s@x.example",
    )
    (g,) = inbox_drop.listing(proj)["groups"]
    e = _row(proj, g["items"][0]["id"])
    assert rc == 0 and (e["mail_to"], e["mail_from"]) == ("a@me.example", "s@x.example")


# ------------------------------------------------------------------ tool: orch inbox drop


def test_a_tool_drops_files_with_the_cli(proj, run, starts, tmp_path):
    tid = _ticket(proj, "Invoice Meier")
    f = tmp_path / "scan.jpg"
    f.write_bytes(PIC)
    rc, out, _ = run(
        "inbox", "drop", str(f), "--text", "From the scanner", "--from", "scanner", "--ticket", tid
    )
    assert rc == 0 and "not linked" in out
    d = inbox_drop.listing(proj)
    (g,) = d["groups"]
    assert g["source"] == "tool" and d["counts"]["waiting"] == 2
    item = next(i for i in g["items"] if i["files"])
    assert (inbox_drop.files_dir(proj, item["id"]) / "scan.jpg").read_bytes() == PIC, "kept byte for byte"
    assert starts == [] and not _chat(proj, tid)


# ------------------------------------------------------------------ webhook with files


def test_only_a_relay_made_inbox_call_counts():
    good = _hook_msg("m_hook000000000001", "b_hookblob00000001", PIC)
    assert relay.is_inbox_webhook(good)
    assert not relay.is_inbox_webhook({**good, "from": PEER}), "a workspace cannot send one"
    assert not relay.is_inbox_webhook({**good, "type": "text"})
    assert not relay.is_inbox_webhook({**good, "body": {**good["body"], "inbox": "yes"}})
    assert not relay.is_inbox_webhook({**good, "body": {"webhook_id": "wh_inbox00001", "payload": "x"}})


def test_a_webhook_file_waits_in_the_inbox_from_outside_and_its_ticket_is_proposed(proj, run, rel, starts):
    tid = _ticket(proj, "Scans")
    connect(run, rel)
    rel.blobs["b_hookblob00000001"] = PIC
    rel.inbox.append(_hook_msg("m_hook000000000001", "b_hookblob00000001", PIC, ticket=tid, text="Scan 12"))
    out = run("relay", "inbox")[1]
    assert "in the Inbox from outside" in out
    d = inbox_drop.listing(proj)
    (g,) = d["groups"]
    assert g["source"] == "webhook" and d["counts"]["waiting"] == 2
    pic = next(i for i in g["items"] if i["files"])
    assert (inbox_drop.files_dir(proj, pic["id"]) / "scan 12.jpg").read_bytes() == PIC
    e = _row(proj, pic["id"])
    assert e["from"] == HOOK and e["sent_for"] == tid and e["guess"]["ticket"]["id"] == tid
    assert starts == [] and not _chat(proj, tid), "never on a ticket by itself, never a helper"
    assert relay.pickups(proj, waiting=True) == []
    # the same call again (a retry) stays one group
    rel.inbox.append(_hook_msg("m_hook000000000002", "b_hookblob00000001", PIC, ticket=tid, text="Scan 12"))
    run("relay", "inbox")
    assert inbox_drop.listing(proj)["counts"]["waiting"] == 2


def test_a_webhook_file_that_does_not_match_its_sha_is_not_kept(proj, run, rel):
    connect(run, rel)
    rel.blobs["b_hookblob00000003"] = PIC + b"changed"
    m = _hook_msg("m_hook000000000003", "b_hookblob00000003", PIC)
    note, _ = relay._webhook_drop(proj, m, final=True)
    (g,) = inbox_drop.listing(proj)["groups"]
    assert not any(i["files"] for i in g["items"]), "a changed file is never kept"
    assert "could not be fetched" in _row(proj, g["items"][0]["id"])["summary"]


def test_a_webhook_file_over_25_mb_is_refused(proj):
    m = _hook_msg("m_hook000000000004", "b_hookblob00000004", PIC)
    m["body"]["file"]["size"] = inbox_drop.FILE_MAX + 1
    with pytest.raises(Refused, match="25 MB"):
        relay._webhook_drop(proj, m, final=True)
    assert inbox_drop.listing(proj)["counts"]["waiting"] == 0


def test_an_unreachable_relay_is_tried_again_then_the_words_stay(proj, monkeypatch):
    def down(*a, **k):
        raise relay.Transient("no answer")

    monkeypatch.setattr(relay, "_fetch_blob", down)
    m = _hook_msg("m_hook000000000005", "b_hookblob00000005", PIC, text="Scan 13")
    with pytest.raises(relay.Transient):
        relay._webhook_drop(proj, m, final=False)
    relay._webhook_drop(proj, m, final=True)
    assert inbox_drop.listing(proj)["counts"]["waiting"] == 1


def test_the_inbox_is_full_for_a_webhook_after_its_daily_room(proj, monkeypatch):
    monkeypatch.setitem(inbox_drop.LIMITS, "webhook", (1, 10**9))
    other = PIC + b"2"
    monkeypatch.setattr(
        relay, "_fetch_blob", lambda root, b, size, sha=None: PIC if b.endswith("6") else other
    )
    relay._webhook_drop(proj, _hook_msg("m_hook000000000006", "b_hookblob00000006", PIC), final=True)
    with pytest.raises(Refused, match="full"):
        relay._webhook_drop(proj, _hook_msg("m_hook000000000007", "b_hookblob00000007", other), final=True)


def test_making_an_inbox_address_asks_the_relay_for_one(proj, monkeypatch):
    sent = []
    monkeypatch.setattr(
        relay, "_api", lambda root, method, path, body=None, *a, **k: sent.append(body) or (201, {})
    )
    relay.webhook_new(proj, "permanent", None, inbox=True)
    relay.webhook_new(proj, "once", "t_abcdef")
    assert sent == [{"mode": "permanent", "inbox": True}, {"mode": "once", "ticket": "t_abcdef"}]


# ------------------------------------------------------------------ another workspace


def test_a_file_from_a_workspace_with_no_words_and_no_request_waits_in_the_inbox(proj, run, rel, starts):
    connect(run, rel)
    data = b"a,b\n1,2\n"
    rel.blobs["b_peerfile00000001"] = data
    body = {
        "blob_id": "b_peerfile00000001",
        "name": "prices.csv",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    rel.inbox.append(msg("m_peer000000000001", "file", body))
    out = run("relay", "inbox")[1]
    assert "in the Inbox from outside" in out
    assert [t for t in tickets.list_all(proj) if not t.get("general")] == [], "no new ticket"
    assert relay.pickups(proj, waiting=True) == [] and starts == []
    (g,) = inbox_drop.listing(proj)["groups"]
    assert g["source"] == "workspace"
    f = next(i for i in g["items"] if i["files"])
    assert (inbox_drop.files_dir(proj, f["id"]) / "prices.csv").read_bytes() == data
    assert _row(proj, f["id"])["from"] == PEER


def test_a_workspace_file_too_big_for_the_inbox_says_how_to_fetch_it(proj, monkeypatch):
    monkeypatch.setattr(relay, "name_of", lambda root, ws: "Reports")
    body = {
        "blob_id": "b_peerfile00000002",
        "name": "big.zip",
        "size": inbox_drop.FILE_MAX + 1,
        "sha256": "0" * 64,
    }
    m = msg("m_peer000000000002", "file", body)
    relay._peer_file_drop(proj, m, "Reports", "")
    (g,) = inbox_drop.listing(proj)["groups"]
    assert "orch relay download m_peer000000000002" in _row(proj, g["items"][0]["id"])["summary"]
