"""Relay client: bugs found by reading (third round), each with the test that fails without its fix."""

import threading

import pytest
from test_phone_proposal import PHONE
from test_phone_proposal import conn as phone_conn  # noqa: F401
from test_phone_review import conn  # noqa: F401
from test_relay_client import msg

from orch import inbox_drop, inbox_sorted, procs, relay, relay_view, runs, tickets
from orch.errors import LockBusy

M, OTHER = "m_phone00000000b0", "m_phone00000000b1"


def test_two_sends_at_once_both_stay_in_the_sent_log(proj, monkeypatch):
    def sent(i):
        return {
            "id": f"m_{i:016d}",
            "to": "ws_aaaaaaaaaa",
            "type": "text",
            "created_at": tickets.now(),
            "body": {"text": f"hi {i}"},
        }

    real, other = relay_view._kept, []

    def kept(lines):
        if not other:  # another process sends between this one's read and its write
            other.append(threading.Thread(target=relay_view.record_sent, args=(proj, sent(2))))
            other[0].start()
            other[0].join(1)
        return real(lines)

    monkeypatch.setattr(relay_view, "_kept", kept)
    relay_view.record_sent(proj, sent(1))
    other[0].join(20)
    assert sorted(e["preview"] for e in relay_view._sent(proj)) == ["hi 1", "hi 2"]
    assert not (proj / ".orch" / "sent.lock").exists()


def test_working_on_it_keeps_what_another_process_wrote_meanwhile(
    proj,
    run,
    new_ticket,
    phone_conn,  # noqa: F811
    monkeypatch,
):
    tid = new_ticket("Kitchen")
    runs.pending_add(proj, tid, "tester", "message", "hi", "phone", "p_" + M[2:])
    runs.mark_delivered(proj, tid, ["p_" + M[2:]])
    relay._working_add(proj, M, PHONE, tid, False, "item")

    def slow_send(root, *a, **kw):
        # while this send is on the network, the `relay inbox` of another process handles a new phone text
        relay._working_add(root, OTHER, PHONE, tid, False, "item")
        relay._mark_described(root, OTHER)
        return {}

    monkeypatch.setattr(relay, "send_text", slow_send)
    assert relay.send_working(proj) == [M]
    st = relay._v3_state(proj)
    assert M not in st["working"]  # sent once
    assert OTHER in st["working"], "the other text's 'Working on it' was wiped by a stale save"
    assert OTHER in st["described"]


def test_a_take_back_whose_send_failed_is_sent_by_a_later_pull(
    proj,
    run,
    new_ticket,
    conn,  # noqa: F811
    monkeypatch,
):
    tid = new_ticket()
    code, out, err = run(
        "ask", tid, "Which format?", "--option", "CSV", "--option", "XLSX", "--recommend", "CSV",
        "--phone", "--by", "agent:x",
    )  # fmt: skip
    assert code == 0, out + err

    def full(*a, **k):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(relay, "_write_outbox", full)
        run("ask", tid, "--take-back", "q1", "not needed", "--by", "agent:x")
    assert tickets.load(proj, tid)["questions"][0].get("taken_back")
    assert not [m for m in conn.sent if "taken_back" in m["body"]]
    (rec,) = [r for r in relay.net.read_json(relay._asked_path(proj), {}).values() if r["ticket"] == tid]
    assert "taken_back_msg" not in rec and rec["taken_back_retry"]["reason"] == "not needed"
    relay.sync_closed(proj)  # too early: tried again after CLOSE_RETRY
    assert not [m for m in conn.sent if "taken_back" in m["body"]]
    relay.sync_closed(proj, now=rec["close_after"] + 1)
    (closed,) = [m for m in conn.sent if "taken_back" in m["body"]]
    assert closed["id"] == rec["taken_back_retry"]["id"]  # the very same message
    assert closed["body"]["taken_back"] == {"reason": "not needed"}


@pytest.mark.slow  # the list lock is waited for 5 s
def test_a_phone_share_waits_for_a_busy_inbox_list_instead_of_being_reported_saved(
    proj,
    run,
    phone_conn,  # noqa: F811
):
    mid = "m_dr0p000000000b01"
    phone_conn.inbox.append(
        msg(mid, "text", {"text": "Kitchen Meier", "drop": True, "general": True}, frm=PHONE)
    )
    lock = inbox_sorted._dir(proj) / ".lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with procs.file_lock(lock, wait=5.0) as got:  # another process holds the list (a sync, a slow disk)
        assert got
        run("relay", "inbox")
    told = [m["body"].get("text") for m in phone_conn.sent]
    assert not any("In the Inbox" in str(t) for t in told), told  # nothing was saved yet
    assert mid not in relay.seen(proj)
    run("relay", "inbox")  # the next pull
    told = [m["body"].get("text") for m in phone_conn.sent]
    assert inbox_drop.listing(proj)["counts"]["waiting"] == 1, told
    assert [t for t in told if "In the Inbox: 1 item" in str(t)]


@pytest.mark.slow
def test_a_drop_says_not_saved_when_the_inbox_list_is_busy(proj):
    lock = inbox_sorted._dir(proj) / ".lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with procs.file_lock(lock, wait=5.0) as got, pytest.raises(LockBusy, match="not saved"):
        assert got
        inbox_drop.drop(proj, [], text="Counter is 3.20 m", source="computer", by="human:Me")
    r = inbox_drop.drop(proj, [], text="Counter is 3.20 m", source="computer", by="human:Me")
    assert [i["new"] for i in r["items"]] == [True]
    assert inbox_drop.listing(proj)["counts"]["waiting"] == 1


@pytest.mark.slow
def test_dropping_a_binned_item_again_says_not_saved_when_the_inbox_list_is_busy(proj):
    def drop():
        return inbox_drop.drop(proj, [], text="Counter is 3.20 m", source="computer", by="human:Me")

    (mid,) = [i["id"] for i in drop()["items"]]
    inbox_sorted.place(proj, inbox_drop._rows(proj)[mid], None, next(iter(inbox_drop.BIN)), by="human:Me")
    lock = inbox_sorted._dir(proj) / ".lock"
    with procs.file_lock(lock, wait=5.0) as got, pytest.raises(LockBusy, match="not saved"):
        assert got
        drop()
    assert [i["new"] for i in drop()["items"]] == [True]
    assert inbox_drop.listing(proj)["counts"]["waiting"] == 1
