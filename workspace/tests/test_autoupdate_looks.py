"""ORCH-5608: what the automatic update and an update request do with a look that failed, came back half or
could not tell (the five proofs of post-merge review pm53, turned around). GitHub is faked at urlopen, so the
real updateinfo, ghlook and autoupdate run together."""

from __future__ import annotations

import io
import json
import time
import unittest.mock as um
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from orch import addons, autoupdate, grants, msgtrust, relay, tickets, updateinfo, updaterequest
from orch.errors import Refused

ME, MGMT = "ws_orchdev001", "ws_mgmtwks001"
MID = "m_" + "a" * 16
OLD, NEW, NEWER = "a" * 40, "b" * 40, "c" * 40
API = "https://api.github.com/repos/severinlindenmann/orch"
REAL_FETCH = updateinfo._fetch_messages
REAL_INFO = updateinfo.info
NOW = time.time()


@pytest.fixture
def gh(proj, monkeypatch):
    monkeypatch.setattr(addons, "repo", lambda: "https://github.com/severinlindenmann/orch")
    monkeypatch.setattr(addons, "ref", lambda: "main")
    monkeypatch.setattr(addons, "pinned", lambda: None)
    addons.home().mkdir(parents=True, exist_ok=True)
    (addons.home() / "installed.json").write_text(json.dumps({"sha": OLD, "release": 15}))
    calls: list[str] = []
    state = {"head": NEW, "refuse": None, "history_down": False}

    def urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else req
        calls.append(url)
        if state["refuse"]:
            code, headers = state["refuse"]
            raise HTTPError(url, code, "limit", headers, io.BytesIO(b"{}"))
        if url == f"{API}/commits/main":
            return io.BytesIO(state["head"].encode())
        if state["history_down"]:
            raise HTTPError(url, 502, "bad gateway", {}, io.BytesIO(b"{}"))
        if url.startswith(f"{API}/commits?sha="):
            return io.BytesIO(
                json.dumps(
                    [{"commit": {"message": "Merge pull request #9 from u/release/part16\n\nR"}}]
                ).encode()
            )
        if url.startswith(f"{API}/compare/"):
            return io.BytesIO(
                json.dumps(
                    {"commits": [{"commit": {"message": "Merge pull request #5 from u/x\n\nA fix"}}]}
                ).encode()
            )
        if "/contents/" in url:
            import base64

            return io.BytesIO(json.dumps({"content": base64.b64encode(b"[]").decode()}).encode())
        raise AssertionError(url)

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(updateinfo, "_fetch_messages", REAL_FETCH)
    monkeypatch.setattr(updateinfo, "info", REAL_INFO)
    return calls, state


@pytest.fixture
def ws(proj, monkeypatch):
    d = proj / ".agents" / "skills" / "orch-relay"
    d.mkdir(parents=True, exist_ok=True)
    (d / "workspaces.json").write_text(
        json.dumps({"self": ME, "workspaces": [{"id": MGMT, "name": "Management"}]})
    )
    (proj / ".orch" / "run" / "tickets").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(autoupdate, "_update_under_way", lambda: False)
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)  # the test itself may run inside an agent tool
    sent = []
    monkeypatch.setattr(
        relay, "send_text", lambda root, to, text, **kw: sent.append((to, text, kw.get("reply_to"))) or {}
    )
    p = proj / ".orch" / "inbox" / f"{MID}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"id": MID, "from": MGMT, "type": "text", "body": {"text": "please update"}}))
    return SimpleNamespace(root=proj, sent=sent)


class Starter:
    calls = 0

    def __call__(self):
        self.calls += 1
        return 999_999


def at(seconds: float):
    """The clock `seconds` from now, for every module."""
    t = time.time() + seconds
    return um.patch.object(time, "time", lambda: t)


def allow(ws):
    with msgtrust.as_person():
        grants.give(ws.root, MGMT, "update_orch", by="human:Severin")
    assert updaterequest.request(ws.root, MID, by="agent:claude")["state"] == "allowed"


LIMIT = (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(time.time()) + 1800)})


def test_half_an_answer_is_asked_again_within_the_hour(gh):
    """(d) Only the newest commit was read (the release number and the changes failed): shown, but asked
    again after an hour, not kept for a day."""
    calls, state = gh
    state["history_down"] = True
    first = updateinfo.info()
    assert first["update_available"] is True and first["incomplete"] is True
    assert first["newest"]["release"] is None and first["changes"] == []
    state["history_down"] = False  # GitHub answers again
    n = len(calls)
    with at(updateinfo.RETRY_FAILED - 60):
        assert updateinfo.info() == first and len(calls) == n  # not every few minutes either
    with at(updateinfo.RETRY_FAILED + 60):
        later = updateinfo.info()
    assert later["newest"]["release"] == 16 and later["newest"]["label"] == "orch 16"
    assert later["changes"] == ["A fix"] and "incomplete" not in later
    n = len(calls)
    with at(23 * 3600):
        assert updateinfo.info()["newest"]["release"] == 16 and len(calls) == n  # a whole answer: once a day


