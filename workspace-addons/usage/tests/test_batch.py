"""One Save for many changes from the Usage page (ORCH-83, draft C): the page sends every change at once."""

import io
import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from orch_usage import acts, batch, evenpace, page, store
from orch_usage import cli as usage_cli


def _model(ws):
    return page.build(usage_cli.gather(ws), ws)


@pytest.fixture
def save(cli, ws, monkeypatch):
    monkeypatch.delenv("ORCH_RUN", raising=False)
    monkeypatch.delenv("ORCH_AGENT", raising=False)
    monkeypatch.setattr("orch.tickets.agent_tool", lambda: None)  # a person in a terminal, not a helper

    def run(changes, revision=None, by="human:owner"):
        m = _model(ws)
        form = json.dumps({"changes": changes})
        monkeypatch.setattr("sys.stdin", io.StringIO(form))
        rev = revision if revision is not None else m["rules_save"]["revision"]
        code, out, err = cli("act", "save", m["rules_save"]["item"], "--value", rev, "--by", by)
        return code, out, err

    return run


def _error(out, err):
    """A refusal: the JSON answer with --json, else the plain line on stderr."""
    try:
        return json.loads(out)["error"]
    except (ValueError, KeyError):
        return err


def _subs(ws):
    return sorted(
        (a for a in store.load(ws)["accounts"] if a["type"] == "subscription"), key=lambda a: a["order"]
    )


def test_every_change_is_saved_with_one_save(fake_switcher, ws, save):
    _model(ws)  # the readers list the three subscriptions once
    first, second, _ = _subs(ws)
    code, out, err = save(
        [["limit", f"{first['id']}:5h:95"], ["order", f"{second['id']}:1"], ["off", first["id"]]]
    )
    assert code == 0, err
    lines = out.strip().splitlines()
    assert len(lines) == 1  # one answer for the dashboard, not one per change
    answer = json.loads(lines[0])
    assert (
        answer["saved"] == 3 and answer["of"] == 3 and answer["refused"] is None and answer["changed"] is True
    )
    subs = _subs(ws)
    assert subs[0]["id"] == second["id"]
    moved = store.find(store.load(ws)["accounts"], first["id"])
    assert moved["on"] is False
    assert any(lim["period"] == "5h" and lim["value"] == 95 for lim in moved["rule"]["limits"])
    assert answer["revision"] == batch.revision(ws) == _model(ws)["rules_save"]["revision"]
    whats = [r for r in store.history(ws) if r.get("who") == "human:owner"]
    assert len(whats) >= 3


def test_a_model_stop_is_saved_with_the_rest(fake_switcher, ws, save):
    """ORCH-4914: Change rules is the one place for every stop, so its one Save takes a model's stop too."""
    _model(ws)
    first = _subs(ws)[0]
    code, out, err = save([["limit", f"{first['id']}:week:80"], ["stop", f"{first['id']}:fable:48"]])
    assert code == 0 and json.loads(out)["saved"] == 2, err
    rule = store.find(store.load(ws)["accounts"], first["id"])["rule"]
    assert rule["model_stops"] == {"fable": 48} and rule["limits"][0]["value"] == 80
    whats = [r["what"] for r in store.history(ws)]
    assert "stops at 80% (week)" in whats and "stops at 48% (Fable week)" in whats
    acc = next(a for a in _model(ws)["accounts"] if a["id"] == first["id"])
    assert acc["model_stops"] == {"fable": 48} and acc["default_stops"] == {"5h": 90.0}


def test_a_save_from_an_older_page_changes_nothing(fake_switcher, ws, save, cli):
    _model(ws)
    first = _subs(ws)[0]
    before = json.dumps(store.load(ws)["accounts"], sort_keys=True)
    code, out, err = save([["off", first["id"]]], revision="0" * 64)
    assert code == 2 and "changed since the page was opened" in _error(out, err)
    assert json.dumps(store.load(ws)["accounts"], sort_keys=True) == before


