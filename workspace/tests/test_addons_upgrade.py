"""After the install script replaced orch: the add-on packages are gone but the registry still lists them,
or a registered folder is gone. None of that may block the user."""

import json
import os
import sys
from pathlib import Path

import pytest
from test_addons import make_addon, run, uv_calls  # noqa: F401

from orch import addons


def _write_registry(entries):
    p = Path(os.environ["ORCH_HOME"]) / "addons.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(entries), encoding="utf-8")
    return p


OLD = [
    {"name": "dashboard", "source": "built-in", "version": "0.0.0"},
    {"name": "automation", "source": "built-in", "version": "0.0.0"},
]


@pytest.fixture(autouse=True)
def source_metadata(monkeypatch):
    monkeypatch.setattr(addons, "_source_sha", lambda: None)
    monkeypatch.setattr(addons, "_release_title", lambda: None)


@pytest.fixture
def github(monkeypatch):
    monkeypatch.delenv("ORCH_REPO", raising=False)
    monkeypatch.delenv("ORCH_REF", raising=False)
    origin = {"repo": "https://github.com/o/orch", "ref": "develop"}
    monkeypatch.setattr(addons, "_install_origin", lambda: origin)


def _withs(call):
    return [call[i + 1].rsplit("=", 1)[-1] for i, a in enumerate(call) if a == "--with"]


def test_update_installs_every_registered_addon(proj, run, github, uv_calls, monkeypatch):  # noqa: F811
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    _write_registry(OLD)
    code, _, err = run("update")
    assert code == 0, err
    assert _withs(uv_calls[0]) == ["workspace-addons/dashboard", "workspace-addons/automation"]


