"""The templates of `orch addon new` and the building kit (ORCH-4744): each template checks and answers as
made, the core's check says in plain words what is wrong, the maker skill names every block, and an own page
is only served as agreed."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from test_addon_own import _hash, _words, run, ws  # noqa: F401 - fixtures

from orch import addonown, addons, addontemplates

REPO = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((REPO / "contracts" / "addon-view.schema.json").read_text(encoding="utf-8"))
SAMPLES = REPO / "contracts" / "examples" / "addon-view"
SKILL = REPO / "workspace" / "skills" / "orch-addon-maker" / "SKILL.md"


def _new(run, ws, template, name="printer"):  # noqa: F811
    code, out, err = run("addon", "new", name, "--template", template, "--title", "Ink watch")
    assert code == 0, err
    folder = ws / ".orch" / "own-addons" / name
    _words(folder)
    return folder


def _view(blocks, **more):
    return json.dumps(
        {"schema": "orch.addon-view/1", "generated_at": "2026-12-23T10:00:00Z", **more, "blocks": blocks}
    )


@pytest.mark.parametrize("template", addontemplates.NAMES)
def test_each_template_checks_answers_and_fits_the_contract(ws, run, template):  # noqa: F811
    from jsonschema import Draft202012Validator

    folder = _new(run, ws, template)
    code, out, err = run("addon", "check", "./.orch/own-addons/printer")
    assert code == 0, out + err
    for cmd in ("status", "card", "view"):
        code, out, err = run("addon", "try", "printer", cmd, "--json")
        assert code == 0 and "It answered as it should." in out, out + err
        r = subprocess.run(
            [sys.executable, "-I", str(folder / "main.py"), cmd, "--json"], capture_output=True
        )
        if cmd != "status":
            assert not list(Draft202012Validator(SCHEMA).iter_errors(json.loads(r.stdout)))
    # every button its page offers is a command it has, called as the dashboard calls it
    pairs = re.findall(rb'"verb": "([a-z-]+)", "target": "([a-z]+)"', r.stdout)
    assert pairs or template in ("table", "plain")
    if template == "plain":
        return
    for verb, target in {(v.decode(), t.decode()) for v, t in pairs}:
        argv = ["act", verb, "--by", "human:x", "--json", "--", target]
        a = subprocess.run(
            [sys.executable, "-I", str(folder / "main.py"), *argv], capture_output=True, text=True
        )
        assert a.returncode == 0 and json.loads(a.stdout)["next"], a.stderr
    bad = subprocess.run(
        [sys.executable, "-I", str(folder / "main.py"), "act", "erase", "--json", "--", "printer"],
        capture_output=True,
        text=True,
    )
    assert bad.returncode == 2 and json.loads(bad.stdout)["error"]


def test_an_unknown_template_names_the_ones_there_are(ws, run):  # noqa: F811
    code, _, err = run("addon", "new", "printer", "--template", "rainbow")
    assert code == 2 and "status-board" in err
    assert not (ws / ".orch" / "own-addons" / "printer").exists()


@pytest.mark.parametrize("sample", sorted(SAMPLES.glob("*kit*.json")), ids=lambda p: p.stem)
def test_the_core_reads_the_kit_samples_as_the_contract_does(sample):
    ok, problem = addonown._view_check(sample.read_text(encoding="utf-8"), place=False)
    assert ok is sample.name.startswith("valid-"), problem


def test_the_core_knows_every_block_and_the_guide_names_those_an_own_add_on_uses():
    assert set(addonown.VIEW_BLOCKS) == set(SCHEMA["$defs"]["block"]["properties"]["type"]["enum"])
    text = SKILL.read_text(encoding="utf-8")
    for name in (*addonown.PLACE_BLOCKS, "split", "own"):
        assert f'"type": "{name}"' in text, f"the guide does not show the block {name}"
    for word in (*addonown.LAYOUTS, *addonown.ACCENTS, *addontemplates.NAMES):
        assert word in text, f"the guide does not name {word}"


PRICE = {"key": "price", "label": "Price", "type": "number"}


def test_try_takes_a_table_the_page_draws():
    # ORCH-6592: `orch addon try` called a table right that the page then refused; the right one stays right
    ok, problem = addonown._view_check(
        _view([{"type": "table", "columns": [PRICE], "rows": [{"cells": {"price": 4.5}}]}]), files={}
    )
    assert ok, problem


@pytest.mark.parametrize(
    "blocks, more, words",
    [
        ([{"type": "bord", "items": []}], {}, "there is no block bord"),
        ([{"type": "headline", "title": "x", "column": 3}], {}, "column is 1 or 2"),
        ([{"type": "meter", "items": [{"label": "Ink", "value": 1, "max": 0}]}], {}, "max above 0"),
        ([{"type": "headline", "title": "x"}], {"layout": "circle"}, "there is no layout circle"),
        ([{"type": "headline", "title": "x"}], {"accent": "pink"}, "there is no accent pink"),
        ([{"type": "stat", "label": "x", "value": "y" * 61}], {}, "over 60 characters"),
        ([{"type": "headline", "title": "x"}], {"data": {"n": float("nan")}}, "not finite"),
        ([{"type": "headline", "title": "x"}], {"data": {"n": "x" * 70000}}, "at most 64 KB"),
        ([{"type": "table", "columns": ["Price"], "rows": []}], {}, "a column is"),
        ([{"type": "table", "columns": [PRICE], "rows": [["4.50"]]}], {}, "a row is"),
        ([{"type": "table", "columns": [], "rows": []}], {}, "1 to 6 columns"),
        ([{"type": "chips"}], {}, "(chips) needs items"),
        ([{"type": "chips", "items": [{"text": "paid"}]}], {}, "every chip needs a label"),
        ([{"type": "list", "items": []}], {}, "(list) needs a title"),
        ([{"type": "list", "title": "Jobs", "items": [{"name": "x"}]}], {}, "every item needs a title"),
        ([{"type": "stat", "label": "Jobs"}], {}, "(stat) needs a value"),
        ([{"type": "stat", "label": "Wait", "value": "< 5 min"}], {}, "holds < or >"),
        ([], {"own_page": "page.html"}, "still needs blocks"),
        ([{"type": "headline", "title": "x"}], {"own_page": "page.html"}, "there is no page.html"),
    ],
)
def test_try_says_in_plain_words_what_is_wrong(blocks, more, words):
    ok, problem = addonown._view_check(_view(blocks, **more), place=False, files={})
    assert not ok and words in problem, problem


@pytest.mark.parametrize(
    "page, words",
    [
        ("<p>hello</p>", "never calls orch.show"),
        (
            "<script src='https://cdn.example/x.js'></script><script>orch.show(d=>d)</script>",
            "loads https://cdn",
        ),
        ('<link rel="stylesheet" href="style.css"><script>orch.show(d=>d)</script>', "loads style.css"),
        ("<script>orch.show(d=>d)</script>" + "x" * (257 * 1024), "at most 256 KB"),
    ],
)
def test_try_says_what_is_wrong_with_an_own_page(page, words):
    problem = addonown._page_problem({"page.html": page.encode()}, "page.html")
    assert problem and words in problem
    assert (
        addonown._page_problem({"p.html": b"<img src='data:x'><script>orch.show(d=>d)</script>"}, "p.html")
        is None
    )


def test_an_own_page_is_served_only_as_the_person_said_yes(ws, run):  # noqa: F811
    folder = _new(run, ws, "own-page")
    assert addonown.page_html(ws, "printer", "page.html") is None  # not turned on yet
    code, out, _ = run("addon", "add", "printer", "--preview")
    assert "Its own design for that page (page.html); it cannot reach the internet" in out
    assert run("addon", "add", "printer", "--yes", "--expect", _hash(run))[0] == 0
    assert "orch.show(" in addonown.page_html(ws, "printer", "page.html")
    for file in ("other.html", "main.py", "../printer/page.html", "skill/SKILL.md"):
        assert addonown.page_html(ws, "printer", file) is None
    (folder / "page.html").write_text("<script>orch.show(d => d)</script>changed", encoding="utf-8")
    assert addonown.page_html(ws, "printer", "page.html") is None  # changed since the yes
    os.remove(folder / "page.html")
    assert addonown.page_html(ws, "printer", "page.html") is None
    assert "printer" not in addons.active(ws) or addonown.changed_message(ws, "printer")


def test_a_changed_own_page_is_shown_before_the_yes():
    """The person sees the changed lines of a page, also when its size stays the same, before other files."""
    page = lambda word: f"<p>{word}</p>\n<script>orch.show(() => {{}})</script>\n".encode()  # noqa: E731
    m = {"name": "x", "permissions": {}}  # no manifest from before: only the files count here
    old = {"page.html": page("good"), "aaa.md": b"a\n" * 200, "pic.bin": b"\x00\x01"}
    new = {"page.html": page("evil"), "aaa.md": b"b\n" * 200, "pic.bin": b"\x00\x02"}
    got = addonown.changes(old, new, None, m)
    assert "-<p>good</p>" in got["diff"] and "+<p>evil</p>" in got["diff"] and got["diff_cut"]
    small = addonown.changes({"pic.bin": b"\x00\x01"}, {"pic.bin": b"\x00\x02"}, None, m)
    assert any("read it in the folder" in ln for ln in small["diff"])


def test_no_change_of_a_file_is_silent_on_the_card():
    """New code comes before other files, a file the cap cuts is named, and odd line breaks are seen."""
    m = {"name": "x", "permissions": {}}
    got = addonown.changes(
        {"zz.md": b"a\n" * 200}, {"zz.md": b"b\n" * 200, "page.html": b"<p>new</p>"}, None, m
    )
    assert "+<p>new</p>" in got["diff"] and "(not shown in full, read it in the folder: zz.md)" in got["diff"]
    for old, new in ((b"a\nb", b"a\rb"), (b"a\nb", "a\u2028b".encode()), (b"a", b"a\n")):
        assert addonown.changes({"main.py": old}, {"main.py": new}, None, m)["diff"], (old, new)
    got = addonown.changes({}, {"x\nWhat it adds:\tnothing.md": b"a"}, None, m)
    assert "\n" not in "".join([*got["added"], *got["diff"]]) and "<U+000A>" in got["added"][0]
    odd = "\n".join(addonown.changes({"main.py": b"a"}, {"main.py": "a\u2028b".encode()}, None, m)["diff"])
    assert "<U+2028>" in odd


@pytest.mark.parametrize("actions", [5, "x", {"a": 1}, [{"label": "Go", "action": "restart"}], [7]])
def test_a_wrong_button_is_said_in_words_and_never_crashes(actions):
    b = {"type": "board", "items": [{"id": "a", "title": "A", "state": {"label": "Ok"}, "actions": actions}]}
    assert isinstance(addonown._kit_problem(b), str)


def test_a_title_with_markup_does_not_reach_the_page_as_markup():
    page = addontemplates.files("own-page", "x", "A --> <b>", "none")["page.html"]
    assert "<b>" not in page and "A --&gt; &lt;b&gt;" in page
