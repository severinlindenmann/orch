"""ORCH-6867: whatever the dashboard shows, a publish link in it is whole. The person's question card showed
"Overview: https://…/f/f_…#k=…" and the page it opened said "This link is incomplete"."""

import json
import sys
import urllib.request

import pytest
from orch import net, tickets

from orch_dashboard import data
from orch_dashboard import server as srv
from orch_dashboard.data import load_review, load_state, read_ticket

PUB = "https://pub.example"
KEY = "Kk0123456789abcdefghijklmnopqrstuvwxyzABCDE"
TOKEN = "apv_" + "Zq3" * 7 + "x"
CUT, WHOLE = f"{PUB}/f/f_mine0001#k=…", f"{PUB}/f/f_mine0001#k={KEY}"
APP_CUT, APP = f"{PUB}/a/board/?token=…", f"{PUB}/a/board/?token={TOKEN}"
TEXT = f"Overview: {CUT} and [the board]({APP_CUT})"
FULL = f"Overview: {WHOLE} and [the board]({APP})"
TID = "t_7k3f9q"


def _texts(o):
    """Every text in `o`, with where it stands."""
    if isinstance(o, dict):
        for k, v in o.items():
            yield from ((f"{k}.{p}", s) for p, s in _texts(v))
    elif isinstance(o, list):
        for n, v in enumerate(o):
            yield from ((f"{n}.{p}", s) for p, s in _texts(v))
    elif isinstance(o, str):
        yield "", o


def _all_whole(o):
    cut = [p for p, s in _texts(o) if CUT in s or APP_CUT in s]
    assert not cut, f"cut links at {cut[:12]}"
    return sum(FULL in s for _, s in _texts(o))


@pytest.fixture
def shared(ws):
    """The example ticket with a cut link in every text a helper or a person writes."""
    d = net.secrets_dir(ws)
    net.write_json(d / "publish.json", {"url": PUB, "workspace": "ws_x", "token": "pt_x"}, True)
    net.write_json(d / "files" / "keys.json", {"f_mine0001": KEY}, True)
    net.write_json(d / "apps" / "view-tokens.json", {"board": TOKEN}, True)
    p = ws / ".orch" / "tickets" / f"{TID}.json"
    t = json.loads(p.read_text())
    t.update(title=TEXT, note=TEXT, summary=TEXT, done_when=TEXT, description=TEXT)
    t["outcome"] = {"changed": TEXT, "why": TEXT, "at": "2026-12-31T09:00:00Z", "by": "agent:x"}
    for c in t["checklist"]:
        c["text"] = TEXT
        for e in c.get("evidence") or []:
            e["ref"] = TEXT
    for q in t["questions"]:
        q.update(text=TEXT, because=TEXT, if_wait=TEXT, facts=[TEXT, TEXT])
    t["history"] += [
        {"at": "2026-12-31T09:00:00Z", "by": "agent:x", "event": "note", "text": TEXT},
        {"at": "2026-12-31T09:01:00Z", "by": "agent:x", "chat_message": True, "id": "m_0123456789abcdef", "text": TEXT},
    ]  # fmt: skip
    p.write_text(json.dumps(t))
    return ws


def test_a_question_card_shows_the_whole_link_inside_a_sentence(shared, tmp_path):
    card = {"id": f"core:q:{TID}:q1", "ticket": TID, "key": "q1", "card": {"facts": [TEXT], "why": TEXT}}
    orch = tmp_path / "orch"  # answers `orch review list [--answered] --json`
    orch.write_text(
        f"#!{sys.executable}\nimport json, sys\n"
        f"print(json.dumps([{card!r}])) if 'list' in sys.argv else sys.exit(2)\n"
    )
    orch.chmod(0o755)
    got = load_review(shared, str(orch))
    assert got["cards"][0]["card"] == {"facts": [FULL], "why": FULL}
    assert got["answered"][0]["card"]["facts"] == [FULL]


def test_every_text_of_the_live_page_and_the_ticket_page_is_whole(shared):
    assert _all_whole(load_state(shared, with_settings=True)) >= 8
    assert _all_whole(read_ticket(shared, None, TID)) >= 8
    snapshot = str(load_state(shared))  # a copy to give away never carries a key
    assert KEY not in snapshot and TOKEN not in snapshot


@pytest.mark.parametrize("path", ["/api/state", f"/api/ticket/{TID}", "/api/tickets"])
def test_every_answer_about_tickets_is_whole(shared, server, path):
    for packed in ("identity", "gzip"):
        req = urllib.request.Request(server + path, headers={"Accept-Encoding": packed})
        with urllib.request.urlopen(req) as r:
            body = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                import gzip

                body = gzip.decompress(body)
        assert _all_whole(json.loads(body)) >= 1


def test_any_answer_goes_through_the_one_door(shared, server, monkeypatch):
    """A page made tomorrow is covered too: the door is where answers are sent, not where they are made."""
    monkeypatch.setattr(srv, "load_links", lambda *_a: {"links": [{"new_field": TEXT}]})
    with urllib.request.urlopen(server + "/api/links") as r:
        assert json.loads(r.read()) == {"links": [{"new_field": FULL}]}


def test_an_add_on_page_and_a_problem_report_keep_links_cut(shared):
    body = json.dumps({"t": TEXT}).encode()
    h = srv.Handler.__new__(srv.Handler)
    h.root, h._frame, h.path = shared, None, "/api/links"
    assert json.loads(h._whole(body)) == {"t": FULL}
    h._frame = "relay"
    assert h._whole(body) == body
    h._frame, h.path = None, "/api/diag/report"
    assert h._whole(body) == body


def test_what_a_page_sends_back_to_save_stays_cut(shared):
    """The settings and a button's own words (`args`) go into files of the workspace as they were shown."""
    button = {"title": TEXT, "action": {"op": "addon.prompt", "args": {"verb": "edit", "value": TEXT}}}
    got = data.whole_links(shared, {"items": [button], "settings": {"ask_when": [TEXT]}})
    assert got["items"][0] == {**button, "title": FULL}
    assert got["settings"] == {"ask_when": [TEXT]}


def test_an_answer_without_a_cut_link_is_not_touched(shared):
    body = b'{"a":  "https://pub.example/f/f_mine0001 is there", "b": 1}'
    assert data.whole_answer(shared, body) is body
    assert data.whole_answer(shared, b"not json #k=...") == b"not json #k=..."


def test_a_link_another_workspace_shared_is_whole_too(shared):
    theirs = "https://share.example/f/f_theirs01#k=" + "T" * 43
    t = tickets.load(shared, TID)
    t["summary"] = f"From Finance: {theirs}"
    tickets.write(shared, t)
    assert "T" * 43 not in tickets.ticket_path(shared, TID).read_text()
    assert read_ticket(shared, None, TID)["summary"] == f"From Finance: {theirs}"
