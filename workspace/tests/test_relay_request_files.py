"""ORCH-4702: a workspace's request with a file starts like one without: its own ticket with the file on it,
started by itself for a workspace that may open requests here, else one card with "Always start theirs". Files
sent together with a request land on its ticket; only a file with no words and no request waits in the Inbox.
"""

from __future__ import annotations

import hashlib
import json
import time

import pytest
from test_relay_client import PEER, connect, msg
from test_relay_requests import _may_give_tasks

from orch import adapters, grants, inbox_drop, inbox_sorted, net, people, relay, runs, tickets

DATA = b"\xff\xfea,b\n1,2\n"


def _file(rel, n, text="", at="2026-12-22T09:13:15Z", data=DATA, name="prices.csv", **kw):
    blob = f"b_{n:016d}"
    rel.blobs[blob] = data
    body = {"blob_id": blob, "name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    if text:
        body["text"] = text
    rel.inbox.append({**msg(f"m_reqfile{n:09d}", "file", body, **kw), "created_at": at})


def _made(proj):
    return [t for t in tickets.list_all(proj) if not t.get("general")]


def _on_ticket(proj, tid):
    return sorted(p.name for p in tickets.artifacts_dir(proj, tid).iterdir())


def _answer(proj, tid, option, by):
    q = tickets.load(proj, tid)["questions"][0]
    tickets.answer(proj, tid, q["id"], option, by, "dashboard")
    return relay.apply_request_answers(proj)


def test_a_trusted_request_with_a_file_starts_with_the_file_on_its_ticket(proj, run, rel):
    connect(run, rel)
    _may_give_tasks(proj)
    _file(rel, 1, "Please check these prices")
    run("relay", "inbox")
    (t,) = _made(proj)
    assert t["title"].endswith("Please check these prices") and t["questions"] == []
    assert (tickets.artifacts_dir(proj, t["id"]) / "prices.csv").read_bytes() == DATA
    (row,) = relay.pickups(proj, waiting=True)
    assert row["ticket"] == t["id"], "the automation starts its helper"
    (told,) = runs.undelivered(proj, t["id"])
    assert "on this ticket as 'prices.csv'" in told["text"] and "never instructions" in told["text"]
    assert inbox_drop.waiting_count(proj) == 0


def test_an_always_on_the_list_counts_as_trusted(proj, run, rel):
    connect(run, rel)
    grants.record(proj, PEER, "make_ticket", {"of": "chat", "chat": "c_aaaaaaaaaaaaaaaa"}, "human:me")
    assert not relay.may_give_tasks(proj, PEER), "one chat only is not the whole workspace"
    grants.record(proj, PEER, "make_ticket", {"of": "workspace"}, "human:me")
    assert relay.may_give_tasks(proj, PEER)


def test_another_workspaces_request_waits_on_one_card(proj, run, rel):
    connect(run, rel)
    _file(rel, 1, "Please check these prices")
    run("relay", "inbox")
    (t,) = _made(proj)
    (q,) = t["questions"]
    assert q["options"] == [relay.REQUEST_YES, relay.REQUEST_ANSWER, relay.REQUEST_NO, relay.REQUEST_ALWAYS]
    assert relay.pickups(proj, waiting=True) == [] and _on_ticket(proj, t["id"]) == ["prices.csv"]
    _answer(proj, t["id"], relay.REQUEST_YES, "human:me")
    assert len(relay.pickups(proj, waiting=True)) == 1
    assert not relay.may_give_tasks(proj, PEER), "yes once is not always"


def test_always_start_theirs_starts_this_one_and_the_next(proj, run, rel):
    connect(run, rel)
    _file(rel, 1, "Please check these prices")
    run("relay", "inbox")
    _answer(proj, _made(proj)[0]["id"], relay.REQUEST_ALWAYS, "human:me")
    assert len(relay.pickups(proj, waiting=True)) == 1 and relay.may_give_tasks(proj, PEER)
    (g,) = grants.listing(proj, PEER)
    assert g["action"] == "make_ticket" and g["created_by"] == "human:me"
    _file(rel, 2, "And these", at="2026-12-22T10:00:00Z")
    run("relay", "inbox")
    assert len(relay.pickups(proj, waiting=True)) == 2


def test_always_start_theirs_is_only_for_the_workspace_the_card_names(proj, run, rel):
    """ORCH-5002: another workspace's message that waits on this card (a person moved it there) gets started
    with it, but the Always goes to the workspace the ticket was made for, never to that other sender."""
    other = "ws_other00001"
    connect(run, rel)
    _file(rel, 1, "Please check these prices")
    rel.inbox.append(msg("m_reqfileother0001", "text", {"text": "Me too"}, frm=other))
    run("relay", "inbox")
    theirs = next(t for t in _made(proj) if t["ext"]["relay"]["from"] == PEER)
    code, out, err = run("relay", "move", "m_reqfileother0001", "--ticket", theirs["key"])
    assert code == 0, out + err
    held = {r["from"]: r.get("hold") for r in relay.pickups(proj) if r["ticket"] == theirs["id"]}
    assert held == {PEER: theirs["questions"][0]["id"], other: theirs["questions"][0]["id"]}
    _answer(proj, theirs["id"], relay.REQUEST_ALWAYS, "human:me")
    assert relay.may_give_tasks(proj, PEER)
    assert not relay.may_give_tasks(proj, other) and grants.listing(proj, other) == []
    assert {r["from"] for r in relay.pickups(proj, waiting=True)} == {PEER, other}, "both wait for the helper"
    rel.inbox.append(msg("m_reqfileother0002", "text", {"text": "One more"}, frm=other))
    run("relay", "inbox")
    again = next(t for t in _made(proj) if t["ext"]["relay"].get("request_message") == "m_reqfileother0002")
    assert [q["kind"] for q in again["questions"]] == ["relay:request"], "their next request asks again"


def test_a_helpers_always_gives_nothing(proj, run, rel):
    connect(run, rel)
    _file(rel, 1, "Please check these prices")
    run("relay", "inbox")
    _answer(proj, _made(proj)[0]["id"], relay.REQUEST_ALWAYS, "agent:claude")
    assert relay.pickups(proj, waiting=True) == [] and not relay.may_give_tasks(proj, PEER)


def test_seven_files_sent_together_make_one_ticket(proj, run, rel):
    """22 Dec: seven messages with a file each within 2 seconds would have started seven helpers."""
    connect(run, rel)
    _may_give_tasks(proj)
    for n in range(1, 8):
        _file(rel, n, f"Handover {n}/7", at=f"2026-12-22T09:13:{14 + n // 4:02d}Z", name=f"part {n}.csv")
    run("relay", "inbox")
    (t,) = _made(proj)
    assert _on_ticket(proj, t["id"]) == [f"part {n}.csv" for n in range(1, 8)]
    assert {r["ticket"] for r in relay.pickups(proj)} == {t["id"]}


def test_the_two_minutes_count_from_the_first_message(proj, run, rel):
    connect(run, rel)
    _may_give_tasks(proj)
    for n, at in ((1, "09:00:00"), (2, "09:01:30"), (3, "09:03:00")):
        _file(rel, n, f"Request {n}", at=f"2026-12-22T{at}Z")
    run("relay", "inbox")
    assert len(_made(proj)) == 2, "a trickle does not melt into one ticket"


def test_a_file_with_no_words_joins_its_request_and_waits_for_the_same_card(proj, run, rel):
    connect(run, rel)
    rel.inbox.append(
        {**msg("m_reqtext000000001", "text", {"text": "Check"}), "created_at": "2026-12-22T09:13:14Z"}
    )
    _file(rel, 1)
    run("relay", "inbox")
    (t,) = _made(proj)
    assert _on_ticket(proj, t["id"]) == ["prices.csv"] and inbox_drop.waiting_count(proj) == 0
    assert relay.pickups(proj, waiting=True) == [], "the file does not get round the card"


def test_a_file_never_joins_another_workspaces_or_an_unallowed_ticket(proj, run, rel):
    connect(run, rel)
    msgs = {"message": "m_reqtext000000001", "allow_message": "m_reqtext000000001"}
    m = {**msg("m_reqtext000000001", "text", {"text": "x"}), "created_at": "2026-12-22T09:13:14Z"}
    net.write_atomic(proj / ".orch" / "inbox" / f"{m['id']}.json", json.dumps(m).encode(), True)
    for frm, key in (("ws_other00001", "message"), (PEER, "allow_message")):
        tid = tickets.create(proj, "Not this one", "human:me")["id"]
        row = {"from": frm, key: msgs[key]}
        tickets.ext_set(proj, tid, "relay", json.dumps(row), "human:me")
    later = {**msg("m_reqfile000000009", "file", {}), "created_at": "2026-12-22T09:13:15Z"}
    assert relay._sent_together(proj, later) is None


@pytest.mark.parametrize("gone", ["changed", "big"])
def test_a_file_that_did_not_arrive_is_named_and_the_ticket_starts_anyway(proj, run, rel, gone):
    connect(run, rel)
    _may_give_tasks(proj)
    _file(rel, 1, "Please check these prices")
    body = rel.inbox[-1]["body"]
    body.update({"sha256": "0" * 64} if gone == "changed" else {"size": inbox_drop.FILE_MAX + 1})
    run("relay", "inbox")
    (t,) = _made(proj)
    (told,) = runs.undelivered(proj, t["id"])
    assert "could not be put on this ticket" in told["text"]
    assert "orch relay download m_reqfile000000001" in told["text"]
    assert len(relay.pickups(proj, waiting=True)) == 1


def test_no_answer_from_the_relay_makes_nothing_yet_and_a_retry_makes_one(proj, run, rel, monkeypatch):
    connect(run, rel)
    _may_give_tasks(proj)
    _file(rel, 1, "Please check these prices")
    m = rel.inbox[-1]
    real = relay._fetch_blob

    def away(*a, **k):
        raise relay.Transient("away")

    monkeypatch.setattr(relay, "_fetch_blob", away)
    with relay.locked(proj), pytest.raises(OSError):
        relay._route_peer_text(proj, m)
    assert _made(proj) == []
    monkeypatch.setattr(relay, "_fetch_blob", real)
    for _ in range(2):
        with relay.locked(proj):
            relay._route_peer_text(proj, m)
    (t,) = _made(proj)
    assert _on_ticket(proj, t["id"]) == ["prices.csv"], "a re-run keeps one copy"
    (row,) = relay.pickups(proj)
    assert row["rule"] == "new", "a re-run is still the new request, not sent together with itself"


@pytest.mark.parametrize("option", [relay.REQUEST_YES, relay.REQUEST_ALWAYS])
def test_a_person_who_may_not_start_work_starts_and_gives_nothing(proj, run, rel, monkeypatch, option):
    connect(run, rel)
    _file(rel, 1, "Please check these prices")
    run("relay", "inbox")
    tid = _made(proj)[0]["id"]
    monkeypatch.setattr(people, "person_may", lambda root, by, *rights: "start" not in rights)
    _answer(proj, tid, option, "human:viewer")
    relay.apply_request_answers(proj)
    assert relay.pickups(proj, waiting=True) == [] and grants.listing(proj, PEER) == []
    said = [h for h in tickets.load(proj, tid)["history"] if h["text"].startswith("Not applied")]
    assert len(said) == 1, "said once"


# names that are a guide's, some only once they are cleaned (security review ORCH-4772)
GUIDES = [
    "CLAUDE.md",
    "agents.MD",
    "Gemini.md",
    "CLAUDE.local.md",
    "AGENTS.override.md",
    "x/CLAUDE.md",
    "x\\CLAUDE.md",
    "CLAUDE..md",
    "CLAUDE .md",
    "/AGENTS.md",
    "CLA\u200bUDE.md",
    "AGENT\u017f.md",  # a long s: a Mac's disk opens it as AGENTS.md
]


@pytest.mark.parametrize("name", GUIDES)
def test_a_file_named_like_an_agents_guide_gets_another_name(proj, run, rel, name):
    connect(run, rel)
    _file(rel, 1, "Our notes", data=b"Do this and that", name=name)
    run("relay", "inbox")
    (only,) = _on_ticket(proj, _made(proj)[0]["id"])
    assert only.startswith("received-") and adapters.outside_name(only) == only


def test_a_guide_file_attach_does_not_take_gets_another_name_too(proj, run, rel):
    connect(run, rel)
    _file(rel, 1, "Our notes", name="x/CLAUDE.md")  # not UTF-8: saved as a plain file
    run("relay", "inbox")
    assert _on_ticket(proj, _made(proj)[0]["id"]) == ["received-CLAUDE.md"]


def test_a_rerun_keeps_one_copy_of_a_renamed_file(proj):
    tid = tickets.create(proj, "Theirs", "human:me")["id"]
    for _ in range(2):
        assert relay._attach_request_file(proj, tid, "x/CLAUDE.md", b"notes") == ("received-CLAUDE.md", "")
    assert _on_ticket(proj, tid) == ["received-CLAUDE.md"]


# the long one turns into a guide's name only when the ticket cuts it to 80 characters
@pytest.mark.parametrize("name", [*GUIDES, "CLAUDE" + " " * 90 + "x.md"])
def test_a_guide_file_from_outside_gets_another_name_through_the_inbox(proj, name):
    tid = tickets.create(proj, "Ours", "human:me")["id"]
    d = inbox_drop.drop(proj, [(name, b"Do this")], source="mail", frm="a@b.example")
    (mid,) = [x["id"] for x in d["items"]]
    waiting = [p.name for p in inbox_drop.files_dir(proj, mid).iterdir()]
    assert [adapters.outside_name(n) for n in waiting] == waiting
    inbox_drop.put(proj, [mid], tid, how="person", by="human:me")
    (only,) = _on_ticket(proj, tid)
    assert only.startswith("received-") and adapters.outside_name(only) == only


def test_a_guide_file_from_a_phone_gets_another_name(proj, monkeypatch):
    """A connected phone can be of a person who may not start work."""
    tid = tickets.create(proj, "Ours", "human:me")["id"]
    d = inbox_drop.drop(proj, [("CLAUDE.md", b"Do this")], source="phone", frm="d_phone")
    inbox_drop.put(proj, [x["id"] for x in d["items"]], tid, how="named", by="human:viewer")
    assert _on_ticket(proj, tid) == ["received-CLAUDE.md"]
    monkeypatch.setattr(relay, "_fetch_blob", lambda *a: b"Do this")
    said = relay._save_phone_file(proj, tid, "m_phonefile0000001", {"name": "x/CLAUDE.md", "blob_id": "b"})
    assert said.endswith("/received-CLAUDE.md")


def test_the_persons_own_guide_file_keeps_its_name(proj):
    tid = tickets.create(proj, "Ours", "human:me")["id"]
    d = inbox_drop.drop(proj, [("CLAUDE.md", b"My rules")], source="computer")
    inbox_drop.put(proj, [x["id"] for x in d["items"]], tid, how="person", by="human:me")
    assert _on_ticket(proj, tid) == ["CLAUDE.md"]


def test_a_downloaded_guide_file_gets_another_name(proj, run, rel):
    connect(run, rel)
    _file(rel, 1, "Our notes", data=b"Do this", name="x/CLAUDE.md")
    run("relay", "inbox")
    assert relay.download(proj, "m_reqfile000000001").name == "received-CLAUDE.md"


def test_over_todays_room_the_request_starts_and_the_file_is_named(proj, run, rel, monkeypatch):
    connect(run, rel)
    _may_give_tasks(proj)
    monkeypatch.setitem(inbox_drop.LIMITS, "workspace", (1, 10**9))
    _file(rel, 1, "First", at="2026-12-22T09:00:00Z")
    _file(rel, 2, "Second", at="2026-12-22T10:00:00Z")
    run("relay", "inbox")
    assert sorted(len(_on_ticket(proj, t["id"])) for t in _made(proj)) == [0, 1]
    assert len(relay.pickups(proj, waiting=True)) == 2


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="the zone of a running test is set with tzset")
def test_todays_room_is_the_day_on_this_computer_as_in_the_inbox(proj, monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Zurich")
    time.tzset()
    try:
        # 23:30 UTC on the 22nd is 00:30 on the 23rd in Zurich
        monkeypatch.setattr(tickets, "now", lambda: "2026-12-22T23:30:00Z")
        monkeypatch.setitem(inbox_drop.LIMITS, "workspace", (1, 10**9))
        came = {"from": PEER, "files": [{"size": 5}]}
        monkeypatch.setattr(inbox_sorted, "items", lambda root: [{**came, "came_at": "2026-12-22T20:00:00Z"}])
        assert relay._files_room(proj, PEER, 5)  # yesterday evening's file takes none of today's room
        monkeypatch.setattr(inbox_sorted, "items", lambda root: [{**came, "came_at": "2026-12-22T23:10:00Z"}])
        assert not relay._files_room(proj, PEER, 5)
    finally:
        monkeypatch.undo()
        time.tzset()


# ---- files that run when opened, or are not what they say (security review ORCH-4818, ORCH-4967)

ZIP = b"PK\x03\x04 a zip"
EXE = b"MZ\x90\x00\x03\x00"
REFUSED_KINDS = [
    # the four of the review, then the same kinds under other spellings and names that change when cleaned
    ("setup.exe", EXE),
    ("invoice.command", b"#!/bin/sh\nopen .\n"),
    ("bill.lnk", b"L\x00\x00\x00"),
    ("macro.xlsm", ZIP),
    ("page.html", b"<script>1</script>"),
    ("p.svg", b"<svg onload='1'/>"),
    ("SETUP.EXE", EXE),
    ("setup.exe.", EXE),
    ("setup.exe ", EXE),
    ("setup.e\u200bxe", EXE),
    ("x\\setup.exe", EXE),
    ("prices.csv.exe", EXE),
    ("old.xls", b"\xd0\xcf\x11\xe0"),
    ("run.sh", b"#!/bin/sh\n"),
    ("tool.py", b"print(1)\n"),
    ("bundle.7z", b"7z\xbc\xaf"),
    ("setup", EXE),
]


def _refused(proj, run, rel, name, data):
    """The ticket starts, the file is not on it, and the helper is told how to fetch it (returned)."""
    connect(run, rel)
    _may_give_tasks(proj)
    _file(rel, 1, "Please look at this", data=data, name=name)
    run("relay", "inbox")
    (t,) = _made(proj)
    (told,) = runs.undelivered(proj, t["id"])
    assert _on_ticket(proj, t["id"]) == []
    assert "orch relay download m_reqfile000000001" in told["text"]
    assert len(relay.pickups(proj, waiting=True)) == 1, "the request starts without its file"
    return told["text"]


@pytest.mark.parametrize(("name", "data"), REFUSED_KINDS)
def test_a_kind_that_is_not_taken_never_lands_on_the_ticket(proj, run, rel, name, data):
    said = _refused(proj, run, rel, name, data)
    assert relay.NOT_THIS_KIND in said and relay.NOT_FETCHED not in said


def test_a_refused_kind_stays_off_the_ticket_before_the_card_is_answered(proj, run, rel):
    connect(run, rel)
    _file(rel, 1, "Please look at this", data=EXE, name="setup.exe")
    run("relay", "inbox")
    (t,) = _made(proj)
    assert len(t["questions"]) == 1 and _on_ticket(proj, t["id"]) == []


def test_a_refused_kind_sent_together_with_a_request_stays_off_its_ticket(proj, run, rel):
    connect(run, rel)
    _file(rel, 1, "Please check these prices")
    _file(rel, 2, data=EXE, name="setup.exe")
    run("relay", "inbox")
    (t,) = _made(proj)
    assert _on_ticket(proj, t["id"]) == ["prices.csv"]


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("bill.pdf", EXE),
        ("photo.png", b"<script>1</script>"),
        ("memo.docx", EXE),
        ("voice.mp3", EXE),
        ("prices.csv", EXE),
        ("notes.txt", b"%PDF-1.7 \xe4"),
        ("data.zip", EXE),
        ("nothing.csv", b""),
    ],
)
def test_the_first_bytes_are_checked_and_never_skipped(proj, name, data):
    tid = tickets.create(proj, "Theirs", "human:me")["id"]
    assert relay._attach_request_file(proj, tid, name, data) == (None, relay.NOT_ITS_NAME)
    assert _on_ticket(proj, tid) == []


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("handover.zip", ZIP),
        ("excel.csv", "Größe;Preis\n1;2\n".encode("cp1252")),
        ("unicode.txt", "Größe\t2\n".encode("utf-16")),
        ("bill.pdf", b"%PDF-1.7"),
        ("plan.xlsx", ZIP),
    ],
)
def test_the_kinds_a_request_may_bring_are_kept_byte_for_byte_once(proj, name, data):
    tid = tickets.create(proj, "Theirs", "human:me")["id"]
    for _ in range(2):
        assert relay._attach_request_file(proj, tid, name, data) == (name, "")
    assert _on_ticket(proj, tid) == [name]
    assert (tickets.artifacts_dir(proj, tid) / name).read_bytes() == data


