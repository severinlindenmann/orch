"""ORCH-5050: what the Health check card says while a check runs, after one that stopped early and after one that
finished. The real checkup.js runs in node with a small stand-in for the page."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / "src/orch_insights/web/checkup.js"
RUNNER = """
const fs = require('fs'), vm = require('vm');
const el = tag => ({tag, kids: [], own: '', hidden: false,
  set textContent(t) { this.own = t; }, get textContent() { return this.own + this.kids.map(k => k.textContent).join(' | '); },
  append(...k) { this.kids.push(...k); }, replaceChildren(...k) { this.kids = k; }, setAttribute() {}, addEventListener() {}});
const ids = {checkup: el('section'), 'checkup-note': el('p')};
const view = JSON.parse(process.argv[2]);
const ctx = vm.createContext({
  document: {documentElement: {dataset: {prefix: process.argv[3]}}, getElementById: id => ids[id], createElement: el},
  fetch: async () => ({ok: true, json: async () => view}), AbortSignal: {timeout: () => null},
  window: {}, setTimeout: () => 0, clearTimeout: () => {}});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
setImmediate(() => {
  const all = e => [e, ...e.kids.flatMap(all)];
  const card = all(ids.checkup);
  const button = card.find(e => e.tag === 'button');
  console.log(JSON.stringify({text: ids.checkup.textContent, button: button.textContent, off: button.disabled,
    links: card.filter(e => e.tag === 'a').map(e => [e.textContent, e.href])}));
});
"""
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node missing")


def card(running=False, answered=None, found=None, weekly="off", prefix="/addon/insights", last=True):
    view = {
        "available": True, "running": running, "weekly": weekly, "proposals": [],
        "last": {"ticket": "t_chk123", "at": "2026-12-23T00:24:00Z", "runs": 1, "tickets": 1,
                 "answered": answered, "found": found} if last else None,
    }  # fmt: skip
    out = subprocess.run(
        ["node", "-e", RUNNER, str(JS), json.dumps(view), prefix],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=30,
    )
    return json.loads(out.stdout)


NO_RESULT = ("proposal", "Nothing to propose")


def test_while_a_check_runs_the_card_says_so_and_names_no_result():
    got = card(running=True)
    assert "A health check is running" in got["text"] and "Last health check" not in got["text"]
    assert not any(w in got["text"] for w in NO_RESULT)
    assert got["button"] == "Checking…" and got["off"] is True


def test_a_check_that_stopped_early_says_so_and_offers_to_run_it_again():
    got = card(answered=False)
    assert "stopped before it was finished" in got["text"]
    assert not any(w in got["text"] for w in NO_RESULT)
    assert got["button"] == "Run it again" and got["off"] is False
    assert ["See the ticket", "/#ticket/t_chk123"] in got["links"]


def test_a_finished_check_names_its_result():
    got = card(answered=True, found=0)
    assert "0 proposals" in got["text"] and "Nothing to propose right now." in got["text"]
    assert got["button"] == "Run a health check" and got["links"] == []


def test_a_check_with_no_known_end_claims_nothing():
    got = card()
    assert "Last health check (run by hand)" in got["text"] and "stopped" not in got["text"]
    assert not any(w in got["text"] for w in NO_RESULT)


def test_the_greyed_weekly_switch_leads_to_the_add_ons_page():
    assert ["See add-ons", "/#addons"] in card(weekly="unavailable", last=False)["links"]
    assert (
        card(weekly="unavailable", prefix="", last=False)["links"] == []
    )  # no dashboard around it: nowhere to go
