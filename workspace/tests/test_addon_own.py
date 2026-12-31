"""Add-ons made in a workspace (ORCH-4321, Marketplace C): the light kind in .orch/own-addons/<name>/,
`orch addon new`, `orch addon try`, the person's one yes (a helper is refused), the copy that runs, a change
that turns it off until a new yes whose card shows what changed and who changed it."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from orch import addonown, addons, addonsnap, cli, tickets
from orch.errors import Refused

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _git(cwd: Path, *args: str, who: str = "Anna Test") -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": who,
        "GIT_COMMITTER_NAME": who,
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    r = subprocess.run(
        ["git", "-c", "core.autocrlf=false", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return r.stdout.strip()


@pytest.fixture
def run(capfd):
    def _run(*argv):
        code = cli.main(list(argv))
        cap = capfd.readouterr()
        return code, cap.out, cap.err

    return _run


@pytest.fixture
def ws(proj, run, monkeypatch):
    for k in ("ORCH_RUN", "ORCH_ADDON"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)  # this test is the person
    code, _, err = run("init", "--yes")
    assert code == 0, err
    orig = addonsnap._bases  # the test home is no ~/.orch-test folder of a real account: count it as one
    monkeypatch.setattr(addonsnap, "_bases", lambda: [*orig(), addons.guarded_home_of(proj)])
    return proj


PRINTER = '''"""orch printer: a fake printer (state, ink, last documents)."""
import argparse, datetime as dt, json, sys

COMMANDS = ("status", "jobs", "levels", "card", "view")
STATE = {"state": "ready", "model": "HP OfficeJet Pro 9010"}
INK = {"Black": 62, "Cyan": 18, "Magenta": 44, "Yellow": 71}
JOBS = [{"title": "flyer-fr-v3.pdf", "when": "14:02"}, {"title": "price-list-december.pdf", "when": "11:40"}]


def _view(blocks):
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"schema": "orch.addon-view/1", "generated_at": now, "blocks": blocks}


def card():
    return _view([
        {"type": "stat", "label": STATE["model"], "value": STATE["state"], "tone": "good"},
        {"type": "chart", "title": "Ink", "labels": list(INK),
         "series": [{"name": "Ink %", "values": list(INK.values())}]},
        {"type": "list", "title": "Last printed",
         "items": [{"title": j["title"], "subtitle": j["when"]} for j in JOBS]},
    ])


def main(argv=None):
    p = argparse.ArgumentParser(prog="orch printer")
    sub = p.add_subparsers(dest="cmd", required=True)
    for c in COMMANDS:
        sub.add_parser(c).add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    out = {"status": lambda: STATE, "jobs": lambda: {"jobs": JOBS}, "levels": lambda: INK,
           "card": card, "view": card}[a.cmd]()
    print(json.dumps(out) if a.json else out.get("state", json.dumps(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


def _make(run, ws, name="printer") -> Path:
    code, out, err = run("addon", "new", name, "--title", "Ink watch")
    assert code == 0, err
    folder = ws / ".orch" / "own-addons" / name
    (folder / "main.py").write_text(PRINTER, encoding="utf-8")
    _words(folder)
    return folder


def _words(folder: Path) -> None:
    """Its own words instead of the template's (check refuses those)."""
    p = folder / "orch-addon.toml"
    text = p.read_text(encoding="utf-8")
    text = text.replace(
        ": say in one sentence what it shows or does.", ": the printer's state, ink and documents."
    )
    text = text.replace("Say what helpers can do with it (shown in Settings)", "See the printer")
    text = text.replace("Say what helpers cannot do while it is off", "Helpers cannot see the printer")
    p.write_text(text, encoding="utf-8")


def _hash(run) -> str:
    code, out, err = run("addon", "add", "printer", "--preview", "--json")
    assert code == 0, err
    return json.loads(out)["hash"]


# ---------------------------------------------------------------- new, check, try