def test_update_leaves_out_a_folder_that_is_gone(proj, run, github, uv_calls, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    gone = str(tmp_path / "no-such-addon")
    _write_registry([OLD[0], {"name": "mine", "source": gone, "version": "0.1.0"}])
    code, _, err = run("update")
    assert code == 0, err
    assert _withs(uv_calls[0]) == ["workspace-addons/dashboard"] and gone not in uv_calls[0]
    assert "mine was left out" in err and "folder" in err


def test_add_reinstalls_when_the_package_is_gone(proj, run, github, tmp_path, monkeypatch, uv_calls):  # noqa: F811
    """The registry says dashboard is installed, but the install script removed the package."""
    folder = make_addon(tmp_path / "pkgs", name="dashboard")
    eps = {}
    monkeypatch.setattr(addons, "_entry_points", lambda: dict(eps))

    def fake_uv(args):
        uv_calls.append(args)
        sys.path.insert(0, str(folder / "src"))
        eps["dashboard"] = "orch_dashboard"

    monkeypatch.setattr(addons, "run_uv", fake_uv)
    _write_registry(OLD)
    try:
        code, out, err = run("addon", "add", "dashboard", "--yes")
    finally:
        sys.path.remove(str(folder / "src"))
    assert code == 0, err
    assert len(uv_calls) == 1
    assert _withs(uv_calls[0]) == ["workspace-addons/automation", "workspace-addons/dashboard"]
    assert addons.installed_names() == ["automation", "dashboard"]
    assert "dashboard" in addons.active(proj)


def test_after_install_puts_registered_addons_back(proj, run, github, uv_calls, capfd):  # noqa: F811
    assert run("update", "--after-install")[0] == 0 and uv_calls == []  # first install: nothing to do
    p = _write_registry(OLD)
    code, out, err = run("update", "--after-install")
    assert code == 0, err
    assert _withs(uv_calls[0]) == ["workspace-addons/dashboard", "workspace-addons/automation"]
    assert [e["name"] for e in json.loads(p.read_text(encoding="utf-8"))] == ["automation", "dashboard"]
    assert "automation" in out


@pytest.mark.parametrize("registered", [OLD, []])
def test_after_install_restarts_everything_that_runs(proj, run, github, uv_calls, monkeypatch, registered):  # noqa: F811
    """The install script swapped orch before this command ran: comparing the code before and after putting
    the add-ons back finds nothing changed, and every running service stayed on the old release."""
    core = {"orch-workspace": ("new orch", frozenset())}  # already the new one
    with_addons = {**core, "orch-dashboard": ("new dashboard", frozenset({"dashboard"}))}
    monkeypatch.setattr(addons, "_tool_files", lambda: with_addons if uv_calls else core)
    asked = []
    monkeypatch.setattr(
        addons,
        "_restart_updated",
        lambda root=None, only=None, **_: asked.append(only) or ["Restarted: x (y)"],
    )
    _write_registry(registered)
    code, out, err = run("update", "--after-install")
    assert code == 0, err
    assert asked == [None]  # once, and all of them
    assert "Restarted: x (y)" in out


def test_after_install_drops_a_builtin_that_no_longer_ships(proj, run, github, uv_calls):  # noqa: F811
    """An install from an older orch registered 'scheduler' (renamed to automation): the reinstall leaves it
    out and removes it from the registry instead of failing on a missing folder."""
    p = _write_registry([OLD[0], {"name": "scheduler", "source": "built-in", "version": "0.2.0"}])
    code, out, err = run("update", "--after-install")
    assert code == 0, err
    assert _withs(uv_calls[0]) == ["workspace-addons/dashboard"]
    assert "scheduler" not in " ".join(uv_calls[0])
    assert [e["name"] for e in json.loads(p.read_text(encoding="utf-8"))] == ["dashboard"]
    assert "scheduler removed" in out


def test_after_install_with_only_a_dropped_builtin(proj, run, github, uv_calls):  # noqa: F811
    p = _write_registry([{"name": "scheduler", "source": "built-in", "version": "0.2.0"}])
    code, out, err = run("update", "--after-install")
    assert code == 0, err
    assert uv_calls == [] and json.loads(p.read_text(encoding="utf-8")) == []


def test_update_leaves_out_a_builtin_that_no_longer_ships(proj, run, github, uv_calls, monkeypatch):  # noqa: F811
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    _write_registry([OLD[0], {"name": "scheduler", "source": "built-in", "version": "0.2.0"}])
    code, out, err = run("update")
    assert code == 0, err
    assert _withs(uv_calls[0]) == ["workspace-addons/dashboard"]
    assert "scheduler removed" in out


def test_an_unknown_old_name_is_refused_plainly(proj, run, uv_calls, tmp_path, monkeypatch):  # noqa: F811
    (proj / ".orch").mkdir()
    (proj / ".orch/addons.json").write_text('{"active": {"scheduler": {"version": "0.2.0"}}}')
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    (tmp_path / "repo" / "workspace-addons").mkdir(parents=True)
    monkeypatch.setenv("ORCH_REPO", str(tmp_path / "repo"))
    assert addons.active(proj) == {}
    code, _, err = run("addon", "add", "scheduler", "--yes")
    assert code == 2 and "There is no add-on 'scheduler'" in err and "Traceback" not in err, err


def test_install_script_puts_addons_back():
    root = Path(__file__).resolve().parents[2]
    assert "update --after-install" in (root / "install.sh").read_text(encoding="utf-8")
    assert "update --after-install" in (root / "install.ps1").read_text(encoding="utf-8")


# ---------------------------------------------------------------- an add-on removed from the repository
# ORCH-1369: after #1772 removed dashboard-tester, `orch update` on an install that had it failed: the
# running (old) orch still listed it as shipped, so uv was asked for workspace-addons/dashboard-tester, which
# the new source no longer has, and the update was refused. `orch addon remove` refused it too (it was off).

# Every add-on that once shipped in workspace-addons/ and was removed. Removing another one from the
# repository: add its name here (test_every_removed_addon_is_listed fails until then); the tests below then
# prove an install that still lists it updates and can remove it.
REMOVED_ADDONS = ("context", "dashboard-tester", "insights", "scheduler", "sheets")
# Of those, the ones a release still ships: they keep a placeholder package in workspace-addons/<name>.
PLACEHOLDERS = ("dashboard-tester",)


def _old_orch_ships(monkeypatch, *names):
    """The running orch is the OLD one: its own catalog still lists these add-ons."""
    monkeypatch.setattr(addons, "SHIPPED_ADDONS", tuple(sorted({*addons.SHIPPED_ADDONS, *names})))


@pytest.mark.parametrize("gone", REMOVED_ADDONS)
def test_update_drops_an_addon_the_new_source_no_longer_ships(proj, run, github, uv_calls, monkeypatch, gone):  # noqa: F811
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    _old_orch_ships(monkeypatch, gone)
    asked = []

    def catalog(r, at):
        asked.append((r, at))
        return frozenset({"dashboard", "automation"})

    monkeypatch.setattr(addons, "_fetch_source_catalog", catalog)
    p = _write_registry([OLD[0], {"name": gone, "source": "built-in", "version": "0.1.0"}])
    code, out, err = run("update")
    assert code == 0, err
    assert asked == [("https://github.com/o/orch", "develop")]
    assert _withs(uv_calls[0]) == ["workspace-addons/dashboard"]
    assert gone not in " ".join(uv_calls[0])
    assert f"Add-on {gone} removed: it no longer ships with orch." in out
    assert [e["name"] for e in json.loads(p.read_text(encoding="utf-8"))] == ["dashboard"]


def test_update_drops_it_after_uv_says_the_folder_is_gone(proj, run, github, monkeypatch):  # noqa: F811
    """The source catalog could not be read (offline, another host): uv's own error names the missing
    folder, so the update drops that add-on and installs once more without it."""
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    _old_orch_ships(monkeypatch, "dashboard-tester")
    calls = []

    def fake_uv(args):
        calls.append(args)
        if "dashboard-tester" in " ".join(args):
            raise RuntimeError(
                "Failed to build `orch-dashboard-tester @ https://github.com/o/orch/archive/develop.zip`\n"
                "  Caused by: The source distribution has no subdirectory workspace-addons/dashboard-tester"
            )

    monkeypatch.setattr(addons, "run_uv", fake_uv)
    monkeypatch.setattr(addons, "reexec", lambda args: None)
    p = _write_registry([OLD[0], {"name": "dashboard-tester", "source": "built-in", "version": "0.1.0"}])
    code, out, err = run("update")
    assert code == 0, err
    assert len(calls) == 2 and _withs(calls[1]) == ["workspace-addons/dashboard"]
    assert "Add-on dashboard-tester removed: it no longer ships with orch." in out
    assert [e["name"] for e in json.loads(p.read_text(encoding="utf-8"))] == ["dashboard"]


def test_another_uv_failure_still_refuses_the_update(proj, run, github, monkeypatch):  # noqa: F811
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    calls = []

    def fake_uv(args):
        calls.append(args)
        raise RuntimeError("network down")

    monkeypatch.setattr(addons, "run_uv", fake_uv)
    p = _write_registry(OLD)
    code, _, err = run("update")
    assert code == 2 and len(calls) == 1, err
    assert len(json.loads(p.read_text(encoding="utf-8"))) == 2


@pytest.mark.parametrize("shipped", [True, False])
def test_remove_uninstalls_an_addon_that_is_off(proj, run, github, uv_calls, monkeypatch, shipped):  # noqa: F811
    """`orch addon remove <name>` for an add-on that is installed but off here (also one this orch no longer
    ships): it is taken off this computer instead of 'not turned on in this workspace'."""
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    if shipped:
        _old_orch_ships(monkeypatch, "dashboard-tester")
    p = _write_registry([OLD[0], {"name": "dashboard-tester", "source": "built-in", "version": "0.1.0"}])
    code, out, err = run("addon", "remove", "dashboard-tester")
    assert code == 0, err
    assert "dashboard-tester is uninstalled." in out
    assert [e["name"] for e in json.loads(p.read_text(encoding="utf-8"))] == ["dashboard"]
    assert _withs(uv_calls[-1]) == ["workspace-addons/dashboard"]


def test_remove_of_an_unknown_addon_is_still_refused(proj, run, uv_calls):  # noqa: F811
    code, _, err = run("addon", "remove", "never-was")
    assert code == 2 and "not turned on in this workspace" in err and uv_calls == []


def test_a_broken_source_catalog_never_drops_everything():
    assert addons._catalog_names("{}") is None
    assert addons._catalog_names("[]") is None
    assert addons._catalog_names("not json") is None
    assert addons._catalog_names('{"dashboard": {}, "../x": {}}') == frozenset({"dashboard"})


def test_every_removed_addon_is_listed():
    """Rule: an add-on removed from workspace-addons/ must be named in REMOVED_ADDONS, so update and remove
    paths above are proven for installs that still list it (ORCH-1369). One that a release still ships keeps a
    placeholder folder (pyproject.toml only, no src/): the OLD orch runs the install step of `orch update` and
    asks uv for that folder."""
    import subprocess

    top = Path(__file__).resolve().parents[2]
    r = subprocess.run(
        [
            "git",
            "log",
            "--diff-filter=D",
            "--name-only",
            "--format=",
            "--",
            "workspace-addons/*/*/*/orch-addon.toml",
        ],
        cwd=top,
        capture_output=True,
        text=True,
        check=False,
    )
    shallow = subprocess.run(
        ["git", "rev-parse", "--is-shallow-repository"], cwd=top, capture_output=True, text=True, check=False
    ).stdout.strip()
    if r.returncode != 0 or shallow != "false":
        pytest.skip("no full git history here")
    removed = {
        line.split("/")[1]
        for line in r.stdout.splitlines()
        if line.startswith("workspace-addons/")
        and not (top / "workspace-addons" / line.split("/")[1] / "src").is_dir()
    }
    missing = sorted(removed - set(REMOVED_ADDONS))
    assert not missing, f"add-ons removed from the repository but not in REMOVED_ADDONS: {missing}"
    assert not set(REMOVED_ADDONS) & set(addons.SHIPPED_ADDONS)


@pytest.mark.parametrize("name", PLACEHOLDERS)
def test_a_placeholder_is_an_empty_package_orch_never_offers(name):
    import tomllib

    folder = Path(__file__).resolve().parents[2] / "workspace-addons" / name
    assert sorted(p.name for p in folder.iterdir() if not p.name.startswith(".")) == ["pyproject.toml"]
    data = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["name"] == f"orch-{name}"  # what spec() asks uv for
    assert data["project"]["dependencies"] == [] and "entry-points" not in data["project"]
    assert name not in addons.SHIPPED_ADDONS and name not in addons.bundled_manifests()


def test_the_project_step_drops_what_the_old_orch_kept(proj, run, github, uv_calls, monkeypatch):  # noqa: F811
    """A release that still shipped dashboard-tester installed it from the placeholder; the new code's project
    step then takes it off the list with the plain line."""
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    p = _write_registry([OLD[0], {"name": "dashboard-tester", "source": "built-in", "version": "0.1.0"}])
    code, out, err = run("update", "--project-only")
    assert code == 0, err
    assert "Add-on dashboard-tester removed: it no longer ships with orch." in out
    assert [e["name"] for e in json.loads(p.read_text(encoding="utf-8"))] == ["dashboard"]


def test_a_failed_retry_keeps_the_add_on_list(proj, run, github, monkeypatch):  # noqa: F811
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    _old_orch_ships(monkeypatch, "dashboard-tester")

    def fake_uv(args):
        if "dashboard-tester" in " ".join(args):
            raise RuntimeError("has no subdirectory workspace-addons/dashboard-tester")
        raise RuntimeError("network down")

    monkeypatch.setattr(addons, "run_uv", fake_uv)
    p = _write_registry([OLD[0], {"name": "dashboard-tester", "source": "built-in", "version": "0.1.0"}])
    code, _, err = run("update")
    assert code == 2, err
    assert [e["name"] for e in json.loads(p.read_text(encoding="utf-8"))] == ["dashboard", "dashboard-tester"]


def test_a_local_source_placeholder_is_not_an_add_on(proj, run, tmp_path, monkeypatch, uv_calls):  # noqa: F811
    """A source folder that keeps only the placeholder (no src/): the update drops the add-on there too."""
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    src = tmp_path / "src-repo"
    (src / "workspace-addons" / "dashboard-tester").mkdir(parents=True)
    (src / "workspace-addons" / "dashboard-tester" / "pyproject.toml").write_text(
        "[project]\n", encoding="utf-8"
    )
    (src / "workspace-addons" / "dashboard" / "src").mkdir(parents=True)
    monkeypatch.setenv("ORCH_REPO", str(src))
    p = _write_registry([OLD[0], {"name": "dashboard-tester", "source": "built-in", "version": "0.1.0"}])
    code, out, err = run("update")
    assert code == 0, err
    assert "Add-on dashboard-tester removed: it no longer ships with orch." in out
    assert [e["name"] for e in json.loads(p.read_text(encoding="utf-8"))] == ["dashboard"]


# ---------------------------------------------------------------- a removed add-on still on in a workspace
# ORCH-4130: Sheets left orch (owner, 14 Dec). A workspace that had it on loses it on update; the person's own
# sheet files and the add-on's folder under .orch/addons stay.


def _sheets_was_on(proj, tmp_path):
    from orch import skills

    src = tmp_path / "old-skill" / "orch-sheets"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("---\nname: orch-sheets\ndescription: d\n---\nbody\n", encoding="utf-8")
    skills.install_skill(proj, "orch-sheets", src)
    skills.set_block(proj, "sheets", "## orch-sheets\nRead the skill.\n", addon=True)
    addons._save_active(proj, {"sheets": {"version": "0.1.0"}})
    addons.record_consent(proj, "sheets")
    (proj / "sheets").mkdir()
    (proj / "sheets" / "budget.xlsx").write_bytes(b"PK the person's own sheet")
    state = proj / ".orch" / "addons" / "sheets"
    state.mkdir(parents=True)
    (state / "changes.jsonl").write_text("{}\n", encoding="utf-8")
    shares = {
        "budget": {"app": "sheet-budget-a1b2c3", "keys": {"edit": "x", "view": "y"}, "link": "https://p/x"},
        "odd": {"app": "Not A Name; rm -rf", "keys": {"edit": "x"}},
    }
    (state / "shares.json").write_text(json.dumps(shares), encoding="utf-8")
    return state


def test_update_turns_off_a_removed_addon_and_keeps_the_persons_files(proj, tmp_path, monkeypatch):
    from orch import harness

    state = _sheets_was_on(proj, tmp_path)
    monkeypatch.setattr(addons, "discover", lambda *a, **k: {})
    lines = addons._retire_removed(proj)
    assert lines[0] == (
        "The sheets add-on is no longer part of orch and was turned off here. Your files stay as they are."
    )
    # a shared sheet stays online until the person stops it: named with the command, never a key or a link
    assert lines[1] == (
        "Links you shared with it still open until you stop them: orch publish delete sheet-budget-a1b2c3"
    )
    assert "https://" not in "\n".join(lines) and "rm -rf" not in "\n".join(lines) and len(lines) == 2
    assert "sheets" not in addons.listed(proj) and not addons.consented(proj, "sheets")
    assert not (proj / ".orch" / "harness" / "skills" / "orch-sheets").exists()
    assert not harness.block_file(proj, "sheets", True).exists()
    assert "orch-sheets" not in harness.combined(proj)
    assert (proj / "sheets" / "budget.xlsx").read_bytes() == b"PK the person's own sheet"
    assert (state / "changes.jsonl").is_file() and (state / "shares.json").is_file()
    assert addons._retire_removed(proj) == []  # once


@pytest.mark.parametrize("raw", [b"{nope", b"[" * 100_000, b"[]", b'{"a": "x"}', b"x" * 1_000_001])
def test_a_broken_shares_file_does_not_stop_the_update(proj, tmp_path, monkeypatch, raw):
    state = _sheets_was_on(proj, tmp_path)
    (state / "shares.json").write_bytes(raw)
    monkeypatch.setattr(addons, "discover", lambda *a, **k: {})
    assert len(addons._retire_removed(proj)) == 1 and "sheets" not in addons.listed(proj)


def test_a_removed_addon_that_is_still_installed_here_is_left_alone(proj, tmp_path, monkeypatch):
    """A test or dev install that still has the package keeps it until the person turns it off."""
    _sheets_was_on(proj, tmp_path)
    monkeypatch.setattr(addons, "discover", lambda *a, **k: {"sheets": {"name": "sheets"}})
    assert addons._retire_removed(proj) == []
    assert "sheets" in addons.listed(proj)


def test_the_project_step_turns_it_off(proj, run, github, uv_calls, tmp_path, monkeypatch):  # noqa: F811
    _sheets_was_on(proj, tmp_path)
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    _write_registry([OLD[0]])
    code, out, err = run("update", "--project-only")
    assert code == 0, err
    assert "The sheets add-on is no longer part of orch and was turned off here." in out
    assert "orch publish delete sheet-budget-a1b2c3" in out
    assert "sheets" not in addons.listed(proj)
    assert (proj / "sheets" / "budget.xlsx").is_file()


# ORCH-4745: Context left orch (22 Dec). Its saved items are mails and notes, often private: they stay on
# disk and must not show up in git once the add-on, which asked for its own ignore line, is gone.


@pytest.mark.parametrize("own_line", [True, False], ids=["its-own-ignore-line", "only-the-core-lines"])
def test_update_turns_context_off_and_its_items_stay_on_disk_and_out_of_git(
    proj,
    run,  # noqa: F811
    github,
    uv_calls,  # noqa: F811
    tmp_path,
    monkeypatch,
    own_line,
):
    import subprocess

    from orch import harness, skills

    def git(*args):
        r = subprocess.run(["git", *args], cwd=proj, capture_output=True, text=True, check=False)
        return r.returncode, r.stdout

    assert git("init", "-q")[0] == 0
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    assert run("init")[0] == 0
    src = tmp_path.parent / f"{tmp_path.name}_old" / "orch-context"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("---\nname: orch-context\ndescription: d\n---\nbody\n", encoding="utf-8")
    skills.install_skill(proj, "orch-context", src)
    skills.set_block(proj, "context", "## orch-context\nRead the skill.\n", addon=True)
    addons._save_active(proj, {"context": {"version": "0.1.0"}})
    addons.record_consent(proj, "context")
    if own_line:
        assert harness.exclude_set(proj, "addon-context", [".orch/addons/context/"])
    item = proj / ".orch" / "addons" / "context" / "cx_7k3f9q2m4a.md"
    item.parent.mkdir(parents=True)
    text = b"---\nid: cx_7k3f9q2m4a\nkind: mail\n---\nThe person's own mail\n"
    item.write_bytes(text)
    _write_registry([OLD[0]])

    code, out, err = run("update", "--project-only")
    assert code == 0, err
    assert "The context add-on is no longer part of orch and was turned off here." in out
    assert "context" not in addons.listed(proj) and not addons.consented(proj, "context")
    assert not (proj / ".orch" / "harness" / "skills" / "orch-context").exists()
    assert "orch-context" not in harness.combined(proj)

    assert item.read_bytes() == text
    rel = item.relative_to(proj).as_posix()
    assert git("check-ignore", "-q", rel)[0] == 0
    (proj / "seen.txt").write_text("x", encoding="utf-8")  # control: git does list a plain new file
    status = git("status", "--porcelain", "--untracked-files=all")[1]
    assert "seen.txt" in status and "addons/context" not in status
    assert git("add", "-A")[0] == 0
    assert "addons/context" not in git("ls-files")[1]


def test_add_records_an_addon_from_a_shared_install(proj, run, tmp_path, monkeypatch, uv_calls):  # noqa: F811
    """Fleet: one read-only orch for every user of a server, add-ons already in it. A user's own orch folder
    has
    no record of them; adding one records and turns it on, with no reinstall (which would be refused)."""
    folder = make_addon(tmp_path / "pkgs", name="dashboard")
    monkeypatch.setattr(addons, "_entry_points", lambda: {"dashboard": "orch_dashboard"})
    monkeypatch.setattr(addons, "_reinstall_plan", lambda: None)
    monkeypatch.setattr(addons, "_reinstall_anywhere", lambda: False)
    _write_registry([])
    sys.path.insert(0, str(folder / "src"))
    try:
        code, out, err = run("addon", "add", "dashboard", "--yes")
    finally:
        sys.path.remove(str(folder / "src"))
    assert code == 0, err
    assert uv_calls == []
    assert addons.installed_names() == ["dashboard"]
    assert "dashboard" in addons.active(proj)


def test_shared_install_without_the_addon_still_refuses(proj, run, monkeypatch, uv_calls):  # noqa: F811
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    monkeypatch.setattr(addons, "_reinstall_plan", lambda: None)
    monkeypatch.setattr(addons, "_reinstall_anywhere", lambda: False)
    _write_registry([])
    code, out, err = run("addon", "add", "dashboard", "--yes")
    assert code != 0 and "not running from its tool folder" in err
    assert uv_calls == []


def test_add_records_an_addon_from_a_read_only_tool_env(proj, run, tmp_path, monkeypatch, uv_calls):  # noqa: F811
    """A fleet server's shared orch has no installer record, so it reads as a normal install; it is still
    shared when this user may not write to it: the add-on is recorded, never reinstalled (Debian 13 VM)."""
    folder = make_addon(tmp_path / "pkgs", name="dashboard")
    monkeypatch.setattr(addons, "_entry_points", lambda: {"dashboard": "orch_dashboard"})
    monkeypatch.setattr(addons, "_reinstall_plan", lambda: {"kind": "normal", "env": tmp_path, "pin": "/"})
    monkeypatch.setattr(addons, "_tool_env_writable", lambda: False)
    monkeypatch.setattr(addons, "_reinstall_anywhere", lambda: False)
    _write_registry([])
    sys.path.insert(0, str(folder / "src"))
    try:
        code, out, err = run("addon", "add", "dashboard", "--yes")
    finally:
        sys.path.remove(str(folder / "src"))
    assert code == 0, err
    assert uv_calls == []
    assert "dashboard" in addons.active(proj)


def test_read_only_tool_env_without_the_addon_says_who_adds_it(proj, run, tmp_path, monkeypatch, uv_calls):  # noqa: F811
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    monkeypatch.setattr(addons, "_reinstall_plan", lambda: {"kind": "normal", "env": tmp_path, "pin": "/"})
    monkeypatch.setattr(addons, "_tool_env_writable", lambda: False)
    monkeypatch.setattr(addons, "_reinstall_anywhere", lambda: False)
    _write_registry([])
    code, out, err = run("addon", "add", "dashboard", "--yes")
    assert code != 0 and "only its admin can add it" in err
    assert uv_calls == []


# ---------------------------------------------------------------- a Built in add-on stays (ORCH-5452)

BUILT_IN = sorted(
    n for n in addons.MARKETPLACE if n not in addons.CORE_ADDONS and addons.tier_of(n)["tier"] == "built-in"
)


def _entry(name, source="built-in"):
    return {"name": name, "source": source, "version": "0.1.0"}


@pytest.mark.parametrize("verb", ["uninstall", "remove"])
@pytest.mark.parametrize("name", BUILT_IN)
def test_a_built_in_addon_is_never_uninstalled(proj, run, github, uv_calls, verb, name):  # noqa: F811
    """Off here: `uninstall` and a second `remove` both refuse and say how to turn it off elsewhere."""
    p = _write_registry([_entry(name)])
    code, _, err = run("addon", verb, name)
    assert code == 2, err
    assert "you can turn it off, but not remove it" in err and f"orch addon remove {name}" in err
    assert "off here already" in err
    assert uv_calls == [] and [e["name"] for e in json.loads(p.read_text(encoding="utf-8"))] == [name]


def test_a_built_in_addon_that_is_on_names_the_turn_off_command(proj, run, github, uv_calls, monkeypatch):  # noqa: F811
    _write_registry([_entry("usage")])
    monkeypatch.setattr(addons, "listed", lambda root: {"usage": {}})
    code, _, err = run("addon", "uninstall", "usage")
    assert code == 2 and "Turn it off here with: orch addon remove usage" in err, err
    assert uv_calls == []


@pytest.mark.parametrize("verb", ["uninstall", "remove"])
def test_an_addon_from_orch_is_still_uninstalled(proj, run, github, uv_calls, verb):  # noqa: F811
    _write_registry([_entry("usage"), _entry("factory")])
    code, _, err = run("addon", verb, "factory")
    assert code == 0, err
    assert _withs(uv_calls[0]) == ["workspace-addons/usage"] and addons.installed_names() == ["usage"]


@pytest.mark.parametrize("verb", ["uninstall", "remove"])
def test_a_folder_addon_named_like_a_built_in_one_is_still_uninstalled(
    proj,
    run,  # noqa: F811
    github,
    uv_calls,  # noqa: F811
    tmp_path,
    verb,
):
    folder = make_addon(tmp_path / "mine", name="usage")
    _write_registry([_entry("usage", str(folder))])
    code, _, err = run("addon", verb, "usage")
    assert code == 0, err
    assert addons.registry() == []


@pytest.mark.parametrize("verb", ["uninstall", "remove"])
def test_a_built_in_addon_the_source_no_longer_ships_is_still_uninstalled(
    proj,
    run,  # noqa: F811
    github,
    uv_calls,  # noqa: F811
    monkeypatch,
    verb,
):
    """The running orch still lists it as Built in, the source it installs from has dropped it (ORCH-1369)."""
    monkeypatch.setattr(addons, "_fetch_source_catalog", lambda r, at: frozenset({"dashboard"}))
    _write_registry([_entry("dashboard"), _entry("usage")])
    code, _, err = run("addon", verb, "usage")
    assert code == 0, err
    assert addons.installed_names() == ["dashboard"]
