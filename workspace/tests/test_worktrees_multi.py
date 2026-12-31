"""Separate copies for a workspace folder that holds several git projects (issue 960): one copy folder per
ticket with a copy of each project inside, handed over by pull request (orch never merges it back), removed
only when nothing in it would be lost."""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from orch import addons, config, copy_start, publish, runs, sandbox_copies, spare_ticket, tickets, worktrees
from orch.errors import Refused

pytestmark = pytest.mark.skipif(os.name == "nt", reason="uses POSIX links")


@pytest.fixture(autouse=True)
def _no_detached_clean(monkeypatch):
    monkeypatch.setenv("ORCH_NO_DETACHED_CLEAN", "1")


def git(cwd, *args, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=env, check=False)
    if check:
        assert p.returncode == 0, p.stderr
    return p.stdout.strip()


def _project(d: Path, text: str) -> None:
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.email", "t@t")
    git(d, "config", "user.name", "t")
    (d / "code.txt").write_text(text)
    git(d, "add", "-A")
    git(d, "commit", "-qm", "init")


@pytest.fixture
def ws(proj, new_ticket):
    """A workspace folder that is no git project, with two projects side by side and its own instructions."""
    _project(proj / "app", "app\n")
    _project(proj / "kit", "kit\n")
    (proj / "AGENTS.md").write_text("workspace rules\n")
    (proj / "CLAUDE.md").write_text("@AGENTS.md\n")
    (proj / "notes").mkdir()
    (proj / "notes" / "n.txt").write_text("n\n")
    addons.workspace_id(proj, create=True)
    config.set_copies_mode(proj, "always")
    w = type("Ws", (type(proj),), {})(proj)
    w.tids = (new_ticket("One"), new_ticket("Two"))
    yield w
    for t in list(worktrees.registry(w)):
        for e in worktrees.registry(w)[t]["paths"]:
            top = w / e.get("project", "")
            subprocess.run(["git", "worktree", "remove", "--force", e["path"]], cwd=top, capture_output=True)
    for name in ("app", "kit"):
        subprocess.run(["git", "worktree", "prune"], cwd=w / name, capture_output=True)


def _route(root, ticket):
    """The copy folder as orch made it at a start before ORCH-3008 (a copy of every project, the workspace's
    other entries linked in): tickets that have one keep it, and the cleanup rules below still hold for it.
    A start now works in the workspace folder (see the ORCH-3008 tests at the end)."""
    with worktrees._scoped(root), worktrees.start_lock(root):
        ent = (worktrees.registry(root).get(ticket) or {}).get("paths")
        if ent:
            entry = ent[0]
        else:
            entry, why = worktrees._create(root, ticket)
            if entry is None:
                return root, [why]
    notes = worktrees._prepare_files(root, entry)
    for e in worktrees.registry(root)[ticket]["paths"]:
        worktrees._record_on_ticket(root, ticket, e)
    return worktrees.work_dir(entry), notes


def _start(root, ticket):
    folder, notes, after = worktrees.route(root, ticket)
    for step in after:
        notes = notes + step()
    return folder, notes


def test_each_project_gets_its_copy_in_one_folder(ws):
    t = ws.tids[0]
    folder, notes = _route(ws, t)
    want = worktrees.path_for(addons.workspace_id(ws), t)
    assert folder == want and notes == []
    for name, text in (("app", "app\n"), ("kit", "kit\n")):
        copy = folder / name
        assert (copy / "code.txt").read_text() == text
        assert git(copy, "rev-parse", "--abbrev-ref", "HEAD") == f"orch/{t}"
        assert git(copy, "status", "--porcelain") == ""
        assert git(ws / name, "status", "--porcelain") == ""  # the project itself is untouched
    paths = worktrees.registry(ws)[t]["paths"]
    assert [e["project"] for e in paths] == ["app", "kit"]
    assert worktrees.count(ws) == 1  # one copy folder, however many projects
    assert worktrees.is_orch_copy(folder) and worktrees.is_orch_copy(folder / "app")
    # the workspace's own files are there as links (its rule files as files); the store and projects are not
    assert (folder / "AGENTS.md").read_text() == "workspace rules\n"
    assert not (folder / "AGENTS.md").is_symlink()
    assert os.readlink(folder / "notes") == str(ws / "notes")
    assert not os.path.lexists(folder / ".orch")
    assert not (folder / "app").is_symlink()
    # the ticket records each project's copy for people (never the local path)
    rec = tickets.load(ws, t)["work"]["folders"]
    assert sorted(r["project"] for r in rec) == ["app", "kit"] and all("path" not in r for r in rec)
    # a second start finds the same folder, nothing is made twice
    assert _route(ws, t)[0] == folder and worktrees.count(ws) == 1


