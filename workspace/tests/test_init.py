import json
import os
import sys
from pathlib import Path

import pytest

from orch import adapters, harness, safegit, skills


@pytest.fixture(autouse=True)
def claude_found(monkeypatch):
    """Claude is on this machine (the files entry of a found agent is applied; CI has none)."""
    monkeypatch.setattr(
        adapters,
        "detect",
        lambda **_: [{"name": "claude", "label": "Claude", "found": True, "version": None}],
    )


def _git(proj, *args):
    import subprocess

    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", *args], cwd=proj, env=env, capture_output=True, text=True, check=True
    ).stdout


def _git_repo(proj):
    _git(proj, "init", "-q")
    _git(proj, "config", "user.email", "t@example.com")
    _git(proj, "config", "user.name", "t")


def _no_known_tools(monkeypatch):
    """A faked win32 on another system breaks shutil.which; init's check folder asks which tools are here."""
    from orch import health

    monkeypatch.setattr(health, "known_recipes", lambda: [])
    monkeypatch.setattr(health, "helper_recipes", lambda: [])  # init --yes asks if a found tool is signed in


def test_init_creates_everything(proj, run):
    code, out, _ = run("init")
    assert code == 0
    assert "name: orch" in (proj / ".orch/harness/skills/orch/SKILL.md").read_text(encoding="utf-8")
    assert not (proj / ".orch/harness/skills/orch/AGENTS-block.md").exists()
    assert (proj / ".agents/skills/orch/SKILL.md").is_file()  # through the link
    assert (proj / ".claude/skills/orch/SKILL.md").is_file()
    assert "orch" in (proj / ".orch/harness/AGENTS.orch.md").read_text(encoding="utf-8")
    local = (proj / "CLAUDE.local.md").read_text(encoding="utf-8")
    assert "@.orch/harness/AGENTS.orch.md" in local and "@AGENTS.md" not in local  # the team has no AGENTS.md
    assert not (proj / "AGENTS.md").exists() and not (proj / "CLAUDE.md").exists()
    assert not (proj / ".gitignore").exists()
    assert (proj / ".orch/tickets").is_dir()


def test_fresh_init_in_a_git_repo_leaves_git_status_clean(proj, run):
    _git_repo(proj)
    (proj / "AGENTS.md").write_text("# Team rules\n", encoding="utf-8")
    (proj / ".gitignore").write_text("node_modules\n", encoding="utf-8")
    _git(proj, "add", "-A")
    _git(proj, "commit", "-qm", "base")
    assert run("init")[0] == 0
    # .orch/tickets, config.toml are the team's workspace state; everything of the harness is invisible
    status = _git(proj, "status", "--porcelain", "--untracked-files=all").splitlines()
    names = [x[3:] for x in status]
    assert not any(
        n.startswith((".agents", ".claude", ".orch/harness")) or n == "CLAUDE.local.md" for n in names
    )
    assert (proj / "AGENTS.md").read_text(encoding="utf-8") == "# Team rules\n"
    assert (proj / ".gitignore").read_text(encoding="utf-8") == "node_modules\n"
    assert "@AGENTS.md" in (proj / "CLAUDE.local.md").read_text(
        encoding="utf-8"
    )  # team AGENTS.md, no CLAUDE.md
    ex = (proj / ".git/info/exclude").read_text(encoding="utf-8")
    assert "/.agents/skills/orch\n" in ex and "/.claude/skills/orch\n" in ex and "/CLAUDE.local.md" in ex
    assert run("init")[0] == 0  # again: same result, one block
    assert (proj / ".git/info/exclude").read_text(encoding="utf-8") == ex


def test_a_colleague_clone_without_orch_sees_no_orch_files(proj, run, tmp_path_factory):
    _git_repo(proj)
    (proj / "AGENTS.md").write_text("# Team rules\n", encoding="utf-8")
    assert run("init")[0] == 0
    _git(proj, "add", "-A")
    _git(proj, "commit", "-qm", "work")
    tracked = _git(proj, "ls-files").split()
    assert not any(
        t.startswith((".agents", ".claude", ".orch/harness")) or t == "CLAUDE.local.md" for t in tracked
    )
    clone = tmp_path_factory.mktemp("colleague") / "c"
    _git(proj, "clone", "-q", str(proj), str(clone))
    files = sorted(
        p.relative_to(clone).as_posix()
        for p in clone.rglob("*")
        if p.is_file() and ".git/" not in p.as_posix()
    )
    assert "AGENTS.md" in files
    assert not [f for f in files if "harness" in f or f.startswith((".agents", ".claude")) or "CLAUDE" in f]


def test_init_keeps_user_files_and_is_idempotent(proj, run):
    (proj / "AGENTS.md").write_text("# Mine\nhello\n", encoding="utf-8")
    (proj / "CLAUDE.md").write_text("# Claude\n", encoding="utf-8")
    (proj / "CLAUDE.local.md").write_text("my private notes\n", encoding="utf-8")
    (proj / ".gitignore").write_text("node_modules\n", encoding="utf-8")
    assert run("init")[0] == 0
    names = ("AGENTS.md", "CLAUDE.md", "CLAUDE.local.md", ".gitignore")
    first = {n: (proj / n).read_text(encoding="utf-8") for n in names}
    assert run("init")[0] == 0
    assert first == {n: (proj / n).read_text(encoding="utf-8") for n in names}
    assert first["AGENTS.md"] == "# Mine\nhello\n" and first["CLAUDE.md"] == "# Claude\n"
    assert first[".gitignore"] == "node_modules\n"
    local = first["CLAUDE.local.md"]
    assert local.startswith("my private notes\n") and local.count("orch:begin local") == 1
    assert "@AGENTS.md" not in local  # the team's CLAUDE.md is there: Claude reads it already


def test_no_git_same_layout_without_exclude(proj, run):
    assert run("init")[0] == 0
    assert not (proj / ".git").exists()
    assert (proj / ".agents/skills/orch/SKILL.md").is_file() and (proj / "CLAUDE.local.md").is_file()


def test_the_orch_block_is_in_the_start_prompt_of_a_non_claude_agent(proj, run):
    from orch import harness, runs

    assert run("init")[0] == 0
    assert "orch" in harness.start_text(proj)
    runs_mod_plan = runs.plan
    t = run("ticket", "new", "x", "--json")[1]
    import json

    tid = json.loads(t)["id"]
    plan_codex = runs_mod_plan(proj, tid, agent="codex")
    assert harness.start_text(proj)[:40] in plan_codex["prompt"]
    plan_claude = runs_mod_plan(proj, tid, agent="claude")
    assert harness.start_text(proj)[:40] not in plan_claude["prompt"]


def test_windows_copy_fallback_is_kept_in_sync(proj, run, monkeypatch):
    from orch import harness

    def no_links(link, target):
        harness._copy_dir(target, link)

    monkeypatch.setattr(harness, "_link_dir", no_links)
    assert run("init")[0] == 0
    cp = proj / ".agents/skills/orch"
    assert cp.is_dir() and not cp.is_symlink() and (cp / harness.COPY_MARK).is_file()
    (proj / ".orch/harness/skills/orch/SKILL.md").write_text("changed", encoding="utf-8")
    assert run("init")[0] == 0
    assert (cp / "SKILL.md").read_text(encoding="utf-8") == "changed" or "name: orch" in (
        cp / "SKILL.md"
    ).read_text(encoding="utf-8")


def test_does_not_replace_a_users_own_orch_folder(proj, run):
    (proj / ".agents/skills/orch").mkdir(parents=True)
    (proj / ".agents/skills/orch/SKILL.md").write_text("mine", encoding="utf-8")
    code, _, err = run("init")
    assert code == 2 and "not orch's" in err
    assert (proj / ".agents/skills/orch/SKILL.md").read_text(encoding="utf-8") == "mine"


def test_replaces_a_marker_less_copy_of_an_older_orch(proj, run):
    assert run("init")[0] == 0
    d = proj / ".agents/skills/orch-dashboard"
    d.mkdir(parents=True)
    old_text = "---\nname: orch-dashboard\ndescription: older\n---\nolder text"
    (d / "SKILL.md").write_text(old_text, encoding="utf-8")
    target = proj / ".orch/harness/skills/orch-dashboard"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("---\nname: orch-dashboard\n---\nnew", encoding="utf-8")
    harness.link_skill(proj, ".agents/skills", "orch-dashboard")
    assert (d / "SKILL.md").read_text(encoding="utf-8").endswith("new")
    kept = list((proj / ".orch/harness/replaced-skills").glob("orch-dashboard-*/SKILL.md"))
    assert kept and "older text" in kept[0].read_text(encoding="utf-8")


def test_users_own_orch_dash_folder_is_still_refused(proj, run):
    assert run("init")[0] == 0
    d = proj / ".agents/skills/orch-mine"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("mine", encoding="utf-8")
    (proj / ".orch/harness/skills/orch-mine").mkdir(parents=True)
    with pytest.raises(harness.Refused):
        harness.link_skill(proj, ".agents/skills", "orch-mine")
    assert (d / "SKILL.md").read_text(encoding="utf-8") == "mine"


