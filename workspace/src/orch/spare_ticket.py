"""One ticket's helper on a spare computer, the ticket kept here (ORCH-5363).

    python -m orch.spare_ticket <ticket> [--env VAR]... [--project P] [--base B] [--push] -- <command...>

What happens, by program (no AI call of orch's own):
1. The ticket is claimed like any helper start, so a ticket with a helper is left alone, and gets its own copy
   of the project (never your own folder).
2. The helper's brief is fixed rules for a computer without orch, the ticket's text and your words from input.
3. `orch.spare` runs the command there and brings the commits and `.spare-out/` files back.
4. With `--push`: push the copy's branch and open a draft pull request. Not when the commits touch files that
   run by themselves (CI, git hooks), that steer a helper tool (its settings and guide files), add
   links or hold what looks like a key:
   those stay here, and a question on the ticket holds every helper off until a person answered.
5. What the session says it did goes on the ticket, marked as its own word: checks always, a task is done only
   with a pull request, Review only when every task is; otherwise the ticket is Ready again and the rest is
   done here. Then the claim ends.

What comes back is data: the helper that wrote it ran with full rights on another computer.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from orch import (
    adapters,
    keystart,
    keystore,
    procs,
    runs,
    safegit,
    sandbox,
    secretscan,
    spare,
    tickets,
    worktrees,
)
from orch.errors import Refused

BY = "agent:spare"
SAID = "Reported by the helper on a spare computer, not checked here"
PUSH_S = 300
LINES_MOST = 10
# what a build service runs once it is pushed, on top of worktrees.CONTROL_NAMES
RUNS_WHEN_PUSHED = {
    ".circleci",
    ".buildkite",
    ".gitlab",
    ".gitlab-ci.yml",
    ".travis.yml",
    "azure-pipelines.yml",
    "jenkinsfile",
}

# no name from there in it: a text orch refuses must not cost the question
ASK_HELD = (
    "The helper on a spare computer left work here that a person should see first: {what}. Nothing was "
    "pushed; the ticket's history says where. May a helper here check it and go on?"
)
RISKY = "files that can run or steer things by themselves"
PARTLY = "only a part of it arrived"
KEYLIKE = "text that looks like a key or password"

BRIEF = """You work alone on one orch ticket; nobody answers questions in this session.
You run on a spare computer, not the one the ticket lives on. Your folder holds the project's last commit,
without history. Read the project's instruction files first (such as AGENTS.md); they bind you.
There is no orch, no ticket store, no GitHub sign-in and no way back: do not try them. Stop every program you
started. Never print, write or commit a key.