def test_the_copy_reads_the_workspace_instructions_and_says_where_the_projects_are(ws, monkeypatch):
    from orch import skills

    monkeypatch.setattr(skills, "detected_agents", lambda root: ["claude"])
    h = ws / ".orch" / "harness"
    (h / "skills" / "orch").mkdir(parents=True)
    (h / "skills" / "orch" / "SKILL.md").write_text("# orch\n")
    (h / "blocks").mkdir(parents=True, exist_ok=True)
    (h / "blocks" / "core.md").write_text("## orch workspace\nthe orch block\n")
    (h / "AGENTS.orch.md").write_text("## orch workspace\nthe orch block\n")
    (ws / ".claude").mkdir()
    (ws / ".claude" / "settings.json").write_text("{}\n")
    skills.apply_agent_files(ws)
    assert (ws / "CLAUDE.local.md").is_file()
    t = ws.tids[0]
    folder, notes = _route(ws, t)
    assert notes == []
    # the agent tools' settings and skills are the workspace's own (links), never written through
    assert os.readlink(folder / ".claude") == str(ws / ".claude")
    assert (folder / ".agents" / "skills" / "orch" / "SKILL.md").read_text() == "# orch\n"
    # orch's own local instruction file: not the workspace's (that one imports the workspace's harness)
    local = folder / "CLAUDE.local.md"
    assert local.is_file() and not local.is_symlink()
    assert ".orch-harness/AGENTS.orch.md" in local.read_text()
    own = (folder / ".orch-harness" / "AGENTS.orch.md").read_text()
    assert "the orch block" in own and "app, kit" in own and "pull request" in own
    _route(ws, t)  # refreshed at each start: the note is there exactly once
    assert (folder / ".orch-harness" / "AGENTS.orch.md").read_text().count("## This separate copy") == 1
    # closed with nothing to lose: the whole copy folder goes; the workspace's linked files stay
    tickets.set_status(ws, t, "dropped", "human:test")
    worktrees.sweep(ws)
    assert not os.path.lexists(folder)
    trash = folder.parent / worktrees.TRASH
    assert any(trash.iterdir())
    worktrees._empty_trash_in(ws, folder.parent, time.monotonic() + 60, grace=False)
    assert not any(trash.iterdir())  # emptied, without following a link into the workspace
    assert (ws / ".claude" / "settings.json").is_file() and (ws / "AGENTS.md").is_file()
    assert (ws / "notes" / "n.txt").is_file() and (ws / "CLAUDE.local.md").is_file()
    assert (ws / ".orch" / "harness" / "skills" / "orch" / "SKILL.md").is_file()


def test_the_rule_files_are_plain_files_so_no_import_leaves_the_copy(ws):
    """A copy folder of several projects linked the workspace's CLAUDE.md and AGENTS.md: CLAUDE.md's
    `@AGENTS.md` then resolved outside the folder, so Claude Code asked "Allow external CLAUDE.md file
    imports?" (a live helper hung there) and an unattended run started without the workspace rules. They are
    plain files of the copy now, with the top-level files they import, written again at each start."""
    import re

    (ws / "CLAUDE.md").write_text("@AGENTS.md\n@RULES.md\n@notes/n.txt\n@../outside.md\n")
    (ws / "RULES.md").write_text("more rules\n")
    t = ws.tids[0]
    folder, notes = _route(ws, t)
    assert notes == []
    for name in ("CLAUDE.md", "AGENTS.md", "RULES.md"):
        f = folder / name
        assert f.is_file() and not f.is_symlink(), name
        assert f.read_text() == (ws / name).read_text(), name
    assert not os.path.lexists(folder / "outside.md")
    for imp in re.findall(r"^@(\S+)", (folder / "CLAUDE.md").read_text(), re.M)[:2]:
        assert (folder / imp).resolve().is_relative_to(folder.resolve()), imp
    # the workspace's text wins at the next start
    (ws / "AGENTS.md").write_text("workspace rules v2\n")
    _route(ws, t)
    assert (folder / "AGENTS.md").read_text() == "workspace rules v2\n"
    # a copy made before (a link orch made) becomes a file; the workspace's file is never written through
    (folder / "AGENTS.md").unlink()
    os.symlink(ws / "AGENTS.md", folder / "AGENTS.md")
    _route(ws, t)
    assert not (folder / "AGENTS.md").is_symlink()
    assert (folder / "AGENTS.md").read_text() == "workspace rules v2\n"
    assert (ws / "AGENTS.md").read_text() == "workspace rules v2\n" and not (ws / "AGENTS.md").is_symlink()
    # a link orch did not make stays as it is, with a note
    other = folder.parent / "elsewhere.md"
    other.write_text("not ours\n")
    (folder / "RULES.md").unlink()
    os.symlink(other, folder / "RULES.md")
    _, notes = _route(ws, t)
    assert os.readlink(folder / "RULES.md") == str(other) and other.read_text() == "not ours\n"
    assert any("RULES.md" in n for n in notes)
    (folder / "RULES.md").unlink()
    other.unlink()
    # closed with nothing to lose: the rule files never keep the copy folder
    tickets.set_status(ws, t, "dropped", "human:test")
    worktrees.sweep(ws)
    assert not os.path.lexists(folder)
    assert (ws / "CLAUDE.md").is_file() and (ws / "RULES.md").read_text() == "more rules\n"


def test_a_linked_rule_file_in_the_workspace_stays_a_link(ws, tmp_path):
    real = tmp_path / "shared-rules.md"
    real.write_text("shared\n")
    (ws / "AGENTS.md").unlink()
    os.symlink(real, ws / "AGENTS.md")
    folder, _ = _route(ws, ws.tids[0])
    assert os.readlink(folder / "AGENTS.md") == str(ws / "AGENTS.md")  # linked as before, never copied
    assert (folder / "CLAUDE.md").is_file() and not (folder / "CLAUDE.md").is_symlink()


def test_a_folder_without_projects_still_gets_no_copy(proj, new_ticket):
    t = new_ticket("No git")
    (proj / "plain").mkdir()
    assert worktrees.create(proj, t) is None
    assert worktrees.count(proj) == 0


def test_a_linked_or_hidden_folder_is_not_a_project(ws, tmp_path):
    other = tmp_path.parent / f"{tmp_path.name}_other"
    _project(other, "x\n")
    os.symlink(other, ws / "linked")
    _project(ws / ".hidden", "h\n")
    names = [n for n, _, _ in worktrees._projects(ws)[0]]
    assert names == ["app", "kit"]