@pytest.mark.skipif(sys.platform == "win32", reason="symlink setup")
def test_harness_folder_linked_outside_is_refused(proj, run, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside2")
    (proj / ".orch").mkdir()
    os.symlink(outside, proj / ".orch" / "harness", target_is_directory=True)
    code, _, err = run("init")
    assert code == 2 and list(outside.iterdir()) == []


def test_share_with_team_on_and_off(proj, run):
    from orch import harness

    (proj / "AGENTS.md").write_text("# Team rules\n", encoding="utf-8")
    assert run("init")[0] == 0
    harness.share_on(proj)
    harness.share_on(proj)  # twice: still one block
    t = (proj / "AGENTS.md").read_text(encoding="utf-8")
    assert (
        t.startswith("# Team rules\n") and t.count("orch:begin share") == 1 and "If it does not, ignore" in t
    )
    assert "AGENTS.md merge=union" in (proj / ".gitattributes").read_text(encoding="utf-8")
    assert harness.share_state(proj)
    other = proj.parent / (proj.name + "_other")
    other.mkdir()
    (other / "AGENTS.md").write_text("# Team rules\n", encoding="utf-8")
    harness.share_on(other)
    assert (other / "AGENTS.md").read_text(encoding="utf-8") == t  # same text for everyone
    harness.share_off(proj)
    assert (proj / "AGENTS.md").read_text(encoding="utf-8") == "# Team rules\n"
    assert not (proj / ".gitattributes").exists() and not harness.share_state(proj)


def test_existing_claude_skills_folder_gets_per_skill_links(proj, run):
    (proj / ".claude/skills/mine").mkdir(parents=True)
    (proj / ".claude/skills/mine/SKILL.md").write_text("x", encoding="utf-8")
    assert run("init")[0] == 0
    assert (proj / ".claude/skills/mine/SKILL.md").is_file()
    assert (proj / ".claude/skills/orch/SKILL.md").is_file()
    link = (
        proj / ".claude/skills/orch"
    )  # a symlink; on Windows a copy marked as orch's (no links there, #438)
    is_link = link.is_symlink() or (os.name == "nt" and (link / ".orch-copy").is_file())
    assert not (proj / ".claude/skills").is_symlink() and is_link


def test_all_packaged_skills_have_front_matter():
    root = skills.packaged_skills_dir()
    assert sorted(p.name for p in root.iterdir() if p.is_dir()) == [
        "orch",
        "orch-addon-maker",
        "orch-diagnose",
        "orch-github",
    ]
    builtin = Path(skills.__file__).parent / "builtin"  # publish and relay: built-in add-ons
    dirs = {n: root / n for n in ("orch", "orch-addon-maker", "orch-diagnose", "orch-github")} | {
        f"orch-{n}": builtin / n / "skills" / f"orch-{n}" for n in ("publish", "relay")
    }
    for n, d in dirs.items():
        text = (d / "SKILL.md").read_text(encoding="utf-8")
        assert text.startswith(f"---\nname: {n}\ndescription: ")
        assert (d / "AGENTS-block.md").is_file()


@pytest.mark.skipif(sys.platform == "win32", reason="symlink")
def test_unix_symlink_is_relative(proj, run):
    assert run("init")[0] == 0
    assert os.readlink(proj / ".claude/skills/orch") == os.path.join(
        "..", "..", ".orch", "harness", "skills", "orch"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="symlink setup")
def test_refuses_skills_dir_pointing_outside(proj, run, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (proj / ".agents").mkdir()
    os.symlink(outside, proj / ".agents" / "skills", target_is_directory=True)
    code, _, err = run("init")
    assert code == 2 and "outside" in err
    assert list(outside.iterdir()) == []


def test_init_says_what_it_linked_and_what_is_next(proj, run):
    code, out, _ = run("init", "--json")
    said = json.loads(out)["details"]
    assert code == 0 and any(x.startswith("Linked for: Claude") for x in said)
    assert "Your helper is allowed to work in this folder." in said


def test_init_prints_the_short_text_and_doctor_the_facts(proj, run):
    """ORCH-4900: a few short lines; the long facts moved to orch doctor."""
    assert run("init", "--code", "MP")[0] == 0
    out = run("init")[1].splitlines()
    assert out[0] == "orch is ready in this folder."
    assert "Tickets     .orch/tickets/ (stay on this computer), keys MP-1, MP-2, ..." in out
    assert "Details: orch doctor" == out[-2] and out[-1] == 'Next: orch ticket new "<title>"'
    assert not [x for x in out if x.startswith(("Skill", "Ticket keys", "Permissions", "Linked for"))], out
    facts = run("doctor")[1]
    assert "ok       Ticket keys MP-1, MP-2" in facts and "ok       Permissions auto: helpers" in facts
    assert "Your helper is allowed to work in this folder." in facts


def test_no_agent_found_links_nothing(proj, run, monkeypatch):
    monkeypatch.setattr(adapters, "detect", lambda **_: [])
    code, out, _ = run("init")
    assert code == 0 and "Linked for" not in out
    assert not (proj / ".claude").exists() and not (proj / "CLAUDE.local.md").exists()
    assert (proj / ".agents/skills/orch/SKILL.md").is_file()


def test_codex_only_needs_only_agents_md(proj, run, monkeypatch):
    monkeypatch.setattr(
        adapters, "detect", lambda **_: [{"name": "codex", "label": "Codex", "found": True, "version": None}]
    )
    code, out, _ = run("init")
    assert code == 0 and "Linked for" not in out and not (proj / "CLAUDE.local.md").exists()
    # Codex reads .agents/skills itself; its orch text comes in the start prompt
    assert (proj / ".agents/skills/orch/SKILL.md").is_file() and not (proj / ".claude").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="symlink")
def test_files_entries_come_from_the_data(proj, monkeypatch):
    reg = adapters._registry()
    monkeypatch.setitem(
        reg["codex"],
        "files",
        {"instructions_link": {"OTHER.md": "@AGENTS.md"}, "skills_link": ".other/skills"},
    )
    monkeypatch.setattr(
        adapters, "detect", lambda **_: [{"name": "codex", "label": "Codex", "found": True, "version": None}]
    )
    skills.set_block(proj, "orch", "x")
    assert skills.apply_agent_files(proj) == ["Codex"]
    assert (proj / "OTHER.md").is_file() and not (proj / "AGENTS.md").exists()
    assert (proj / ".other/skills").is_dir() or not (proj / ".orch/harness/skills").exists()


def test_recommended_turns_on_marked_addons_or_none(proj, run, monkeypatch):
    from orch import addons, init

    rows = [
        {"name": "a1", "recommended": True, "active": False},
        {"name": "a2", "recommended": True, "active": False},
        {"name": "a3", "recommended": False, "active": False},
    ]
    monkeypatch.setattr(addons, "listing", lambda root: rows)
    monkeypatch.setattr(addons, "shipped_recommended", lambda fetch=True: {})
    man = {"name": "x", "version": "1", "description": "d", "background": False}
    monkeypatch.setattr(addons, "discover", lambda: {r["name"]: man | {"name": r["name"]} for r in rows})
    seen = []
    monkeypatch.setattr(addons, "add", lambda root, n, yes=False: seen.append(n))
    assert init.recommended(proj, yes=True) == ["a1", "a2"] and seen == ["a1", "a2"]
    seen.clear()
    with pytest.raises(skills.Refused):  # not asked and no --yes: nothing happens
        init.recommended(proj, yes=False, interactive=False)
    assert seen == []


def test_recommended_prompt_shows_each_description_once_and_no_next_per_addon(proj, monkeypatch, capsys):
    """ORCH-1875: after "Turn these on? y" the descriptions came again, plus one "Next:" per add-on."""
    import io

    from orch import addons, init

    rows = [{"name": n, "recommended": True, "active": False} for n in ("a1", "a2")]
    monkeypatch.setattr(addons, "listing", lambda root: rows)
    monkeypatch.setattr(addons, "shipped_recommended", lambda fetch=True: {})
    man = {"version": "1", "description": "Shows things.", "background": False}
    mans = {r["name"]: man | {"name": r["name"]} for r in rows}
    monkeypatch.setattr(addons, "discover", lambda: mans)

    def add(root, n, yes=False):
        print(addons.consent_text(mans[n], False))
        print(f"{n} is turned on in this workspace.\nNext: orch addon list")
        if n == "a2":
            print("Started: a2")

    monkeypatch.setattr(addons, "add", add)
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\n"))
    assert init.recommended(proj, interactive=True) == ["a1", "a2"]
    err = capsys.readouterr().err
    assert err.count("Shows things.") == 2  # once per add-on, before the question only
    assert err.index("Turn these on?") > err.rindex("Shows things.")
    assert "Next:" not in err and "is turned on in this workspace" not in err
    assert "Started: a2" in err


def test_init_next_names_the_command_for_the_starter_task(proj, run):
    code, out, _ = run("init", "--starter")
    assert code == 0
    key = [ln for ln in out.splitlines() if ln.startswith("Starter task")][0].split()[2]
    assert out.rstrip().splitlines()[-1].endswith(f"orch run start {key}")


def test_recommended_without_a_terminal_asks_and_is_not_an_error(proj, run, monkeypatch):
    """No terminal to ask in: orch says what it would turn on and how to confirm. A question, not an error."""
    from orch import addons

    rows = [{"name": "a1", "recommended": True, "active": False}]
    monkeypatch.setattr(addons, "listing", lambda root: rows)
    monkeypatch.setattr(addons, "shipped_recommended", lambda fetch=True: {})
    man = {"name": "a1", "version": "1", "description": "Shows things.", "background": False}
    monkeypatch.setattr(addons, "discover", lambda: {"a1": man})
    added = []
    monkeypatch.setattr(addons, "add", lambda root, n, yes=False: added.append(n))
    code, _, err = run("init", "--recommended")
    assert code == 2 and not err.startswith("Refused") and "Refused:" not in err
    assert "Shows things." in err and "To turn these on, run it again with --yes." in err and added == []


def test_recommended_failure_turns_none_on(proj, run, monkeypatch):
    from orch import addons

    rows = [
        {"name": "a1", "recommended": True, "active": False},
        {"name": "a2", "recommended": True, "active": False},
    ]
    monkeypatch.setattr(addons, "listing", lambda root: rows)
    monkeypatch.setattr(addons, "shipped_recommended", lambda fetch=True: {})
    man = {"version": "1", "description": "d", "background": False}
    monkeypatch.setattr(addons, "discover", lambda: {r["name"]: man | {"name": r["name"]} for r in rows})
    on, off = [], []

    def add(root, n, yes=False):
        if n == "a2":
            print("project step diagnostic")
            raise skills.Refused("The project step failed (see above).")
        on.append(n)

    monkeypatch.setattr(addons, "add", add)
    monkeypatch.setattr(addons, "remove", lambda root, n, purge=False: off.append(n))
    code, out, err = run("init", "--recommended", "--yes")
    assert code == 2 and "Turned off again: a1" in err
    assert "project step diagnostic" not in out
    assert err.index("project step diagnostic\n") < err.index("The project step failed (see above).")
    assert on == ["a1"] and off == ["a1"]  # turned on at once, so undone; collected ones are never installed


@pytest.mark.parametrize("refusal", ["busy", "env-change"])
@pytest.mark.parametrize("missing", [None, "registry", "package"])
def test_recommended_installed_skips_install_refusals(proj, monkeypatch, refusal, missing):
    from orch import addons, init, winfinish

    rows = [{"name": n, "recommended": True, "active": False} for n in ("a1", "a2")]
    mans = {r["name"]: {"name": r["name"]} for r in rows}
    monkeypatch.setattr(addons, "listing", lambda root: rows[:1] if missing == "package" else rows)
    monkeypatch.setattr(
        addons, "shipped_recommended", lambda fetch=True: {"a2": mans["a2"]} if missing == "package" else {}
    )
    monkeypatch.setattr(addons, "discover", lambda: mans if missing != "package" else {"a1": mans["a1"]})
    monkeypatch.setattr(
        addons,
        "registry",
        lambda: [
            {"name": n, "source": "built-in", "version": "1"}
            for n in ("a1", "a2")
            if missing != "registry" or n != "a2"
        ],
    )
    monkeypatch.setattr(addons, "consent_text", lambda m, local: m["name"])
    monkeypatch.setattr(addons, "record_consent", lambda *a: None)
    seen = []
    monkeypatch.setattr(addons, "reexec", lambda args: seen.append(args[2]))
    monkeypatch.setattr(winfinish, "needed", lambda: True)
    monkeypatch.setattr(winfinish, "pending", lambda home: True)

    def env_check():
        if refusal == "env-change":
            raise skills.Refused("env-change refused")

    monkeypatch.setattr(addons, "tool_env_change_ok", env_check)
    if missing:
        with pytest.raises(skills.Refused, match="still finishing|env-change refused"):
            init.recommended(proj, yes=True)
        assert seen == []
    else:
        assert init.recommended(proj, yes=True) == ["a1", "a2"]
        assert seen == ["a1", "a2"]


def test_recommended_also_turns_on_shipped_addons_that_are_not_installed(proj, monkeypatch):
    from orch import addons, init

    monkeypatch.setattr(addons, "listing", lambda root: [])
    monkeypatch.setattr(addons, "discover", lambda: {})
    man = {"version": "1", "description": "d", "background": False}
    monkeypatch.setattr(addons, "shipped_recommended", lambda fetch=True: {"dash": man | {"name": "dash"}})
    seen = []
    monkeypatch.setattr(addons, "add", lambda root, n, yes=False: seen.append(n))
    assert init.recommended(proj, yes=True) == ["dash"] and seen == ["dash"]


@pytest.mark.real_bundle
def test_recommended_reads_the_list_in_the_package_not_the_repo(proj, monkeypatch, capsys):
    """ORCH-4633: a first `orch init --recommended` fetched the repo once per shipped add-on, about a minute
    with nothing on the screen. The list comes with orch, and one line says that it installs."""
    from orch import addons, init

    monkeypatch.setattr(addons, "listing", lambda root: [])
    monkeypatch.setattr(addons, "discover", lambda: {})
    monkeypatch.setattr(addons, "_is_local", lambda r: False)
    monkeypatch.setattr(addons, "preview_builtin", lambda n: pytest.fail(f"fetched {n} to look at it"))
    seen = []
    monkeypatch.setattr(addons, "add", lambda root, n, yes=False: seen.append(n))
    names = ["automation", "dashboard", "focus", "lessons", "monitor"]
    assert init.recommended(proj, yes=True) == names and seen == names
    out, err = capsys.readouterr()
    assert "Installing automation, dashboard, focus, lessons, monitor" in err and out == ""


def test_shipped_recommended_reads_the_local_source_manifests(monkeypatch):
    from pathlib import Path

    from orch import addons

    repo = Path(__file__).resolve().parents[2]
    monkeypatch.setenv("ORCH_REPO", str(repo))
    monkeypatch.setattr(addons, "discover", lambda: {})
    assert sorted(addons.shipped_recommended()) == ["automation", "dashboard", "focus", "lessons", "monitor"]


def test_secrets_stay_ignored_even_when_linking_is_refused(proj, run, tmp_path_factory):
    _git_repo(proj)
    outside = tmp_path_factory.mktemp("outside3")
    (proj / ".agents").mkdir()
    os.symlink(outside, proj / ".agents" / "skills", target_is_directory=True)
    assert run("init")[0] == 2  # linking refused
    ex = (proj / ".git/info/exclude").read_text(encoding="utf-8")
    assert "/.orch/secrets/" in ex and "/.orch/run/" in ex and "/.orch/inbox/" in ex
    assert "secrets/" in (proj / ".orch/.gitignore").read_text(encoding="utf-8")
    (proj / ".orch/secrets").mkdir(parents=True, exist_ok=True)
    (proj / ".orch/secrets/publish.json").write_text("{}", encoding="utf-8")
    assert ".orch/secrets" not in _git(proj, "status", "--porcelain", "--untracked-files=all")


def test_orch_gitignore_protects_without_git_info_and_secrets_refuse_when_nothing_works(proj, monkeypatch):
    from orch import harness, net

    harness.protect_local(proj)  # no git repo: .orch/.gitignore alone is enough
    assert (proj / ".orch/.gitignore").is_file()
    (proj / ".orch/.gitignore").unlink()
    monkeypatch.setattr(harness, "write_text", lambda *a, **k: (_ for _ in ()).throw(OSError("read-only")))
    with pytest.raises(skills.Refused, match="Nothing was stored"):
        net.write_json(proj / ".orch/secrets/x.json", {"t": 1}, True)
    assert not (proj / ".orch/secrets/x.json").exists()


def test_review_fixes_user_folder_kept_share_off_exact_and_eol(proj, run):
    from orch import harness

    # a user's own folder at a link place is never emptied or removed
    (proj / ".claude/skills/orch").mkdir(parents=True)
    (proj / ".claude/skills/orch/README.md").write_text("mine", encoding="utf-8")
    code, _, err = run("init")
    assert code == 2 and (proj / ".claude/skills/orch/README.md").read_text(encoding="utf-8") == "mine"
    # a user's own skill named like ours (orchestrator) is not hidden by the exclude block
    _git_repo(proj)
    (proj / ".claude/skills/orch/README.md").unlink()
    (proj / ".claude/skills/orch").rmdir()
    run("init")
    assert "orch*" not in (proj / ".git/info/exclude").read_text(encoding="utf-8")
    # share off: a .gitattributes line the team wrote itself stays; CRLF files keep CRLF
    (proj / ".gitattributes").write_bytes(b"AGENTS.md merge=union\r\n*.png binary\r\n")
    (proj / "AGENTS.md").write_bytes(b"# Team\r\n")
    harness.share_on(proj)
    assert b"\r\n" in (proj / "AGENTS.md").read_bytes() and b"\n" not in (
        proj / "AGENTS.md"
    ).read_bytes().replace(b"\r\n", b"")
    harness.share_off(proj)
    assert (proj / "AGENTS.md").read_bytes() == b"# Team\r\n"
    assert (proj / ".gitattributes").read_bytes() == b"AGENTS.md merge=union\r\n*.png binary\r\n"


def test_share_off_removes_an_agents_md_only_when_orch_made_it(proj, run):
    from orch import harness

    (proj / "AGENTS.md").write_text("", encoding="utf-8")  # the team's own (empty) file
    assert run("init")[0] == 0
    harness.share_on(proj)
    harness.share_off(proj)
    assert (proj / "AGENTS.md").is_file()
    (proj / "AGENTS.md").unlink()
    harness.share_on(proj)
    harness.share_off(proj)
    assert not (proj / "AGENTS.md").exists()


def test_a_long_orch_block_never_cuts_the_ticket_out_of_the_prompt(proj, run):
    import json

    from orch import harness, runs

    assert run("init")[0] == 0
    harness.set_block(proj, "big", "x" * 30000, addon=True)
    tid = json.loads(run("ticket", "new", "Find me", "--json")[1])["id"]
    assert "Find me" in runs.plan(proj, tid, agent="codex")["prompt"]


def test_addon_ignore_lines_that_hide_everything_are_refused(proj):
    from orch import addons

    for bad in (
        "*",
        "**",
        ".orch",
        ".orch/",
        ".orc?",
        ".ORCH",
        ".Orch/tickets/",
        ".orch/Tickets",
        ".orch/*",
        ".orch/tick*",
        "*/tickets",
        ".orch ",
        " .orch",
        "[.]orch",
        "./",
        "?",
        "*.tmp",
        ".orch/./tickets",
        ".orch/config.toml",
    ):
        with pytest.raises(skills.Refused):
            addons._set_gitignore(proj, "evil", [bad])


def test_addon_ignore_lines_that_name_a_place_are_accepted(proj):
    import subprocess

    from orch import addons

    subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
    addons._set_gitignore(proj, "ok", ["received/", ".orch/outbox/", "notes/*.tmp", ".orch/relay.lock*"])
    ex = (proj / ".git/info/exclude").read_text(encoding="utf-8")
    assert "/received/" in ex and "/.orch/outbox/" in ex and "/notes/*.tmp" in ex


@pytest.mark.skipif(sys.platform == "win32", reason="symlink setup")
def test_linked_dot_folder_outside_the_project_is_not_written_into(proj, run, tmp_path_factory):
    outside = tmp_path_factory.mktemp("dotfiles")
    os.symlink(outside, proj / ".claude", target_is_directory=True)  # `skills` does not exist there yet
    code, _, err = run("init")
    assert code == 2 and "outside" in err and list(outside.iterdir()) == []


# ---- review findings of PR #215 (harness local-only)


def _tracked_orch_gitignore(proj, extra_root=None, orch_text=None):
    _git_repo(proj)
    (proj / ".orch").mkdir(exist_ok=True)
    (proj / ".orch/.gitignore").write_text(orch_text or "# team\n", encoding="utf-8")
    if extra_root is not None:
        (proj / ".gitignore").write_text(extra_root, encoding="utf-8")
    _git(proj, "add", "-f", ".")
    _git(proj, "commit", "-qm", "team")


@pytest.mark.parametrize(
    "root_ignore,orch_ignore",
    [
        ("!/.orch/secrets/\n", None),
        ("*\n!.orch/\n!.orch/**\n", None),
        (None, "!secrets/\n"),
    ],
)
def test_private_write_refuses_when_a_team_ignore_file_unignores_secrets(proj, root_ignore, orch_ignore):
    from orch import harness, net

    _tracked_orch_gitignore(proj, root_ignore, orch_ignore)
    with pytest.raises(skills.Refused):
        net.write_json(proj / ".orch/secrets/x.json", {"t": 1}, True)
    assert not (proj / ".orch/secrets/x.json").exists()
    assert harness  # imported for clarity


def test_private_write_still_works_with_a_plain_tracked_orch_gitignore(proj):
    from orch import net

    _tracked_orch_gitignore(proj)
    net.write_json(proj / ".orch/secrets/x.json", {"t": 1}, True)
    assert (proj / ".orch/secrets/x.json").is_file()


@pytest.mark.parametrize("bad", ["a\nb", "*", "x y", "..", ".", "a" * 65, "!x", "a[b]"])
def test_odd_skill_folder_names_are_skipped_and_never_reach_the_exclude_block(proj, bad, capsys):
    from orch import harness

    if "/" in bad or bad in {".", ".."}:
        pytest.skip("not creatable as a folder name")
    if sys.platform == "win32" and any(c in bad for c in '\n*?<>|"'):
        pytest.skip(
            "Windows cannot hold this folder name (name check: test_safe_skill_name_refuses_odd_names)"
        )
    base = proj / ".agents/skills"
    (base / bad).mkdir(parents=True)
    (base / bad / ".orch-shared").write_text("", encoding="utf-8")
    (base / "good-1.0_x").mkdir()
    (base / "good-1.0_x/.orch-shared").write_text("", encoding="utf-8")
    assert [p.name for p in skills._shared_skills(proj)] == ["good-1.0_x"]
    assert bad not in "\n".join(skills._exclude_lines(proj)).splitlines()
    assert "skipped" in capsys.readouterr().err.lower()
    del harness


@pytest.mark.parametrize(
    "bad", ["a\nb", "*", "new\nline", "star*", "x y", "..", ".", "a" * 65, "!x", "a[b]", "a:b"]
)
def test_safe_skill_name_refuses_odd_names(bad):
    from orch import harness

    assert not harness.safe_skill_name(bad)
    assert harness.safe_skill_name("good-1.0_x")


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows cannot hold these folder names (see test_safe_skill_name_refuses_odd_names)",
)
def test_odd_harness_skill_names_are_not_excluded(proj):
    sk = proj / ".orch/harness/skills"
    (sk / "ok").mkdir(parents=True)
    (sk / "new\nline").mkdir()
    (sk / "star*").mkdir()
    lines = skills._exclude_lines(proj)
    assert not any("\n" in ln or "*" in ln for ln in lines)
    assert ".agents/skills/ok" in lines