Commit your work (`git add`, `git commit`). Home gets your commits and the files in `.spare-out/`:
- pr-title.txt: one line; only when your commits should become a pull request
- pr-body.md: what, why, and the tests you ran with their results
- checks.tsv: tests you really ran, one per line: exit code, tab, command
- steps.tsv: tasks you truly finished, one per line: task id, tab, what came out
- ticket-summary.txt: one line, at most 150 characters
You push nothing and mark nothing done yourself. Report honestly, name what failed or was skipped.
"""


@dataclass
class Job:
    ticket: str
    command: list[str]
    env: list[str] = field(default_factory=list)  # variables of this program the session gets
    project: str | None = None
    base: str | None = None
    push: bool = False
    words: str = ""
    key: tuple[str, str] | None = None  # (variable there, name in the key store): the session's sign-in


def say(text: str) -> None:
    spare.say(text)


def _root() -> Path:
    from orch import cli

    return cli._find_root()  # noqa: SLF001 - the one way orch finds its workspace


def _orch(root: Path, *words: str) -> tuple[int, str]:
    try:
        r = subprocess.run(
            procs.orch_python_argv(*words),
            cwd=root,
            env={**os.environ, "ORCH_ROOT": str(root)},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=PUSH_S,
        )
    except subprocess.TimeoutExpired:
        return 124, f"orch {words[0]} gave no answer in {PUSH_S} seconds"
    return r.returncode, (r.stdout + r.stderr).strip()


def _git(folder: Path, *args: str) -> str:
    rc, out, err = safegit.run(list(args), folder, read_only=True, strip=False)
    if rc != 0:
        raise Refused(f"git {args[0]} did not work in {folder} ({err.strip()[-200:]}).")
    return out


def new_start(top: Path, tid: str, base: str | None) -> str | None:
    """The commit a new copy starts at, so that it never holds a commit that is only in the person's folder
    (a push would publish it): the newest of `base`, else of the branch the folder is on, else of origin's
    default branch. None: as the folder is (the ticket's branch is there from an earlier run, there is no
    origin, or origin is out of reach and the folder has no commit of its own)."""

    def git(*args: str) -> tuple[int, str]:
        rc, out, _ = safegit.run(list(args), top, read_only=True)
        return rc, out.strip()

    if git("show-ref", "--verify", "-q", f"refs/heads/orch/{tid}")[0] == 0:
        return None
    if git("config", "--get", "remote.origin.url")[0] != 0:
        return None  # nothing can be pushed from here
    for branch in [base] if base else [current_branch(top), "HEAD"]:
        if not branch:
            continue
        rc, err = safegit.origin("fetch", branch, top)
        if rc == 0:
            ref = safegit.ORIGIN_HEAD if branch == "HEAD" else f"refs/remotes/origin/{branch}"
            return _git(top, "rev-parse", "--verify", ref).strip()
        if base:
            raise Refused(f"The newest {base} could not be fetched ({err[-200:]}).")
    if not _git(top, "log", "-n1", "--format=%H", "HEAD", "--not", "--remotes=origin").strip():
        return None
    raise Refused(
        "Origin could not be reached, and this folder has commits that are not on origin: no copy is made."
    )


def own_copy(root: Path, tid: str, project: str | None, base: str | None = None) -> Path:
    """The ticket's copy of the project: the session's commits never land in the person's own folder."""
    names = worktrees.several_projects(root)
    if names:
        if not project:
            raise Refused(f"This workspace holds several projects. Name one: --project {' | '.join(names)}")
        start = new_start(root / project, tid, base) if project in names else None
        return worktrees.make_project_copy(root, tid, project, spare=True, start=start)[0]
    entry = worktrees.create(root, tid, start=new_start(root, tid, base))
    if entry is None:
        raise Refused(
            "orch cannot make a separate copy of this folder (it needs a git project with a commit)."
        )
    return worktrees.work_dir(entry)


def current_branch(folder: Path) -> str | None:
    """The branch the person's own folder is on, when origin has it: what an empty Branch means. None (no
    branch, or one that is only here): the work starts from the folder's own commit."""
    rc, branch, _ = safegit.run(["symbolic-ref", "-q", "--short", "HEAD"], folder, read_only=True)
    if rc != 0 or not branch:
        return None
    ref = f"refs/remotes/origin/{branch}"
    return (
        branch if safegit.run(["show-ref", "--verify", "-q", ref], folder, read_only=True)[0] == 0 else None
    )


def from_current(root: Path, folder: Path, project: str | None) -> str | None:
    """No branch was chosen: the copy starts from the newest commit of the one the person's folder is on,
    and the pull request goes into it. None when that cannot be, or the copy has work from before (nobody
    knows which branch that was for): it starts as it is, and it goes into the default branch."""
    branch = current_branch(root / project if project and worktrees.several_projects(root) else root)
    if branch:
        with contextlib.suppress(Refused):  # gone from origin, say: the fetch does not work
            if from_base(folder, branch):
                return branch
    say("no branch is chosen, and the current one could not be used: the work starts from the copy as it is.")
    return None


def from_base(folder: Path, base: str) -> bool:
    """The copy starts from the newest commit of `base` on origin: the person's own folder may be days behind.
    A copy with work of its own keeps it as it is (False)."""
    rc, err = safegit.origin("fetch", base, folder)
    if rc != 0:
        raise Refused(f"The newest {base} could not be fetched ({err[-200:]}).")
    if _git(folder, "rev-list", "--count", f"origin/{base}..HEAD").strip() != "0":
        return False
    rc, _, err = safegit.run(["merge", "-q", "--ff-only", f"origin/{base}"], folder)
    if rc != 0:
        raise Refused(f"The copy could not be brought to the newest {base} ({err.strip()[-200:]}).")
    return True


