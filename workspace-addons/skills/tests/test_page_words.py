"""ORCH-1692: the Skills list shows plain names, a skill that needs a look shows no green switch, one count per tab.

The page script runs in node with a tiny stand-in DOM (no browser) on a sample answer of `api/page`."""

import json
import shutil
import subprocess
from importlib import resources

import pytest

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

DOM = r"""
const vm = require('node:vm');
class N {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.className = ''; this.hidden = false; this._t = ''; }
  set textContent(v) { this._t = String(v); this.kids = []; }
  get textContent() { return this._t + this.kids.map(k => typeof k === 'string' ? k : k.textContent).join(''); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener() {}
  append(...k) { this.kids.push(...k); }
  replaceChildren(...k) { this.kids = k; }
  all() { return [this, ...this.kids.flatMap(k => typeof k === 'string' ? [] : k.all())]; }
}
const ids = {};
const document = {createElement: t => new N(t), getElementById: id => (ids[id] = ids[id] || new N('div')),
  documentElement: {dataset: {}}};
const model = JSON.parse(process.argv[1]);
const ctx = {document, window: {}, location: {href: 'http://x/', search: '', origin: 'http://x'}, history: {replaceState() {}},
  addEventListener() {}, URL, URLSearchParams, crypto: globalThis.crypto, setTimeout, clearTimeout, console,
  fetch: async () => ({ok: true, json: async () => model})};
ctx.window.parent = ctx.window;
vm.createContext(ctx);
for (const f of ['health.js', 'skills.js']) vm.runInContext(require('node:fs').readFileSync(process.argv[2].replace('skills.js', f), 'utf8'), ctx);
setTimeout(() => {
  const nodes = ids.loaded.all();
  const rows = nodes.filter(n => n.tag === 'tr' && n.attrs.tabindex === '0');
  process.stdout.write(JSON.stringify({
    tabs: nodes.filter(n => n.attrs.role === 'tab').map(n => n.textContent),
    filters: nodes.filter(n => n.tag === 'button' && n.attrs['aria-pressed']).map(n => n.textContent),
    rows: rows.map(r => ({name: r.attrs['aria-label'], text: r.textContent, switch: r.all().some(n => n.attrs.role === 'switch'), badges: r.all().filter(n => n.className.split(' ').includes('badge')).map(n => n.textContent)})),
  }));
}, 50);
"""


def _skill(name, description, problems=()):
    return {"id": "skill:mine:" + name, "kind": "skill", "name": name, "where": "mine", "on": True,
            "can_off": True, "description": description, "problems": list(problems)}  # fmt: skip