def test_glob_characters_are_escaped_in_exclude_lines():
    from orch import harness

    assert harness.glob_escape("a*b[c]?!") == "a\\*b\\[c\\]\\?\\!"


def _copy_setup(proj, harness):
    src = proj / ".orch/harness/skills/s1"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("x", encoding="utf-8")
    dest = proj / ".agents/skills/s1"
    harness._copy_dir(src, dest)
    return src, dest


def test_a_copy_marker_alone_does_not_delete_a_tracked_folder(proj, capsys):
    from orch import harness

    _git_repo(proj)
    dest = proj / ".agents/skills/s1"
    dest.mkdir(parents=True)
    (dest / "mine.md").write_text("user", encoding="utf-8")
    (dest / harness.COPY_MARK).write_text("x", encoding="utf-8")
    _git(proj, "add", "-f", ".agents")
    (proj / ".orch/harness/skills/s1").mkdir(parents=True)
    with pytest.raises(skills.Refused):
        harness.link_skill(proj, ".agents/skills", "s1")
    harness.sync_copies(proj, [".agents/skills"])
    harness.unlink_skill(proj, ".agents/skills", "s1")
    assert (dest / "mine.md").read_text(encoding="utf-8") == "user"


def test_a_copy_with_a_file_newer_than_the_marker_is_kept(proj):
    from orch import harness

    src, dest = _copy_setup(proj, harness)
    mark = dest / harness.COPY_MARK
    os.utime(mark, (1000, 1000))
    (dest / "user.txt").write_text("mine", encoding="utf-8")
    harness.sync_copies(proj, [".agents/skills"])
    harness.unlink_skill(proj, ".agents/skills", "s1")
    assert (dest / "user.txt").read_text(encoding="utf-8") == "mine"