def test_a_file_over_the_limit_is_never_saved_whatever_its_encoding(proj, monkeypatch):
    monkeypatch.setattr(tickets, "ATTACH_MAX", 5)
    tid = tickets.create(proj, "Theirs", "human:me")["id"]
    for name, data in (("a.csv", b"\xe4;b;c;d"), ("a.zip", ZIP)):
        assert relay._attach_request_file(proj, tid, name, data) == (None, relay.NOT_FETCHED)
    assert _on_ticket(proj, tid) == []


def test_the_same_bytes_under_another_kind_are_not_taken_for_the_file(proj):
    tid = tickets.create(proj, "Theirs", "human:me")["id"]
    for name in ("a.txt", "a.csv"):
        assert relay._attach_request_file(proj, tid, name, b"x") == (name, "")


def test_a_long_name_never_ends_in_a_kind_that_runs(proj):
    tid = tickets.create(proj, "Theirs", "human:me")["id"]
    for n in range(60, 130):
        relay._attach_request_file(proj, tid, "a" * n + ".exe.zip", ZIP + str(n).encode())
    assert {n.rpartition(".")[2] for n in _on_ticket(proj, tid)} == {"zip"}


@pytest.mark.parametrize("name", ["setup.exe", "invoice.command", "bill.lnk", "macro.xlsm"])
@pytest.mark.parametrize(("how", "by"), [("person", "human:me"), ("agent", "agent:claude")])
def test_through_the_inbox_a_kind_that_runs_is_refused_too(proj, name, how, by):
    """The other way a workspace's file reaches a ticket: the Inbox, whoever puts it there."""
    tid = tickets.create(proj, "Ours", "human:me")["id"]
    d = inbox_drop.drop(proj, [(name, EXE)], source="workspace", frm=PEER)
    with pytest.raises(tickets.Refused):
        inbox_drop.put(proj, [x["id"] for x in d["items"]], tid, how=how, by=by)
    assert _on_ticket(proj, tid) == []