def test_new_writes_the_light_template_that_checks_and_answers(ws, run):
    code, out, err = run("addon", "new", "printer")
    assert code == 0, err
    folder = ws / ".orch" / "own-addons" / "printer"
    assert sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()) == [
        "main.py",
        "orch-addon.toml",
        "skill/AGENTS-block.md",
        "skill/SKILL.md",
    ]
    code, out, err = run("addon", "check", "./.orch/own-addons/printer")
    assert code == 1 and "still has the template's" in out, out + err
    _words(folder)
    code, out, err = run("addon", "check", "./.orch/own-addons/printer")
    assert code == 0 and "orch ask" in out + err, out + err  # the next step: ask the person, never turn it on
    for args in (["status", "--json"], ["card", "--json"], ["view", "--json"]):
        code, out, err = run("addon", "try", "printer", *args)
        assert code == 0 and "It answered as it should." in out, out + err
    assert "printer" not in addons.active(ws)  # trying turns nothing on


def test_the_next_step_new_prints_works_on_the_untouched_template(ws, run):
    code, out, err = run("addon", "new", "printer")
    assert code == 0, err
    step = next(x for x in out.splitlines() if x.startswith("Try a command: orch "))
    code, out, err = run(*step.removeprefix("Try a command: orch ").split())
    assert code == 0 and "It answered as it should." in out, out + err
    with pytest.raises(Refused, match="template's"):  # turning it on still needs its own words
        addonown.read_folder(ws, "printer")


@pytest.mark.parametrize("extra", [[], ["--json"]])
def test_try_reports_an_unknown_command(ws, run, extra):
    _make(run, ws)
    code, out, err = run("addon", "try", "printer", "nosuch", *extra)
    assert code == 1 and "did not take this command" in out, out + err


def test_try_takes_a_refusal_in_plain_words(ws, run):
    folder = _make(run, ws)
    (folder / "main.py").write_text(
        "import json, sys\nprint(json.dumps({'error': 'The printer is off.'}))\nsys.exit(2)\n", "utf-8"
    )
    code, out, err = run("addon", "try", "printer", "status", "--json")
    assert code == 0 and "The printer is off." in out, out + err


def test_try_takes_the_reason_of_a_card(ws, run):
    """ORCH-6918: the card shows this sentence, so it is a good answer; a refusal without words is not."""
    folder = _make(run, ws)
    for said, code_, words in (("The printer is off.", 0, "as it should"), ("", 1, "Problem:")):
        (folder / "main.py").write_text(
            f"import json, sys\nprint(json.dumps({{'error': {said!r}}}))\nsys.exit(2)\n", "utf-8"
        )
        code, out, err = run("addon", "try", "printer", "card", "--json")
        assert code == code_ and words in out, out + err


@pytest.mark.parametrize("title", ['My "tool"', "C:\\new\\ink", 'Ink "\\" größe'])
def test_new_keeps_a_title_with_quotes_and_backslashes(ws, title):
    base = addonown.scaffold(ws, "printer", title=title)
    m = addons.parse_manifest(base / addons.MANIFEST)
    assert m["dashboard"]["label"] == title
    assert m["home_card"][0]["title"] == title
    assert m["description"].startswith(f"{title}: ")


def test_new_refuses_a_title_with_a_line_break(ws):
    with pytest.raises(Refused, match="plain characters"):
        addonown.scaffold(ws, "printer", title="Ink\nwatch")
    assert not addonown.folder(ws, "printer").exists()


def test_new_refuses_a_taken_or_reserved_name_and_an_existing_folder(ws, run):
    for name in ("ticket", "dashboard", "relay"):
        code, _, err = run("addon", "new", name)
        assert code == 2, name
    assert run("addon", "new", "printer")[0] == 0
    code, _, err = run("addon", "new", "printer")
    assert code == 2 and "is there already" in err


def test_new_from_a_skill_names_it(ws, run):
    sk = ws / ".agents" / "skills" / "printing"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: printing\ndescription: x\n---\n", encoding="utf-8")
    assert run("addon", "new", "printer", "--from-skill", "printing")[0] == 0
    text = (ws / ".orch/own-addons/printer/skill/SKILL.md").read_text(encoding="utf-8")
    assert ".agents/skills/printing/SKILL.md" in text
    code, _, err = run("addon", "new", "other", "--from-skill", "nope")
    assert code == 2 and "no skill nope" in err