def test_a_failed_project_takes_back_the_whole_copy(ws, monkeypatch):
    t = ws.tids[0]
    real = worktrees._add_copy

    def fail_on_kit(root, ticket, top, rel, head, dest, bring_back):
        if dest.name == "kit":
            return None, "boom"
        return real(root, ticket, top, rel, head, dest, bring_back)

    monkeypatch.setattr(worktrees, "_add_copy", fail_on_kit)
    assert worktrees.create(ws, t) is None
    assert not os.path.lexists(worktrees.path_for(addons.workspace_id(ws), t))
    assert git(ws / "app", "branch", "--list", f"orch/{t}") == ""
    assert t not in worktrees.registry(ws)


def test_done_never_brings_work_back_and_a_saved_copy_goes(ws):
    t = ws.tids[0]
    folder, _ = _route(ws, t)
    app = folder / "app"
    (app / "code.txt").write_text("changed\n")
    git(app, "commit", "-qam", "work")
    git(app, "branch", "pushed")  # the work is on another branch too (as after a push)
    tickets.set_status(ws, t, "done", "human:test")
    worktrees.sweep(ws)
    assert (ws / "app" / "code.txt").read_text() == "app\n"  # never merged into the project
    assert not (tickets.load(ws, t).get("work") or {}).get("bring_back")
    assert not os.path.lexists(folder)  # moved to the trash
    assert t not in worktrees.registry(ws)
    assert git(ws / "app", "branch", "--list", f"orch/{t}") == ""
    assert git(ws / "kit", "branch", "--list", f"orch/{t}") == ""  # held nothing new


def test_uncommitted_work_keeps_that_projects_copy(ws):
    t = ws.tids[0]
    folder, _ = _route(ws, t)
    (folder / "kit" / "new.txt").write_text("not committed\n")
    tickets.set_status(ws, t, "dropped", "human:test")
    worktrees.sweep(ws)
    assert (folder / "kit" / "new.txt").is_file()
    assert not os.path.lexists(folder / "app")  # the clean one went
    assert [e["project"] for e in worktrees.registry(ws)[t]["paths"]] == ["kit"]


def test_commits_on_no_other_branch_keep_the_branch(ws):
    t = ws.tids[0]
    folder, _ = _route(ws, t)
    app = folder / "app"
    (app / "code.txt").write_text("only here\n")
    git(app, "commit", "-qam", "unsaved work")
    tickets.set_status(ws, t, "dropped", "human:test")
    worktrees.sweep(ws)
    assert not os.path.lexists(app)  # the folder goes: everything in it is committed
    assert git(ws / "app", "branch", "--list", f"orch/{t}").strip().endswith(f"orch/{t}")  # the work stays


def test_a_detached_commit_on_no_branch_keeps_the_copy(ws):
    t = ws.tids[0]
    folder, _ = _route(ws, t)
    app = folder / "app"
    git(app, "checkout", "-q", "--detach")
    (app / "code.txt").write_text("detached\n")
    git(app, "commit", "-qam", "detached work")
    tickets.set_status(ws, t, "dropped", "human:test")
    worktrees.sweep(ws)
    assert (app / "code.txt").read_text() == "detached\n"


def test_an_open_ticket_or_a_live_run_keeps_the_copies(ws):
    a, b = ws.tids
    fa, _ = _route(ws, a)
    worktrees.sweep(ws)
    assert fa.is_dir()  # open ticket
    fb, _ = _route(ws, b)
    runs.claim(ws, b, "agent:x", "claude", pid=os.getpid())
    tickets.set_status(ws, b, "dropped", "human:test")
    worktrees.sweep(ws)
    assert fb.is_dir()  # an agent is still in it


def test_other_files_in_the_copy_folder_keep_it(ws):
    t = ws.tids[0]
    folder, _ = _route(ws, t)
    (folder / "draft.md").write_text("an agent's own file\n")
    tickets.set_status(ws, t, "dropped", "human:test")
    worktrees.sweep(ws)
    assert (folder / "draft.md").is_file()
    assert not os.path.lexists(folder / "app")
    assert (ws / "AGENTS.md").read_text() == "workspace rules\n"  # a link is never followed


def test_a_forged_line_never_touches_another_folder(ws, tmp_path):
    t = ws.tids[0]
    _route(ws, t)
    decoy = tmp_path.parent / f"{tmp_path.name}_decoy"
    decoy.mkdir()
    (decoy / "keep.txt").write_text("k\n")
    reg = worktrees.registry(ws)
    reg[t]["paths"][0]["path"] = str(decoy)
    worktrees._save_registry(ws, reg)
    tickets.set_status(ws, t, "dropped", "human:test")
    worktrees.sweep(ws)
    assert (decoy / "keep.txt").is_file()


@pytest.mark.parametrize("name", ["..", "../x", ".hidden/..", "a/b"])
def test_a_registry_project_name_that_leaves_the_folder_is_refused(ws, name):
    t = ws.tids[0]
    _route(ws, t)
    reg = worktrees.registry(ws)
    reg[t]["paths"][0]["project"] = name
    worktrees._save_registry(ws, reg)
    assert [e["project"] for e in worktrees.registry(ws)[t]["paths"]] == ["kit"]