def test_the_list_says_plain_names_hides_a_broken_switch_and_counts_once():
    page = {
        "skills": [
            _skill("claude-api-credit", "Check the credit left (codex:codex-rescue, /codex:review) before a run."),
            _skill("pass-tool", "Read a password.", ["Not ready here: a program it needs is not installed (pass-cli)"]),
        ]
    }
    js = str(resources.files("orch_skills").joinpath("web", "skills.js"))
    out = subprocess.run(
        ["node", "-e", DOM, json.dumps(page), js], check=False, capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    by = {r["name"]: r for r in got["rows"]}
    assert set(by) == {"Claude API credit", "Pass tool"}
    assert (
        "codex:" not in by["Claude API credit"]["text"]
        and "Check the credit left before a run." in by["Claude API credit"]["text"]
    )
    assert by["Claude API credit"]["switch"] is True
    assert by["Pass tool"]["switch"] is False  # Needs a look: no switch that looks on
    assert got["tabs"][0] == "Skills 2"  # one number, not "Skills 2 1"
    assert "Needs a look (1)" in got["filters"]


def test_a_row_that_needs_a_look_says_it_plainly_and_has_one_action():
    """ORCH-3741: the row showed orch's own words ('orch cannot read its header. Line 3: ...', '(pass-cli)') and
    nothing to click. It shows the plain sentence (and how many more), one 'Show how to fix' button, no raw text."""
    raw = "Not ready here: a program it needs is not installed (pass-cli)"
    pass_tool = _skill("pass-tool", "Read a password.", [raw, "Review date passed (2026-01-01)"])
    pass_tool["looks"] = [
        {
            "say": "It needs a program that is not installed on this computer.",
            "fix": "Install pass-cli.",
            "detail": raw,
        },
        {"say": "Its look-again date has passed.", "fix": "Read it.", "detail": "Review date passed (2026-01-01)"},
    ]
    old = _skill("old-server", "An older server.", ["Has no real description"])  # no looks: the raw words stand in
    js = str(resources.files("orch_skills").joinpath("web", "skills.js"))
    out = subprocess.run(
        ["node", "-e", DOM.replace("switch: r.all()", "buttons: r.all().filter(n => n.tag === 'button').map(n => n.textContent), switch: r.all()"),
         json.dumps({"skills": [pass_tool, old]}), js],
        check=False, capture_output=True, text=True, timeout=30,
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    by = {r["name"]: r for r in json.loads(out.stdout)["rows"]}
    row = by["Pass tool"]
    assert "It needs a program that is not installed on this computer. (+1 more)" in row["text"]
    assert "pass-cli" not in row["text"] and "Not ready here" not in row["text"]
    assert row["buttons"] == ["Show how to fix"] and row["badges"] == ["Needs a look"]
    assert by["Old server"]["buttons"] == ["Show how to fix"] and "Has no real description" in by["Old server"]["text"]


def test_the_preview_tag_looks_like_on_other_pages():
    """ORCH-3741: Skills had a blue Preview badge (badge info), every other page a grey page tag."""
    page = resources.files("orch_skills").joinpath("web", "index.html").read_text()
    assert '<span class="badge page-tag" title="Not finished yet">Preview</span>' in page
    assert "badge info" not in page


def _run(page):
    js = str(resources.files("orch_skills").joinpath("web", "skills.js"))
    out = subprocess.run(
        ["node", "-e", DOM, json.dumps(page), js], check=False, capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr
    return {r["name"]: r for r in json.loads(out.stdout)["rows"]}


def test_names_keep_their_spelling_and_the_line_is_one_plain_sentence():
    """Report r-1127-0540-ws: 'Github links', 'Openai api credit' and helper instructions as the description."""
    workspace_copy = (
        "(Workspace copy of the shipped orch-github skill; orch installs it only with a GitHub remote.) "
        "Link GitHub issues and pull requests to tickets. Keep their state current."
    )
    by = _run(
        {
            "skills": [
                _skill("github-links", workspace_copy),
                _skill("openai-api-credit", "Use when the owner says use openai (or GPT API) for a task. More text."),
                _skill("orch-ux-checklist", "Use for ANY orch UI work, a new page or a state."),
                _skill("constructor", "A skill whose name is also a word of every script object."),
            ]
        }
    )
    assert set(by) == {"GitHub links", "OpenAI API credit", "orch UX checklist", "Constructor"}
    assert "Link GitHub issues and pull requests to tickets." in by["GitHub links"]["text"]
    assert "Workspace copy" not in by["GitHub links"]["text"] and "Keep their" not in by["GitHub links"]["text"]
    assert "When the owner says use openai for a task." in by["OpenAI API credit"]["text"]
    assert "Use when" not in by["OpenAI API credit"]["text"]
    assert "For any orch UI work, a new page or a state." in by["orch UX checklist"]["text"]


def test_a_second_copy_is_named_on_the_row():
    mine = _skill("orch-mockup", "How a mockup is built.")
    ws = dict(_skill("orch-mockup", "How a mockup is built here."), id="skill:workspace:orch-mockup", where="workspace")
    mine["copy"], ws["copy"] = "A different copy is also in this workspace", "A different copy is also on your computer"
    mine["copy_row"] = ws["copy_row"] = "Helpers can get both: open it to keep one."
    js = str(resources.files("orch_skills").joinpath("web", "skills.js"))
    out = subprocess.run(
        ["node", "-e", DOM, json.dumps({"skills": [mine, ws]}), js],
        check=False, capture_output=True, text=True, timeout=30,
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    texts = [r["text"] for r in json.loads(out.stdout)["rows"]]
    assert len(texts) == 2
    assert any("also on your computer" in t for t in texts) and any("also in this workspace" in t for t in texts)
    assert all("Helpers can get both: open it to keep one." in t for t in texts)  # what it means (r-1130-1253-ws-6)


WIDE_DOM = DOM.replace(
    "rows: rows.map(",
    "heads: nodes.filter(n => n.tag === 'th').map(n => n.textContent),\n"
    "    cells: rows.map(r => r.kids.filter(k => k && k.tag === 'td').map(td => ({cls: td.className, span: td.attrs.colspan || '', lines: td.kids.filter(k => k && k.tag)"
    ".map(k => ({cls: k.className, text: k.textContent, from: 'data-from' in k.attrs}))}))),\n"
    "    rows: rows.map(",
)


def _list_at(width, page):
    js = str(resources.files("orch_skills").joinpath("web", "skills.js"))
    dom = WIDE_DOM.replace("window: {}", f"window: {{innerWidth: {width}}}")
    assert dom != WIDE_DOM
    out = subprocess.run(
        ["node", "-e", dom, json.dumps(page), js], check=False, capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


LONG_LINE = (
    "Reads every open pull request of the team and writes one short plain summary for the weekly meeting "
    "with the numbers that changed since the last run and the three things that need a decision"
)


@pytest.mark.parametrize("width", [617, 785, 390, 320])
def test_beside_the_focus_panel_from_sits_under_the_name_and_state_keeps_its_width(width):
    """O-29 (owner 28 Nov): under 900 px of page area the From column moves under the name as grey text, State is
    never cut and the description gets two lines (at 1440 with the panel at 40 % the page has 617 or 785 px)."""
    page = {"skills": [{**_skill("weekly-summary", LONG_LINE + "."), "from": "Your workspace"},
                       _skill("pass-tool", "Read a password.", ["Not ready here: a program it needs is not installed"])]}  # fmt: skip
    got = _list_at(width, page)
    cards = width <= 720  # the kit's card form: it hides the third cell and puts State under the name
    assert got["heads"] == (["On", "Name", "From", "State"] if cards else ["On", "Name", "State"])
    by = dict(zip([r["name"] for r in got["rows"]], got["cells"], strict=True))
    name, state = by["Weekly summary"][1], by["Weekly summary"][-1]
    assert len(by["Weekly summary"]) == (4 if cards else 3)
    assert [x["text"] for x in name["lines"]][:2] == ["Weekly summary", "Your workspace"]
    assert name["lines"][1]["cls"] == "meta" and name["lines"][1]["from"]
    text = name["lines"][2]
    assert "truncate" not in text["cls"]  # it wraps onto a second line instead of one cut line
    assert text["text"].endswith("…") and LONG_LINE.startswith(text["text"][:-1])
    per_line = (width - (130 if cards else 300)) / 6.5
    assert len(text["text"]) <= 2 * per_line and (len(text["text"]) > per_line or width > 720)  # at most two lines
    assert state["cls"] == "nowrap" and state["lines"] == []
    assert by["Pass tool"][-1]["lines"][0]["text"] == "Needs a lookShow how to fix"  # the pill and its one action


@pytest.mark.parametrize("width", [1208, 1440, 900])
def test_a_wide_page_keeps_the_from_column_and_one_line(width):
    page = {"skills": [{**_skill("weekly-summary", LONG_LINE + "."), "from": "Your workspace"}]}
    got = _list_at(width, page)
    assert got["heads"] == ["On", "Name", "From"]  # no row needs a look: no State column, empty in every row
    _switch, name, where = got["cells"][0]
    assert where["cls"] == "nowrap" and "truncate" in name["lines"][1]["cls"]


@pytest.mark.parametrize("width", [1280, 390])
def test_the_state_column_shows_only_when_a_row_needs_a_look(width):
    """Report r-1130-1253-ws-6: State was an empty column in every row (only Needs a look has a pill, W-058a)."""
    good = _skill("daily-report", "Summarises the day.")
    problem = _skill("missing-tool", "Needs a program.", ["A required program is missing."])
    assert "State" not in _list_at(width, {"skills": [good]})["heads"]
    got = _list_at(width, {"skills": [good, problem]})
    assert got["heads"][-1] == "State"
    assert all(len(cells) == len(got["heads"]) for cells in got["cells"])


@pytest.mark.parametrize("width", [1280, 785, 617, 390])
def test_a_row_with_no_switch_keeps_no_empty_room_on_its_left(width):
    """ORCH-3011: a row that needs a look has no switch; its first cell is empty (the kit hides an empty first cell)
    and its name cell takes that room too, at every width. A row with a switch stays as it was."""
    good = _skill("daily-report", "Summarises the day.")
    problem = _skill("missing-tool", "Needs a program.", ["A required program is missing."])
    got = _list_at(width, {"skills": [good, problem]})
    by = dict(zip([r["name"] for r in got["rows"]], got["cells"], strict=True))
    assert got["heads"][:2] == ["On", "Name"]
    assert by["Missing tool"][0]["lines"] == [] and by["Missing tool"][1]["span"] == "2"
    assert len(by["Daily report"][0]["lines"]) == 1 and by["Daily report"][1]["span"] == ""
    # no switch in the whole list: the column's head goes too, "Name" stands over the names
    alone = _list_at(width, {"skills": [problem]})
    assert alone["heads"][:2] == ["", "Name"] and alone["cells"][0][1]["span"] == "2"


def test_the_kit_hides_an_empty_first_cell_of_a_switch_list():
    """ORCH-3011: the master rule the page relies on, in the table form and in the card form (up to 720 px)."""
    from pathlib import Path

    kit = Path(__file__).resolve().parents[3] / "workspace" / "src" / "orch_ui" / "static"
    css = (kit / "widgets.css").read_text(encoding="utf-8")
    assert ".switch-table td:first-child:empty,.switch-table th:first-child:empty{display:none}" in css
    assert ".switch-table tr:has(>td:first-child:empty){grid-template-columns:minmax(0,1fr)}" in css
    # ORCH-5469: "Always on" is wider than the switch column: on a phone it stands whole under the name
    assert ".switch-table tr:has(>td:first-child>.chip){grid-template-columns:minmax(0,1fr)}" in css


def test_only_needs_a_look_has_a_pill():
    good = _skill("daily-report", "Summarises the day.")
    off = {**_skill("off-report", "Summarises the week."), "on": False}
    problem = _skill("missing-tool", "Needs a program.", ["A required program is missing."])
    rows = list(_run({"skills": [good, off, problem]}).values())
    assert sorted(b for row in rows for b in row["badges"]) == ["Needs a look"]
    assert sum(row["switch"] for row in rows) == 2


NEW_SKILL_SETUP = r"""
N.prototype.addEventListener = function (k, f) { (this.on = this.on || {})[k] = f; };
N.prototype.focus = N.prototype.showModal = N.prototype.close = N.prototype.remove = function () {};
document.body = new N('body');
const seen = [];
let hint, name;
const look = () => ({text: hint.textContent, cls: hint.className, bad: name.attrs['aria-invalid']});
ctx.window = {parent: {postMessage: () => seen.push(look())}};  // the dashboard is asked to make the skill
"""
NEW_SKILL_CLICKS = r"""
setTimeout(() => {
  ids.loaded.all().find(n => n.tag === 'button' && n.textContent === 'New skill').on.click();
  const all = document.body.all(), form = all.find(n => n.tag === 'form');
  hint = all.find(n => n.attrs.id === 'new-hint');
  name = all.find(n => n.attrs.id === 'new-name');
  const press = v => { name.value = v; form.on.submit({preventDefault() {}}); };
  seen.push(look());
  press('Weekly Report');
  seen.push(look());
  press('weekly-report');
  process.stdout.write(JSON.stringify(seen), () => process.exit(0));
}, 50);
"""


def test_a_good_name_takes_the_old_error_away_before_the_skill_is_made():
    """ORCH-5052: the refused name's sentence stayed under the field while the skill was made."""
    js = str(resources.files("orch_skills").joinpath("web", "skills.js"))
    setup, _, start = DOM.partition("ctx.window.parent = ctx.window;\n")
    script = setup + NEW_SKILL_SETUP + start[: start.index("setTimeout(")] + NEW_SKILL_CLICKS
    page = {"skills": [_skill("other", "Another one.")]}
    out = subprocess.run(
        ["node", "-e", script, json.dumps(page), js], check=False, capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr
    usual, refused, making = json.loads(out.stdout)
    assert usual["cls"] == "meta"
    assert refused["text"].startswith("Use small letters") and refused["cls"] == "meta err" and refused["bad"] == "true"
    assert making == {**usual, "bad": "false"}
