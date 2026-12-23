"""ORCH-2556: a pause (`orch pause`, R8.6) stays until someone runs `orch resume`: an update and a restart of
the add-ons leave it as it was, and a lifted pause always says who lifted it."""

import json
import time

from test_addons import uv_calls  # noqa: F401  (fixture)
from test_addons_upgrade import github  # noqa: F401  (fixture)
from test_services import svc  # noqa: F401  (fixture)
from test_update_text import _snap, source  # noqa: F401  (fixture)

from orch import brake, tickets


def _pause(proj):
    rec = brake.pause(proj, "human:t", "too many helpers")
    assert brake.paused(proj) == rec
    return rec


def test_an_update_leaves_the_pause(proj, run, source):  # noqa: F811
    rec = _pause(proj)
    assert run("update")[0] == 0  # the install step
    _snap(proj)
    code, out, err = run("update", "--project-only", "--update-nonce", "n1")  # the project step of an update
    assert code == 0 and out.startswith("Updating orch"), out + err
    assert brake.paused(proj) == rec
    assert run("update", "--project-only")[0] == 0  # a plain refresh
    assert brake.paused(proj) == rec
    assert brake.resumed(proj) is None
    assert "Automation is paused" in run("status")[1]


def test_a_restart_leaves_the_pause(svc, proj, run):  # noqa: F811
    assert run("start")[0] == 0
    rec = _pause(proj)
    for argv in (("restart",), ("stop",), ("start",)):
        code, out, err = run(*argv)
        assert code == 0, out + err
        assert brake.paused(proj) == rec, argv
    assert "Automation is paused" in run("status")[1]


def test_resume_says_who_turned_it_back_on(proj, run):
    rec = _pause(proj)
    code, out, err = run("resume", "--by", "human:anna")
    assert code == 0, err
    note = json.loads((proj / ".orch" / "run" / "resumed.json").read_text(encoding="utf-8"))
    assert note["by"] == "human:anna" and note["paused_by"] == "human:t" and note["paused_at"] == rec["at"]
    out = run("status")[1]
    assert "Automation was turned back on by human:anna" in out and "(human:t had stopped it)" in out
    assert "orch pause" in out
    # a resume with nothing paused changes nothing; paused again: only the pause line; a day later: no line
    run("resume", "--by", "human:bob")
    assert brake.resumed(proj)["by"] == "human:anna"
    assert brake.resumed(proj, now=time.time() + brake.WINDOW + 1) is None
    run("pause")
    out = run("status")[1]
    assert "Automation is paused" in out and "turned back on" not in out


def test_a_helper_that_resumes_is_named_as_itself(proj, run, monkeypatch):
    brake.pause(proj, "agent:codex", "too many helpers")  # a person's pause it cannot lift (ORCH-5171)
    monkeypatch.setattr(tickets, "_helper_tool", lambda: "claude")
    assert run("resume", "--by", "human:anna")[0] == 0
    assert brake.resumed(proj)["by"] == "agent:claude"


def test_a_trace_edited_by_hand_prints_only_a_plain_actor(proj, run):
    _pause(proj)
    brake.resume(proj, "human:anna")
    p = proj / ".orch" / "run" / "resumed.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    p.write_text(json.dumps({**d, "by": "x\x1b[2J", "paused_by": 7}), encoding="utf-8")
    assert "turned back on by unknown on" in run("status")[1]
    p.write_text("{not json", encoding="utf-8")
    assert "turned back on" not in run("status")[1]