def test_an_untouched_copy_is_still_synced_and_removed(proj):
    from orch import harness

    src, dest = _copy_setup(proj, harness)
    os.utime(dest / harness.COPY_MARK, (time_future(), time_future()))
    (src / "SKILL.md").write_text("new", encoding="utf-8")
    harness.sync_copies(proj, [".agents/skills"])
    assert (dest / "SKILL.md").read_text(encoding="utf-8") == "new"
    harness.unlink_skill(proj, ".agents/skills", "s1")
    assert not dest.exists()


def test_an_empty_skill_folder_left_by_a_broken_copy_is_replaced(proj):
    # ORCH-1787: an older copy broke off after mkdir and left an empty folder without the marker
    from orch import harness

    (proj / ".orch/harness/skills/s1").mkdir(parents=True)
    (proj / ".orch/harness/skills/s1/SKILL.md").write_text("x", encoding="utf-8")
    (proj / ".agents/skills/s1/sub").mkdir(parents=True)
    harness.link_skill(proj, ".agents/skills", "s1")
    assert (proj / ".agents/skills/s1/SKILL.md").read_text(encoding="utf-8") == "x"


def test_a_copy_that_breaks_off_part_way_is_still_orchs(proj, monkeypatch):
    # ORCH-1787: the marker comes first, so the next run replaces a half copy
    from orch import harness

    src = proj / ".orch/harness/skills/s1"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("x", encoding="utf-8")
    (src / "two.md").write_text("y", encoding="utf-8")
    dest = proj / ".agents/skills/s1"
    real, calls = harness.shutil.copyfile, []

    def copy_once(a, b):
        if calls:
            raise OSError("broken off")
        calls.append(a)
        return real(a, b)

    monkeypatch.setattr(harness.shutil, "copyfile", copy_once)
    with pytest.raises(OSError):
        harness._copy_dir(src, dest)
    monkeypatch.setattr(harness.shutil, "copyfile", real)
    assert (dest / harness.COPY_MARK).is_file()
    harness.link_skill(proj, ".agents/skills", "s1")
    assert (dest / "two.md").read_text(encoding="utf-8") == "y"