def test_try_names_a_home_card_the_dashboard_would_not_draw(ws, run):
    folder = _make(run, ws)
    (folder / "main.py").write_text(PRINTER.replace('"orch.addon-view/1"', '"orch.view/9"'), "utf-8")
    code, out, err = run("addon", "try", "printer", "card", "--json")
    assert code == 1 and "Problem:" in out


@pytest.mark.parametrize(
    ("edit", "words"),
    [
        (lambda f: f.joinpath("pyproject.toml").write_text("[project]\nname='x'\n"), "no pyproject.toml"),
        (lambda f: _toml(f, 'run = "main"', 'run = "printer"'), 'run = "main"'),
        (lambda f: _toml(f, 'skill = "skill"', 'skill = "skill"\nbackground = true'), "background process"),
        (lambda f: _toml(f, 'name = "printer"', 'name = "printers"'), "make them the same"),
        (lambda f: f.joinpath("main.py").unlink(), "main.py"),
    ],
)  # fmt: skip
def test_the_light_kind_refuses_what_it_cannot_have(ws, run, edit, words):
    folder = _make(run, ws)
    edit(folder)
    code, out, err = run("addon", "check", "./.orch/own-addons/printer")
    assert code == 1 and words in out, out


def _toml(folder: Path, old: str, new: str) -> None:
    p = folder / "orch-addon.toml"
    text = p.read_text(encoding="utf-8")
    assert old in text
    p.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_a_link_in_the_folder_is_refused(ws, run, tmp_path):
    folder = _make(run, ws)
    secret = tmp_path / "secret.txt"
    secret.write_text("x", encoding="utf-8")
    try:
        (folder / "extra.txt").symlink_to(secret)
    except OSError:
        pytest.skip("no symlinks here")
    with pytest.raises(Refused, match="link"):
        addonown.card(ws, "printer")


# ---------------------------------------------------------------- the person's yes


def test_a_helper_cannot_turn_it_on(ws, run, monkeypatch):
    _make(run, ws)
    h = _hash(run)
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    code, _, err = run("addon", "add", "printer", "--yes", "--expect", h)
    assert code == 2 and "Only a person turns on" in err
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    for var, val in (("ORCH_RUN", "r_x"), ("ORCH_ADDON", "printer2")):
        monkeypatch.setenv(var, val)
        code, _, err = run("addon", "add", "printer", "--yes", "--expect", h)
        assert code == 2 and "Only a person turns on" in err, var
        monkeypatch.delenv(var)
    assert "printer" not in addons.active(ws)


def test_the_dashboard_add_on_may_pass_the_persons_click(ws, run, monkeypatch):
    _make(run, ws)
    monkeypatch.setenv("ORCH_ADDON", "dashboard")
    code, _, err = run("addon", "add", "printer", "--yes", "--expect", _hash(run))
    assert code == 0, err


def test_yes_alone_is_no_yes_and_the_card_says_what_it_adds(ws, run):
    _make(run, ws)
    code, out, err = run("addon", "add", "printer", "--yes")
    assert code == 2 and "--expect" in err and "A card on Home: Ink watch" in err
    assert "printer" not in addons.active(ws)


