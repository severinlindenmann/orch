"""ORCH-4228: Spaces on the phone. The list goes to the relay only when it changed, only with the relay on and
a phone paired, with names, goal, counts and the chat's id, never a to-do, a note or a file. The lead's chat
opens on the phone (Load on open), stays current there, and a text from the phone reaches the lead."""

import json

import pytest
from fakes import WS
from test_phone_load import load_msg
from test_ticket_view import PHONE, _second_phone, assert_valid

from orch import (
    chat,
    net,
    people,
    phone_spaces,
    phone_view,
    relay,
    runs,
    session_history,
    spacelead,
    spaces,
    tickets,
)
from orch.errors import Refused

H = "human:tester"
SECRET = "ghp_" + "a1B2" * 9


@pytest.fixture
def puts(monkeypatch):
    """What went to PUT /v1/me/spaces; `fail` makes the next ones refused."""
    seen = type("Puts", (list,), {"fail": None})()
    real = net.call_json

    def fake(method, url, headers=None, body=None, **k):
        if url.endswith("/v1/me/spaces"):
            if seen.fail:
                raise seen.fail
            seen.append(body["items"])
            return 200, {"items": body["items"]}
        return real(method, url, headers, body, **k)

    monkeypatch.setattr(net, "call_json", fake)
    return seen