def test_a_faked_start_commit_never_deletes_unsaved_work(ws):
    t = ws.tids[0]
    folder, _ = _route(ws, t)
    app = folder / "app"
    (app / "code.txt").write_text("only here\n")
    git(app, "commit", "-qam", "unsaved work")
    tip = git(app, "rev-parse", "HEAD")
    reg = worktrees.registry(ws)
    reg[t]["paths"][0]["base"] = tip  # an agent can write the registry
    worktrees._save_registry(ws, reg)
    tickets.set_status(ws, t, "dropped", "human:test")
    worktrees.sweep(ws)
    assert git(ws / "app", "rev-parse", f"refs/heads/orch/{t}") == tip


def test_files_git_ignores_wait_in_the_trash(ws):
    t = ws.tids[0]
    folder, _ = _route(ws, t)
    app = folder / "app"
    (app / ".gitignore").write_text(".env\n")
    git(app, "add", ".gitignore")
    git(app, "commit", "-qm", "ignore")
    git(app, "branch", "pushed")
    (app / ".env").write_text("local only\n")
    tickets.set_status(ws, t, "dropped", "human:test")
    worktrees.sweep(ws)
    assert not os.path.lexists(app)
    kept = list((folder.parent / worktrees.TRASH).glob("*/.env"))
    assert kept and kept[0].read_text() == "local only\n"


def test_a_project_left_out_is_never_linked_in(ws):
    (ws / "sub").mkdir()
    (ws / "sub" / ".git").write_text("gitdir: /nowhere\n")  # a submodule or another worktree
    t = ws.tids[0]
    folder, _ = _route(ws, t)
    assert [e["project"] for e in worktrees.registry(ws)[t]["paths"]] == ["app", "kit"]
    assert not os.path.lexists(folder / "sub")


def test_a_workspace_that_is_a_git_project_never_gets_project_copies(proj, new_ticket):
    t = new_ticket("Fresh repo")
    git(proj, "init", "-q")  # a git project without a commit: no copy at all, not one of its sub folders
    _project(proj / "inner", "i\n")
    assert worktrees.create(proj, t) is None
    assert worktrees.count(proj) == 0


# ---------------------------------------------------------------- ORCH-3008: start in the workspace folder


def test_a_start_works_in_the_workspace_and_makes_only_the_empty_copy_folder(ws):
    """Pilatus, 4 Dec: the helper worked in ~/.orch-work/... and wrote work/ files through a link into the
    workspace, so Claude Code asked before every file. Now it works in the workspace folder itself."""
    t = ws.tids[0]
    folder, notes = _start(ws, t)
    group = worktrees.path_for(addons.workspace_id(ws), t)
    assert folder == ws and notes == []
    assert group.is_dir() and list(group.iterdir()) == []  # no project copy, no links
    assert worktrees.registry(ws).get(t) is None and worktrees.count(ws) == 0
    assert worktrees.group_for(ws, t) == group
    assert git(ws / "app", "worktree", "list").count("\n") == 0  # no worktree of any project
    assert _start(ws, t)[0] == ws  # a second start: the same


def test_the_tool_may_write_the_copy_folder_without_asking(ws):
    t = ws.tids[0]
    _start(ws, t)
    group = worktrees.path_for(addons.workspace_id(ws), t)
    argv = ["claude", "--permission-mode", "acceptEdits", "--", "go"]
    out = runs.store_access(argv, "claude", ws, ws, t)
    assert out[out.index("--add-dir") + 1] == str(group) and out[-2:] == ["--", "go"]
    other = ws.tids[1]  # a ticket with no copy folder gets nothing extra
    assert runs.store_access(list(argv), "claude", ws, ws, other) == argv


def test_a_live_start_trusts_the_ticket_copy_folder_it_hands_to_the_tool(ws, monkeypatch, tmp_path):
    """Claude Code asks "Adding a new directory" about an --add-dir folder it does not trust (ORCH-5188)."""
    from orch import adapters, runs_live

    cfg = tmp_path / "claude-cfg"
    cfg.mkdir()
    (cfg / ".claude.json").write_text("{}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    monkeypatch.setattr(
        runs_live, "tmux", lambda root, *a, **k: subprocess.CompletedProcess(a, 0, stdout="4242\n", stderr="")
    )
    monkeypatch.setattr(runs_live, "session_exists", lambda *a, **k: False)
    t = ws.tids[0]
    runs_live.start_live(ws, t, "human:t", "claude", fresh=False, take_over=False, busy_text="x")
    group = worktrees.path_for(addons.workspace_id(ws), t)
    trusted = json.loads((cfg / ".claude.json").read_text())["projects"]
    assert trusted[str(group.resolve())]["hasTrustDialogAccepted"] is True
    # only this ticket's own folder in this workspace's copies: never another folder that was named
    other = group.parent / ws.tids[1]
    other.mkdir()
    assert adapters.trust_folder("claude", group.parent, copy_of=ws) == "skipped"
    assert adapters.trust_folder("claude", cfg, copy_of=ws) == "skipped"
    elsewhere = tmp_path / "elsewhere" / t
    elsewhere.mkdir(parents=True)
    assert adapters.trust_folder("claude", elsewhere, copy_of=ws) == "skipped"
    other.rmdir()
    # the entry goes with the folder
    tickets.set_status(ws, t, "dropped", "human:test")
    worktrees.sweep(ws)
    assert not os.path.lexists(group)
    assert str(group) not in json.loads((cfg / ".claude.json").read_text())["projects"]


def test_the_start_text_names_the_projects_and_the_copy_command(ws):
    t = ws.tids[0]
    assert runs.copies_plan(ws, t) == []
    _start(ws, t)
    text = runs.fresh_prompt(tickets.load(ws, t), [], ws)
    assert "app, kit" in text and f"orch copy make {t} <project>" in text