@needs_git
def test_turned_on_its_command_page_and_home_card_work_from_the_copy(ws, run):
    _git(ws, "init", "-q")
    _make(run, ws)
    _git(ws, "add", ".orch/own-addons")  # only the add-on: on Windows the skill copies would turn "yours"
    _git(ws, "commit", "-qm", "Add the printer add-on")
    code, out, err = run("addon", "add", "printer", "--yes", "--expect", _hash(run))
    assert code == 0, err
    assert "printer" in addons.active(ws)
    m = addons.discover()["printer"]
    snap = addons.registry()[-1]["source"]
    assert addons.command(m, "status")[:3] == [addons.sys.executable, "-I", str(Path(snap) / "main.py")]
    assert not str(Path(snap)).startswith(
        str(ws) + os.sep
    )  # the copy in the guarded home runs, never the folder
    code, out, err = run("printer", "levels", "--json")
    assert code == 0 and json.loads(out)["Cyan"] == 18, err
    row = next(r for r in addons.listing(ws) if r["name"] == "printer")
    assert row["active"] and row["source"] == "own" and row["own"]["state"] == "on"
    assert row["home_card"][0]["args"] == ["card", "--json"] and row["dashboard"]["label"] == "Ink watch"
    assert row["own"]["made"]["by"] == "Anna Test"
    assert json.loads(addons.activation_path(ws).read_text())["active"]["printer"]["source"] == {
        "own": ".orch/own-addons/printer"
    }


def test_its_process_gets_the_cleaned_environment(ws, run, monkeypatch):
    _make(run, ws)
    assert run("addon", "add", "printer", "--yes", "--expect", _hash(run))[0] == 0
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    env = addons._child_env(ws, "printer")
    assert "ANTHROPIC_API_KEY" not in env and env["ORCH_ADDON"] == "printer"


# ---------------------------------------------------------------- a change needs a new yes


@needs_git
def test_a_teammates_change_turns_it_off_and_the_new_card_shows_who_and_what(ws, run):
    _git(ws, "init", "-q")
    folder = _make(run, ws)
    _git(ws, "add", ".orch/own-addons")  # only the add-on: on Windows the skill copies would turn "yours"
    _git(ws, "commit", "-qm", "Add the printer add-on")
    assert run("addon", "add", "printer", "--yes", "--expect", _hash(run))[0] == 0
    _toml(folder, "network = []", 'network = ["printer.local"]')
    p = folder / "main.py"
    p.write_text(p.read_text(encoding="utf-8").replace('"Cyan": 18', '"Cyan": 5'), encoding="utf-8")
    _git(ws, "commit", "-qam", "Ask the printer itself", who="Ben Other")
    assert "printer" not in addons.active(ws)
    code, _, err = run("printer", "status")
    assert code == 2 and "changed in this workspace since you turned it on" in err
    c = addonown.card(ws, "printer")
    assert c["state"] == "changed" and c["made"]["by"] == "Ben Other" and c["made"]["saved"]
    assert c["changes"]["changed"] == ["main.py", "orch-addon.toml"]
    assert c["changes"]["new_permissions"] == {"network": ["printer.local"]}
    assert any(line.startswith('+INK = {"Black": 62, "Cyan": 5') for line in c["changes"]["diff"])
    text = addonown.card_text(c)
    assert "Last changed by Ben Other" in text and "NEW permission: network: printer.local" in text
    row = next(r for r in addons.listing(ws) if r["name"] == "printer")
    assert row["own"]["state"] == "changed" and not row["active"]
    assert run("addon", "add", "printer", "--yes", "--expect", c["hash"])[0] == 0
    code, out, _ = run("printer", "levels", "--json")
    assert code == 0 and json.loads(out)["Cyan"] == 5


def test_a_change_after_the_card_is_refused(ws, run):
    folder = _make(run, ws)
    h = _hash(run)
    (folder / "main.py").write_text(PRINTER + "\n# more\n", encoding="utf-8")
    code, _, err = run("addon", "add", "printer", "--yes", "--expect", h)
    assert code == 2 and "changed since you read its card" in err


def test_an_uncommitted_change_says_so(ws, run):
    _make(run, ws)
    assert addonown.made_by_text(addonown.made_by(ws, "printer")).startswith("Made in this workspace")


# ---------------------------------------------------------------- names, off, uninstall


