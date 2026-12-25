"""ORCH-4795: Insights is part of Usage and Skills now (orch/addonmoved.py). What an update does in a
workspace that had it: nothing is lost, nothing is turned on by itself, and one that had only Insights gets
one row on Home."""

import json
import sys

import pytest

from orch import addonmoved, addons, needs

pytestmark = pytest.mark.real_bundle  # the manifests orch ships say what took its place
TITLE = "Insights is now part of Usage."
TEXT = "Turn on Usage to see your numbers again. It sets no limits and switches no accounts until you say so."


@pytest.fixture(autouse=True)
def installed(monkeypatch):
    """Nothing is installed but what a test says."""
    found = {}
    monkeypatch.setattr(addons, "discover", lambda *a, **k: found)
    return found


def _on(proj, *names):
    addons._save_active(proj, {n: {"version": "0.1.0"} for n in names})
    for n in names:
        addons.record_consent(proj, n)


def _had_insights(proj, *others):
    """Insights on, with its record, its settings and an open health check proposal."""
    _on(proj, "insights", *others)
    kept = {
        proj / ".orch" / "config.toml": b"[insights]\nshare_names = false\n\n[record]\nkeep_days = 30\n",
        proj / ".orch" / "insights" / "proposals" / "pr_abcd1234.json": b'{"id": "pr_abcd1234"}\n',
        proj / ".orch" / "record" / "counts" / "2026-12-20.json": b"{}\n",
    }
    for p, body in kept.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)
    return kept


def _home(proj):
    return [r for r in needs.core_rows(proj) if r.get("kind") == addonmoved.KIND]


def test_only_insights_gets_one_row_and_loses_nothing(proj):
    kept = _had_insights(proj)
    lines = addons._retire_removed(proj)
    assert lines == [
        f"{TITLE} Your files stay as they are.",
        f"{TEXT} Turn it on: orch addon add usage",
    ]
    assert addons.listed(proj) == {} and not addons.consented(proj, "insights")
    assert not addons.consented(proj, "usage")  # never turned on by itself
    assert {p: p.read_bytes() for p in kept} == kept
    (row,) = _home(proj)
    assert (row["title"], row["text"], row["cli"]) == (TITLE, TEXT, "orch addon add usage")
    assert row["turn_on"] == {"name": "usage", "label": "Usage", "old": "insights"} and row["ticket"] is None
    assert addons._retire_removed(proj) == [] and len(_home(proj)) == 1  # the next update adds nothing


@pytest.mark.parametrize("others", [("usage",), ("usage", "skills")])
def test_with_usage_on_there_is_nothing_to_do(proj, others):
    _had_insights(proj, *others)
    assert addons._retire_removed(proj) == [f"{TITLE} Your files stay as they are."]
    assert _home(proj) == [] and set(addons.listed(proj)) == set(others)


def test_a_workspace_without_insights_sees_no_change(proj):
    _on(proj, "skills")
    assert addons._retire_removed(proj) == [] and _home(proj) == []
    assert not (proj / ".orch" / "addons" / "insights").exists()


def test_listed_but_never_turned_on_here_asks_nothing(proj):
    """A list that came with a git clone is a wish: this person never had the numbers."""
    addons._save_active(proj, {"insights": {"version": "0.1.0"}})
    addons._retire_removed(proj)
    assert "insights" not in addons.listed(proj) and _home(proj) == []


def test_not_now_is_for_good(proj, run):
    _had_insights(proj)
    addons._retire_removed(proj)
    code, out, err = run("addon", "dismiss", "insights")
    assert code == 0 and "Settings, Add-ons" in out, err
    assert _home(proj) == []
    _on(proj, "insights")  # e.g. an older orch turned it on again
    code, _, err = run("addon", "dismiss", "sheets")
    assert code == 2 and "no row about sheets" in err


def test_turning_usage_on_answers_the_row_for_good(proj):
    _had_insights(proj)
    addons._retire_removed(proj)
    _on(proj, "usage")
    assert _home(proj) == []
    addonmoved.turned_on(proj, "usage")
    _on(proj)  # off again later
    assert _home(proj) == []


@pytest.mark.parametrize("raw", [b"{nope", b"[]", b'{"to": 4}', b'{"to": "relay"}', b"[" * 100_000])
def test_a_broken_note_shows_no_row_and_stops_nothing(proj, raw):
    f = proj / ".orch" / "addons" / "insights" / "moved.json"
    f.parent.mkdir(parents=True)
    f.write_bytes(raw)
    assert _home(proj) == []


@pytest.mark.parametrize("skills_on", [True, False])
def test_the_weekly_health_check_stops_only_where_skills_is_off(
    proj, installed, monkeypatch, tmp_path, skills_on
):
    from orch import tickets

    t = tickets.create(proj, "Workspace health check", "human:a")
    t["ext"] = {"automation": {"next_run": "2026-12-28T07:00:00Z"}}
    tickets.save(proj, t)
    _had_insights(proj, "usage", "automation", *(["skills"] if skills_on else []))
    (proj / ".orch" / "insights" / "checkups.json").write_text(json.dumps({"weekly_ticket": t["id"]}))
    log = tmp_path / "asked.json"
    tool = tmp_path / "tool.py"
    tool.write_text(f"import json, sys\nopen({str(log)!r}, 'w').write(json.dumps(sys.argv[1:]))\n")
    installed["automation"] = {"name": "automation"}
    monkeypatch.setattr(addons, "command", lambda m, *a: [sys.executable, str(tool), *a])
    monkeypatch.setattr(addons, "_child_env", lambda root, name: None)
    lines = addons._retire_removed(proj)
    if skills_on:
        assert len(lines) == 1 and not log.exists()
    else:
        assert lines[1] == (
            "The weekly health check stopped: it is part of Skills, which is off here. "
            "Turn it on: orch addon add skills"
        )
        assert json.loads(log.read_text()) == ["repeat", t["id"], "--off", "--json"]


def test_the_old_commands_work_for_one_release_and_name_the_new_one(proj, monkeypatch, capsys):
    from orch import cli

    ran = []
    monkeypatch.setattr(addons, "dispatch", lambda root, name, argv: ran.append((name, argv)) or 0)
    _on(proj, "usage", "skills")
    for argv, to in (
        (["week", "--json"], "usage"),
        (["checkup", "list"], "skills"),
        (["propose", "d.json"], "skills"),
    ):
        assert cli.main(["insights", *argv]) == 0
        cap = capsys.readouterr()
        assert cap.err.strip() == f"`orch insights {argv[0]}` is `orch {to} {argv[0]}` now." and cap.out == ""
        assert ran[-1] == (to, argv)
    assert cli.main(["insights", "open"]) == 2  # no such command now: says where it went
    assert "part of Skills and Usage now" in capsys.readouterr().err
    _on(proj, "skills")
    assert cli.main(["insights", "week"]) == 2 and len(ran) == 3
    err = capsys.readouterr().err
    assert "`orch usage week` now" in err and "orch addon add usage" in err


@pytest.mark.parametrize(
    "bad",
    [
        {"Bad Name": {}},
        {"old": {"run": "x"}},
        {"old": {"commands": ["--yes"]}},
        {"old": {"commands": "week"}},
        {"old": {"title": "x" * 61}},
        {"old": {"text": "x" * 201}},
        {},
        [],
    ],
)
def test_a_manifest_says_it_in_the_contracts_shape_only(bad):
    with pytest.raises(addons.Refused):
        addons._check_replaces({"replaces": bad})
