"""ORCH-5050: what the Health check card says while a check runs, after one that stopped early and after one that
finished. The real health.js runs in node with a small stand-in for the page."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / "src/orch_skills/web/health.js"
RUNNER = """
const fs = require('fs'), vm = require('vm');
const h = (tag, props, ...kids) => ({tag, own: '', kids: kids.flat().filter(Boolean), ...props,
  get words() { return [this.text || '', ...this.kids.map(k => k.words)].filter(Boolean).join(' | '); },
  addEventListener() {}, replaceChildren(...k) { this.kids = k; }});
const view = JSON.parse(process.argv[2]);
const ctx = vm.createContext({window: {}, document: {}, setTimeout: () => 0, clearTimeout: () => {},
  fetch: async () => ({ok: true, json: async () => view})});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const card = ctx.window.SkillsHealth({ask: null, say: null, h, P: '', embedded: process.argv[3] === 'yes', onUsage() {}});
card.load().then(() => {
  const all = e => [e, ...e.kids.flatMap(all)], parts = all(card.node), button = parts.find(e => e.tag === 'button');
  console.log(JSON.stringify({text: card.node.words, button: button.text, off: button.disabled,
    links: parts.filter(e => e.tag === 'a').map(e => [e.text, e.href])}));
});
"""
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node missing")


def card(running=False, answered=None, weekly="off", embedded=True, last=True, proposals=()):
    view = {
        "available": True, "running": running, "weekly": weekly, "proposals": list(proposals), "usage": False,
        "last": {"ticket": "t_chk123", "at": "2026-12-23T00:24:00Z", "runs": 1, "tickets": 1,
                 "answered": answered, "found": 0 if answered else None} if last else None,
    }  # fmt: skip
    out = subprocess.run(
        ["node", "-e", RUNNER, str(JS), json.dumps(view), "yes" if embedded else "no"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=30,
    )
    return json.loads(out.stdout)


def test_while_a_check_runs_the_card_says_so_and_names_no_result():
    got = card(running=True)
    assert "A health check is running." in got["text"] and "Last run" not in got["text"]
    assert "Nothing to propose" not in got["text"]
    assert got["button"] == "Checking…" and got["off"] is True
    assert ["See the ticket", "/#ticket/t_chk123"] in got["links"]


def test_a_check_that_stopped_early_says_so_and_offers_to_run_it_again():
    got = card(answered=False)
    assert "stopped before it was finished" in got["text"]
    assert "Nothing to propose" not in got["text"]
    assert got["button"] == "Run it again" and got["off"] is False
    assert ["See the ticket", "/#ticket/t_chk123"] in got["links"]


def test_a_finished_check_names_its_result():
    got = card(answered=True)
    assert "Last run" in got["text"] and "Nothing to propose right now." in got["text"]
    assert got["button"] == "Run a health check" and got["links"] == []


def test_a_check_with_no_known_end_claims_nothing():
    got = card()
    assert "Last run" in got["text"] and "stopped" not in got["text"]
    assert "Nothing to propose" not in got["text"]


def test_before_the_first_check_there_is_only_the_offer():
    got = card(last=False)
    assert "Last run" not in got["text"] and "propose right now" not in got["text"]
    assert got["button"] == "Run a health check"


def test_the_greyed_weekly_switch_leads_to_the_add_ons_page():
    assert ["See add-ons", "/#addons"] in card(weekly="unavailable", last=False)["links"]
    # no dashboard around it: nowhere to go
    assert card(weekly="unavailable", embedded=False, last=False)["links"] == []


def _fix(state, status="proposed", **tests):
    return {"id": "pr_demo0001", "kind": "skill.fix", "title": "Dates in one form", "plain": "Adds: write dates as 28 December 2026.\nMore words.",
            "likely": False, "status": status, "target": {"kind": "skill", "name": "report", "source": "workspace"},
            "tests": {"state": state, "cases_passed": 0, "cases": 1, **tests}}  # fmt: skip


def test_a_fix_that_did_not_pass_says_what_it_adds_and_why():
    """ORCH-6599: the row said only 'Did not pass'."""
    text = card(proposals=[_fix("failed", why="The skill would fit this ticket less.")])["text"]
    assert "Adds: write dates as 28 December 2026." in text and "More words" not in text
    assert "The test failed: the skill would fit this ticket less." in text
    text = card(proposals=[_fix("failed", why="SKILL.md needs a header.")])["text"]
    assert "The test failed: SKILL.md needs a header." in text
    text = card(proposals=[_fix("error", why="No past ticket to test against.")])["text"]
    assert "The test could not run: no past ticket to test against." in text
    assert "The test failed: no reason was given. Test it again." in card(proposals=[_fix("failed")])["text"]


def test_the_other_rows_stay_as_they_are():
    for p in (_fix("not_run"), _fix("passed", "tested"), _fix("failed", "stale", why="x")):
        text = card(proposals=[p])["text"]
        assert "Adds:" not in text and "The test" not in text
