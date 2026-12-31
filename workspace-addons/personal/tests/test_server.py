import http.client
import json
import threading

import pytest
from conftest import as_helper

KEY = "vouch-key-for-tests-0123456789"
READ_KEY = "read-vouch-key-for-tests-0123456"


@pytest.fixture
def server(ws):
    from orch_personal.server import make_server

    srv = make_server(ws, 0, vouch=lambda: KEY, read_vouch=lambda: READ_KEY)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def call(port, method, path, body=None, vouched=True, origin=True, site="same-origin", reader=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    h = {"Host": f"127.0.0.1:{port}"}
    if vouched:
        h["X-Orch-Person"] = KEY
    if reader:
        h["X-Orch-Reader"] = reader
    if body is not None:
        h["Content-Type"] = "application/json"
        if origin:
            h["Origin"] = f"http://127.0.0.1:{port}"
        if site:
            h["Sec-Fetch-Site"] = site
    c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
    r = c.getresponse()
    data = r.read()
    return r.status, data


def test_page_and_kit_are_served(server):
    code, body = call(server, "GET", "/", vouched=False)
    assert code == 200 and b"personal.js" in body and b"__P__" not in body
    assert call(server, "GET", "/web/personal.js", vouched=False)[0] == 200
    assert call(server, "GET", "/web/../server.py", vouched=False)[0] == 404


def test_api_needs_the_dashboard(server):
    code, body = call(server, "GET", "/api/today", vouched=False)
    assert code == 403 and b"from the dashboard" in body
    code, _ = call(server, "POST", "/api/act", {"op": "add", "args": {"part": "notes"}}, vouched=False)
    assert code == 403


def test_person_adds_notes_chooses_folder_and_reads(server, vault, ws):
    assert call(server, "POST", "/api/act", {"op": "add", "args": {"part": "notes"}})[0] == 200
    code, body = call(server, "POST", "/api/act", {"op": "folder", "args": {"path": str(vault)}})
    assert code == 200, body
    today = json.loads(call(server, "GET", "/api/today")[1])
    assert today["parts"][0]["status"] == "3 notes"
    notes = json.loads(call(server, "GET", "/api/notes")[1])
    assert len(notes["notes"]) == 3
    note = json.loads(call(server, "GET", "/api/note?id=Projects%2FHelvetia%20Logistik")[1])
    assert note["title"] == "Helvetia Logistik" and note["tickets"] == []
    found = json.loads(call(server, "GET", "/api/find?q=fixpreis")[1])
    assert found["notes"][0]["id"] == "Projects/Preismodell 2027"
    tickets = json.loads(call(server, "GET", "/api/tickets")[1])["tickets"]
    assert tickets[0]["id"] == "t_abc123"
    code, body = call(server, "POST", "/api/act", {"op": "rules", "args": {"read": "all"}})
    assert code == 200 and json.loads(body)["result"]["read"] == "all"


def test_orch_6912_a_notes_folder_in_the_workspace_is_said_before_it_is_chosen(server, ws):
    notes = ws / "Notizen Büro"
    notes.mkdir()

    def choose(**more):
        code, body = call(server, "POST", "/api/act", {"op": "folder", "args": {"path": str(notes), **more}})
        assert code == 200, body
        return json.loads(body)["result"]

    said = choose()
    assert said == {
        "inside": "ws / Notizen Büro",
        "text": "This folder lies in the workspace. Everybody here can read these notes under Files.",
    }
    assert json.loads(call(server, "GET", "/api/today")[1])["parts"] == []  # nothing chosen yet
    assert choose(anyway=True)["folder"] == str(notes.resolve())


def test_page_is_the_person_even_when_started_by_a_helper(server, vault, monkeypatch):
    as_helper(
        monkeypatch
    )  # the server process may inherit a helper's environment; the vouched click is the person
    assert call(server, "POST", "/api/act", {"op": "add", "args": {"part": "notes"}})[0] == 200


def test_refusals_are_plain_and_unknown_ops_fail(server, tmp_path):
    code, body = call(server, "POST", "/api/act", {"op": "folder", "args": {"path": str(tmp_path / "nope")}})
    assert code == 409 and "does not exist" in json.loads(body)["error"]
    assert call(server, "POST", "/api/act", {"op": "delete", "args": {}})[0] == 400
    assert (
        call(server, "POST", "/api/act", {"op": "add", "args": {"part": "notes"}}, site="cross-site")[0]
        == 403
    )
    assert call(server, "POST", "/api/act", {"op": "add", "args": {"part": "notes"}}, origin=False)[0] == 403
    assert call(server, "DELETE", "/api/act")[0] in (403, 405)


def test_notes_paging_takes_only_plain_numbers(server, vault):
    assert call(server, "POST", "/api/act", {"op": "add", "args": {"part": "notes"}})[0] == 200
    assert call(server, "POST", "/api/act", {"op": "folder", "args": {"path": str(vault)}})[0] == 200
    assert len(json.loads(call(server, "GET", "/api/notes?limit=1")[1])["notes"]) == 1
    for bad in ("%C2%B2", "%EF%BC%92", "-1", "x"):  # ² and a full-width 2 look like digits to str.isdigit
        code, body = call(server, "GET", f"/api/notes?limit={bad}&offset={bad}")
        assert code == 200 and len(json.loads(body)["notes"]) == 3, bad


def test_open_tickets_survive_hand_edited_files(server, ws):
    """Ticket files are plain JSON a person may fix by hand (R1.3): odd values never break Use in a ticket."""
    d = ws / ".orch" / "tickets"
    (d / "t_num00001.json").write_text(json.dumps({"title": 5, "updated_at": 17, "status": "open"}))
    (d / "t_lst00001.json").write_text(json.dumps({"id": ["x"], "key": None, "updated_at": None}))
    (d / "t_bad00001.json").write_text("{not json")
    (d / "t_arr00001.json").write_text("[1]")
    (d / "t_don00001.json").write_text(json.dumps({"status": "done", "title": "finished"}))
    code, body = call(server, "GET", "/api/tickets")
    assert code == 200, body
    rows = {r["id"]: r for r in json.loads(body)["tickets"]}
    assert set(rows) == {"t_abc123", "t_num00001", "t_lst00001"}
    assert rows["t_num00001"]["status_word"] == "Backlog"  # the word the board uses, not the one in the file
    assert rows["t_num00001"]["title"] == "5" and all(isinstance(r["updated"], str) for r in rows.values())


def test_server_edges(server, ws):
    assert call(server, "GET", "/nothing", vouched=False)[0] == 404
    assert call(server, "GET", "/api/nothing")[0] == 404
    assert json.loads(call(server, "GET", "/api/calendar")[1]) == {"on": False}
    rules = json.loads(call(server, "GET", "/api/rules")[1])
    assert rules["notes"] is None and rules["read"] and rules["write"]
    assert call(server, "POST", "/elsewhere", {"op": "add"})[0] in (403, 405)
    code, _ = call(server, "POST", "/api/act", {"op": "add", "args": {"part": "notes"}}, vouched=False)
    assert code == 403
    assert call(server, "POST", "/api/act", {"op": "add", "args": []})[0] == 400
    code, body = call(server, "POST", "/api/act", {"op": "add", "args": {"part": ""}})
    assert code == 409 and "Reload the page" in json.loads(body)["error"]
    code, body = call(server, "POST", "/api/act", {"op": "use", "args": {"ticket": "t_gone0001", "id": "x"}})
    assert code == 409 and "not there any more" in json.loads(body)["error"]
    for args in ({"part": "notes", "way": "w"}, {"part": "mail", "way": "w", "accounts": "all"}):
        code, body = call(server, "POST", "/api/act", {"op": "inbox_source", "args": args})
        assert code == 409 and "Reload the page" in json.loads(body)["error"]
    code, body = call(server, "POST", "/api/act", {"op": "meet_tickets", "args": {"id": "m", "steps": [0]}})
    assert code == 409 and "Reload the page" in json.loads(body)["error"]


# --- WhatsApp by chat export (ORCH-653): the page sends the file in parts ------------------------------------
WA_CHAT = (
    "[18.11.26, 10:21:40] Nina Muster: Wer holt morgen die Kinder ab?\n"
    "[18.11.26, 10:23:05] Tom Beispiel: Ich kann um 16 Uhr.\n"
) * 400  # made up; long enough for several parts


def act(port, op, args, **kw):
    code, body = call(port, "POST", "/api/act", {"op": op, "args": args}, **kw)
    data = json.loads(body) if body[:1] == b"{" else {"raw": body}
    return code, data.get("result", data)


def send_file(port, data: bytes, name: str, **finish):
    import base64

    code, r = act(port, "wa_start", {"size": len(data)})
    assert code == 200, r
    for n, i in enumerate(range(0, len(data), r["part"])):
        part = base64.b64encode(data[i : i + r["part"]]).decode()
        assert act(port, "wa_part", {"id": r["id"], "n": n, "data": part})[0] == 200
    return act(port, "wa_finish", {"id": r["id"], "name": name, **finish})


def test_a_chat_export_dropped_on_the_page_shows_updates_and_deletes(server, ws):
    assert act(server, "add", {"part": "messages"})[0] == 200
    data = WA_CHAT.encode()
    assert len(data) > 3 * 11400
    code, r = send_file(server, data, "WhatsApp Chat with Nina Muster.txt")
    assert code == 200 and r["name"] == "Nina Muster" and r["count"] == 800 and r["helpers"] is False
    assert "Brought in Nina Muster: 800 messages." == r["words"]
    page = json.loads(call(server, "GET", "/api/messages")[1])
    assert [c["id"] for c in page["whatsapp"]] == [r["id"]]
    one = json.loads(call(server, "GET", f"/api/messages/whatsapp?id={r['id']}")[1])
    assert one["total"] == 800 and one["start"] == 600 and len(one["messages"]) == 200
    earlier = json.loads(call(server, "GET", f"/api/messages/whatsapp?id={r['id']}&before=600")[1])
    assert earlier["start"] == 400 and len(earlier["messages"]) == 200
    # dropped again with one more message: the chat is updated, not doubled
    more = data + b"[19.11.26, 08:00:00] Tom Beispiel: Erledigt.\n"
    code, r2 = send_file(server, more, "WhatsApp Chat with Nina Muster.txt")
    assert code == 200 and r2["id"] == r["id"] and r2["added"] == 1 and r2["count"] == 801
    assert r2["words"] == "1 new message added to Nina Muster."
    # the switch and delete
    code, sw = act(server, "wa_helpers", {"id": r["id"], "on": True})
    assert code == 200 and sw["helpers"] is True and "nothing" in sw["uses"]  # Read chats is not "all" yet
    assert act(server, "wa_delete", {"id": r["id"]})[0] == 200
    assert json.loads(call(server, "GET", "/api/messages")[1])["whatsapp"] == []
    assert call(server, "GET", f"/api/messages/whatsapp?id={r['id']}")[0] == 409
    assert not list((ws / ".orch" / "addons" / "personal").rglob("wa_*"))


def test_the_page_asks_for_unclear_dates_and_keeps_the_file_until_answered(server):
    assert act(server, "add", {"part": "messages"})[0] == 200
    data = b"03/04/26, 10:00 - A Muster: a\n03/04/26, 10:05 - B Muster: b\n"
    import base64

    _, r = act(server, "wa_start", {"size": len(data)})
    act(server, "wa_part", {"id": r["id"], "n": 0, "data": base64.b64encode(data).decode()})
    code, ask = act(server, "wa_finish", {"id": r["id"], "name": "_chat.txt"})
    assert code == 200 and ask == {
        "ask": "dates",
        "sample": "03/04/26",
        "dmy": "3 April 2026",
        "mdy": "4 March 2026",
    }
    code, done = act(server, "wa_finish", {"id": r["id"], "name": "_chat.txt", "dates": "dmy"})
    assert code == 200 and done["first"] == "2026-04-03T10:00:00"
    assert act(server, "wa_finish", {"id": r["id"], "name": "_chat.txt", "dates": "dmy"})[0] == 409  # used up


def test_upload_limits_and_what_is_not_a_chat(server, ws):
    import base64

    from orch_personal import server as srv

    assert act(server, "add", {"part": "messages"})[0] == 200
    code, r = act(server, "wa_start", {"size": srv.UPLOAD_MAX + 1})
    assert code == 409 and "too large" in r["error"]
    assert act(server, "wa_start", {"size": 0})[0] == 409
    assert act(server, "wa_start", {"size": "12"})[0] == 409
    b64 = lambda b: base64.b64encode(b).decode()
    # more than was announced, a part out of order, a part that is not base64, a part too big for one request
    _, r = act(server, "wa_start", {"size": 4})
    assert act(server, "wa_part", {"id": r["id"], "n": 0, "data": b64(b"12345")})[0] == 409
    _, r = act(server, "wa_start", {"size": 4})
    assert act(server, "wa_part", {"id": r["id"], "n": 1, "data": b64(b"12")})[0] == 409
    _, r = act(server, "wa_start", {"size": 4})
    assert act(server, "wa_part", {"id": r["id"], "n": 0, "data": "<not base64>"})[0] == 409
    _, r = act(server, "wa_start", {"size": 40000})
    assert (
        call(
            server,
            "POST",
            "/api/act",
            {"op": "wa_part", "args": {"id": r["id"], "n": 0, "data": "A" * 20000}},
        )[0]
        == 400
    )
    # finished before every part arrived
    _, r = act(server, "wa_start", {"size": 4})
    act(server, "wa_part", {"id": r["id"], "n": 0, "data": b64(b"12")})
    code, e = act(server, "wa_finish", {"id": r["id"], "name": "x.txt"})
    assert code == 409 and "did not arrive whole" in e["error"]
    # a file that is no chat export: one sentence, nothing kept
    code, e = send_file(server, b"shopping list\nmilk\n", "notes.txt")
    assert code == 409 and "could not read this as a WhatsApp chat export" in e["error"]
    assert not list((ws / ".orch" / "addons" / "personal").rglob("wa_*"))
    assert srv._UPLOADS == {} or all(len(u["buf"]) <= 4 for u in srv._UPLOADS.values())
    # never more than a few files wait in memory
    for _ in range(10):
        act(server, "wa_start", {"size": 4})
    assert len(srv._UPLOADS) <= srv.UPLOADS_AT_ONCE


def test_a_helper_cannot_reach_whatsapp_through_the_page(server, ws):
    assert act(server, "add", {"part": "messages"})[0] == 200
    code, r = send_file(server, WA_CHAT.encode(), "_chat.txt")
    assert code == 200
    # without the dashboard's word that the person sent it, nothing is read and nothing changes
    assert call(server, "GET", f"/api/messages/whatsapp?id={r['id']}", vouched=False)[0] == 403
    for op, args in (
        ("wa_start", {"size": 4}),
        ("wa_helpers", {"id": r["id"], "on": True}),
        ("wa_delete", {"id": r["id"]}),
    ):
        assert call(server, "POST", "/api/act", {"op": op, "args": args}, vouched=False)[0] == 403
    from orch_personal import whatsapp

    assert whatsapp.chat(ws, r["id"])["helpers"] is False


def test_the_page_hands_some_days_of_a_chat_to_a_ticket(server, ws, fake_orch):
    act(server, "add", {"part": "messages"})
    data = (
        "[17.11.26, 09:00:00] Nina Muster: Früher\n[18.11.26, 10:21:40] Nina Muster: Wer holt morgen die Kinder ab?\n"
    ).encode()
    code, r = send_file(server, data, "_chat.txt")
    assert code == 200, r
    args = {"ticket": "t_abc123", "part": "messages", "id": r["id"], "since": "2026-11-18"}
    code, p = act(server, "use", {**args, "preview": True})
    assert code == 200 and p["count"] == 1 and p["first"] == "2026-11-18" and not fake_orch.exists()
    code, u = act(server, "use", args)
    assert code == 200 and u["count"] == 1 and "Früher" not in json.loads(fake_orch.read_text())["data"]
    assert act(server, "use", {**args, "since": 18})[0] == 409
    one = json.loads(call(server, "GET", f"/api/messages/whatsapp?id={r['id']}")[1])
    assert one["tickets"] == {"t_abc123": "DM1-12"}


def test_a_crash_answers_500_and_a_bad_rules_part_is_refused(server, ws, monkeypatch):
    from orch_personal import api

    assert act(server, "add", {"part": "notes"})[0] == 200
    code, d = act(server, "rules", {"part": "bogus", "read": "all"})
    assert code == 409 and "Reload the page" in d["error"]
    assert act(server, "rules", {"part": "notes", "read": "never"})[0] == 200
    monkeypatch.setattr(api, "today", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    code, body = call(server, "GET", "/api/today")
    assert code == 500 and "Try again" in json.loads(body)["error"]
    monkeypatch.setattr(api, "add_part", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    code, d = act(server, "add", {"part": "meetings"})
    assert code == 500 and "Try again" in d["error"]


@pytest.mark.parametrize("owner", ["Sev", ""])
def test_a_signed_in_person_who_is_not_the_owner_is_told_whose_personal_it_is(server, monkeypatch, owner):
    """ORCH-3948: the dashboard vouches only for the owner's ways in (X-Orch-Person); another signed-in person
    comes with the read vouch only and learns whose Personal it is, reading and writing nothing."""
    from orch_personal import server as srv_mod

    monkeypatch.setattr(srv_mod, "_owner_name", lambda root: owner)
    for method, path, body in (
        ("GET", "/api/today", None),
        ("POST", "/api/act", {"op": "add", "args": {"part": "notes"}}),
    ):
        code, data = call(server, method, path, body, vouched=False, reader=READ_KEY)
        got = json.loads(data)
        assert code == 403 and got["owner"] == owner
        assert got["error"].startswith(f"Only {owner or srv_mod.NOT_YOURS_NOBODY} can open Personal here.")
    # a wrong read key is no sign-in: the old plain answer
    code, data = call(server, "GET", "/api/today", vouched=False, reader=READ_KEY + "x")
    assert code == 403 and data.decode() == srv_mod.FROM_DASHBOARD
    # the owner (the act vouch) still reads
    assert call(server, "GET", "/api/today", reader=READ_KEY)[0] == 200


def test_this_mac_clicks_reach_the_server_and_the_page_reads_it(server):
    """ORCH-4453: the This Mac switches and the code field are page ops; off, the page still lists the switches."""
    code, raw = call(server, "GET", "/api/mac")
    body = json.loads(raw)
    assert code == 200 and body["on"] is False and len(body["features"]) == 11
    code, raw = call(
        server, "POST", "/api/act", {"op": "mac_feature", "args": {"feature": "clipboard", "on": False}}
    )
    body = json.loads(raw)
    assert code == 409 and "Turn This Mac on first" in body["error"]
    code, raw = call(server, "POST", "/api/act", {"op": "mac_code_b", "args": {"code": "12"}})
    body = json.loads(raw)
    assert code == 409 and "six digits" in body["error"]