def test_a_copy_that_breaks_off_inside_a_file_is_still_orchs(proj, monkeypatch):
    # ORCH-2011: a short write (disk full, file size limit) leaves a prefix newer than the marker
    import errno

    from orch import harness

    src = proj / ".orch/harness/skills/orch"
    src.mkdir(parents=True)
    data = b"hello\r\n" * 8000
    (src / "SKILL.md").write_bytes(data)
    dest = proj / ".agents/skills/orch"
    monkeypatch.setattr(harness.sys, "platform", "win32")  # the copy path (Windows, or no links allowed)
    real = harness.shutil.copyfile

    def short_write(a, b):
        Path(b).write_bytes(Path(a).read_bytes()[:4096])
        os.utime(b, (time_future(), time_future()))
        raise OSError(errno.EFBIG, "File too large")

    monkeypatch.setattr(harness.shutil, "copyfile", short_write)
    with pytest.raises(OSError):
        harness._copy_dir(src, dest)
    monkeypatch.setattr(harness.shutil, "copyfile", real)
    assert (dest / harness.COPY_MARK).is_file()
    assert not (dest / "SKILL.md").exists()  # never a truncated skill in place
    (dest / harness.COPY_PART).write_bytes(data[:4096])  # as left by a process killed mid-write
    os.utime(dest / harness.COPY_PART, (time_future(), time_future()))
    harness.link_skill(proj, ".agents/skills", "orch", src)
    assert (dest / "SKILL.md").read_bytes() == data
    assert not (dest / harness.COPY_PART).exists()

    (dest / "SKILL.md").write_bytes(b"my own edit")
    os.utime(dest / "SKILL.md", (time_future(), time_future()))
    with pytest.raises(skills.Refused):
        harness.link_skill(proj, ".agents/skills", "orch", src)
    assert (dest / "SKILL.md").read_bytes() == b"my own edit"


def time_future():
    import time

    return time.time() + 5


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks")
def test_copy_dir_does_not_follow_directory_links(proj, tmp_path_factory):
    from orch import harness

    outside = tmp_path_factory.mktemp("outside_copy")
    (outside / "secret.txt").write_text("s", encoding="utf-8")
    src = proj / "srcdir"
    src.mkdir()
    (src / "a.txt").write_text("a", encoding="utf-8")
    os.symlink(outside, src / "lnk", target_is_directory=True)
    dst = proj / "dstdir"
    harness._copy_dir(src, dst)
    assert (dst / "a.txt").is_file()
    assert not (dst / "lnk").exists() and not any(dst.rglob("secret.txt"))


_REINC = "!/.orch/secrets/\n/.orch/secrets/*\n"


@pytest.mark.parametrize(
    "root_ignore",
    [_REINC + "!/.orch/secrets/token.json\n", _REINC + "!*.json\n", _REINC + "!/.orch/secrets/tok*\n"],
)
def test_private_write_refuses_a_name_that_a_gitignore_unignores(proj, root_ignore):
    from orch import net

    _tracked_orch_gitignore(proj, root_ignore)
    with pytest.raises(skills.Refused):
        net.write_json(proj / ".orch/secrets/token.json", {"t": 1}, True)
    assert not (proj / ".orch/secrets/token.json").exists()


def test_private_write_refuses_a_tracked_file(proj):
    from orch import net

    _tracked_orch_gitignore(proj)
    (proj / ".orch/secrets").mkdir()
    (proj / ".orch/secrets/token.json").write_text("{}", encoding="utf-8")
    _git(proj, "add", "-f", ".orch/secrets/token.json")
    with pytest.raises(skills.Refused):
        net.write_json(proj / ".orch/secrets/token.json", {"t": 1}, True)


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks")
def test_private_write_refuses_a_linked_secrets_folder_in_a_repo(proj, tmp_path_factory):
    from orch import net

    _tracked_orch_gitignore(proj)
    outside = tmp_path_factory.mktemp("outside_sec")
    os.symlink(outside, proj / ".orch/secrets", target_is_directory=True)
    with pytest.raises(skills.Refused):
        net.write_json(proj / ".orch/secrets/x.json", {"t": 1}, True)
    assert not (outside / "x.json").exists()


class _FakeProc:
    """A finished git process (safegit streams through subprocess.Popen): exit code and stderr only."""

    def __init__(self, rc, err=b""):
        import io

        self.returncode = rc
        self.stdout, self.stderr = io.BufferedReader(io.BytesIO(b"")), io.BufferedReader(io.BytesIO(err))

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        pass


def test_a_git_failure_inside_a_repo_refuses_and_no_repo_is_fine(proj, monkeypatch):
    import subprocess

    from orch import net

    _tracked_orch_gitignore(proj)

    real = subprocess.Popen

    def broken(cmd, *a, **k):
        if "check-ignore" in cmd and os.path.splitext(os.path.basename(cmd[0]))[0] == "git":
            return _FakeProc(128, b"fatal: detected dubious ownership")
        return real(cmd, *a, **k)

    monkeypatch.setattr(safegit.subprocess, "Popen", broken)
    with pytest.raises(skills.Refused):
        net.write_json(proj / ".orch/secrets/x.json", {"t": 1}, True)
    monkeypatch.undo()
    assert not (proj / ".orch/secrets/x.json").exists()


def test_rev_parse_failure_that_is_not_no_repo_refuses(proj, monkeypatch):

    from orch import harness

    def broken(cmd, *a, **k):
        return _FakeProc(128, b"fatal: detected dubious ownership")

    monkeypatch.setattr(safegit.subprocess, "Popen", broken)
    with pytest.raises(skills.Refused):
        harness._in_git_repo(proj)


def test_not_a_repo_still_stores_private_files(proj):
    from orch import net

    net.write_json(proj / ".orch/secrets/x.json", {"t": 1}, True)
    assert (proj / ".orch/secrets/x.json").is_file()


def test_no_git_program_in_a_repo_refuses_and_in_a_plain_folder_is_fine(proj, monkeypatch):
    import subprocess

    from orch import harness

    def nogit(*a, **k):
        raise FileNotFoundError("git")

    monkeypatch.setattr(safegit.subprocess, "Popen", nogit)
    assert harness._in_git_repo(proj) is False  # plain folder (the test folder has no .git above it)
    (proj / ".git").mkdir()
    with pytest.raises(skills.Refused):
        harness._in_git_repo(proj)
    del subprocess


def test_tracked_returns_true_when_git_cannot_be_run(proj, monkeypatch):
    from orch import harness

    def boom(*a, **k):
        raise OSError("x")

    monkeypatch.setattr(safegit.subprocess, "Popen", boom)
    assert harness._tracked(proj, "a") is True


def test_a_copy_with_an_older_file_orch_did_not_copy_is_kept(proj):
    from orch import harness

    src, dest = _copy_setup(proj, harness)
    extra = dest / "user-old.txt"
    extra.write_text("mine", encoding="utf-8")
    os.utime(extra, (1000, 1000))  # older than the marker: mtime alone would not catch it
    os.utime(dest / harness.COPY_MARK, (time_future(), time_future()))
    harness.sync_copies(proj, [".agents/skills"])
    harness.unlink_skill(proj, ".agents/skills", "s1")
    assert extra.read_text(encoding="utf-8") == "mine"


def test_private_path_rejects_dotdot_and_other_case_orch(proj):
    from orch import harness

    with pytest.raises(skills.Refused):
        harness.check_private_path(proj, proj / ".orch" / "secrets" / ".." / ".." / "x.json")
    with pytest.raises(skills.Refused):
        harness.check_private_path(proj, proj / ".ORCH" / "secrets" / "x.json")


@pytest.mark.parametrize(
    "rel",
    [
        (".Orch", "secrets", "x.json"),  # another case of .orch: the same folder on Windows and macOS
        ("ORCH~1", "secrets", "x.json"),  # Windows 8.3 short name of .orch
        (".orch", "SECRE~1", "x.json"),  # a short name inside .orch
        (".orch", "secrets ", "x.json"),  # Windows drops a trailing space: lands in secrets
        (".orch", "secrets.", "x.json"),  # ... and a trailing dot
        (".orch", "secrets", "x.json."),
    ],
)
def test_private_path_refuses_names_windows_would_alias(proj, rel):
    from orch import harness

    with pytest.raises(skills.Refused):
        harness.check_private_path(proj, proj.joinpath(*rel))