def sign_in(root: Path, run: str, tid: str, name: str) -> str:
    """The key's value from the key store, its use written on this run first (as for every key start)."""
    rows = [r for r in keystore.list_keys(root) if r["name"] == name and r.get("state") != "shadowed"]
    if not rows or rows[0].get("type") != "token":
        raise Refused(f"This workspace's key store has no token named {name}.")
    keystart._record_use(root, run, tid, name, "orch.spare", "env")
    value = keystore.get_value(root, name)
    value = value.strip() if isinstance(value, str) else ""
    if not value or "\n" in value or len(value) > keystart.VALUE_MAX:
        raise Refused(f"The key {name} is not one short line, so it is not a sign-in.")
    return value


def brief(root: Path, tid: str, words: str, values: list[str]) -> str:
    rc, shown = _orch(root, "ticket", "show", tid)
    if rc != 0:
        raise Refused(f"The ticket could not be read ({shown[-200:]}).")
    text = f"{BRIEF}\n## The ticket\n\n{shown}\n" + (f"\n## The job\n\n{words}\n" if words.strip() else "")
    if any(v in text for v in values if len(v) >= spare.NEEDLE_MIN) or secretscan.find(text, root):
        raise Refused(
            "The ticket or the job text holds what looks like a key. Take it out, then start again."
        )
    return text


def runs_itself(folder: Path, *commits: str) -> list[str]:
    """The changed paths that keep a push here: files that run by themselves or steer a helper tool that opens
    the folder, links and nested projects. commits: git's words for which commits, every one of them, not only
    the end result."""
    out = _git(folder, "log", "--raw", "-z", "--no-renames", "--format=", *commits)
    # one record per change: ":<modes, ids, letter>" NUL "<path>" NUL; an empty line may stand before a record
    parts = out.split("\0")
    if parts.pop().strip() or len(parts) % 2:
        raise Refused("git's list of the changed files could not be read.")
    held = []
    for raw, path in zip(parts[0::2], parts[1::2], strict=True):
        meta = raw.lstrip("\n")
        if not re.match(r":[0-7]{6} [0-7]{6} ", meta) or not path:
            raise Refused("git's list of the changed files could not be read.")
        mode = meta.split()[1]  # the new mode: 120000 a link, 160000 a nested project
        if (
            mode in ("120000", "160000")
            or worktrees.control_path(path)
            or RUNS_WHEN_PUSHED & set(path.casefold().split("/"))
        ):
            held.append(path)
    return held


def keylike(root: Path, folder: Path, out: Path | None, *commits: str) -> bool:
    """A push would show others what looks like a key: in the pull request's text or in any commit (its text,
    its files, also one a later commit takes out again)."""
    words = f"{_read(out, 'pr-title.txt')}\n{_read(out, 'pr-body.md')}"
    if secretscan.find(words, root, shape=True):
        return True
    diff = _git(folder, "log", "-p", "-m", "-a", *commits)  # -a: a file called binary is read too
    return bool(secretscan.find_in_diff(diff, root))


def _hold(root: Path, tid: str, folder: Path, what: str, held: list[str]) -> None:
    """A question that keeps every helper off this folder until a person answered; no program answers it.
    Refused: the caller
    makes the ticket wait for a person, which nothing ends by itself."""
    say(f"not pushed; look at it in {folder} first: {', '.join(held[:10]) or what}")
    with contextlib.suppress(Refused, ValueError):  # names from there: orch may refuse them
        tickets.log(root, tid, f"Held in {folder}: {', '.join(held[:5]) or what}"[:400], BY)
    yes = "Yes, check it and go on"
    t, q = tickets.ask(
        root, tid, ASK_HELD.format(what=what), [yes, "No, leave it to me"], yes, BY, owner_only=True
    )
    if t.get("status") != "waiting":  # the same question was still open from an earlier session
        tickets.wait(root, tid, None, f"question:{q['id']}", BY)


def _read(out: Path | None, name: str, limit: int = 20000) -> str:
    """One `.spare-out` file as text ("" when it is not a plain file)."""
    if out is None:
        return ""
    p = out / name
    if p.is_symlink() or not p.is_file():
        return ""
    with p.open("rb") as f:
        return f.read(limit).decode("utf-8", "replace").strip()


