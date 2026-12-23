"""ORCH-5108: a ticket file cut in half is in no list, so the live page's state names it and GET /api/ticket/<ref>
says why there is no ticket; a shared copy names no file."""

from __future__ import annotations

import json
import urllib.request

from orch import (
    addons,  # noqa: F401 - imported first, so the isolation fixture fakes its real home
    tickets,
)

from orch_dashboard import data

TID = "t_cut00001"
OLD = "t_broken0001.json"  # the workspace of the fixture holds this broken file already


def _cut(ws):
    whole = json.dumps(
        {"schema": "orch.ticket/1", "id": TID, "key": "MB-2", "title": "Cut", "status": "open"}
    )
    (ws / ".orch" / "tickets" / f"{TID}.json").write_text(whole[:-20], encoding="utf-8")


def test_the_live_state_names_the_broken_file_and_a_shared_copy_does_not(ws, act_orch):
    (ws / ".orch" / "tickets" / OLD).unlink()
    assert data.load_state(ws, orch_bin=str(act_orch), with_settings=True)["broken_files"] == []
    _cut(ws)
    want = [{"file": f"{TID}.json", "text": tickets.broken_file(f"{TID}.json")}]
    assert data.load_state(ws, orch_bin=str(act_orch), with_settings=True)["broken_files"] == want
    assert data.load_state(ws, orch_bin=str(act_orch), with_addons=False)["broken_files"] == []


def test_the_ticket_page_answer_says_the_file_is_broken(ws, server):
    def get(ref):
        with urllib.request.urlopen(f"{server}/api/ticket/{ref}", timeout=10) as r:
            return json.loads(r.read())

    maybe = get("MB-2")  # no file names this key: it may be in the broken one, or never have been a ticket
    assert maybe["ticket"] is None and maybe["broken"]["sure"] is False and OLD in maybe["broken"]["text"]
    assert get("t_nothere1") == {"ticket": None}
    _cut(ws)
    for ref in ("MB-2", TID):
        got = get(ref)
        assert got["ticket"] is None and got["broken"]["sure"] is True
        assert tickets.broken_file(f"{TID}.json") in got["broken"]["text"]