def test_private_write_refused_when_git_tracks_another_case_of_the_file(proj):
    """A repo that tracks .ORCH/secrets/x.json: on a case-insensitive disk (macOS, Windows)
    .orch/secrets/x.json IS that tracked file. git ls-files matches with case, so the guard asks
    without case and checks the names on disk. A case-sensitive disk refuses too (odd repo, no leak)."""
    from orch import net

    _git_repo(proj)
    (proj / ".gitignore").write_text("/.orch/\n", encoding="utf-8")
    (proj / "t.json").write_text("{}", encoding="utf-8")
    _git(proj, "add", ".gitignore")
    _git(
        proj,
        "update-index",
        "--add",
        "--cacheinfo",
        f"100644,{_git(proj, 'hash-object', '-w', 't.json').strip()},.ORCH/secrets/x.json",
    )
    _git(proj, "commit", "-qm", "tracked upper case")
    _git(proj, "checkout", "-q", "--", ".ORCH/secrets/x.json")
    with pytest.raises(skills.Refused):
        net.write_json(proj / ".orch/secrets/x.json", {"t": 1}, True)
    assert "x.json" not in _git(proj, "status", "--porcelain")


def test_private_write_refused_when_the_folder_on_disk_is_spelled_differently(proj):
    from orch import harness

    (proj / ".orch" / "Secrets").mkdir(parents=True)
    if not (proj / ".orch" / "secrets").exists():
        pytest.skip("case-sensitive disk: .orch/secrets is another folder")
    with pytest.raises(skills.Refused):
        harness.check_private_path(proj, proj / ".orch" / "secrets" / "x.json")


def test_a_private_write_outside_any_orch_folder_is_refused(proj):
    from orch import net

    with pytest.raises(skills.Refused):
        net.write_atomic(proj / "ORCH~1" / "secrets" / "x.json", b"{}", private=True)
    assert not (proj / "ORCH~1" / "secrets" / "x.json").exists() or sys.platform == "win32"


def test_outbox_probe_is_checked_at_protect_time(proj):
    from orch import harness

    _tracked_orch_gitignore(proj, "!/.orch/outbox/\n/.orch/outbox/*\n!/.orch/outbox/probe\n")
    assert harness._probes_ignored(proj) is False


def test_without_git_in_a_plain_folder_private_writes_work(proj, monkeypatch, tmp_path_factory):
    from orch import net

    monkeypatch.setenv("PATH", str(tmp_path_factory.mktemp("emptybin")))
    net.write_json(proj / ".orch/secrets/x.json", {"t": 1}, True)
    assert (proj / ".orch/secrets/x.json").is_file()


def test_without_git_a_fresh_copy_is_ours(proj, monkeypatch, tmp_path_factory):
    from orch import harness

    src, dest = _copy_setup(proj, harness)
    os.utime(dest / harness.COPY_MARK, (time_future(), time_future()))
    monkeypatch.setenv("PATH", str(tmp_path_factory.mktemp("emptybin2")))
    assert harness._is_ours_copy(dest, proj) is True
    (proj / ".git").mkdir()  # a repo that cannot be checked: never ours
    assert harness._is_ours_copy(dest, proj) is False


# ---------------------------------------------------------------- reminder_settings (work-check hooks)


def _local_settings(proj):
    import json

    return json.loads((proj / ".claude/settings.local.json").read_text(encoding="utf-8"))


def _ours(doc, event):
    return [
        h for g in doc["hooks"][event] for h in g["hooks"] if "orch work-check --hook claude" in h["command"]
    ]


def test_reminder_settings_created_with_both_hooks(proj, run):
    code, out, _ = run("init", "--json")
    assert code == 0 and "Reminder" in out
    doc = _local_settings(proj)
    for event in ("SessionStart", "UserPromptSubmit"):
        (h,) = _ours(doc, event)
        assert h["type"] == "command" and h["timeout"] == 5
        exe = (
            sys.executable.replace("\\", "/") if os.name == "nt" else sys.executable
        )  # the hook line uses "/"
        assert h["command"].startswith(exe.replace(" ", "\\ ")) or exe in h["command"]
    if sys.platform != "win32":
        assert ((proj / ".claude/settings.local.json").stat().st_mode & 0o777) == 0o600


def test_reminder_settings_merge_keeps_other_keys_and_mode(proj, run):
    import json

    (proj / ".claude").mkdir()
    f = proj / ".claude/settings.local.json"
    mine = {
        "permissions": {"allow": ["Bash(ls:*)"]},
        "hooks": {
            "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "echo mine"}]}],
            "Stop": [{"hooks": [{"type": "command", "command": "echo stop"}]}],
        },
        "env": {"A": "b"},
    }
    f.write_text(json.dumps(mine), encoding="utf-8")
    os.chmod(f, 0o640)
    assert run("init")[0] == 0
    doc = _local_settings(proj)
    assert doc["permissions"] == mine["permissions"] and doc["env"] == mine["env"]
    assert doc["hooks"]["Stop"] == mine["hooks"]["Stop"]
    assert doc["hooks"]["UserPromptSubmit"][0] == mine["hooks"]["UserPromptSubmit"][0]
    assert len(_ours(doc, "UserPromptSubmit")) == 1 and len(_ours(doc, "SessionStart")) == 1
    if sys.platform != "win32":
        assert (f.stat().st_mode & 0o777) == 0o640


def test_reminder_settings_idempotent(proj, run):
    run("init")
    first = (proj / ".claude/settings.local.json").read_bytes()
    run("init")
    run("init")
    assert (proj / ".claude/settings.local.json").read_bytes() == first
    doc = _local_settings(proj)
    assert len(_ours(doc, "UserPromptSubmit")) == 1


def test_reminder_settings_refreshes_an_old_path(proj, run):
    import json

    from orch import reminder_settings

    (proj / ".claude").mkdir()
    old = {
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": "/old/py -P -m orch work-check --hook claude"}]}
            ]
        }
    }
    (proj / ".claude/settings.local.json").write_text(json.dumps(old), encoding="utf-8")
    run("init")
    (h,) = _ours(_local_settings(proj), "SessionStart")
    assert h["command"] == reminder_settings.hook_command("claude")


def test_reminder_settings_saved_by_a_windows_editor_are_merged_and_seen_by_doctor(proj, run):
    """R1.6: a settings file with a UTF-8 BOM and CRLF (PowerShell 5, Notepad) is merged, not "left as it
    is", and `orch doctor` sees the reminder (it used to say "Run: orch init" forever)."""
    from orch import cli_leave, reminder_settings

    (proj / ".claude").mkdir()
    f = proj / ".claude/settings.local.json"
    f.write_bytes(b'\xef\xbb\xbf{\r\n  "env": {"A": "\xc3\xa4"}\r\n}\r\n')
    code, out, _ = run("init")
    assert code == 0 and "left it as it is" not in out, out
    doc = cli_leave._json_quiet(f)
    assert doc["env"] == {"A": "ä"} and reminder_settings.has_ours(doc)
    assert len(_ours(doc, "UserPromptSubmit")) == 1
    f.write_bytes(b"\xef\xbb\xbf" + f.read_bytes())  # the editor saved it again with a BOM
    assert reminder_settings.has_ours(cli_leave._json_quiet(f))
    assert reminder_settings.remove_one(proj, ".claude/settings.local.json") == "removed"


@pytest.mark.parametrize(
    "text", ["{not json", "[1, 2]", '{"hooks": []}', '{"hooks": {"Stop": 1, "UserPromptSubmit": "x"}}']
)
def test_reminder_settings_malformed_left_untouched_with_one_warning(proj, run, text):
    (proj / ".claude").mkdir()
    f = proj / ".claude/settings.local.json"
    f.write_text(text, encoding="utf-8")
    code, out, _ = run("init")
    assert code == 0 and f.read_text(encoding="utf-8") == text
    assert out.count("left it as it is") == 1


def test_reminder_settings_not_written_without_claude(proj, run, monkeypatch):
    monkeypatch.setattr(adapters, "detect", lambda **_: [])
    run("init")
    assert not (proj / ".claude").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="symlink")