def test_reading_the_use_again_does_not_make_the_page_old(fake_switcher, ws):
    _model(ws)
    rev = batch.revision(ws)
    _model(ws)  # the readers sync again (use, fetched time)
    assert batch.revision(ws) == rev


@pytest.mark.parametrize(
    "change",
    [
        ["remove", "a_aaaaaa"],  # removing stays its own click
        ["limit", "a_zzzzzz:5h:90"],  # no such account
        ["limit", "not a target"],
        ["limit"],
    ],
)
def test_a_wrong_change_is_refused_before_any_runs(fake_switcher, ws, save, change):
    _model(ws)
    first = _subs(ws)[0]
    before = json.dumps(store.load(ws)["accounts"], sort_keys=True)
    code, out, err = save([["off", first["id"]], change])
    assert code == 2 and _error(out, err)
    assert json.dumps(store.load(ws)["accounts"], sort_keys=True) == before


def test_a_refused_change_stops_the_rest_and_says_which(fake_switcher, ws, save):
    _model(ws)
    first, second, _ = _subs(ws)
    code, out, err = save([["off", second["id"]], ["limit", f"{first['id']}:5h:150"], ["off", first["id"]]])
    assert code == 0, err
    answer = json.loads(out)
    assert answer["saved"] == 1 and answer["of"] == 3
    assert answer["refused"]["index"] == 1 and answer["refused"]["error"]
    accounts = store.load(ws)["accounts"]
    assert store.find(accounts, second["id"])["on"] is False  # saved before the refusal
    assert store.find(accounts, first["id"])["on"] is True  # after it: not run


def test_nothing_to_save_and_too_many_are_refused(fake_switcher, ws, save):
    _model(ws)
    first = _subs(ws)[0]
    assert save([])[0] == 2
    assert save([["off", first["id"]]] * (batch.MAX_CHANGES + 1))[0] == 2


def test_a_helper_cannot_save_the_page(fake_switcher, ws, save):
    _model(ws)
    first = _subs(ws)[0]
    code, out, err = save([["off", first["id"]]], by="agent:claude")
    assert code == 2 and "A person saves" in _error(out, err)
    assert store.find(store.load(ws)["accounts"], first["id"])["on"] is True


def _saved_words(answer):
    """What the page says after this answer of its Save: what the page's own message handler keeps of it, through its
    own withHints(), run in node (what the dashboard lets through: embedsave.test.js there)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    js = (Path(page.__file__).parent / "web" / "usage.js").read_text(encoding="utf-8")
    assert "say(a.changed === false ? 'Saved. It was already like that.' : withHints('Saved', a));" in js
    start = js.index("  function withHints(")
    body = js[start : js.index("\n  async function reloadKeep(", start)]
    line = js[js.index("d.type === 'orch.save.done'") :]
    kept = line[line.index("answer: {") + len("answer: ") : line.index("});")]
    code = (
        body
        + f"\nconst d = JSON.parse(process.argv[1]);\nconsole.log(JSON.stringify(withHints('Saved', {kept})));"
    )
    out = subprocess.run(
        [node, "-e", code, json.dumps(answer)], capture_output=True, text=True, encoding="utf-8", check=True
    )
    return json.loads(out.stdout)


def test_a_moved_subscription_says_that_usage_orders_by_itself(fake_switcher, ws, save, cli):
    """ORCH-5411: order by pace is on by default and moves a person's order back at the next look. The command line
    says so after a move; the page's Save said only 'Saved'. Off, or for a place with an end date: no hint."""
    _model(ws)
    first, second, third = _subs(ws)
    assert evenpace.is_on(ws)
    code, out, err = save([["order", f"{second['id']}:1"], ["off", third["id"]]])
    assert code == 0, err
    answer = json.loads(out)
    assert answer["hints"] == [evenpace.KEEP_ORDER]
    assert _saved_words(answer) == "Saved. " + evenpace.KEEP_ORDER
    assert "orch usage pace off" in evenpace.KEEP_ORDER and "by itself" in evenpace.KEEP_ORDER
    # two moves in one Save: the sentence once
    code, out, err = save([["order", f"{first['id']}:1"], ["order", f"{third['id']}:2"]])
    assert code == 0, err
    assert json.loads(out)["hints"] == [evenpace.KEEP_ORDER]
    # a change that is no move: nothing on top
    code, out, err = save([["limit", f"{first['id']}:5h:90"]])
    assert code == 0, err
    assert json.loads(out)["hints"] == [] and _saved_words(json.loads(out)) == "Saved"
    # a place with an end date is the person's own until then: no hint
    ends = (datetime.now(UTC) + timedelta(days=3)).strftime("%Y-%m-%dT08:00")
    code, out, err = save([["end", f"{second['id']}:{ends}"], ["order", f"{second['id']}:1"]])
    assert code == 0, err
    assert json.loads(out)["hints"] == []
    # order by pace off: the order stays, so nothing to say
    assert cli("pace", "off", "--by", "human:owner")[0] == 0
    code, out, err = save([["order", f"{third['id']}:1"]])
    assert code == 0, err
    answer = json.loads(out)
    assert answer["changed"] is True and answer["hints"] == [] and _saved_words(answer) == "Saved"


