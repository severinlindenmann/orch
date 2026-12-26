import json
import os
import subprocess
from pathlib import Path

import pytest

from orch import adapters, cli_leave


@pytest.fixture(autouse=True)
def claude_found(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "detect",
        lambda **_: [{"name": "claude", "label": "Claude", "found": True, "version": None}],
    )


def _git(proj, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", *args], cwd=proj, env=env, capture_output=True, text=True, check=True
    ).stdout


def _snapshot(proj: Path) -> dict[str, bytes]:
    out = {}
    for p in sorted(proj.rglob("*")):
        rel = p.relative_to(proj).as_posix()
        if rel.startswith(".git/") and rel != ".git/info/exclude":
            continue
        if p.is_file() and not p.is_symlink():
            out[rel] = p.read_bytes()
    return out


USER_HOOK = {
    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine", "timeout": 3}]}]},
    "theme": "dark",
}


def test_uninstall_leaves_the_folder_as_it_was(proj, run):
    _git(proj, "init", "-q")
    (proj / "CLAUDE.local.md").write_text("# My notes\n", encoding="utf-8")
    (proj / ".claude/skills/mine").mkdir(parents=True)
    (proj / ".claude/skills/mine/SKILL.md").write_text("mine\n", encoding="utf-8")
    (proj / ".claude/settings.local.json").write_text(
        json.dumps(USER_HOOK, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    before = _snapshot(proj)
    status = _git(proj, "status", "--porcelain", "--untracked-files=all")
    assert run("init")[0] == 0
    assert run("ticket", "new", "Keep me")[0] == 0
    assert (proj / ".claude/skills/orch").exists()
    code, out, _ = run("uninstall")
    assert code == 0
    assert "uv tool uninstall orch-workspace" in out.splitlines()[-2]
    assert "orch home" in out.splitlines()[-1]
    after = _snapshot(proj)
    for rel, data in before.items():
        assert after.get(rel) == data, rel
    extra = sorted(set(after) - set(before))
    assert extra and all(
        x.startswith((".orch/tickets/", ".orch/diag/"))
        or x in (".orch/config.toml", ".orch/ticket-counter.json", ".orch/.gitignore")
        for x in extra
    ), extra
    assert not (proj / ".agents").exists()
    assert not (proj / ".orch/harness").exists() and not (proj / ".orch/run").exists()
    assert (proj / ".orch/.gitignore").is_file()  # kept tickets keep their ignore rules (R5.2)
    now = _git(proj, "status", "--porcelain", "--untracked-files=all").splitlines()
    assert [x for x in now if not x[3:].startswith(".orch/")] == status.splitlines()
    code, out, _ = run("uninstall")
    assert code == 0 and "Nothing to remove." in out


def test_uninstall_after_a_plain_init_deletes_the_files_orch_made(proj, run):
    assert run("init")[0] == 0
    assert run("uninstall")[0] == 0
    assert not (proj / "CLAUDE.local.md").exists()
    assert not (proj / ".claude").exists()
    assert (proj / ".orch/tickets").is_dir()


def test_uninstall_refuses_a_folder_that_is_not_set_up(proj, run):
    code, _, err = run("uninstall")
    assert code != 0 and "not set up" in err


def test_uninstall_keeps_secrets_out_of_git(proj, run):
    _git(proj, "init", "-q")
    assert run("init")[0] == 0
    (proj / ".orch/secrets").mkdir()
    (proj / ".orch/secrets/k").write_text("x", encoding="utf-8")
    assert run("uninstall")[0] == 0
    assert (proj / ".orch/secrets/k").is_file()
    assert (proj / ".orch/.gitignore").is_file()


def test_uninstall_keeps_ignore_rules_while_data_stays(proj, run):
    """R5.2: no secrets folder, but tickets and config stay: .orch/.gitignore stays, so a later `git add -A`
    still leaves the kept tickets and orch's private files (here a message in .orch/inbox/) out of git."""
    _git(proj, "init", "-q")
    assert run("init")[0] == 0
    rules = (proj / ".orch/.gitignore").read_text(encoding="utf-8")
    assert run("ticket", "new", "Private plan")[0] == 0
    assert not (proj / ".orch/secrets").exists()
    assert run("uninstall")[0] == 0
    assert (proj / ".orch/.gitignore").read_text(encoding="utf-8") == rules
    (proj / ".orch/inbox").mkdir(exist_ok=True)
    (proj / ".orch/inbox/m_1.json").write_text("{}", encoding="utf-8")
    _git(proj, "add", "-A")
    staged = _git(proj, "diff", "--cached", "--name-only").splitlines()
    assert not [x for x in staged if x.startswith(".orch/")], staged  # nothing of .orch goes in


def test_uninstall_json(proj, run):
    assert run("init")[0] == 0
    code, out, _ = run("uninstall", "--json")
    d = json.loads(out)
    assert code == 0 and d["ok"] and d["removed"] and ".orch/tickets" in d["kept"]
    assert cli_leave.TOOL in d["remove_orch"]


def test_uninstall_removes_only_the_untouched_check_template(proj, run):
    assert run("init")[0] == 0
    checks = proj / ".orch/checks"
    assert (checks / "_template.json").is_file()  # a new workspace gets its own check folder at init
    assert run("uninstall")[0] == 0
    assert not checks.exists()  # orch's own template, unchanged: gone with the empty folder
    assert run("init")[0] == 0  # an existing workspace: init leaves its checks as they are
    checks.mkdir(parents=True, exist_ok=True)
    (checks / "_template.json").write_text('{"label": "mine"}\n', encoding="utf-8")
    (checks / "gh.json").write_text("{}\n", encoding="utf-8")
    assert run("uninstall")[0] == 0
    assert (checks / "_template.json").read_text(encoding="utf-8") == '{"label": "mine"}\n'
    assert (checks / "gh.json").is_file()  # the workspace's own checks stay


def _team_repo(proj, files: dict[str, str]) -> str:
    _git(proj, "init", "-q")
    for rel, text in {"AGENTS.md": "# Team\n", **files}.items():
        (proj / rel).write_text(text, encoding="utf-8")
    _git(proj, "add", "-A")
    _git(proj, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "team")
    return _git(proj, "status", "--porcelain", "--untracked-files=all")


@pytest.mark.parametrize(
    "files, said",
    [
        ({"CLAUDE.local.md": "# Ours, committed\n"}, "part of your team's files"),  # a team commits it
        ({".gitignore": "*\n!*.md\n!.gitignore\n"}, "your .gitignore lets it in"),  # beats info/exclude
    ],
)
def test_init_and_uninstall_keep_git_status_clean_with_team_files(proj, run, files, said):
    """R1.4/R8.5: a committed CLAUDE.local.md is the team's file, and a new one a `!` line in .gitignore would
    let into git is not made; git status stays as it was through init, doctor and uninstall."""
    status = _team_repo(proj, files)
    before = _snapshot(proj)
    code, out, _ = run("init")
    assert code == 0 and said in out
    assert _git(proj, "status", "--porcelain", "--untracked-files=all") == status
    code, out, _ = run("doctor", "--json")
    row = next(r for r in json.loads(out)["checks"] if r["name"] == "CLAUDE.local.md")
    assert row["ok"] and said in row["fact"]  # left alone on purpose: no "Run: orch init" loop
    assert run("uninstall")[0] == 0
    assert _git(proj, "status", "--porcelain", "--untracked-files=all") == status
    after = _snapshot(proj)
    assert {k: v for k, v in after.items() if not k.startswith(".orch/")} == before


def test_uninstall_prints_no_line_from_an_add_on_stop_hook(proj, capfd, tmp_path, monkeypatch):
    """ORCH-2116: the stop hook of a background add-on ran after its process was already stopped and printed
    'The dashboard was not running.' above the summary; uninstall prints only its own Removed/Kept lines."""
    from orch import addons, cli

    assert cli.main(["init"]) == 0
    mods = tmp_path.parent / f"{tmp_path.name}_mods"
    mods.mkdir()
    (mods / "fakebg.py").write_text("print('The fakebg was not running.')\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(mods))
    addons._save_active(proj, {"fakebg": {}})
    monkeypatch.setattr(addons, "consented", lambda root, name: True)
    man = {"name": "fakebg", "background": True, "run": "fakebg"}
    monkeypatch.setattr(addons, "discover", lambda: {"fakebg": man})
    capfd.readouterr()
    code = cli.main(["uninstall"])
    out = capfd.readouterr().out
    assert code == 0 and "Add-on fakebg" in out
    assert "was not running" not in out


def test_uninstall_drops_this_folders_sign_in_files_and_names_the_orch_home(proj, run):
    """ORCH-3364 (R8.5): the orch home keeps no dashboard sign-in or running row of a removed workspace; the
    folder itself stays (other workspaces share it) and the last line says how to remove it."""
    from orch import addons, dashlogin, pagesession, services
    from orch import home as orch_home

    assert run("init")[0] == 0
    home = addons.home()
    d = orch_home.key_dir(proj)
    pagesession.keep_session(proj, "dashboard", 8420, "c" * 32, "s" * 32)
    assert dashlogin.open_link_session(proj, "Safari on Mac")
    (d / "secret-mine.key").write_text("kept", encoding="utf-8")  # anything else in the key folder stays
    other = str(proj.parent / "Other Workspace")
    services._save(
        [
            {"workspace": str(proj.resolve()), "name": "w", "addon": "dashboard", "pid": 99999999},
            {"workspace": other, "name": "o", "addon": "dashboard", "pid": os.getpid()},  # alive
        ]
    )
    code, out, _ = run("uninstall")
    assert code == 0
    assert not list(d.glob("session-*.key")) and not (d / "dashboard-sessions.json").exists()
    assert (d / "secret-mine.key").read_text(encoding="utf-8") == "kept"
    assert [e["workspace"] for e in services._load()] == [other]
    last = out.splitlines()[-1]
    assert str(home) in last and cli_leave.remove_home_command(home, os.name == "nt") in last
    assert home.is_dir()  # never deleted on its own
    assert "uv tool uninstall orch-workspace" in out.splitlines()[-2]
    d2 = json.loads(run("uninstall", "--json")[1])
    assert d2["orch_home"] == last


@pytest.mark.parametrize(
    "home, windows, cmd",
    [
        (
            r"C:\Users\Jörg Müller\.orch-tool",
            True,
            r"Remove-Item -LiteralPath 'C:\Users\Jörg Müller\.orch-tool' -Recurse -Force",
        ),
        (
            r"C:\Users\o'neil\.orch-tool",
            True,
            r"Remove-Item -LiteralPath 'C:\Users\o''neil\.orch-tool' -Recurse -Force",
        ),
        ("/Users/Jörg Müller/.orch-tool", False, "rm -rf '/Users/Jörg Müller/.orch-tool'"),
        ("/home/ana/.orch-tool", False, "rm -rf /home/ana/.orch-tool"),
    ],
)
def test_the_orch_home_command_quotes_the_path_on_every_os(home, windows, cmd):
    assert cli_leave.remove_home_command(home, windows) == cmd


def test_uninstall_drops_every_setting_kept_for_this_folder_in_the_orch_home(proj, run):
    """ORCH-5144: only permissions.json and copies.json lost this folder's entry. The other files keyed the
    same way kept it for good, so a workspace set up again in the same folder still had the old choices
    (who set the icon and the name, the switches for shared pages and previews, the session mode, "You")."""
    from orch import addons, config

    assert run("init")[0] == 0
    home, key = addons.home(), config._perm_key(proj)
    names = (
        "permissions.json",
        "copies.json",
        "look-set-by.json",
        "profile-set-by.json",
        "shared-pages.json",
        "link-previews.json",
        "session-modes.json",
        "people.json",
    )
    for name in names:
        (home / name).write_text(json.dumps({key: "x", "other": "y"}), encoding="utf-8")
    code, out, _ = run("uninstall")
    assert code == 0
    for name in names:
        assert json.loads((home / name).read_text(encoding="utf-8")) == {"other": "y"}, name
        assert f"{name} in your orch home" in out