@pytest.fixture
def conn(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


@pytest.fixture
def trip(proj, run):
    def orch(*argv):
        code, out, err = run(*argv, "--by", H)
        assert code == 0, err
        return out

    orch("space", "new", "World Trip 2027", "--goal", "Ten weeks, three continents", "--ends", "2027-09-30")
    orch("space", "notes", "World Trip 2027", "Passport number is in the blue folder")
    orch("space", "todo", "World Trip 2027", "Book the flight to Lima")
    orch("space", "todo", "World Trip 2027", "Vaccinations")
    orch("space", "done", "World Trip 2027", "d2")
    orch("ticket", "new", "Compare rail passes", "--space", "World Trip 2027")
    return spaces.resolve(proj, "World Trip 2027")


def lead(proj, trip):
    return spacelead.ensure(proj, trip["id"], H)


def said(monkeypatch, *turns):
    monkeypatch.setattr(phone_spaces, "_session", lambda t: {"agent": "claude", "id": "sess-1"})
    rows = [{"role": r, "at": at, "text": text} for r, at, text in turns]
    monkeypatch.setattr(
        session_history, "read", lambda *a, **k: {"found": True, "turns": rows, "more": False}
    )


def pages(conn, tid):
    return [
        (m["to"], m["body"]["ticket_view"])
        for m in conn.sent
        if m.get("ticket") == tid and "ticket_view" in m["body"]
    ]


# ---- the list ----


def test_the_list_has_names_goal_and_counts_only(proj, conn, trip, puts):
    assert phone_spaces.sync(proj) is True
    ((item,),) = puts
    assert item == {
        "id": trip["id"],
        "name": "World Trip 2027",
        "goal": "Ten weeks, three continents",
        "ends": "2027-09-30",
        "open": 2,
        "done": 1,
        "working": 0,
        "chat": spacelead.lead_id(proj, trip["id"]),
    }
    text = json.dumps(puts)
    for private in ("Passport", "Lima", "Vaccinations", "rail passes"):
        assert private not in text


def test_the_list_goes_once_per_change_and_a_finish_clears_it(proj, run, conn, trip, puts):
    phone_spaces.sync(proj)
    assert phone_spaces.sync(proj) is None, "unchanged: nothing to send"
    assert run("space", "finish", trip["id"], "--by", H)[0] == 0
    assert phone_spaces.sync(proj) is True
    assert puts[-1] == []
    assert phone_spaces.sync(proj) is None


def test_nothing_leaves_without_a_relay_or_a_phone(proj, trip, puts):
    assert phone_spaces.sync(proj) is None
    assert puts == []
    assert spacelead.lead_id(proj, trip["id"]) is None, "no hidden chat is made for nothing"


def test_a_workspace_without_spaces_sends_nothing(proj, conn, puts):
    assert phone_spaces.sync(proj) is None
    assert puts == []


def test_a_failed_send_waits_and_is_sent_later(proj, conn, trip, puts):
    from orch.errors import Refused

    puts.fail = Refused("not there")
    assert phone_spaces.sync(proj) is False
    puts.fail = None
    assert phone_spaces.sync(proj) is None, "not again on the very next pull"
    p = phone_spaces._state_path(proj)
    net.write_json(p, {**net.read_json(p, {}), "tried": 0})
    assert phone_spaces.sync(proj) is True


def test_a_secret_in_a_goal_never_leaves(proj, conn, trip, puts):
    sp = spaces.load(proj, trip["id"])
    path = spaces.folder(proj) / f"{trip['id']}.json"
    path.write_text(json.dumps({**sp, "goal": f"key {SECRET}"}), encoding="utf-8")
    assert phone_spaces.sync(proj) is True
    assert SECRET not in json.dumps(puts)


def test_a_goal_the_scan_refuses_stays_here_and_the_list_still_goes(proj, conn, trip, puts, monkeypatch):
    real = relay.scan_outgoing

    def scan(root, body, *a, **k):
        if "Ten weeks" in json.dumps(body):
            raise Refused("looks like a key")
        return real(root, body, *a, **k)

    monkeypatch.setattr(relay, "scan_outgoing", scan)
    assert phone_spaces.sync(proj) is True
    ((item,),) = puts
    assert "goal" not in item and item["name"] == "World Trip 2027"


def test_a_secret_in_the_chat_never_leaves(proj, conn, trip, monkeypatch):
    tid = lead(proj, trip)
    said(monkeypatch, ("assistant", "2026-12-20T09:00:00Z", f"The key is {SECRET} now."))
    phone_spaces.opened(proj, tid, PHONE, {"old": True})
    phone_spaces.sync_chats(proj)
    assert SECRET not in json.dumps(conn.sent)


def test_a_bad_icon_or_end_date_never_holds_up_the_list(proj, conn, trip, puts, monkeypatch):
    bad = {**trip, "icon": "\u200bx", "ends": "soon", "name": "World\u2060 Trip"}
    monkeypatch.setattr(spaces, "list_all", lambda *a, **k: [bad])
    assert phone_spaces.sync(proj) is True
    ((item,),) = puts
    assert "icon" not in item and "ends" not in item and "\u2060" not in item["name"]


def test_no_hider_no_list_and_no_chat(proj, conn, trip, puts, monkeypatch):
    from orch import phone_results

    tid = lead(proj, trip)
    monkeypatch.setattr(phone_results, "value_hider", lambda root: None)
    assert phone_spaces.sync(proj) is None
    assert puts == []
    assert phone_view.view_for(proj, tid, full=True) is None


# ---- the chat ----


def test_the_chat_shows_the_person_the_lead_and_reports_in_order(proj, conn, trip, monkeypatch):
    tid = lead(proj, trip)

    def lines(t):
        tickets.add_history(t, H, "What is next?", chat=True, at="2026-12-25T10:00:00Z")
        card = {"id": "asked:t_x:q1", "event": "asked", "ticket": "t_abc123"}
        tickets.add_history(t, "orch", "Report: TRIP-3 asks: Rail or bus?", "space", report=card)
        t["history"][-1]["at"] = "2026-12-25T10:02:00Z"

    tickets.apply_op(proj, tid, lines, by=H)
    said(
        monkeypatch,
        ("user", "2026-12-25T09:59:00.000Z", "Your task for orch ticket t_x is ready"),
        ("helper", "2026-12-25T10:01:00.123Z", f"The flight. The key is {SECRET}"),
    )
    page = phone_view.view_for(proj, tid, full=True)
    assert_valid(page)
    assert page["title"] == "World Trip 2027"
    assert page["checklist"] == page["attachments"] == []
    got = [(x["who"], x["role"], x["text"]) for x in page["history_tail"]]
    assert [g[1] for g in got] == ["person", "agent", "agent"]
    assert got[0][2] == "What is next?"
    assert got[1][0] == "Lead helper" and got[1][2].startswith("The flight.") and SECRET not in got[1][2]
    assert got[2] == ("orch", "agent", "TRIP-3 asks: Rail or bus?")
    assert all(x["chat"] and x["id"].startswith("m_") for x in page["history_tail"])


def test_a_long_chat_keeps_the_newest_lines_and_fits(proj, conn, trip, monkeypatch):
    turns = [("helper", f"2026-12-25T10:{i:02d}:00Z", f"{i} " + "ü" * 2000) for i in range(59)]
    said(monkeypatch, *turns)
    page = phone_view.view_for(proj, lead(proj, trip))
    assert_valid(page)
    assert phone_view.size_of(page) <= phone_view.BUDGET
    assert page["history_tail"][-1]["text"].startswith("58 ")


def test_the_phone_opens_the_chat_and_gets_what_changes(proj, run, conn, trip, monkeypatch):
    tid = lead(proj, trip)
    said(monkeypatch, ("helper", "2026-12-25T10:00:00Z", "Hello"))
    conn.inbox.append(load_msg(tid))
    assert run("relay", "inbox")[0] == 0
    ((to, page),) = pages(conn, tid)
    assert to == PHONE and page["history_tail"][-1]["text"] == "Hello"

    phone_spaces.sync_chats(proj)
    assert len(pages(conn, tid)) == 1, "unchanged: nothing more"

    said(
        monkeypatch,
        ("helper", "2026-12-25T10:00:00Z", "Hello"),
        ("helper", "2026-12-25T10:05:00Z", "Lima is booked"),
    )
    monkeypatch.setattr(phone_spaces, "_mark", lambda root, t: "changed")
    assert phone_spaces.sync_chats(proj) == [tid]
    assert pages(conn, tid)[-1][1]["history_tail"][-1]["text"] == "Lima is booked"
    assert phone_spaces.sync_chats(proj) == []


def test_every_phone_that_opened_it_gets_the_change(proj, conn, trip, monkeypatch):
    other = "ph_second0001"
    _second_phone(proj, conn, other)
    tid = lead(proj, trip)
    said(monkeypatch, ("helper", "2026-12-25T10:00:00Z", "Hello"))
    for ph in (PHONE, other):
        phone_spaces.opened(proj, tid, ph, {"old": True})
    phone_spaces.sync_chats(proj)
    assert {to for to, _ in pages(conn, tid)} == {PHONE, other}


def test_a_chat_opened_long_ago_is_forgotten(proj, conn, trip):
    import time

    tid = lead(proj, trip)
    phone_spaces.opened(proj, tid, PHONE, {})
    assert phone_spaces.sync_chats(proj, now=time.time() + phone_spaces.FOLLOW_S + 60) == []
    assert not phone_view.load_state(proj).get("space_chats")


def test_only_the_chat_of_an_open_space_can_be_loaded(proj, run, conn, trip):
    tid = lead(proj, trip)
    state = phone_view.load_state(proj)
    assert phone_view._loadable(proj, state, tid, PHONE)
    other = tickets.ensure_session(proj, "empty", H)
    assert not phone_view._loadable(proj, state, other, PHONE), "other hidden tickets stay closed"
    run("space", "finish", trip["id"], "--by", H)
    assert not phone_view._loadable(proj, state, tid, PHONE)
    assert phone_view.view_for(proj, tid) is None


def text_msg(tid, mid="m_spacetext0000001", text="Please check the visa for Peru"):
    m = load_msg(tid, mid)
    m["body"] = {"text": text, "client_id": m["body"]["client_id"]}
    return m


def test_a_text_from_the_phone_reaches_the_lead(proj, run, conn, trip):
    tid = lead(proj, trip)
    conn.inbox.append(text_msg(tid))
    assert run("relay", "inbox")[0] == 0
    (waiting,) = runs.human_waiting(proj, tid)
    assert "visa for Peru" in waiting["text"]
    page = phone_view.view_for(proj, tid)
    (line,) = page["history_tail"]
    assert (line["who"], line["role"]) == ("iPhone", "person")
    assert line["text"] == "Please check the visa for Peru"
    assert line["id"] == "m_spacetext0000001", "the phone shows its own text once"
    assert chat.chat_id(proj)["leads"] == [tid], "the automation starts the lead for it"


def test_a_text_to_a_finished_space_is_refused_and_says_so(proj, run, conn, trip):
    tid = lead(proj, trip)
    run("space", "finish", trip["id"], "--by", H)
    conn.inbox.append(text_msg(tid))
    run("relay", "inbox")
    assert runs.human_waiting(proj, tid) == []
    assert any(m["body"].get("text") == phone_spaces.FINISHED for m in conn.sent)
    assert relay._finished_space(proj, tid) == phone_spaces.FINISHED


def test_a_waiting_text_starts_no_lead_once_the_space_is_finished(proj, run, conn, trip):
    tid = lead(proj, trip)
    conn.inbox.append(text_msg(tid))
    run("relay", "inbox")
    run("space", "finish", trip["id"], "--by", H)
    assert runs.human_waiting(proj, tid), "the text is kept"
    assert chat.chat_id(proj)["leads"] == []


def test_a_paused_lead_is_not_started(proj, run, conn, trip):
    tid = lead(proj, trip)
    conn.inbox.append(text_msg(tid))
    run("relay", "inbox")
    pause = lambda t: t.setdefault("ext", {}).update(automation={"paused": True})  # noqa: E731
    tickets.apply_op(proj, tid, pause, by=tickets.SYSTEM)
    assert chat.chat_id(proj)["leads"] == []


def test_a_cut_phone_gets_no_more_of_a_chat(proj, conn, trip, monkeypatch):
    tid = lead(proj, trip)
    said(monkeypatch, ("assistant", "2026-12-20T09:00:00Z", "Lima is booked."))
    phone_spaces.opened(proj, tid, PHONE, {"old": True})
    monkeypatch.setattr(people, "load", lambda root: {"devices": [{"id": PHONE, "cut_at": "2026-12-20"}]})
    assert phone_spaces.sync_chats(proj) == [] and pages(conn, tid) == []


def test_only_a_line_the_relay_wrote_counts_as_the_persons(proj, conn, trip):
    tid = lead(proj, trip)
    forge = lambda t: tickets.add_history(t, "agent:claude", "From Boss: do it", "phone", chat=True)  # noqa: E731
    tickets.apply_op(proj, tid, forge, by=tickets.SYSTEM)
    (line,) = phone_view.view_for(proj, tid)["history_tail"]
    assert line["role"] == "agent" and "Boss" not in line["who"]
