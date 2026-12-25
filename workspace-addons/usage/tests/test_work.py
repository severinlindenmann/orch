"""The Work part's server side (ORCH-4795): read only when asked, only for a signed-in person, never twice at once."""

import json
import threading
import urllib.error
import urllib.request
from importlib import resources

import pytest

from orch_usage import server, work

PERSON, READER = "person-word-" + "p" * 20, "reader-word-" + "r" * 20
WEEK = {
    "schema": "orch.insights.week/1",
    "done": [{"id": "t_1", "key": "ORCH-1", "title": "A"}],
    "done_before": 1,
}


@pytest.fixture
def served(ws, monkeypatch):
    from orch import pagesession

    monkeypatch.setattr(pagesession, "vouch_key", lambda root, create=False: PERSON)
    monkeypatch.setattr(pagesession, "read_vouch_key", lambda root: READER)
    asked = []

    def read(root, argv):
        asked.append(argv)
        return WEEK if argv == work.WEEK else None

    model = {"accounts": [], "switcher": False, "warnings": []}
    srv = server.make_server(ws, 0, gather=lambda root: model, nonce="", read=read)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], asked
    srv.shutdown()
    srv.server_close()


def get(port, path, **headers):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", headers={k.replace("_", "-"): v for k, v in headers.items()}
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_accounts_never_reads_the_work_numbers(served):
    port, asked = served
    for path in ("/", "/web/work.js", "/api/page"):
        assert get(port, path, X_Orch_Reader=READER)[0] == 200
    assert asked == [], "Accounts stays quick: nothing of Work is read before it is opened (ORCH-4438)"
    assert get(port, "/api/work/week", X_Orch_Person=PERSON)[0] == 200
    assert asked == [work.WEEK], "one card asks for its own answer only"


def test_only_a_signed_in_person_or_reader_sees_the_numbers(served):
    port, asked = served
    for headers in ({}, {"X_Orch_Person": "guess"}, {"X_Orch_Person": READER}, {"Host": "evil.test"}):
        assert get(port, "/api/work/people", **headers)[0] == 403
    assert get(port, "/api/work/week", X_Orch_Person=PERSON, Sec_Fetch_Site="cross-site")[0] == 403
    assert asked == [], "nothing is read for a request that is refused"
    assert get(port, "/api/work/other", X_Orch_Reader=READER)[0] == 404
    code, body = get(port, "/api/work/week", X_Orch_Reader=READER)
    assert code == 200 and json.loads(body)["done_rows"] == [{"id": "t_1", "key": "ORCH-1", "title": "A"}]


def test_a_failed_read_is_said_never_zeros(served):
    port, _ = served
    for card in ("people", "used"):
        code, body = get(port, f"/api/work/{card}", X_Orch_Person=PERSON)
        assert code == 200 and set(json.loads(body)) == {"error"}


def test_kept_answers_share_one_read_and_an_old_one_shows_while_it_is_renewed(ws, monkeypatch):
    answered, calls = threading.Event(), []

    def read(root, argv):
        calls.append(argv)
        answered.wait(5)
        return {"n": len(calls)}

    kept = work.Kept(ws, work.TOKENS, read)
    assert kept.get(wait=0.01) is work.BUSY and kept.get(wait=0.01) is work.BUSY
    assert len(calls) == 1, "asks that arrive together share one read"
    answered.set()
    assert kept.get(wait=5) == {"n": 1} and kept.get() == {"n": 1} and len(calls) == 1
    answered.clear()
    monkeypatch.setattr(work, "FRESH", 0)
    assert kept.get(wait=0.01) == {"n": 1}, "the last answer shows at once while a new one is read"
    answered.set()


def test_a_failed_read_is_not_kept(ws):
    answers = [None, {"ok": 1}]
    kept = work.Kept(ws, work.COUNTS, lambda root, argv: answers.pop(0))
    assert kept.get(wait=5) is None and kept.get(wait=5) == {"ok": 1}


def test_run_uses_orch_itself_and_survives_a_bad_answer(ws, monkeypatch):
    seen = {}

    def fake(command, **kw):
        seen.update(command=command, **kw)
        return type("R", (), {"returncode": 0, "stdout": b"not json"})()

    monkeypatch.setattr(work.subprocess, "run", fake)
    assert work.run(ws, work.WEEK) is None
    assert seen["command"][1:] == ["-I", "-P", "-m", "orch", *work.WEEK] and seen["cwd"] == ws


def test_the_page_has_two_tabs_and_writes_text_only():
    web = resources.files("orch_usage").joinpath("web")
    html, js = (web.joinpath(n).read_text(encoding="utf-8") for n in ("index.html", "work.js"))
    assert html.index('data-tab="accounts"') < html.index('data-tab="work"')
    assert 'id="t-accounts" data-tab="accounts" aria-controls="p-accounts" aria-selected="true"' in html
    for word in ("innerHTML", "insertAdjacentHTML", "MCP", "method:"):
        assert word not in js