def test_an_older_dashboard_answer_without_hints_still_says_saved():
    assert _saved_words({"saved": 1, "of": 1, "changed": True}) == "Saved"
    assert _saved_words({"hints": ["A. B: c"]}) == "Saved. A. B: c"


def test_keep_my_order_is_a_button_and_not_a_command_to_type():
    """ORCH-6599: the hint leaves the toast and stands as a message with the button; other hints stay in the toast."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    js = (Path(page.__file__).parent / "web" / "usage.js").read_text(encoding="utf-8")
    start = js.index("  const PACE_HINT")
    body = js[start : js.index("\n  async function reloadKeep(", start)]
    code = (
        "const said = [], asked = []; let busy = false, saving = false, embedded = true;\n"
        "const h = (tag, p, ...kids) => ({tag, ...p, kids}), $ = () => ({}), load = async () => {}, ownRevision = () => {};\n"
        "const ask = async m => { asked.push([m.type, m.verb, m.target]); return {ok: true}; };\n"
        "const window = {UI: {toast: (text, undo) => said.push([text, undo])}};\n"
        + body
        + """
(async () => {
  const left = takePaceHint({hints: [process.argv[1], 'Another one.']}).hints, note = paceNote();
  await note.kids[1].onclick({currentTarget: {}});
  const after = ordersItself;
  await said[0][1]();  // Undo
  console.log(JSON.stringify({left, words: note.kids[0].text, button: note.kids[1].text, asked, after, toasts: said.map(s => s[0])}));
})();"""
    )
    out = subprocess.run(
        [node, "-e", code, evenpace.KEEP_ORDER], capture_output=True, text=True, encoding="utf-8", check=True
    )
    got = json.loads(out.stdout)
    assert got["left"] == ["Another one."] and got["after"] == ""
    assert got["words"] == "Usage orders subscriptions by itself." and got["button"] == "Keep my order"
    assert got["asked"] == [["orch.act", "pace", "off"], ["orch.act", "pace", "on"]]
    assert got["toasts"] == ["Your order stays.", "Usage orders subscriptions by itself again."]


def test_the_button_runs_the_same_command_and_its_check(fake_switcher, ws, cli):
    _model(ws)
    assert acts.argv_for(ws, "pace", "off", "human:Anna Muster") == [
        "pace",
        "off",
        "--by",
        "human:Anna_Muster",
    ]
    with pytest.raises(store.Refused):
        acts.argv_for(ws, "pace", "off --force", "human:owner")
    code, out, err = cli("act", "pace", "--by", "agent:claude", "--json", "--", "off")
    assert code == 2 and "Only a person" in out + err and evenpace.is_on(ws)
    assert cli("act", "pace", "--by", "human:owner", "--json", "--", "off")[0] == 0
    assert not evenpace.is_on(ws)