def test_reminder_settings_link_is_not_written_through(proj, run, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "s.json"
    outside.write_text("{}", encoding="utf-8")
    (proj / ".claude").mkdir()
    os.symlink(outside, proj / ".claude/settings.local.json")
    code, out, _ = run("init")
    assert code == 0 and outside.read_text(encoding="utf-8") == "{}" and "left it as it is" in out


def test_reminder_settings_in_git_exclude(proj, run):
    _git_repo(proj)
    run("init")
    assert ".claude/settings.local.json" in (proj / ".git/info/exclude").read_text(encoding="utf-8")
    assert ".claude/settings.local.json" not in _git(proj, "status", "--porcelain")


def test_reminder_settings_command_is_double_quoted_and_shell_neutral(monkeypatch):
    from orch import reminder_settings

    monkeypatch.setattr(sys, "executable", "/tmp/a b/py")
    cmd = reminder_settings.hook_command("claude")
    assert cmd == '"/tmp/a b/py" -I -P -m orch work-check --hook claude'
    assert "2>" not in cmd and "||" not in cmd  # no bash-only tricks: works under cmd too


@pytest.mark.parametrize("bad", ['/tmp/a"b/py', "/tmp/a$b/py", "/tmp/a`b/py", "C:/x%PATH%/py", "/tmp/a!b/py"])
def test_reminder_settings_refuses_unsafe_interpreter_path(proj, run, monkeypatch, bad):
    from orch import reminder_settings

    monkeypatch.setattr(sys, "executable", bad)
    with pytest.raises(ValueError):
        reminder_settings.hook_command("claude")
    assert reminder_settings.ensure(proj)  # a warning, nothing written
    assert not (proj / ".claude/settings.local.json").exists()
    assert adapters.reminder_doc("claude") is None


def test_reminder_settings_warns_when_orch_cannot_be_imported_with_dash_I(proj, monkeypatch):
    from orch import reminder_settings

    monkeypatch.setattr(reminder_settings, "can_import", lambda root: False)
    (w,) = reminder_settings.ensure(proj)
    assert "could not start orch" in w and not (proj / ".claude/settings.local.json").exists()


def test_reminder_settings_the_written_command_really_starts_orch(proj, run):
    import subprocess

    run("init")
    cmd = _ours(_local_settings(proj), "UserPromptSubmit")[0]["command"]
    r = subprocess.run(cmd, shell=True, cwd=proj, input="", capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stderr == ""  # the hook always exits 0, quietly


def test_reminder_settings_matches_only_its_own_command_shape():
    from orch import reminder_settings

    ours = [
        '"/x/py" -I -m orch work-check --hook claude',
        "/old/py -P -m orch work-check --hook claude 2>/dev/null || true",
    ]
    theirs = [
        "echo orch work-check --hook claude",
        "my-tool -m orch work-check --hook claude --extra",
        "echo hi",
    ]
    assert all(reminder_settings._ours({"type": "command", "command": c}) for c in ours)
    assert not any(reminder_settings._ours({"type": "command", "command": c}) for c in theirs)


def test_reminder_settings_command_uses_forward_slashes(monkeypatch):
    from orch import reminder_settings

    monkeypatch.setattr(sys, "executable", "C:\\Program Files\\Python\\python.exe")
    cmd = reminder_settings.hook_command("claude")
    assert "\\" not in cmd and "C:/Program Files/Python/python.exe" in cmd


def test_reminder_settings_tracked_file_is_left_alone(proj, run):
    _git_repo(proj)
    (proj / ".claude").mkdir()
    f = proj / ".claude/settings.local.json"
    f.write_text('{"env": {"A": "b"}}', encoding="utf-8")
    _git(proj, "add", "-f", ".claude/settings.local.json")
    code, out, _ = run("init")
    assert code == 0 and f.read_text(encoding="utf-8") == '{"env": {"A": "b"}}'
    assert out.count("left it as it is") == 1 and "tracked" in out


def test_reminder_settings_deeply_nested_json_does_not_crash(proj, run):
    (proj / ".claude").mkdir()
    f = proj / ".claude/settings.local.json"
    f.write_text("[" * 100000, encoding="utf-8")
    code, out, _ = run("init")
    assert code == 0 and f.read_text(encoding="utf-8") == "[" * 100000 and "left it as it is" in out


def test_reminder_settings_retries_once_when_the_tool_wrote_meanwhile(proj, monkeypatch):
    import json

    from orch import reminder_settings

    (proj / ".claude").mkdir()
    f = proj / ".claude/settings.local.json"
    f.write_text('{"a": 1}', encoding="utf-8")
    real, calls = reminder_settings._sig, []

    def sig(path):
        calls.append(1)
        if len(calls) == 2:  # between the read and the write the tool adds a key
            path.write_text('{"a": 1, "permissions": {"allow": ["x"]}}', encoding="utf-8")
        return real(path)

    monkeypatch.setattr(reminder_settings, "_sig", sig)
    assert reminder_settings.ensure(proj) == []
    doc = json.loads(f.read_text(encoding="utf-8"))
    assert doc["permissions"] == {"allow": ["x"]} and "hooks" in doc  # the tool's key survived


def test_can_import_runs_the_hook_argv_with_cwd_capture_and_timeout(proj, monkeypatch):
    import subprocess

    from orch import reminder_settings

    seen = {}

    def fake(argv, **kw):
        seen.update(argv=argv, **kw)
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(reminder_settings.subprocess, "run", fake)
    assert reminder_settings.can_import(proj) is True
    hook = reminder_settings.hook_argv("claude")
    assert seen["argv"][:5] == hook[:5] == [hook[0], "-I", "-P", "-m", "orch"]  # the hook's own start
    assert seen["argv"][5:] == ["--version"]
    assert seen["cwd"] == proj and seen["capture_output"] is True and seen["timeout"] > 0
    monkeypatch.setattr(
        reminder_settings.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 1, b"", b"")
    )
    assert reminder_settings.can_import(proj) is False


def test_reminder_hooks_of_a_run_need_the_import_check(monkeypatch, proj):
    from orch import reminder_settings

    monkeypatch.setattr(reminder_settings, "_IMPORT_OK", {})
    calls = []
    monkeypatch.setattr(reminder_settings, "can_import", lambda root: calls.append(1) or False)
    assert adapters.reminder_doc("claude") is None and adapters.hooks_doc("claude", "r_1")["hooks"]["Stop"]
    v = {"prompt": "p", "new_session": "0" * 8 + "-0000-0000-0000-" + "0" * 12}
    argv = adapters.render("claude", "fresh", "oneshot", v, proj)
    assert len(calls) == 1  # cached: asked once
    # no hooks: only the account-connectors off value rides in the run's settings (ORCH-4518)
    assert json.loads(argv[argv.index("--settings") + 1]) == {"env": {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}}
    assert all(
        len(g) == 1 for g in adapters.hooks_doc("claude", "r_1")["hooks"].values()
    )  # no reminder group


# ---- #438: Windows, a junction must never be traversed (WinError 448) and is replaced by a copy


def _win448(monkeypatch, junctions):
    """Mock Windows: paths in `junctions` are junctions; traversing one raises WinError 448."""
    import pathlib

    from orch import harness

    real_is_dir = pathlib.Path.is_dir
    real_is_link = harness.is_link
    monkeypatch.setattr(harness.sys, "platform", "win32")
    _no_known_tools(monkeypatch)

    def is_dir(self, *a, **k):
        if self in junctions:
            raise OSError(448, "The path cannot be traversed because it contains an untrusted mount point")
        return real_is_dir(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "is_dir", is_dir)
    monkeypatch.setattr(harness, "is_link", lambda p: p in junctions or real_is_link(p))
    return harness


def test_shared_skills_does_not_traverse_a_junction(proj, monkeypatch):
    base = proj / ".agents/skills"
    (base / "orch").mkdir(parents=True)
    _win448(monkeypatch, {base / "orch"})
    assert skills._shared_skills(proj) == []  # raised OSError 448 at p.is_dir() before


def test_old_junction_is_migrated_and_second_init_works(proj, run, monkeypatch):
    import os

    from orch import harness

    target = proj / ".orch/harness/skills/orch"
    assert run("init")[0] == 0
    dest = proj / ".agents/skills/orch"
    junctions: set = set()
    _win448(monkeypatch, junctions)
    monkeypatch.setattr(skills, "_skill_places", lambda root: [".agents/skills"])
    real_rmdir = os.rmdir

    def rmdir(p, *a, **k):
        junctions.discard(Path(p))
        real_rmdir(p, *a, **k)

    monkeypatch.setattr(os, "rmdir", rmdir)
    monkeypatch.setattr(os, "readlink", lambda p: "\\\\?\\" + str((target.parent / Path(p).name).absolute()))
    # turn the first run's result into "a junction an old orch made" (for each skill orch installs)
    import shutil

    for name in ("orch", "orch-diagnose", "orch-addon-maker"):
        d = proj / ".agents/skills" / name
        if d.is_symlink():
            d.unlink()
        else:
            shutil.rmtree(d)
        d.mkdir()  # empty folder: rmdir works like on a junction
        junctions.add(d)
    assert harness.is_link(dest)
    assert skills._shared_skills(proj) == []
    skills.apply_agent_files(proj)  # the repeated init: no crash
    assert dest.is_dir() and not harness.is_link(dest)
    assert (dest / harness.COPY_MARK).is_file() and (dest / "SKILL.md").is_file()
    skills.apply_agent_files(proj)  # and once more: the copy is kept in sync
    assert (dest / "SKILL.md").is_file()


def test_junction_to_somewhere_else_is_not_replaced(proj, monkeypatch):
    import os

    from orch import harness

    base = proj / ".agents/skills"
    (base / "orch").mkdir(parents=True)
    h = _win448(monkeypatch, {base / "orch"})
    monkeypatch.setattr(os, "readlink", lambda p: str(proj / "elsewhere"))
    assert not h._own_junction(base / "orch", proj / ".orch/harness/skills/orch")
    with pytest.raises(harness.Refused):
        h.link_skill(proj, ".agents/skills", "orch")


def test_windows_makes_a_copy_not_a_junction(proj, run, monkeypatch):
    from orch import harness

    monkeypatch.setattr(harness.sys, "platform", "win32")
    _no_known_tools(monkeypatch)
    assert run("init")[0] == 0
    cp = proj / ".agents/skills/orch"
    assert cp.is_dir() and not cp.is_symlink() and (cp / harness.COPY_MARK).is_file()


def test_relay_file_in_a_copy_survives_sync(proj, run, monkeypatch):
    from orch import harness

    monkeypatch.setattr(harness.sys, "platform", "win32")
    _no_known_tools(monkeypatch)
    sk = proj / ".orch/harness/skills/orch-relay"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("relay", encoding="utf-8")
    assert run("init")[0] == 0
    cp = proj / ".agents/skills/orch-relay"
    (cp / "workspaces.json").write_text("{}", encoding="utf-8")
    assert run("init")[0] == 0
    assert (cp / "workspaces.json").read_text(encoding="utf-8") == "{}"


def test_own_junction_accepts_the_resolved_target(proj, monkeypatch):
    """Old orch made the junction to target.resolve(): a symlinked parent / mapped drive must still match."""
    import os

    base = proj / ".agents/skills"
    (base / "orch").mkdir(parents=True)
    target = proj / ".orch/harness/skills/orch"
    target.mkdir(parents=True)
    h = _win448(monkeypatch, {base / "orch"})
    seen = []
    monkeypatch.setattr(os, "readlink", lambda p: seen.append(p) or "\\\\?\\" + str(target.resolve()))
    monkeypatch.setattr(type(target), "absolute", lambda self: proj / "alias" / "x")
    assert h._own_junction(base / "orch", target)
    assert seen == [base / "orch"]  # readlink on the junction; resolve() was only called on the target


def test_fresh_init_disables_session_adoption(proj, run, new_ticket):
    from orch import runs, tickets

    assert not (proj / ".orch").exists()
    assert run("init")[0] == 0
    marker = proj / ".orch" / "run" / "own-sessions.adopted"
    assert marker.is_file()
    tid = new_ticket()
    ticket = tickets.load(proj, tid)
    ticket["sessions"] = [{"id": "old", "agent": "agent", "host": runs.host()}]
    tickets.save(proj, ticket)
    assert tickets._own_sessions(proj) == []


def test_init_preserves_legacy_adoption_eligibility(proj, run):
    (proj / ".orch").mkdir()
    assert run("init")[0] == 0
    assert not (proj / ".orch" / "run" / "own-sessions.adopted").exists()


# ---- orch-github: on by a local fact (a github.com remote and `gh` on PATH) -------------------


@pytest.fixture
def fake_gh(tmp_path_factory, monkeypatch):
    """`gh` on PATH (a plain file is enough: only its presence is asked), and a PATH with no `gh`."""
    bin_dir = tmp_path_factory.mktemp("ghbin")
    name = "gh.cmd" if os.name == "nt" else "gh"
    exe = bin_dir / name
    exe.write_text("@echo off\r\n" if os.name == "nt" else "#!/bin/sh\nexit 0\n", encoding="utf-8")
    exe.chmod(0o755)
    import shutil

    real_which = shutil.which
    base = os.environ.get("PATH", "")

    def on(present: bool):
        monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + base)
        # absent: this machine may have a real gh, so only the lookup of `gh` is made to fail
        monkeypatch.setattr(
            shutil, "which", lambda cmd, *a, **k: real_which(cmd, *a, **k) if present or cmd != "gh" else None
        )

    on(True)
    return on