def _rows(out: Path | None, name: str) -> list[tuple[str, str]]:
    rows = [line.split("\t", 1) for line in _read(out, name).splitlines() if "\t" in line]
    return [(a.strip(), " ".join(b.split())) for a, b in rows if b.strip()][:LINES_MOST]


def pull_request(folder: Path, out: Path | None, base: str | None) -> str | None:
    """Push the copy's branch and open a draft pull request (or find the one it has): its address."""
    title = _read(out, "pr-title.txt").splitlines()
    if not title:
        say("the session named no pull request title, so nothing was pushed.")
        return None
    branch = _git(folder, "rev-parse", "--abbrev-ref", "HEAD").strip()

    def call(*argv: str) -> tuple[int, str]:
        try:
            r = subprocess.run(
                list(argv), cwd=folder, stdin=subprocess.DEVNULL, capture_output=True,
                encoding="utf-8", errors="replace", timeout=PUSH_S,
            )  # fmt: skip
        except (OSError, subprocess.TimeoutExpired) as e:
            return 127, str(e)
        return r.returncode, (r.stdout if r.returncode == 0 else r.stderr).strip()

    rc, text = safegit.origin("push", branch, folder)
    if rc != 0:
        say(f"the push did not work: {text[-200:]}")
        return None
    body = _read(out, "pr-body.md") or title[0]
    body += "\n\nWritten by a helper on a spare computer; orch pushed it and opened this draft."
    new = ["gh", "pr", "create", "--draft", "--head", branch, "--title", title[0][:200], "--body", body]
    rc, text = call(*new, *(["--base", base] if base else []))
    if rc != 0:
        rc, text = call("gh", "pr", "view", branch, "--json", "url", "--jq", ".url")
    urls = [w for w in text.split() if w.startswith("https://")]
    if rc != 0 or not urls:
        say(f"the branch is pushed, but no pull request could be opened: {text[-200:]}")
        return None
    return urls[-1]


def record(root: Path, tid: str, out: Path | None, url: str | None, rc: int) -> None:
    """What the session says, on the ticket, marked as its own word. A part orch refuses is said and left."""

    def tried(what: str, fn) -> None:
        try:
            fn()
        except (Refused, ValueError) as e:
            say(f"not on the ticket ({what}): {e}")

    open_ids = [c["id"] for c in tickets.load(root, tid).get("checklist", []) if not c.get("done")]
    if open_ids:
        for code, cmd in _rows(out, "checks.tsv"):
            if code.isdigit():
                tried(
                    "a check",
                    lambda cmd=cmd, code=code: tickets.check_record(
                        root, tid, open_ids[0], cmd[:300], int(code), None, BY
                    ),
                )
    if _rows(out, "checks.tsv"):
        tried("a note", lambda: tickets.log(root, tid, f"{SAID}: the checks of this run.", BY))
    if url:
        tried("the pull request", lambda: tickets.ref_add(root, tid, url, BY))
    for cid, text in _rows(out, "steps.tsv"):
        if cid not in open_ids:
            continue
        if url and rc == 0:
            evidence = [json.dumps({"type": "pr", "ref": url})]
            tried("a task", lambda cid=cid, ev=evidence: tickets.check_done(root, tid, cid, ev, BY))
        tried("a note", lambda cid=cid, text=text: tickets.log(root, tid, f"{SAID}, {cid}: {text[:300]}", BY))
    summary = _read(out, "ticket-summary.txt").splitlines()
    if summary:
        tried(
            "the summary",
            lambda: tickets.set_summary(root, tid, f"Spare computer says: {summary[0]}"[:200], BY),
        )
    left = [c for c in tickets.load(root, tid).get("checklist", []) if not c.get("done")]
    if url and rc == 0 and not left:
        code, text = _orch(root, "ticket", "status", tid, "review", "--by", BY)
        if code != 0:
            say(f"the ticket was not moved to Review: {text[-300:]}")


def _back_in_line(root: Path, tid: str, status: str) -> None:
    """Not finished there: out of Working again. Ready after a session, so a helper here goes on (in the same
    copy, with what came back); where it was when none started."""
    if tickets.load(root, tid).get("status") == "active":
        tickets.set_status(root, tid, status, BY)