def test_copy_make_makes_one_project_copy_on_its_own_branch(ws):
    t = ws.tids[0]
    _start(ws, t)
    group = worktrees.path_for(addons.workspace_id(ws), t)
    folder, made, notes = worktrees.make_project_copy(ws, t, "app")
    assert made and folder == group / "app" and notes == []
    assert git(folder, "rev-parse", "--abbrev-ref", "HEAD") == f"orch/{t}"
    assert (folder / "code.txt").read_text() == "app\n"
    assert not os.path.lexists(group / "kit")  # only the project it changes
    assert [e["project"] for e in worktrees.registry(ws)[t]["paths"]] == ["app"]
    assert worktrees.is_orch_copy(folder)
    assert worktrees.make_project_copy(ws, t, "app") == (folder, False, [])  # found, not made twice
    assert [r["project"] for r in tickets.load(ws, t)["work"]["folders"]] == ["app"]
    assert _start(ws, t)[0] == ws  # the next start still works in the workspace
    with pytest.raises(worktrees.Refused, match="not one of"):
        worktrees.make_project_copy(ws, t, "notes")
    # closed with nothing to lose: the project copy and the copy folder go
    tickets.set_status(ws, t, "dropped", "human:test")
    worktrees.sweep(ws)
    assert not os.path.lexists(group)


def test_copies_for_spare_computers_and_for_here_have_their_own_places(ws, new_ticket):
    """ORCH-5363: a ticket goes to a spare computer just when every place and copy here is taken."""
    one, two = ws.tids
    config.set_copies_max(ws, "1")
    worktrees.make_project_copy(ws, one, "app")
    with pytest.raises(worktrees.Refused, match="1 separate copies exist"):
        worktrees.make_project_copy(ws, two, "app")
    folder = spare_ticket.own_copy(ws, two, "app")
    assert folder == worktrees.path_for(addons.workspace_id(ws), two) / "app"
    with pytest.raises(worktrees.Refused, match="1 separate copies exist"):  # they have a limit too
        spare_ticket.own_copy(ws, new_ticket("Three"), "app")
    assert worktrees.count(ws) == 2
    tickets.set_status(ws, one, "dropped", "human:test")
    worktrees.sweep(ws)
    worktrees.make_project_copy(
        ws, new_ticket("Four"), "app"
    )  # what came back from there takes no place here


def test_a_spare_computers_work_gets_a_copy_also_when_no_other_helper_works_here(ws):
    config.set_copies_mode(ws, "together")
    with pytest.raises(worktrees.Refused, match="No other helper"):
        worktrees.make_project_copy(ws, ws.tids[0], "app")
    assert spare_ticket.own_copy(ws, ws.tids[0], "app") != ws / "app"
    config.set_copies_mode(ws, "off")  # the person's word
    with pytest.raises(worktrees.Refused, match="turned off"):
        spare_ticket.own_copy(ws, ws.tids[1], "app")


def test_an_unused_copy_folder_goes_when_the_ticket_closes(ws):
    t = ws.tids[0]
    _start(ws, t)
    group = worktrees.path_for(addons.workspace_id(ws), t)
    worktrees.sweep(ws)
    assert group.is_dir()  # an open ticket keeps it
    tickets.set_status(ws, t, "dropped", "human:test")
    worktrees.sweep(ws)
    assert not os.path.lexists(group)


def test_a_copy_folder_with_other_files_is_kept(ws):
    t = ws.tids[0]
    _start(ws, t)
    group = worktrees.path_for(addons.workspace_id(ws), t)
    (group / "mine.txt").write_text("x\n")
    tickets.set_status(ws, t, "dropped", "human:test")
    notes = worktrees.sweep(ws)
    assert (group / "mine.txt").is_file() and any("other files" in n for n in notes)


def test_copies_off_makes_nothing_and_together_alone_only_the_empty_folder(ws):
    t = ws.tids[0]
    config.set_copies_mode(ws, "off")
    assert _start(ws, t)[0] == ws and worktrees.group_for(ws, t) is None
    assert runs.copies_plan(ws, t) == []
    with pytest.raises(worktrees.Refused, match="turned off"):
        worktrees.make_project_copy(ws, t, "app")
    config.set_copies_mode(ws, "together")
    assert _start(ws, t)[0] == ws
    group = worktrees.group_for(ws, t)
    assert group is not None and list(group.iterdir()) == [] and worktrees.count(ws) == 0


def test_a_linked_copy_folder_is_never_handed_to_the_tool(ws, tmp_path):
    t = ws.tids[0]
    _start(ws, t)
    group = worktrees.path_for(addons.workspace_id(ws), t)
    group.rmdir()
    elsewhere = tmp_path.parent / f"{tmp_path.name}_elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, group)
    assert worktrees.group_for(ws, t) is None
    assert "--add-dir" not in runs.store_access(["claude", "--", "go"], "claude", ws, ws, t)
    group.unlink()


def test_a_ticket_with_an_old_copy_folder_now_starts_in_the_workspace(ws):
    t = ws.tids[0]
    old, _ = _route(ws, t)  # made before ORCH-3008: every project copied, the workspace linked in
    assert _start(ws, t)[0] == ws
    assert worktrees.group_for(ws, t) == old
    assert worktrees.make_project_copy(ws, t, "kit") == (old / "kit", False, [])


