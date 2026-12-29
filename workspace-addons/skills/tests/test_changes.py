"""Skills add-on: the note of shared skills that are new or changed since the person's last OK (ORCH-4114)."""

import json
import re
from pathlib import Path

import pytest

from orch_skills import changes, cli, model, shared


def _relay(ws, taken, offered=None):
    """What a relay update writes: the admin's offered versions and the names taken here."""
    d = ws / ".orch/secrets"
    d.mkdir(parents=True, exist_ok=True)
    offered = offered if offered is not None else dict(taken)
    (d / "shared.json").write_text(json.dumps({"version": 5, "skills": list(taken), "offered": offered}))


def _needs(ws, capsys):
    capsys.readouterr()
    assert cli.main(["--dir", str(ws), "needs", "--json"]) == 0
    return json.loads(capsys.readouterr().out)


@pytest.fixture
def person(monkeypatch):
    monkeypatch.setattr(cli, "_a_helper_runs_this", lambda: False)


def test_first_look_is_quiet_then_new_and_newer_skills_give_one_note(ws, capsys):
    _relay(ws, {"crm-notes": 1, "weekly-report": 3})
    assert _needs(ws, capsys) == []  # the skills that were there before are not news
    _relay(ws, {"crm-notes": 1, "weekly-report": 4, "sales-offer": 1})
    rows = _needs(ws, capsys)
    assert len(rows) == 1
    r = rows[0]
    assert r["source"] == "skills" and r["kind"] == "skills:changed" and r["ticket"] is None and r["tone"] == "warn"
    assert r["title"] == "Shared skills: 1 new and 1 changed since you last looked"
    assert r["text"] == (
        "Your admin shared 2 new or changed skills since you last looked: Sales offer (new), "
        "Weekly report (changed). See them on the Skills page."
    )
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", r["since"])
    assert re.fullmatch(r"skills:changed:[0-9a-f]{12}", r["id"])
    assert r["actions"] == [
        {"label": "Got it", "verb": "seen", "target": "skills:changed", "review": {"done": "Marked as seen"}}
    ]
    assert _needs(ws, capsys)[0]["id"] == r["id"]  # stable while nothing changes


def test_ok_clears_the_note_and_a_later_arrival_shows_it_again(ws, capsys, person):
    _relay(ws, {"a-skill": 1})
    _needs(ws, capsys)
    _relay(ws, {"a-skill": 2})
    first = _needs(ws, capsys)[0]["id"]
    assert cli.main(["--dir", str(ws), "act", "seen", "skills:changed", "--by", "human:Anna", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"seen": ["a-skill"]}
    assert _needs(ws, capsys) == []
    _relay(ws, {"a-skill": 2, "b-skill": 1})
    rows = _needs(ws, capsys)
    assert [r["text"] for r in rows] == [
        "Your admin shared 1 new or changed skill since you last looked: B skill (new). See them on the Skills page."
    ]
    assert rows[0]["id"] != first


def test_removed_refused_and_gone_skills_are_not_news(ws, capsys):
    _relay(ws, {"kept": 1})
    _needs(ws, capsys)
    # removed here or refused on this computer: offered but not taken; "kept" left the admin's list
    _relay(ws, {}, offered={"removed-here": 1, "refused-here": 2})
    assert _needs(ws, capsys) == []
    assert changes.tags(ws) == {}


def test_a_new_skill_removed_before_the_ok_leaves_the_note_at_once(ws, capsys):
    """ORCH-5457: remove writes only the removed list, so the names of the last relay update still hold the skill;
    the note must not name it while no relay update has run. A second new skill is still named."""
    _relay(ws, {"kept": 1})
    _needs(ws, capsys)
    for name in ("sales-offer", "price-list"):  # the relay update put both here, with the shared mark
        folder = ws / ".agents/skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n---\n", encoding="utf-8")
        (folder / shared.MARK).write_text("{}")
    _relay(ws, {"kept": 1, "sales-offer": 1, "price-list": 1})
    assert "Sales offer (new)" in _needs(ws, capsys)[0]["text"]
    assert shared.remove(ws, "sales-offer") is True  # no relay update after this
    rows = _needs(ws, capsys)
    assert [r["text"] for r in rows] == [
        "Your admin shared 1 new or changed skill since you last looked: Price list (new). See them on the Skills page."
    ]
    assert rows[0]["title"] == "Shared skills: 1 new since you last looked"
    assert changes.tags(ws) == {"price-list": "new"}
    assert shared.remove(ws, "price-list") is True
    assert _needs(ws, capsys) == []


def test_arrivals_are_written_into_the_history_once(ws, capsys):
    _relay(ws, {"old": 1})
    _needs(ws, capsys)
    _relay(ws, {"old": 2, "fresh": 1})
    _needs(ws, capsys)
    _needs(ws, capsys)
    assert cli.main(["--dir", str(ws), "history", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)["history"]
    assert sorted((r["name"], r["what"], r["version"], r["who"]) for r in rows) == [
        ("fresh", "arrived", 1, "relay:admin"),
        ("old", "updated", 2, "relay:admin"),
    ]
    assert cli.main(["--dir", str(ws), "history"]) == 0
    assert "fresh: arrived from your admin (by admin)" in capsys.readouterr().out


def test_a_helper_cannot_clear_the_note(ws, capsys, monkeypatch):
    monkeypatch.setattr(cli, "_a_helper_runs_this", lambda: True)
    _relay(ws, {"a": 1})
    _needs(ws, capsys)
    _relay(ws, {"a": 2})
    assert cli.main(["--dir", str(ws), "seen", "--json"]) == 2
    assert len(_needs(ws, capsys)) == 1


def test_the_seen_act_takes_only_its_own_target(ws, capsys, person):
    assert cli.main(["--dir", str(ws), "act", "seen", "skill:admin:x", "--by", "human:Anna", "--json"]) == 2


def test_many_changes_name_five_and_count_the_rest(ws, capsys):
    _relay(ws, {})
    _needs(ws, capsys)
    _relay(ws, {f"s{i}": 1 for i in range(8)})
    text = _needs(ws, capsys)[0]["text"]
    assert text.count("(new)") == 5 and "and 3 more" in text


def test_the_skills_list_tags_new_and_changed_shared_skills(ws, capsys):
    _relay(ws, {})
    _needs(ws, capsys)
    _relay(ws, {"tagged": 1})
    assert changes.tags(ws) == {"tagged": "new"}
    folder = ws / ".agents/skills/tagged"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: tagged\ndescription: x\n---\n", encoding="utf-8")
    (folder / ".orch-shared").write_text("")
    items = {i["name"]: i for i in model.build(ws)["skills"] if i["where"] == "admin"}
    assert items["tagged"]["fresh"] == "new"


def test_a_damaged_seen_copy_shows_every_shared_skill_as_new(ws, capsys):
    _relay(ws, {"a": 1, "b": 2})
    _needs(ws, capsys)
    (ws / changes.SEEN).write_text("not json")
    rows = _needs(ws, capsys)
    assert rows and rows[0]["title"] == "Shared skills: 2 new since you last looked"


def test_the_note_names_skills_as_the_skills_page_does():
    js = (Path(cli.__file__).parent / "web" / "skills.js").read_text(encoding="utf-8")
    page = dict(re.findall(r"(\w+): '([^']+)'", re.search(r"const WORDS = \{(.*?)\};", js, re.DOTALL).group(1)))
    assert page == changes.WORDS
    assert changes.plain_name("crm-notes") == "CRM notes"
    assert changes.plain_name("github_links") == "GitHub links"
    assert changes.plain_name("sales-offer") == "Sales offer"