def start(root: Path, job: Job, began: Callable[[], None] | None = None) -> int:
    """The session's exit code; spare.RC_HOLD when none started. began: called once a computer took it."""
    tid = tickets.resolve(root, job.ticket)
    values = [os.environ.get(v, "") for v in job.env]
    try:
        agent = adapters.chosen(root)
    except Refused:  # none found here; the command says what runs there (R1.5)
        agent = "generic"
    was = tickets.load(root, tid).get("status")
    sandbox.check_start(root, tid, elsewhere=True)  # ORCH-4379: `required` holds for this start too
    rec, _ = runs.claim_routed(root, tid, BY, agent, "oneshot", pid=os.getpid())
    got: dict = {}
    looked = False  # what came back was looked at; until then no helper may start in that folder
    try:
        # it works elsewhere: it takes none of the helper places here (runs_live.oneshot_alive)
        runs.set_process(root, tid, rec["run"], os.getpid(), spare=True)
        sandbox.say_started(root, tid, rec["run"], elsewhere=True)
        folder = own_copy(root, tid, job.project, job.base)
        base = job.base or from_current(root, folder, job.project)
        if job.base:
            from_base(folder, job.base)
        secrets_in = {}
        if job.key:
            secrets_in[job.key[0]] = sign_in(root, rec["run"], tid, job.key[1])
        prompt = brief(root, tid, job.words, [*values, *secrets_in.values()])
        before = _git(folder, "rev-parse", "HEAD").strip()
        key = str(tickets.load(root, tid).get("key") or tid)
        rc = spare.run(
            folder, job.command, prompt.encode(), job.env, key, got=got, secrets_in=secrets_in, began=began
        )
        made = _git(folder, "rev-parse", "HEAD").strip() != before
        url = None
        # with a push: all it would add to origin, also commits an earlier run left in this copy
        which = ("HEAD", "--not", "--remotes=origin") if job.push else (f"{before}..HEAD",)
        held = runs_itself(folder, *which) if made else []
        push = made and job.push and "out" in got  # only when all of its work arrived
        what = RISKY if held else PARTLY if got.get("kept") else None
        if what is None and push and keylike(root, folder, got["out"], *which):
            what = KEYLIKE
        if what:
            _hold(root, tid, folder, what, held)
        looked = True
        if push and not what:
            url = pull_request(folder, got.get("out"), base)
        record(root, tid, got.get("out"), url, rc)
        ended = f"Helper on a spare computer ended with code {rc}; " + (
            url or (f"its commits are in {folder}" if made else "it made no commits")
        )
        tickets.log(root, tid, ended, BY)
        return rc
    finally:
        with contextlib.suppress(Refused, OSError):
            runs.release(root, tid, rec["run"])
        with contextlib.suppress(Refused, OSError, ValueError):
            if looked or not got.get("began"):
                _back_in_line(root, tid, "ready" if got.get("began") else was)
            else:  # Working with no run on it would be Ready again soon (runs.settle_orphan)
                tickets.wait(
                    root, tid, None, "external:a person looks at the work from the spare computer", BY
                )


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    cut = argv.index("--") if "--" in argv else len(argv)
    ap = argparse.ArgumentParser(
        prog="python -m orch.spare_ticket", description="One ticket's helper on a spare computer."
    )
    ap.add_argument("ticket")
    ap.add_argument("--env", action="append", default=[], metavar="VAR", help="a variable the session gets")
    ap.add_argument("--project", help="which project, in a workspace of several")
    ap.add_argument("--base", help="the branch the work starts from and goes into (default: the current one)")
    ap.add_argument("--push", action="store_true", help="push and open a draft pull request")
    args = ap.parse_args(argv[:cut])
    command = argv[cut + 1 :]
    spare.stop_on_term()
    try:
        if not command:
            raise Refused("Give the helper's command after --.")
        root = _root()
        words = spare._stdin_bytes().decode("utf-8", "replace")
        job = Job(args.ticket, command, args.env, args.project, args.base, args.push, words)
        return start(root, job)
    except (Refused, ValueError) as e:
        say(str(e))
        return spare.RC_HOLD


if __name__ == "__main__":
    sys.exit(main())
