"""The full test kit (e2e/fulltest, ORCH-6513): its list of parts, its result files and its refusals. The browser half is
e2e/fulltest/walk.test.cjs."""

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[2] / "e2e" / "fulltest"
sys.path.insert(0, str(KIT))
import results

PARTS = json.loads((KIT / "parts.json").read_text(encoding="utf-8"))
SEEN = [{"address": "design:gallery.html", "engine": "webkit", "width": 390}]


def test_every_part_is_in_one_area_and_every_area_says_how_it_starts():
    ids = [p["id"] for p in PARTS["parts"]]
    assert len(ids) == len(set(ids)) == 321
    assert len(PARTS["areas"]) == 20 == len({p["area"] for p in PARTS["parts"]})
    for a, x in PARTS["areas"].items():
        assert x["start"] in ("workspace", "network", "design", "elsewhere") and x["pass"], a
        assert bool(x.get("where")) == (x["start"] == "elsewhere"), a
        assert bool(x.get("addons")) == (x["start"] in ("workspace", "network")), a


def walk():
    def cut(width, px, words="Close"):
        return {"kind": "cut off", "text": f'"{words}" is cut off by {px} px at the side (div.a).', "address": "design:gallery.html",
                "engine": "webkit", "width": width, "picture": "pictures/a.jpg"}  # fmt: skip
    return {"schema": results.WALK, "area": "A11", "commit": "abc", "parts": {
        "UI-SELECT": {"address": "design:gallery.html", "pictures": [{"file": "pictures/a.jpg"}], "notes": [],
                      "problems": [cut(390, 14), cut(320, 84), cut(320, 84, "Open")]}}}  # fmt: skip


def area(folder: Path) -> dict:
    """A complete area file: one part ok, one with a fault, one with a proposal, the others not checked."""
    (folder / "pictures").mkdir(parents=True, exist_ok=True)
    (folder / "pictures" / "a.jpg").write_bytes(b"x")
    d = results.draft(walk(), "tester", PARTS)
    d["parts"]["UI-SELECT"]["checked"] = ["picked with the keyboard"]
    d["to_look_at"] = [{**x, "decision": "no: a sample made narrow on purpose"} for x in d["to_look_at"]]
    d["findings"] = [
        {"kind": "fault", "part": "UI-MENUS", "title": 'The menu "Show" cannot be closed', "where": SEEN, "steps": ["open it", "Escape"],
         "expected": "it closes", "found": "it stays", "picture": "pictures/a.jpg", "repair": "direct"},
        {"kind": "proposal", "part": "UI-TOAST", "title": "Undo stays longer", "where": SEEN, "before": "5 seconds", "picture": "pictures/a.jpg",
         "proposal": "10 seconds", "effort": "S", "recommendation": "later", "why": "seldom missed"}]  # fmt: skip
    return d


def save(folder: Path, d: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{d['area']}.json").write_text(json.dumps(d))
    return folder


def test_a_draft_names_every_part_and_each_problem_once_with_its_places():
    d = results.draft(walk(), "tester", PARTS)
    assert len(d["parts"]) == 23 and not any(p["checked"] for p in d["parts"].values())
    assert [(x["text"].split()[0], [w["width"] for w in x["where"]]) for x in d["to_look_at"]] == [('"Close"', [390, 320]), ('"Open"', [320])]
    assert results.state("UI-SELECT", d) == "not checked"  # a walk alone never makes a part ok


def test_join_counts_the_states_and_writes_the_pages(tmp_path, capsys):
    save(tmp_path / "in" / "A11", area(tmp_path / "in" / "A11"))
    results.join_command(tmp_path / "in", tmp_path / "out", PARTS, "abc")
    j = json.loads((tmp_path / "out" / "joined.json").read_text())
    assert j["count"] == {"fault": 1, "proposal": 1, "ok": 1, "not checked": 318}
    assert "The menu &quot;Show&quot; cannot be closed" in (tmp_path / "out" / "index.html").read_text()
    assert "Undo stays longer" in (tmp_path / "out" / "proposals.html").read_text()
    assert (tmp_path / "out" / j["faults"][0]["picture"]).is_file() and (tmp_path / "out" / "look" / "tokens.css").is_file()


def test_the_same_finding_of_two_agents_is_listed_once_with_all_its_places(tmp_path):
    one, two = tmp_path / "in" / "one", tmp_path / "in" / "two"
    d = area(one)
    other = copy.deepcopy(area(two))
    other["findings"] = [{**other["findings"][0], "part": "UI-SELECT", "title": 'The menu "Sort" cannot be closed',
                          "where": [{**SEEN[0], "engine": "chromium"}]}]  # fmt: skip
    save(one, d)
    save(two, other)
    results.join_command(tmp_path / "in", tmp_path / "out", PARTS, "abc")
    j = json.loads((tmp_path / "out" / "joined.json").read_text())
    assert [(f["seen"], f["parts"], len(f["where"])) for f in j["faults"]] == [(2, ["UI-MENUS", "UI-SELECT"], 2)]


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda d: d["to_look_at"][0].update(decision=""), "no decision yet"),
        (lambda d: d["to_look_at"][0].update(decision="no:"), "no decision yet"),
        (lambda d: d["findings"][0].update(expected=""), "expected is missing"),
        (lambda d: d["findings"][0].update(repair="later"), "repair is direct or list"),
        (lambda d: d["findings"][1].update(effort=""), "effort is S, M or L"),
        (lambda d: d["findings"][1].update(recommendation="maybe"), "recommendation is do, later or no"),
        (lambda d: d["findings"][0].update(picture="../../../etc/hosts"), "there is no picture"),
        (lambda d: d["findings"][0].update(part="NO-SUCH"), "no such part"),
    ],
)
def test_an_unfinished_file_is_not_joined_and_the_reason_is_said(tmp_path, change, said):
    d = area(tmp_path / "in")
    change(d)
    save(tmp_path / "in", d)
    with pytest.raises(results.Bad, match=said):
        results.join_command(tmp_path / "in", tmp_path / "out", PARTS, "abc")
    assert not (tmp_path / "out").exists()


def kit(*words, **env):
    return subprocess.run([sys.executable, str(KIT / "kit.py"), *words], capture_output=True, text=True, env={**os.environ, **env})


@pytest.mark.skipif(os.name == "nt", reason="the kit runs on Mac and Linux")
def test_the_kit_starts_nothing_where_it_must_not(tmp_path):
    r = kit("start", "A19")
    assert r.returncode == 1 and "cannot run here" in r.stderr
    r = kit("start", "A01", FULLTEST_ROOT=str(tmp_path))
    assert r.returncode == 1 and "must be a folder inside" in r.stderr and not list(tmp_path.iterdir())
    r = subprocess.run(["sh", str(KIT / "keeper.sh"), str(tmp_path / "x")], capture_output=True, text=True)
    assert r.returncode == 2 and not (tmp_path / "x").exists()


@pytest.mark.skipif(sys.platform != "darwin", reason="the rule is for the Mac people work on")
def test_a_mac_builds_the_servers_only_when_told_to(tmp_path):
    root = Path.home() / ".orch-test" / f"fulltest-{os.getpid()}"
    try:
        r = kit("start", "A14", FULLTEST_ROOT=str(root), FULLTEST_SERVERS="", FULLTEST_BUILD="")
        assert r.returncode == 1 and "spare Mac" in r.stderr
    finally:
        assert not root.exists() or not any(root.iterdir())
        root.exists() and root.rmdir()
