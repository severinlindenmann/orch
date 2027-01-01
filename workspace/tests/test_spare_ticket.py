"""One ticket's helper on a spare computer (orch.spare_ticket, ORCH-5363): claim, own copy, run, push, ticket.

The spare computer is the stand-in of test_spare (a folder as HOME); `git push` goes to a real bare
repository, `gh` is a stand-in that writes what it was asked.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from test_spare import SSH

from orch import (
    autoreview,
    config,
    copy_start,
    dispatcher,
    reviewer,
    runs,
    spare,
    spare_ticket,
    tickets,
    worktrees,
)
from orch.errors import Refused

pytestmark = pytest.mark.skipif(
    os.name == "nt" or not shutil.which("git") or not shutil.which("tar"), reason="needs sh, git and tar"
)

PR = "https://github.com/someone/project/pull/7"
GH = f"""#!/bin/sh
printf '%s\\n' "$@" >> "$FAKE_SSH/gh.log"
echo {PR}
"""
AGENT = """#!/bin/sh
cat > "$1"
echo work > work.txt
[ "$2" = key ] && echo "ghp_$(printf 'aB3%.0s' 1 2 3 4 5 6 7 8 9 10 11 12)" > note.txt
[ "$2" = ci ] && mkdir -p .github/workflows && echo "on: push" > .github/workflows/x.yml
git add -A && git commit -qm "The work" || exit 90
[ "$2" = key ] && git rm -q note.txt && git commit -qm "Out again"
printf 'A title\\n' > .spare-out/pr-title.txt
printf '0\\tpytest -q\\n' > .spare-out/checks.tsv
printf 'c1\\tthe file is there\\n' > .spare-out/steps.tsv
printf 'All done\\n' > .spare-out/ticket-summary.txt
"""


def git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return r.stdout.strip()


@pytest.fixture
def world(proj, run, new_ticket, tmp_path, monkeypatch):
    fake = tmp_path / "fake"
    (fake / "bin").mkdir(parents=True)
    for name, text in {"ssh": SSH, "gh": GH}.items():
        (fake / "bin" / name).write_text(text)
        (fake / "bin" / name).chmod(0o755)
    (fake / "agent.sh").write_text(AGENT)
    (fake / "one").mkdir()
    monkeypatch.setenv("FAKE_SSH", str(fake))
    (fake / "machine").mkdir()
    monkeypatch.setenv("ORCH_MACHINE_DIR", str(fake / "machine"))  # never the real /var/tmp
    monkeypatch.setenv("PATH", f"{fake / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(spare, "path", lambda: tmp_path / "computers.json")
    for limit in ("MIN_DISK_GB", "MIN_MEM_GB", "HOME_MIN_MEM_GB"):
        monkeypatch.setattr(spare, limit, 0.0)
    monkeypatch.setattr(spare, "LOAD_PER_CORE", 1e9)
    monkeypatch.setattr(worktrees, "schedule_sweep", lambda root: None)  # no background clean-up
    spare.add({"name": "one", "ssh": "one"})
    git(proj, "init", "-q", "-b", "main")
    git(proj, "config", "user.name", "Test Person")
    git(proj, "config", "user.email", "person@example.invalid")
    (proj / "a.txt").write_text("a\n")
    git(proj, "add", "a.txt")
    git(proj, "commit", "-qm", "first")
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(proj, "remote", "add", "origin", str(origin))
    git(proj, "push", "-q", "origin", "main")
    monkeypatch.chdir(proj)
    tid = new_ticket()
    assert run("check", "add", tid, "Make the file", "--by", "agent:claude")[0] == 0
    return fake, proj, origin, tid


def start(world, monkeypatch, *words: str, how: str = "plain", job: bytes = b"make work.txt") -> int:
    fake, _, _, tid = world
    monkeypatch.setattr(spare, "_stdin_bytes", lambda: job)
    return spare_ticket.main([tid, *words, "--", "sh", str(fake / "agent.sh"), str(fake / "brief"), how])


def test_the_work_is_pushed_and_the_ticket_says_it_was_reported(world, monkeypatch, capsys):
    fake, proj, origin, tid = world

    assert start(world, monkeypatch, "--push", "--base", "main") == 0, capsys.readouterr().err

    brief = (fake / "brief").read_text()
    assert "no orch" in brief and "Make the file" in brief and "make work.txt" in brief
    assert not (proj / "work.txt").exists()  # the person's own folder is not touched
    branch = git(origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/orch")
    assert branch and "work.txt" in git(origin, "ls-tree", "--name-only", branch)
    assert "--draft" in (fake / "gh.log").read_text()
    t = tickets.load(proj, tid)
    item = t["checklist"][0]
    assert item["done"] and {e["type"] for e in item["evidence"]} == {"command", "pr"}
    assert t["status"] == "review" and t["summary"] == "Spare computer says: All done"
    assert runs.read(proj, tid) is None  # the claim is over


def t_status(proj, tid):
    return tickets.load(proj, tid)["status"]


def test_held_work_never_goes_back_in_line_without_its_question(world, monkeypatch):
    _, proj, _, tid = world

    def refused(*a, **kw):
        raise Refused("no")

    monkeypatch.setattr(tickets, "ask", refused)

    assert start(world, monkeypatch, "--push", how="ci") == spare.RC_HOLD

    assert t_status(proj, tid) == "waiting" and runs.read(proj, tid) is None
    assert not runs.settle_orphan(proj, tid, time.time() + 86400)
    assert dispatcher.candidates(proj) == [] and t_status(proj, tid) == "waiting"


def test_what_looks_like_a_key_is_never_pushed_also_when_a_later_commit_takes_it_out(world, monkeypatch):
    fake, proj, origin, tid = world

    start(world, monkeypatch, "--push", "--base", "main", how="key")

    (q,) = tickets.load(proj, tid)["questions"]
    assert spare_ticket.KEYLIKE in q["text"] and t_status(proj, tid) == "waiting"
    assert git(origin, "for-each-ref", "refs/heads/orch") == "" and not (fake / "gh.log").exists()


@pytest.mark.parametrize("what", [spare_ticket.RISKY, spare_ticket.PARTLY, spare_ticket.KEYLIKE])
def test_only_a_person_answers_the_hold(world, what):
    _, proj, _, tid = world
    config.set_reviewer_answers(proj, True, "human:tester")
    config.set_key(proj, "workflow", "away", True)
    t = tickets.load(proj, tid)
    t["title"], t["human_review"] = "Fix the slow export", False
    tickets.save(proj, t)

    spare_ticket._hold(proj, tid, proj, what, ["a.txt"])

    t = tickets.load(proj, tid)
    (q,) = t["questions"]
    assert q["owner_only"] is True
    assert reviewer.routine(proj, t, q, now=time.time() + 86400) == (False, "only you answer it")
    assert autoreview.away_answerable(t, q) == (False, "only you answer it")
    digest = tickets.question_digest(q)
    for away in (False, True):
        with pytest.raises(Refused):
            tickets.answer_for_owner(proj, tid, q["id"], digest, "routine", away=away)
    with pytest.raises(Refused, match="only a person"):
        tickets.answer(proj, tid, q["id"], q["recommended"], "agent:claude", "cli")
    with pytest.raises(Refused, match="only a person"):
        tickets.answered_in_conversation(proj, tid, q["id"], "yes", "agent:claude")
    with pytest.raises(Refused, match="only a person"):
        tickets.take_back(proj, tid, q["id"], "no longer matters", spare_ticket.BY)
    tickets.ask(proj, tid, q["text"], ["A", "B"], "A", spare_ticket.BY)  # other answers do not replace it
    assert tickets.load(proj, tid)["questions"][0]["answer"] is None

    tickets.set_status(proj, tid, "active", "human:tester")
    spare_ticket._hold(proj, tid, proj, what, ["a.txt"])  # held again while it is still open
    assert t_status(proj, tid) == "waiting" and len(tickets.load(proj, tid)["questions"]) == 2

    tickets.answer(proj, tid, q["id"], q["recommended"], "human:tester", "dashboard")

    q = tickets.load(proj, tid)["questions"][0]
    assert (q["answer"], q["answered_by"]) == (q["recommended"], "human:tester")


def test_work_that_arrived_in_part_is_held_too(world, monkeypatch):
    _, proj, origin, tid = world
    real = spare.replay

    def broken(top, back):
        real(top, back)
        raise Refused("the disk is full")

    monkeypatch.setattr(spare, "replay", broken)

    start(world, monkeypatch, "--push")

    (q,) = tickets.load(proj, tid)["questions"]
    assert spare_ticket.PARTLY in q["text"] and git(origin, "for-each-ref", "refs/heads/orch") == ""


def test_files_that_run_by_themselves_are_not_pushed(world, monkeypatch, capsys):
    fake, proj, origin, tid = world

    assert start(world, monkeypatch, "--push", how="ci") == 0

    assert ".github/workflows/x.yml" in capsys.readouterr().err
    (q,) = tickets.load(proj, tid)["questions"]  # no helper goes on in that folder before a person said so
    assert "by themselves" in q["text"] and q.get("answer") is None and t_status(proj, tid) == "waiting"
    assert git(origin, "for-each-ref", "refs/heads/orch") == "" and not (fake / "gh.log").exists()
    t = tickets.load(proj, tid)
    assert not t["checklist"][0].get("done") and t["status"] != "review"


def test_a_ticket_with_a_helper_is_left_alone(world, monkeypatch, capsys):
    fake, proj, _, tid = world
    runs.claim(proj, tid, "agent:claude", "claude", pid=os.getpid())

    assert start(world, monkeypatch) == spare.RC_HOLD

    assert not (fake / "brief").exists()
    assert runs.read(proj, tid)["by"] == "agent:claude"


def test_a_key_in_the_job_is_not_sent(world, monkeypatch, capsys):
    fake, proj, _, tid = world
    monkeypatch.setenv("SPARE_TEST_KEY", "made-up-value-123456")

    assert start(world, monkeypatch, "--env", "SPARE_TEST_KEY", job=b"use made-up-value-123456") == 75

    assert not (fake / "brief").exists() and runs.read(proj, tid) is None
    assert "looks like a key" in capsys.readouterr().err


def test_a_local_copy_follows_the_folders_branch_only_when_origin_has_it(world):
    _, proj, _, _ = world
    assert copy_start.current_branch(proj) == "main"

    git(proj, "checkout", "-q", "-b", "only-here")
    assert copy_start.current_branch(proj) is None
    git(proj, "checkout", "-q", "--detach")
    assert copy_start.current_branch(proj) is None


@pytest.mark.parametrize("copy", ["new", "from-an-earlier-run"])
def test_an_empty_branch_starts_from_the_newest_default_branch(world, monkeypatch, tmp_path, copy):
    fake, proj, origin, tid = world
    git(proj, "checkout", "-q", "-b", "side")
    (proj / "side.txt").write_text("s\n")
    git(proj, "add", "side.txt")
    git(proj, "commit", "-qm", "side")
    git(proj, "push", "-q", "origin", "side")
    if copy == "from-an-earlier-run":
        git(proj, "branch", f"orch/{tid}", "main")
    other = tmp_path / "other"  # somebody else's push: the folder is behind origin
    git(tmp_path, "clone", "-q", str(origin), str(other))
    git(other, "config", "user.name", "Other")
    git(other, "config", "user.email", "other@example.invalid")
    (other / "newer.txt").write_text("n\n")
    git(other, "add", "newer.txt")
    git(other, "commit", "-qm", "newer")
    git(other, "push", "-q", "origin", "main")

    assert start(world, monkeypatch, "--push") == 0

    branch = git(origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/orch")
    files = git(origin, "ls-tree", "--name-only", branch).split()
    assert {"work.txt", "newer.txt"} <= set(files) and "side.txt" not in files
    assert "--base" not in (fake / "gh.log").read_text().splitlines()  # it goes into the default branch


@pytest.mark.parametrize("how", ["chosen", "current", "only-here"])
def test_a_new_copy_never_holds_a_commit_that_is_only_in_the_folder(
    world, monkeypatch, capsys, tmp_path, how
):
    fake, proj, origin, tid = world
    other = tmp_path / "other"  # somebody else's push: the folder is behind origin
    git(tmp_path, "clone", "-q", str(origin), str(other))
    git(other, "config", "user.name", "Other")
    git(other, "config", "user.email", "other@example.invalid")
    (other / "newer.txt").write_text("n\n")
    git(other, "add", "newer.txt")
    git(other, "commit", "-qm", "newer")
    git(other, "push", "-q", "origin", "main")
    if how == "only-here":
        git(proj, "checkout", "-q", "-b", "only-here")
    (proj / "mine.txt").write_text("not pushed\n")
    git(proj, "add", "mine.txt")
    git(proj, "commit", "-qm", "mine, never pushed")

    base = ["--base", "main"] if how == "chosen" else []
    assert start(world, monkeypatch, "--push", *base) == 0, capsys.readouterr().err

    branch = git(origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/orch")
    files = git(origin, "ls-tree", "--name-only", branch).split()
    assert "mine.txt" not in files and {"work.txt", "newer.txt"} <= set(files)


def test_a_later_run_keeps_the_commits_of_the_earlier_one(world, monkeypatch, capsys):
    _, proj, _, tid = world
    assert start(world, monkeypatch) == 0, capsys.readouterr().err
    folder = spare_ticket.own_copy(proj, tid, None)
    made = git(folder, "rev-parse", "HEAD")

    assert spare_ticket.own_copy(proj, tid, None) == folder
    assert git(folder, "rev-parse", "HEAD") == made and (folder / "work.txt").exists()


def test_origin_out_of_reach_refuses_only_a_folder_with_its_own_commits(world, tmp_path):
    _, proj, origin, tid = world
    origin.rename(tmp_path / "gone.git")
    (proj / "mine.txt").write_text("not pushed\n")
    git(proj, "add", "mine.txt")
    git(proj, "commit", "-qm", "mine, never pushed")

    with pytest.raises(Refused, match="not on origin"):
        spare_ticket.own_copy(proj, tid, None)
    assert git(proj, "for-each-ref", "refs/heads/orch") == ""  # nothing is left for a later run to keep

    git(proj, "reset", "-q", "--hard", "HEAD~1")
    assert (spare_ticket.own_copy(proj, tid, None) / "a.txt").exists()


@pytest.mark.parametrize("folder_is", ["behind", "ahead", "both"])
def test_work_in_a_new_copy_can_still_come_back_on_done(world, monkeypatch, capsys, tmp_path, folder_is):
    _, proj, origin, tid = world
    if folder_is != "ahead":
        other = tmp_path / "other"
        git(tmp_path, "clone", "-q", str(origin), str(other))
        git(other, "config", "user.name", "Other")
        git(other, "config", "user.email", "other@example.invalid")
        (other / "newer.txt").write_text("n\n")
        git(other, "add", "newer.txt")
        git(other, "commit", "-qm", "newer")
        git(other, "push", "-q", "origin", "main")
    if folder_is != "behind":
        (proj / "mine.txt").write_text("not pushed\n")
        git(proj, "add", "mine.txt")
        git(proj, "commit", "-qm", "mine, never pushed")
    assert start(world, monkeypatch) == 0, capsys.readouterr().err
    tickets.set_status(proj, tid, "done", "human:tester")

    back = worktrees.bring_back(proj, tid)

    assert back and back.get("reason") != worktrees.BASE_CHANGED, back
