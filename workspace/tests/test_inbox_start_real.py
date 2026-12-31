"""ORCH-6224 with a real start of the scripted helper (R3.4): `orch chat sort` starts it for a clean item, not
for one the Gatekeeper does not find clean, and for one the space is not sure about only the space's lead."""

from __future__ import annotations

import json
import os

import pytest
import test_run_wrap

from orch import (
    brake,
    config,
    inbox_drop,
    inbox_sorted,
    inbox_space,
    inbox_suggest,
    runs,
    runs_live,
    spacelead,
    spaces,
    tickets,
    webhookcheck,
)

gen = test_run_wrap.gen  # the generic fake agent as the folder's agent (a fixture)
ME = "human:tester"


@pytest.mark.skipif(os.name == "nt", reason="detached wrapper tests use shell stubs")
def test_a_clean_item_starts_the_scripted_helper_and_an_unsure_one_does_not(proj, run, gen, monkeypatch):
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)  # one step at a time, no tmux
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "busy_words", lambda *a, **k: None)  # a busy test computer holds nothing
    monkeypatch.setattr(runs_live, "AUTO_PACE_SECONDS", 0)
    keeper, say = [], {"do": "new", "title": "Reprint the flyer"}
    monkeypatch.setattr(inbox_suggest, "ask", lambda root, text: (json.dumps(say), 0.0))
    monkeypatch.setattr(webhookcheck, "judge", lambda root, template, shown: (list(keeper), 0.0))
    log = gen("")
    sid = spaces.create(proj, "Marketing", ME)["id"]
    inbox_space.set_gatekeeper(proj, True, by=ME)
    inbox_space.set_level(proj, sid, "start", by=ME)
    config.set_dispatcher(proj, True, ME)

    def came(text):
        got = inbox_drop.drop(proj, text=text, source="mail", frm="anna@example.com")
        mid = got["items"][0]["id"]
        inbox_space.assign(proj, [mid], sid, by=ME)
        code, out, err = run("chat", "sort", "--spaces")
        assert code == 0, err
        return next(e for e in inbox_sorted.items(proj) if e["id"] == mid)

    def ran():
        return [ln.split()[1] for ln in test_run_wrap._lines(log, "env")]

    # the Gatekeeper is not sure (its check failed): nothing starts, not even the lead
    keeper.append("check_failed")
    assert came("hello there")["keeper"]["verdict"] == "blocked"
    assert ran() == [] and tickets.list_all(proj) == [] and spacelead.lead_id(proj, sid) is None

    # clean, but everything is paused: the ticket waits, and starts by itself once that is over
    keeper.clear()
    brake.pause(proj, ME)
    row = came("Please reprint the spring flyer")
    tid = row["ticket"]["id"]
    assert row["space"]["start"] == "waits" and runs.read(proj, tid) is None and ran() == []
    brake.resume(proj, ME)
    assert run("chat", "sort", "--spaces")[0] == 0
    test_run_wrap._wait(proj, tid)
    assert ran() == [tid]
    assert "> Please reprint the spring flyer" in log.read_text(encoding="utf-8")

    # clean, but the space cannot tell where it belongs: its lead gets it, no ticket's helper
    say.clear()
    say["do"] = "unsure"
    row = came("What about the other one?")
    lead = spacelead.lead_id(proj, sid)
    test_run_wrap._wait(proj, lead)
    assert ran() == [tid, lead] and row["ticket"] is None and row["space"]["lead"] == "has"
    assert len(tickets.list_all(proj)) == 1

    # its run ended: the next one starts it again
    row = came("And this one?")
    test_run_wrap._wait(proj, lead)
    assert row["space"]["lead"] == "has", row["space"]
    assert ran() == [tid, lead, lead]