def test_the_same_name_from_another_workspace_is_refused(ws, run, tmp_path, monkeypatch):
    _make(run, ws)
    assert run("addon", "add", "printer", "--yes", "--expect", _hash(run))[0] == 0
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    assert run("init", "--yes")[0] == 0
    assert run("addon", "new", "printer")[0] == 0
    _words(other / ".orch" / "own-addons" / "printer")
    with pytest.raises(Refused, match="already on this computer"):
        addonown.turn_on(other, "printer", yes=True, expect=addonown.card(other, "printer")["hash"])
    row = next(r for r in addons.listing(other) if r["name"] == "printer")
    assert row["own"]["state"] == "broken" and "already on this computer" in row["own"]["problem"]
    # the CLI says why (it never falls through to the git-link path)
    code, out, err = run("addon", "add", "printer", "--preview")
    assert code == 0 and "It cannot be turned on here: An add-on named printer" in out, out + err
    code, out, err = run(
        "addon", "add", "printer", "--yes", "--expect", addonown.card(other, "printer")["hash"]
    )
    assert code == 2 and "already on this computer (from another workspace)" in err, out + err
    # the first workspace's add-on never runs here, even when this workspace lists the name as on
    act = other / ".orch" / "addons.json"
    data = json.loads(act.read_text(encoding="utf-8")) if act.exists() else {}
    data.setdefault("addons", {})["printer"] = {"source": {"own": ".orch/own-addons/printer"}}
    act.write_text(json.dumps(data), encoding="utf-8")
    assert "printer" not in addons.active(other)
    code, out, err = run("printer", "status")
    assert code == 2, out + err


def test_the_cards_hash_for_a_name_that_is_not_here_says_so(ws, run):
    """ORCH-4743: not the words about a git link; an add-on orch ships keeps its own answer."""
    for flags in (("--yes", "--expect", "a" * 64), ("--preview",)):
        code, _, err = run("addon", "add", "printer", *flags)
        assert code == 2 and "There is no add-on named printer in this workspace" in err, err
        assert "git link" not in err
    code, _, err = run("addon", "add", "lessons", "--yes", "--expect", "a" * 64)
    assert code == 2 and "no add-on named" not in err, err


def test_off_then_uninstall(ws, run):
    _make(run, ws)
    assert run("addon", "add", "printer", "--yes", "--expect", _hash(run))[0] == 0
    code, _, err = run("addon", "uninstall", "printer")
    assert code == 2 and "Turn it off first" in err
    assert run("addon", "remove", "printer")[0] == 0
    assert addonown.state(ws, "printer") == "off"
    assert run("addon", "uninstall", "printer")[0] == 0
    assert addonown.state(ws, "printer") == "new"
    code, _, err = run("printer", "status")
    assert code == 2 and "Settings, Add-ons, Made here" in err


def test_the_card_shows_hidden_characters_and_puts_the_code_first(ws, run):
    folder = _make(run, ws)
    assert run("addon", "add", "printer", "--yes", "--expect", _hash(run))[0] == 0
    (folder / "a-notes.md").write_text("x\n" * 400, encoding="utf-8")
    p = folder / "main.py"
    p.write_text(p.read_text(encoding="utf-8") + "# \x1b[2J\u202eevil\n", encoding="utf-8")
    c = addonown.card(ws, "printer")
    assert c["changes"]["diff"][0] == "--- a/main.py"
    text = addonown.card_text(c)
    assert "\x1b" not in text and "\u202e" not in text and "<U+001B>" in text and "<U+202E>" in text
    p.write_text(p.read_text(encoding="utf-8") + "x = 1" + " " * 400 + "; import os\n", encoding="utf-8")
    c = addonown.card(ws, "printer")
    assert c["changes"]["diff_cut"] and any("more characters (line cut" in ln for ln in c["changes"]["diff"])


# ---------------------------------------------------------------- file manager files, doctor, rule area


def _on(run, ws) -> Path:
    folder = _make(run, ws)
    assert run("addon", "add", "printer", "--yes", "--expect", _hash(run))[0] == 0
    return folder