@pytest.mark.parametrize("refuse", [LIMIT, (502, {})], ids=["github-limit", "no-answer"])
def test_a_failed_look_keeps_the_update_request_open(gh, ws, refuse):
    """(a) Installed = the newest known yesterday. A newer release is out, the look fails, another workspace
    asks for an update: the old answer tells nobody 'Already up to date'; the request is tried again."""
    calls, state = gh
    (addons.home() / "installed.json").write_text(json.dumps({"sha": NEW, "release": 16}))
    good = updateinfo.info()
    assert good["update_available"] is False and good["newest"]["sha"] == NEW
    state["head"] = NEWER  # a newer release is out now
    state["refuse"] = refuse
    allow(ws)
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "unknown"
    assert start.calls == 0 and ws.sent == []
    assert updaterequest.listing()[0]["state"] == "allowed"
    assert updateinfo.info() == good  # the pages still show the last good answer
    assert autoupdate.tick(ws.root, start, now=NOW + 60) == "later"
    state["refuse"] = None  # GitHub answers again
    with at(2000):  # past GitHub's own wait
        assert autoupdate.tick(ws.root, start, now=NOW + autoupdate.RETRY_BUSY + 1) == "started"
    assert start.calls == 1 and ws.sent == []
    st = json.loads((addons.home() / "auto-update-state.json").read_text())
    assert st["attempt"]["to_sha"] == NEWER and st["attempt"]["requests"] == [MID]


def test_an_unknown_installed_commit_is_not_told_as_up_to_date(gh, ws):
    """(b) Nothing recorded about the installed commit (update_available None = unknown): the allowed request
    is carried out, never answered 'Already up to date'."""
    (addons.home() / "installed.json").write_text(json.dumps({"release": 15}))
    assert updateinfo.info()["update_available"] is None
    allow(ws)
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "started"
    assert start.calls == 1 and ws.sent == []
    assert updaterequest.listing()[0]["state"] == "allowed"  # answered when the update ended


def test_an_unknown_installed_commit_alone_starts_no_automatic_update(gh, ws):
    (addons.home() / "installed.json").write_text(json.dumps({"release": 15}))
    autoupdate.set_enabled(True, "human:Severin")
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "unknown" and start.calls == 0
    st = json.loads((addons.home() / "auto-update-state.json").read_text())
    assert st["next"] - NOW == autoupdate.CHECK_EVERY  # GitHub answered: the daily look


def test_own_words_on_the_update_card_are_refused_not_read_as_not_now(gh, ws):
    """(c) The card takes its three answers only: a typed yes is refused with the answers to pick, and the
    sender never hears 'said not now' for it."""
    tid = tickets.create(ws.root, "Management asks for an orch update", "agent:claude")["id"]
    updaterequest.request(ws.root, MID, ticket=tid, by="agent:claude")
    [q] = tickets.load(ws.root, tid)["questions"]
    with pytest.raises(Refused, match="Update now / Always for Management / Not now"):
        tickets.answer(ws.root, tid, q["id"], "yes, update", "human:Severin", "cli")
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "off"
    assert ws.sent == [] and updaterequest.listing()[0]["state"] == "asking"
    tickets.answer(ws.root, tid, q["id"], "update now", "human:Severin", "cli")  # any case of an option
    assert autoupdate.tick(ws.root, start, now=NOW) == "started" and start.calls == 1


def test_own_words_kept_on_an_old_update_card_are_not_a_no(ws, monkeypatch):
    """An answer in the person's own words kept before the card refused them decides nothing."""
    from orch import history, people

    item = {"ticket": "t_x", "qid": "q1"}
    q = {"id": "q1", "kind": updaterequest.QKIND, "answered_by": "human:Severin", "via": "cli"}
    monkeypatch.setattr(tickets, "load", lambda root, tid: {"id": tid, "questions": [q]})
    monkeypatch.setattr(history, "shown_ticket", lambda root, raw: raw)
    monkeypatch.setattr(history, "answer_proven", lambda root, raw, rq: True)
    monkeypatch.setattr(people, "answer_still_ok", lambda *a, **kw: True)
    q["answer"] = "yes, update"
    assert updaterequest._answer(ws.root, item) is None
    q["answer"] = "Not now"
    assert updaterequest._answer(ws.root, item) == ("no", "human:Severin")
    q["answer"] = "Update now"
    assert updaterequest._answer(ws.root, item) == ("once", "human:Severin")


def test_a_look_that_got_no_answer_is_tried_again_within_the_hour(gh, ws):
    """(e) Automatic updates on, a release install, the computer is offline at the daily look: the next look
    is an hour later, not a day."""
    calls, state = gh
    state["refuse"] = (502, {})
    autoupdate.set_enabled(True, "human:Severin")
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "unknown"
    st = json.loads((addons.home() / "auto-update-state.json").read_text())
    assert st["next"] - NOW == autoupdate.RETRY_NO_ANSWER == 3600
    state["refuse"] = None
    assert autoupdate.tick(ws.root, start, now=NOW + 3000) == "later"
    assert autoupdate.tick(ws.root, start, now=NOW + 3601) == "started" and start.calls == 1