def test_orch_copy_make_prints_the_folder(ws, run):
    t = ws.tids[0]
    _start(ws, t)
    rc, out, _ = run("copy", "make", t, "kit", "--json")
    assert rc == 0, out
    got = json.loads(out)
    assert got["made"] is True and got["folder"] == str(
        worktrees.path_for(addons.workspace_id(ws), t) / "kit"
    )
    rc, out, err = run("copy", "make", t, "nope")
    assert rc == 2 and "not one of" in (out + err)


def test_copy_make_keeps_the_limit_finds_a_copy_with_copies_off_and_runs_the_setup(ws, monkeypatch):
    a, b = ws.tids
    _start(ws, a)
    _start(ws, b)
    monkeypatch.setattr(config, "copies_max", lambda root: 1)
    ran = []
    monkeypatch.setattr(worktrees, "_setup", lambda root, t, e: ran.append(e["path"]) or ["set up"])
    folder, made, notes = worktrees.make_project_copy(ws, a, "app")
    assert made and notes == ["set up"] and ran == [str(folder)]  # the setup runs in the new project copy
    with pytest.raises(worktrees.Refused, match="the most at once"):
        worktrees.make_project_copy(ws, b, "app")
    assert worktrees.make_project_copy(ws, a, "kit")[1]  # the same ticket's next project: same copy folder
    config.set_copies_mode(ws, "off")
    assert worktrees.make_project_copy(ws, a, "app") == (folder, False, [])  # its unfinished work is found