def test_files_the_file_manager_writes_do_not_turn_it_off_and_a_code_change_still_does(ws, run):
    folder = _on(run, ws)
    (folder / "docs").mkdir()
    for d in (folder, folder / "docs"):
        for name in (".DS_Store", "desktop.ini", "Desktop.ini", "Thumbs.db"):
            (d / name).write_bytes(b"\x00\x01Bud1")
    assert addonown.state(ws, "printer") == "on" and "printer" in addons.active(ws)
    code, out, err = run("printer", "status")
    assert code == 0 and "ready" in out, err
    # and they never reach the copy that runs
    kept = sorted(addonsnap.read_tree(folder))
    assert "main.py" in kept and not [k for k in kept if k.split("/")[-1].lower() in addonsnap.SKIP_FILES]
    (folder / "notes.txt").write_text("another file is still a change", encoding="utf-8")
    assert addonown.state(ws, "printer") == "changed"
    (folder / "notes.txt").unlink()
    assert addonown.state(ws, "printer") == "on"
    p = folder / "main.py"
    p.write_text(p.read_text(encoding="utf-8").replace('"Cyan": 18', '"Cyan": 5'), encoding="utf-8")
    assert addonown.state(ws, "printer") == "changed" and "printer" not in addons.active(ws)
    code, _, err = run("printer", "status")
    assert code == 2 and "changed in this workspace since you turned it on" in err


def test_doctor_has_no_row_for_a_working_one_and_one_for_a_main_py_that_cannot_load(ws, run):
    from orch import cli_leave

    folder = _on(run, ws)
    assert cli_leave.addon_checks(ws) == []
    p = folder / "main.py"
    p.write_text("import no_such_module_orch_5455\n" + p.read_text(encoding="utf-8"), encoding="utf-8")
    assert run("addon", "add", "printer", "--yes", "--expect", _hash(run))[0] == 0
    rows = cli_leave.addon_checks(ws)
    assert len(rows) == 1 and not rows[0]["ok"], rows
    text = json.dumps(rows[0])
    assert "cannot be loaded" in text and "no_such_module_orch_5455" in text
    assert ".orch/own-addons/printer/main.py" in text and "installs it again" not in text


def test_its_rule_area_gives_its_line_and_its_past(ws, run):
    from orch import rulelog

    folder = _make(run, ws)
    p = folder / "main.py"
    code = p.read_text(encoding="utf-8")
    code = code.replace('"levels", "card", "view")', '"levels", "card", "view", "now", "past")')
    code = code.replace(
        '"card": card, "view": card}',
        '"card": card, "view": card, "now": lambda: {"line": "Prints in black only"},\n'
        '           "past": lambda: [{"at": "2026-01-02T03:04:05Z", "what": "Colour off", "by": "Anna"}]}',
    )
    code = code.replace('out.get("state", json.dumps(out))', "json.dumps(out)")
    p.write_text(code, encoding="utf-8")
    with (folder / "orch-addon.toml").open("a", encoding="utf-8") as f:
        f.write('\n[rule_area]\nid = "printing"\nlabel = "What helpers may print"\n')
        f.write('now = ["now", "--json"]\npast = ["past", "--json"]\n')
    assert run("addon", "add", "printer", "--yes", "--expect", _hash(run))[0] == 0
    area = next(a for a in rulelog.areas(ws) if a["id"] == "printing")
    assert area["label"] == "What helpers may print" and area["now"] == "Prints in black only"
    rulelog.import_past(ws)  # a read may have taken its older changes in already: once either way
    rows = rulelog.read(ws, limit=50)
    assert [r.get("imported") for r in rows if r.get("what") == "Colour off"] == [True], rows


def test_a_folder_or_link_with_a_file_manager_name_is_still_checked(ws, run):
    folder = _on(run, ws)
    hidden = folder / "Thumbs.db"
    hidden.mkdir()
    (hidden / "extra.py").write_text("x = 1\n", encoding="utf-8")
    assert "Thumbs.db/extra.py" in addonsnap.read_tree(folder)
    assert addonown.state(ws, "printer") == "changed"
    (hidden / "extra.py").unlink()
    hidden.rmdir()
    try:
        (folder / ".DS_Store").symlink_to(folder / "main.py")
    except OSError:
        pytest.skip("no symlinks here")
    with pytest.raises(Refused, match="link or a special file"):
        addonsnap.read_tree(folder)