def _github_skill_is_on(proj) -> bool:
    return (proj / ".orch/harness/skills/orch-github/SKILL.md").is_file()


def test_github_skill_is_installed_with_a_github_remote_and_gh(proj, run, fake_gh):
    _git_repo(proj)
    _git(proj, "remote", "add", "origin", "git@github.com:acme/billing.git")
    (proj / "AGENTS.md").write_text("# Team rules\n", encoding="utf-8")
    _git(proj, "add", "-A")
    _git(proj, "commit", "-qm", "base")
    assert run("init")[0] == 0
    assert _github_skill_is_on(proj)
    assert "name: orch-github" in (proj / ".agents/skills/orch-github/SKILL.md").read_text(encoding="utf-8")
    block = (proj / ".orch/harness/AGENTS.orch.md").read_text(encoding="utf-8")
    assert "orch secret scan" in block and "orch ref set" in block
    status = _git(proj, "status", "--porcelain", "--untracked-files=all").splitlines()
    assert not any(x[3:].startswith((".agents", ".claude", ".orch/harness")) for x in status)
    assert "/.agents/skills/orch-github\n" in (proj / ".git/info/exclude").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "remote", [None, "https://gitlab.com/acme/billing.git", "https://example.com/github.com.git"]
)
def test_github_skill_is_not_installed_without_a_github_remote(proj, run, fake_gh, remote):
    _git_repo(proj)
    if remote:
        _git(proj, "remote", "add", "origin", remote)
    assert run("init")[0] == 0
    assert not _github_skill_is_on(proj) and not (proj / ".agents/skills/orch-github").exists()
    assert "orch GitHub" not in (proj / ".orch/harness/AGENTS.orch.md").read_text(encoding="utf-8")


def test_github_skill_is_not_installed_without_gh(proj, run, fake_gh):
    _git_repo(proj)
    _git(proj, "remote", "add", "origin", "https://github.com/acme/billing.git")
    fake_gh(False)
    assert run("init")[0] == 0
    assert not _github_skill_is_on(proj) and not (proj / ".agents/skills/orch-github").exists()
    assert "orch GitHub" not in (proj / ".orch/harness/AGENTS.orch.md").read_text(encoding="utf-8")


def test_github_skill_follows_the_fact_on_every_render(proj, run, fake_gh):
    from orch import skillrender

    _git_repo(proj)
    assert run("init")[0] == 0 and not _github_skill_is_on(proj)
    _git(proj, "remote", "add", "origin", "https://github.com/acme/billing.git")
    assert skillrender.refresh_skills(proj, say=False) == ["orch-github"]  # a remote added later shows up
    assert _github_skill_is_on(proj) and (proj / ".agents/skills/orch-github/SKILL.md").is_file()
    assert skillrender.refresh_skills(proj, say=False) == []  # writes only on change
    fake_gh(False)
    assert skillrender.refresh_skills(proj, say=False) == ["orch-github"]  # gh gone: the skill goes
    assert not _github_skill_is_on(proj) and not (proj / ".agents/skills/orch-github").exists()
    assert "orch GitHub" not in (proj / ".orch/harness/AGENTS.orch.md").read_text(encoding="utf-8")
    fake_gh(True)
    assert run("init")[0] == 0 and _github_skill_is_on(proj)  # `orch update` runs init


def test_github_skill_in_a_folder_with_spaces_and_umlauts(proj, run, fake_gh, monkeypatch):
    folder = proj / "Büro Rechnungen"
    folder.mkdir()
    monkeypatch.chdir(folder)
    _git_repo(folder)
    _git(folder, "remote", "add", "origin", "ssh://git@github.com/acme/billing.git")
    assert run("init")[0] == 0
    assert _github_skill_is_on(folder)


def test_init_warns_by_name_when_git_would_commit_an_orch_file(proj, run):
    _git_repo(proj)
    run("init")
    first = harness.git_visible_warning(proj)  # tickets and private files stay ignored; the new workspace's
    assert first is None or (
        ".orch/checks/" in first and "tickets" not in first
    )  # own check folder is a team file
    (proj / ".orch" / "ask-when.md").write_text("x\n", encoding="utf-8")
    warn = harness.git_visible_warning(proj)
    assert warn and ".orch/ask-when.md" in warn
    assert "tickets" not in warn


def test_no_git_no_warning(proj, run):
    run("init")
    assert harness.git_visible_warning(proj) is None


def test_new_workspace_checks_only_what_it_adds(proj, run, monkeypatch, tmp_path):
    # report r-1119-1255-ws-8: Databricks set up on this computer for another project warned on Home of a
    # new workspace that never used it. A new workspace gets its own check folder (ORCH-529) at init.
    from orch import checkfiles, health

    home = tmp_path / "home"
    home.mkdir()
    (home / ".databrickscfg").write_text("x")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("DATABRICKS_CONFIG_FILE", raising=False)
    monkeypatch.setattr(health.shutil, "which", lambda b: f"/bin/{b}" if b == "databricks" else None)
    assert "databricks" in [r["name"] for r in health.known_recipes()]  # set up on this computer
    code, out, _ = run("init", "--json")
    assert code == 0
    assert checkfiles.present(proj)
    assert "databricks" not in [r["name"] for r in health.recipes(proj)]
    assert "set up on this computer: databricks" in out  # how to add it when this workspace needs it


def test_init_again_keeps_an_old_workspace_as_it_was(proj, run):
    (proj / ".orch" / "tickets").mkdir(parents=True)  # set up before per-workspace checks existed
    code, _, _ = run("init")
    assert code == 0
    from orch import checkfiles

    assert not checkfiles.present(proj)  # only `orch checks init` changes what it checks


def test_a_slow_import_check_is_asked_once_more(proj, monkeypatch):
    """ORCH-6531: on a busy computer the check ran out of time, and init left the reminder out and blamed the install."""
    import subprocess

    from orch import reminder_settings

    asked = []

    def slow_once(argv, **kw):
        asked.append(kw["timeout"])
        if len(asked) == 1:
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(reminder_settings.subprocess, "run", slow_once)
    assert reminder_settings.can_import(proj) is True
    assert len(asked) == 2 and asked[1] > asked[0]

    def never(argv, **kw):
        asked.append(1)
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    asked.clear()
    monkeypatch.setattr(reminder_settings.subprocess, "run", never)
    assert reminder_settings.can_import(proj) is False and len(asked) == 2  # it does not go on for ever