def _used_and_closed(ws, t):
    """A ticket whose helper made a copy of `app`, committed in it, and was then set to Done."""
    config.set_copies_mode(ws, "always")
    _start(ws, t)
    folder, _, _ = worktrees.make_project_copy(ws, t, "app")
    (folder / "new.txt").write_text("work\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "work")
    tickets.set_status(ws, t, "done", "human:test")
    worktrees.sweep(ws)
    group = worktrees.path_for(addons.workspace_id(ws), t)
    assert not os.path.lexists(group) and worktrees.registry(ws).get(t) is None
    tickets.set_status(ws, t, "active", "human:test")
    config.set_copies_mode(ws, "together")
    return group


def test_a_reopened_ticket_gets_its_copy_folder_and_work_back_with_no_other_helper(ws):
    """ORCH-5252: the start made no copy folder (no other helper), so orch copy make refused for good."""
    t = ws.tids[0]
    group = _used_and_closed(ws, t)
    assert _start(ws, t)[0] == ws
    assert worktrees.group_for(ws, t) == group
    folder, made, _ = worktrees.make_project_copy(ws, t, "app")
    assert made and folder == group / "app" and (folder / "new.txt").read_text() == "work\n"


def test_copy_make_makes_the_folder_again_for_a_helper_that_kept_running(ws):
    t = ws.tids[0]
    group = _used_and_closed(ws, t)
    folder, made, _ = worktrees.make_project_copy(ws, t, "app")
    assert made and folder == group / "app" and (folder / "new.txt").read_text() == "work\n"


def test_copy_make_alone_on_a_ticket_without_a_copy_says_where_to_work(ws):
    """A new start would not make a folder either, so it must not be advised."""
    config.set_copies_mode(ws, "together")
    t = ws.tids[0]
    _start(ws, t)
    with pytest.raises(worktrees.Refused, match="in its own folder"):
        worktrees.make_project_copy(ws, t, "app")


def test_a_helper_that_started_alone_gets_a_copy_once_another_one_works_here(ws, monkeypatch):
    """ORCH-6084: the start made no folder for a lone helper, so copy make said "start the helper again" for
    good once a second helper had arrived."""
    config.set_copies_mode(ws, "together")
    t = ws.tids[0]
    _start(ws, t)
    monkeypatch.setattr(worktrees.sharedfolder, "alive_in", lambda *a, **k: [{"ticket": ws.tids[1]}])
    folder, made, _ = worktrees.make_project_copy(ws, t, "app")
    assert made and folder == worktrees.group_for(ws, t) / "app"


def test_at_the_limit_copy_make_says_the_limit(ws, monkeypatch):
    """ORCH-6084: with every copy taken the start made no folder, and the limit message was never reached."""
    a, b = ws.tids
    monkeypatch.setattr(config, "copies_max", lambda root: 1)
    _start(ws, a)
    worktrees.make_project_copy(ws, a, "app")
    _start(ws, b)
    assert worktrees.group_for(ws, b) is not None  # the tool may write it once a place is free
    with pytest.raises(worktrees.Refused, match="the most at once"):
        worktrees.make_project_copy(ws, b, "app")


def test_a_closed_tickets_kept_copy_takes_no_place(ws, monkeypatch):
    """ORCH-6434: a Done ticket's copy with uncommitted changes stays, so closing a ticket freed no place."""
    a, b = ws.tids
    monkeypatch.setattr(config, "copies_max", lambda root: 1)
    config.set_copies_mode(ws, "always")
    _start(ws, a)
    folder, _, _ = worktrees.make_project_copy(ws, a, "app")
    (folder / "new.txt").write_text("not committed\n")
    tickets.set_status(ws, a, "done", "human:test")
    runs.release(ws, a)
    worktrees.sweep(ws)
    assert (folder / "new.txt").is_file() and worktrees.count(ws) == 1  # kept, and still shown
    _start(ws, b)
    assert worktrees.make_project_copy(ws, b, "app")[1]


@pytest.mark.parametrize("status", ["waiting", "review"])
def test_a_ticket_that_only_waits_takes_no_place_unless_the_person_set_the_number(ws, monkeypatch, status):
    """ORCH-6786: waiting tickets held all 7 places, so free helpers were refused a copy."""
    a, b = ws.tids
    monkeypatch.setattr(config, "copies_max", lambda root: 1)
    config.set_copies_mode(ws, "always")
    _start(ws, a)
    worktrees.make_project_copy(ws, a, "app")
    runs.claim(ws, a, "agent:x", "claude", pid=os.getpid())
    _start(ws, b)
    tickets.set_status(ws, a, status, "human:test")
    with pytest.raises(worktrees.Refused, match="the most at once"):  # its helper is still on it
        worktrees.make_project_copy(ws, b, "app")
    runs.release(ws, a)
    assert worktrees.count(ws, places=True) == 0 and worktrees.count(ws) == 1  # the copy stays
    monkeypatch.setattr(config, "copies_max_set", lambda root: True)  # the person's number is a hard cap
    with pytest.raises(worktrees.Refused, match="the most at once"):
        worktrees.make_project_copy(ws, b, "app")
    monkeypatch.setattr(config, "copies_max_set", lambda root: False)
    assert worktrees.make_project_copy(ws, b, "app")[1]


def test_copy_make_makes_a_missing_folder_for_a_helper_that_kept_running(ws):
    t = ws.tids[0]
    _start(ws, t)
    worktrees.path_for(addons.workspace_id(ws), t).rmdir()
    folder, made, _ = worktrees.make_project_copy(ws, t, "app")
    assert made and folder == worktrees.group_for(ws, t) / "app"


def test_a_page_in_a_projects_copy_can_be_shared(ws):
    """ORCH-6426: the copies sit in a hidden folder beside the orch home; the page itself does not."""
    folder, _ = _route(ws, ws.tids[0])
    for rel in ("app/site", "app/.drafts"):
        (folder / rel).mkdir()
        (folder / rel / "index.html").write_text("<p>Hello</p>")
    assert publish.check(ws, folder / "app" / "site")["files"] == ["index.html"]
    assert publish.check(ws, folder / "app" / "site" / "index.html") == {"ok": True, "kind": "file"}
    assert publish.check(ws, folder / "notes" / "n.txt") == {"ok": True, "kind": "file"}  # a link to its own
    with pytest.raises(Refused, match="hidden folder .drafts"):
        publish.check(ws, folder / "app" / ".drafts")
    with pytest.raises(Refused, match="whole copy"):
        publish.check(ws, folder)


def test_a_spare_copy_of_a_project_starts_on_origin(ws, tmp_path):
    from orch import spare_ticket

    name = sorted(p.name for p in ws.iterdir() if (p / ".git").is_dir())[0]
    project, t = ws / name, ws.tids[0]
    origin = tmp_path.parent / f"{tmp_path.name}_origin.git"
    git(ws, "init", "-q", "--bare", str(origin))
    git(project, "remote", "add", "origin", str(origin))
    git(project, "push", "-q", "origin", "HEAD:main")
    git(origin, "symbolic-ref", "HEAD", "refs/heads/main")
    pushed = git(project, "rev-parse", "HEAD")
    (project / "mine.txt").write_text("not pushed\n")
    git(project, "add", "mine.txt")
    git(project, "commit", "-qm", "mine, never pushed")

    folder = spare_ticket.own_copy(ws, t, name)

    assert git(folder, "rev-parse", "HEAD") == pushed


def _copy_then_remove(ws, t, how):
    """A project copy of `t` with one commit, then taken away outside orch: its folder of copies stays."""
    _start(ws, t)
    folder, _, _ = worktrees.make_project_copy(ws, t, "app")
    (folder / "new.txt").write_text("work\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "work")
    if how == "git":
        git(ws / "app", "worktree", "remove", str(folder))
    else:
        shutil.rmtree(folder)
    assert folder.parent.is_dir() and not folder.exists()
    return folder


def test_an_empty_copy_folder_takes_no_place(ws, monkeypatch):
    """ORCH-6825: the ticket's folder of copies stayed counted when no project copy was left in it."""
    a, b = ws.tids
    monkeypatch.setattr(config, "copies_max", lambda root: 1)
    _copy_then_remove(ws, a, "git")
    assert worktrees.count(ws, places=True) == 0
    _start(ws, b)
    assert worktrees.make_project_copy(ws, b, "app")[1]


@pytest.mark.parametrize("how", ["git", "rm"])
def test_a_removed_project_copy_is_made_again_with_its_commits(ws, how):
    a = ws.tids[0]
    folder = _copy_then_remove(ws, a, how)
    again, made, _ = worktrees.make_project_copy(ws, a, "app")
    assert made and again == folder and (folder / "new.txt").read_text() == "work\n"
    assert git(folder, "branch", "--show-current") == f"orch/{a}"
    assert [e["project"] for e in worktrees.registry(ws)[a]["paths"]] == ["app"]


def test_making_a_removed_copy_again_needs_a_free_place(ws, monkeypatch):
    a, b = ws.tids
    monkeypatch.setattr(config, "copies_max", lambda root: 1)
    _copy_then_remove(ws, a, "git")
    _start(ws, b)
    worktrees.make_project_copy(ws, b, "app")
    with pytest.raises(worktrees.Refused, match="the most at once"):
        worktrees.make_project_copy(ws, a, "app")


def test_a_copy_made_again_in_the_sandbox_records_its_new_git_name(ws):
    """git's note names are shared by all tickets' copies of a project: a stale one on orch's list would let
    sandbox_copies.mend_notes rewrite another ticket's note."""
    a, b = ws.tids
    folder = _copy_then_remove(ws, a, "git")
    _start(ws, b)
    worktrees.make_project_copy(ws, b, "app")  # takes the freed name
    at = sandbox_copies.place_for_copy(ws, a, "app")
    git(ws / "app", "worktree", "add", at["dest"], f"orch/{a}")
    sandbox_copies.keep_copy(ws, a, "app")
    notes = [worktrees.registry(ws)[t]["paths"][0]["note"] for t in (a, b)]
    assert notes[0] != notes[1] and notes[0] == sandbox_copies._note_name(ws / "app", folder)


# ---------------------------------------------------------------- ORCH-6850: a new copy starts from origin


def _origin(ws, tmp_path) -> Path:
    """An origin for the app project, and a newer commit there that the person's folder has not got."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(ws / "app", "remote", "add", "origin", str(origin))
    git(ws / "app", "push", "-q", "-u", "origin", "main")
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(origin), str(other))
    _commit(other, "newer.txt")
    git(other, "push", "-q", "origin", "main")
    return origin


def _commit(d: Path, name: str) -> str:
    (d / name).write_text("x\n")
    git(d, "add", "-A")
    git(d, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", name)
    return git(d, "rev-parse", "HEAD")


def _make(ws, t):
    return worktrees.make_project_copy(ws, t, "app")


def test_a_new_copy_starts_from_the_newest_version_on_origin(ws, tmp_path):
    origin = _origin(ws, tmp_path)
    mine = _commit(ws / "app", "mine.txt")  # only in the person's folder: never in a copy
    folder, made, notes = _make(ws, ws.tids[0])
    assert made and notes == []
    assert git(folder, "rev-parse", "HEAD") == git(origin, "rev-parse", "main")
    assert not (folder / "mine.txt").exists()
    assert git(ws / "app", "rev-parse", "HEAD") == mine  # the person's folder stays as it is


def test_a_folder_on_a_branch_only_it_has_gets_origins_default_branch(ws, tmp_path):
    origin = _origin(ws, tmp_path)
    git(ws / "app", "checkout", "-qb", "local-only")
    _commit(ws / "app", "mine.txt")
    folder, _, _ = _make(ws, ws.tids[0])
    assert git(folder, "rev-parse", "HEAD") == git(origin, "rev-parse", "main")


@pytest.mark.parametrize("own_commit", [False, True])
def test_with_origin_out_of_reach_the_copy_is_made_and_says_how_old_it_is(ws, tmp_path, own_commit):
    origin = _origin(ws, tmp_path)
    known = git(ws / "app", "rev-parse", "origin/main")
    if own_commit:
        _commit(ws / "app", "mine.txt")
    origin.rename(tmp_path / "gone.git")
    folder, made, notes = _make(ws, ws.tids[0])
    assert made and git(folder, "rev-parse", "HEAD") == known
    day = git(folder, "log", "-1", "--format=%cs")
    assert len(notes) == 1 and "could not be reached" in notes[0] and day in notes[0]


def test_an_old_branch_without_commits_of_its_own_is_brought_up_to_date(ws, tmp_path):
    origin = _origin(ws, tmp_path)
    t = ws.tids[0]
    git(ws / "app", "branch", f"orch/{t}")
    folder, _, notes = _make(ws, t)
    assert git(folder, "rev-parse", "HEAD") == git(origin, "rev-parse", "main") and notes == []


def test_a_branch_with_its_own_commits_stays_and_says_how_far_behind_it_is(ws, tmp_path):
    _origin(ws, tmp_path)
    t = ws.tids[0]
    git(ws / "app", "checkout", "-qb", f"orch/{t}")
    work = _commit(ws / "app", "work.txt")
    git(ws / "app", "checkout", "-q", "main")
    folder, _, notes = _make(ws, t)
    assert git(folder, "rev-parse", "HEAD") == work
    assert len(notes) == 1 and "1 commit behind" in notes[0]
    assert _make(ws, t) == (folder, False, [])  # the copy that is there is left alone


def test_a_helper_in_the_sandbox_gets_the_newest_version_too(ws, tmp_path, monkeypatch):
    from orch import sandbox_door

    origin = _origin(ws, tmp_path)
    t = ws.tids[0]

    def ask(what, project):
        if what == "copy-place":
            return sandbox_copies.place_for_copy(ws, t, project)
        return {"notes": sandbox_copies.keep_copy(ws, t, project)}

    monkeypatch.setattr(sandbox_door, "inside", lambda: True)
    monkeypatch.setattr(sandbox_door, "ask", ask)
    folder, made, notes = _make(ws, t)
    assert made and notes == []
    assert git(folder, "rev-parse", "HEAD") == git(origin, "rev-parse", "main")


def test_an_origin_that_does_not_answer_is_waited_for_only_once(ws, tmp_path, monkeypatch):
    _origin(ws, tmp_path)
    calls = []

    def slow(what, branch, cwd, timeout):
        calls.append(branch)
        time.sleep(timeout)
        return 128, "no route to host"

    monkeypatch.setattr(copy_start, "FETCH_S", 0.2)
    monkeypatch.setattr(copy_start.safegit, "origin", slow)
    assert _make(ws, ws.tids[0])[1] and calls == ["main"]


def test_offline_on_a_branch_only_the_folder_has_the_known_main_is_used(ws, tmp_path):
    origin = _origin(ws, tmp_path)
    known = git(ws / "app", "rev-parse", "origin/main")
    git(ws / "app", "checkout", "-qb", "local-only")
    _commit(ws / "app", "mine.txt")
    origin.rename(tmp_path / "gone.git")
    folder, made, _ = _make(ws, ws.tids[0])
    assert made and git(folder, "rev-parse", "HEAD") == known
