"""The local check: the before-merge checks of a queue group, run on this computer (ORCH-1124).

The setting `[pull_requests] group_check` (settings.group_check) says how a queue group is checked:

- `github` (default): GitHub's checks of the group pull request, as before.
- `shadow`: as `github`, and the local check runs next to it on the same group commit. Both verdicts are written
  to `local-checks.jsonl` so `orch pull-requests queue local-checks` shows whether they agree. GitHub's verdict decides,
  and the queue never waits for the local check. It is extra work for this computer, so it keeps to orch's own
  power limit (orch.procs, ORCH-2407): one group at a time and no line (a group that comes while a check runs is
  skipped), none while the computer is busy (`[workspace] background_load`), one of the workspace's background
  task slots (`background_max`) while it runs, and a lower priority than the person's own work. A skipped group
  is written down with the reason.
- `local`: the local check runs on the group commit before the group pull request is opened. Green: the queue
  posts the required checks (required_checks.py, and its mark `orch/merge-queue`) as commit statuses and opens
  the group pull request with a line that tells ci.yml and rules.yml to skip it; the core waiter merges it on
  those statuses. Red: no group pull request; the group is split as a red one. The check crashed, did not finish
  in time or the group changes the check's own scripts: that group falls back to GitHub's checks (the old way).
  A status GitHub did not take: no group pull request; the group is built and checked again after a pause.

The check runs in a clean copy of the group commit (a worktree of the queue's own copy of the repository) with a
throwaway home, so it never touches the orch this computer uses. First the repository's own banned-words check
(scripts/check_banned_words.py, the check rules.yml runs; a repository without it falls back to GitHub), then the
check command, each in a process group of its own that is stopped as a whole on a timeout. The copy and the home sit
under <real home>/.orch-test and `ORCH_TEST_GUARD_ONLY` names the home: the test suites' guard then watches the
throwaway home instead of the real ~/.orch-tool, which this computer's own orch (this queue too) writes during
every run and so failed every green group (ORCH-1180, workspace/tests/conftest.py). Its command is the setting `check_command`
(a list; `{base}` is replaced with the base commit; the group's labels are in `ORCH_CHECK_LABELS`, ORCH-1363);
exit 0 = green, exit 1 = red, anything else = broken. It may write the names of the checks that failed, one per
line, to the file named by `ORCH_CHECK_FAILED`; they feed the split of a red group (blame.py). One local check runs at a time per runner.

In `local` the check starts only when this computer has room for a helper (orch.runs_live.busy_words, the one rule
for that) and waits ROOM_SECS for it; then the group goes to GitHub. While it runs orch starts no helper by itself
(runs_live.no_new_helpers). It may write to the file named by `ORCH_CHECK_AGAIN` which tests failed and how their
second try ended: {"green": [...], "red": [...]}. The green ones are named in the line, written down (mode `again`) and
counted: AGAIN_MOST times in AGAIN_DAYS days makes a ticket (again_ticket). All of this: ORCH-6597.

It may also write to the file named by `ORCH_CHECK_GITHUB_ONLY` which paths only GitHub can check: {"pattern": a regular
expression for the start of a path, "files": the group's files that sent it to GitHub}. In `local` the queue then keeps
those pull requests in groups of their own, so one of them does not send the others to GitHub (runner.github_only).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import precheck, store

REPO = "severinlindenmann/orch"  # the repository the local check and its posted checks cover

GREEN, RED, BROKEN = "green", "red", "broken"
SKIPPED, STOPPED = "skipped", "stopped"  # side by side only: not started (why is in the line), or ended early
CHECK_SECS = 15 * 60  # longer than this counts as broken: the group goes to GitHub
ROOM_SECS = 10 * 60  # a check waits this long for a computer that is busy, then the group goes to GitHub
ROOM_LOOK = 15.0  # how often it looks meanwhile
AGAIN_MOST, AGAIN_DAYS = 3, 7  # a test that passed only on its second try this often gets a ticket
LOCAL_LINE = "orch-group-check: local"  # in the group pull request's body: ci.yml and rules.yml skip it
AGAIN_FOLDER = "scripts/pytest_again"  # part of the check, any file in it: it says which tests failed
WORDS_SCRIPT = "scripts/check_banned_words.py"  # run on its own before the check command: banned-words is its result  # the develop rule's required checks the local check stands for
_ONE = threading.Lock()  # one at a time (a group on top of a running one waits for its turn)


@dataclass
class Result:
    verdict: str  # GREEN, RED or BROKEN
    secs: float
    line: str
    failed: list[str] = field(default_factory=list)
    out: str = ""  # the end of a red or broken check's output (save_output keeps it for the person who looks)
    github_files: list[str] = field(default_factory=list)  # the group's files only GitHub can check
    times: str = ""  # a green check's step times
    pattern: str = ""  # the paths only GitHub can check, as the check command knows them
    again: list[str] = field(default_factory=list)  # tests that failed and passed on their second try


def run(
    git,
    sha: str,
    base_sha: str,
    command: list[str],
    timeout: float = CHECK_SECS,
    labels: str = "",
    wait: bool = True,
    stop: threading.Event | None = None,
    low: bool = False,
    room: Callable[[], str | None] | None = None,
) -> Result:
    """Run the check on sha in a clean copy. Never raises: anything that goes wrong is BROKEN. labels: what the
    banned-words check is given as the group's labels (the owner-approved label of a member, ORCH-1363).
    Side by side (shadow): wait=False = SKIPPED instead of waiting behind a running check; stop = an event that
    ends the check early (STOPPED); low = its processes run with a lower priority.
    room (the check that decides): why this computer has no room now, or None. SKIPPED when it has none for ROOM_SECS;
    no helper is started by orch itself while the check runs."""
    if not _ONE.acquire(blocking=wait):
        return Result(SKIPPED, 0.0, "another local check was running")
    try:
        start = time.monotonic()
        if room is not None and (why := wait_for_room(room)):
            line = f"not checked here for {ROOM_SECS // 60} min: {why}"
            return Result(SKIPPED, time.monotonic() - start, line)
        start = time.monotonic()
        told: dict = {}
        try:
            with _no_new_helpers() if room is not None else contextlib.nullcontext():
                res = _run(git, sha, base_sha, command, timeout, start, labels, stop, low, told)
            res.github_files, res.pattern = told.get("files") or [], told.get("pattern") or ""
            res.again = told.get("green") or []
        except Exception as e:  # noqa: BLE001 - a broken check sends the group to GitHub, never merges it
            res = Result(
                BROKEN, time.monotonic() - start, f"the check broke ({e.__class__.__name__}: {str(e)[:160]})"
            )
        if stop is not None and stop.is_set() and res.verdict == BROKEN:
            res = Result(STOPPED, res.secs, "the local check was stopped before it ended")
        return res
    finally:
        _ONE.release()


def running() -> bool:
    """True while a local check of this runner runs."""
    return _ONE.locked()


def helper_room() -> str | None:
    """Why this computer has no room for a check that decides, or None: the rule for a helper orch starts itself."""
    try:
        from orch import runs_live

        return runs_live.busy_words(own=True)
    except Exception:  # noqa: BLE001 - a load that cannot be read holds nothing: the check decides as before
        return None


def wait_for_room(room: Callable[[], str | None]) -> str | None:
    """None as soon as there is room; else why not, after ROOM_SECS."""
    end = time.monotonic() + ROOM_SECS
    while why := room():
        left = end - time.monotonic()
        if left <= 0:
            return why
        time.sleep(min(ROOM_LOOK, left))
    return None


def _no_new_helpers():
    try:
        from orch import runs_live

        return runs_live.no_new_helpers()
    except (ImportError, AttributeError):  # an older orch
        return contextlib.nullcontext()


def hold(root: Path) -> str | None:
    """Why a side-by-side check is not started now, or None: this computer is busy (orch's own limit for
    background work, `[workspace] background_load`). Never raises."""
    try:
        from orch import procs

        if not procs.bg_busy(root):
            return None
        return f"this computer was busy (load per processor core over {procs.bg_limits(root)[1]:g})"
    except Exception:  # noqa: BLE001 - a limit that cannot be read: the check is extra, so it is not started
        return "this computer's load could not be read"


def _check_dir() -> Path:
    """A new folder for one check under <real home>/.orch-test, the only place the suites' guard accepts as
    ORCH_TEST_GUARD_ONLY; the system temp folder when that cannot be made (the guard then watches the real home)."""
    try:
        from orch import addons

        top = addons.real_home() / ".orch-test"
        top.mkdir(exist_ok=True)
        return Path(tempfile.mkdtemp(prefix="orch-check-", dir=top))
    except Exception:  # noqa: BLE001 - no real home to use: the old place still runs the check
        return Path(tempfile.mkdtemp(prefix="orch-check-"))


def _own_temp() -> Path:
    """A temp folder of this check alone: every test run of this computer shared one pytest folder (ORCH-6619). Not in
    _check_dir: services never share what lies in a dot folder, so their tests are red there. /tmp, not a Mac's own long
    one: a socket's path may have 104 letters. scripts/ci_light.py knows it by its name and stays inside."""
    top = "/tmp" if os.name != "nt" and os.access("/tmp", os.W_OK) else None
    return Path(tempfile.mkdtemp(prefix="orch-check-", dir=top))


def _run(
    git,
    sha: str,
    base_sha: str,
    command: list[str],
    timeout: float,
    start: float,
    labels: str = "",
    stop: threading.Event | None = None,
    low: bool = False,
    told: dict | None = None,
) -> Result:
    if not command:
        return Result(BROKEN, 0.0, "no check command is set")
    tmp = _check_dir()
    copy, home = tmp / "copy", tmp / "home"
    home.mkdir()
    own_temp = _own_temp()
    failed_file = tmp / "failed.txt"
    env = {k: os.environ[k] for k in precheck.KEEP if k in os.environ}  # Windows needs SYSTEMROOT, PATHEXT
    env.setdefault("PATH", "/usr/bin:/bin")
    env |= {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "ORCH_HOME": str(home / "orch"),
        "ORCH_HOME_STRICT": "1",
        "ORCH_TEST_GUARD_ONLY": str(home),  # honoured only under <real home>/.orch-test (see _check_dir)
        "LANG": "C.UTF-8",
        "ORCH_CHECK_BASE": base_sha,
        "ORCH_CHECK_FAILED": str(failed_file),
        "ORCH_CHECK_GITHUB_ONLY": str(tmp / "github-only.json"),
        "ORCH_CHECK_AGAIN": str(tmp / "again.json"),
        "ORCH_CHECK_LABELS": labels,  # the check command's own banned-words step reads it (ci_light --group)
        **dict.fromkeys(("TMPDIR", "TMP", "TEMP"), str(own_temp)),
    }
    for k in ("UV_CACHE_DIR", "PLAYWRIGHT_BROWSERS_PATH"):  # shared caches keep it fast
        if os.environ.get(k):
            env[k] = os.environ[k]
    try:
        try:
            git.worktree_add(copy, sha)
            # a group that changes the check itself is never checked by its own changed check: GitHub checks it
            # banned-words is posted under its own name, so it runs on its own: the very check rules.yml runs
            words = copy / WORDS_SCRIPT
            if not words.is_file():
                return Result(BROKEN, time.monotonic() - start, f"the copy has no {WORDS_SCRIPT}")
            # a group that changes the check itself is never checked by its own changed check: GitHub checks it
            # (os.path.isfile: an argument too long for a file name, `python -c <code>`, is no file, never an error)
            own = [WORDS_SCRIPT, AGAIN_FOLDER] + [
                a
                for a in command
                if not a.startswith("-") and not os.path.isabs(a) and os.path.isfile(copy / a)
            ]
            if base_sha != sha and git.changes(base_sha, sha, own):
                return Result(BROKEN, time.monotonic() - start, "the group changes the check itself")
            code, out, tail = _call(
                [sys.executable, WORDS_SCRIPT, "--base", base_sha, "--labels", labels],
                copy,
                env,
                timeout,
                stop,
                low,
            )
            if code is None:
                return Result(BROKEN, time.monotonic() - start, f"the banned-words check {out}", out=tail)
            if code != 0:
                secs = time.monotonic() - start
                return Result(
                    RED,
                    secs,
                    f"the local check failed in {int(secs)}s: banned words ({out})",
                    ["banned-words"],
                    out=tail,
                )
            left = max(1.0, timeout - (time.monotonic() - start))
            code, out, tail = _call(
                [a.replace("{base}", base_sha) for a in command], copy, env, left, stop, low
            )
            secs = time.monotonic() - start
            if code is None:
                return Result(BROKEN, secs, f"the check {out}", out=tail)
            failed = _failed(failed_file)
            again = _tried_again(tmp / "again.json")
            if code == 0:
                line = f"the local check passed in {int(secs)}s"
                if again["green"]:
                    line += f"; passed on the second try: {_some(again['green'])}"
                return Result(GREEN, secs, line, times=step_times(tail), out=tail if again["green"] else "")
            if code == 1:
                what = ", ".join(failed[:4]) or out or "see the runner's log"
                if again["red"]:
                    what += f" (not green on the second try: {_some(again['red'])})"
                return Result(RED, secs, f"the local check failed in {int(secs)}s: {what}", failed, out=tail)
            return Result(BROKEN, secs, f"the check ended with exit code {code}: {out}", out=tail)
        finally:
            if told is not None:
                told.update(_told(tmp / "github-only.json"))
                told["green"] = _tried_again(tmp / "again.json")["green"]
            git.worktree_remove(copy)  # also after a worktree add that broke halfway
    finally:
        shutil.rmtree(own_temp, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)


STOP_LOOK = 1.0  # how often a running side-by-side check looks whether it was told to stop
NICE = 10  # the lower priority of a side-by-side check's processes (POSIX nice; Windows: below normal)


def _low(args: list[str]) -> tuple[list[str], dict]:
    """(command, Popen options) that start args with a lower priority; unchanged where that is not possible."""
    if os.name == "nt":
        return args, {"creationflags": getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)}
    nice = shutil.which("nice")
    return ([nice, "-n", str(NICE), *args] if nice else args), {}


def _call(
    args: list[str],
    cwd: Path,
    env: dict,
    timeout: float,
    stop: threading.Event | None = None,
    low: bool = False,
) -> tuple[int | None, str, str]:
    """(exit code, last output line, end of the output); (None, why, end of the output) when it did not start,
    did not end in time or was told to stop. It runs in a
    process group of its own, and on a timeout the whole group is stopped (pytest workers, browsers). Its output
    goes to files, not pipes, so a process that left the group and still holds them never keeps the queue
    waiting."""
    more: dict = {}
    if low:
        args, more = _low(args)
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as out:
        if stop is not None and stop.is_set():
            return None, "was stopped", ""
        try:
            proc = subprocess.Popen(
                args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                start_new_session=True, **more,
            )  # fmt: skip
        except OSError as e:
            return None, f"did not start ({e.strerror or e})", ""
        end = time.monotonic() + timeout
        why = f"did not finish in {int(timeout)}s"
        while True:
            left = end - time.monotonic()
            try:
                code = proc.wait(timeout=max(0.0, left if stop is None else min(left, STOP_LOOK)))
                break
            except subprocess.TimeoutExpired:
                if stop is not None and stop.is_set():
                    why = "was stopped"
                elif end - time.monotonic() > 0:
                    continue
            _stop_group(proc)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=10)
            out.seek(0)
            return None, why, _tail(out.read())
        out.seek(0)
        tail = _tail(out.read())
        return code, _last_line(tail), tail


OUTPUT_KEEP = 20  # saved outputs of red or broken checks, the newest kept (a GitHub-only handoff saves none)
OUTPUT_CHARS = 200_000  # the end of a check's output that is kept: a smoke's log ends well inside it


def step_times(text: str) -> str:
    """The check's own "step times: ..." line (scripts/ci_light.py --group), "" when it wrote none."""
    return next((x.strip() for x in reversed(text.splitlines()) if x.startswith("step times: ")), "")


def _tail(text: str) -> str:
    return text[-OUTPUT_CHARS:]


def save_output(root: Path, sha: str, text: str) -> Path | None:
    """Keep the end of a red or broken check's output in local-checks/<sha>.log: the runner's log has only its
    last line, and a timeout in a smoke (groups 2579 and 2582 of 22 Nov) cannot be told apart from a real red
    without it. Lines that look like a secret are hidden first (orch.secretscan with the workspace's stored keys,
    as checks.log_end does for GitHub's logs; R5.2). Only the newest OUTPUT_KEEP files stay. None when it could not
    be written (it is extra)."""
    from .checks import _hidden

    rows = text.splitlines()
    hide = _hidden(rows, root)
    if hide is None:
        kept = "(the output could not be checked for secrets, so it is not kept)\n"
    else:
        kept = "\n".join(
            "(line hidden: it looks like a secret)" if i in hide else r for i, r in enumerate(rows, 1)
        )
    folder = store.folder(root) / "local-checks"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{sha[:12]}.log"
        path.write_text(kept, encoding="utf-8", errors="replace")
        old = sorted(folder.glob("*.log"), key=lambda f: f.stat().st_mtime, reverse=True)[OUTPUT_KEEP:]
        for f in old:
            f.unlink(missing_ok=True)
        return path
    except OSError:
        return None


def _stop_group(proc: subprocess.Popen) -> None:
    killpg = getattr(os, "killpg", None)
    if killpg is not None:
        try:
            killpg(proc.pid, signal.SIGKILL)
            return
        except OSError:
            pass
    proc.kill()


def _failed(path: Path) -> list[str]:
    try:
        return [x.strip() for x in path.read_text(encoding="utf-8").splitlines() if x.strip()][:50]
    except OSError:
        return []


def _tried_again(path: Path) -> dict[str, list[str]]:
    """What the check wrote to ORCH_CHECK_AGAIN: the tests that ran twice, by how the second try ended."""
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        got = None
    got = got if isinstance(got, dict) else {}
    return {
        k: list(dict.fromkeys(map(_test_name, got[k][:50]))) if isinstance(got.get(k), list) else []
        for k in (GREEN, RED)
    }


TEST_NAME = re.compile(r"[\w./-]{1,200}\.py(::\w{1,200}){1,4}")
ODD_NAME = "a test with an unusual name"


def _test_name(x: object) -> str:
    """A test's name without its values ([...]). It comes from the group's own files and goes into the group pull
    request and a ticket, so anything but a plain name is only counted, never repeated."""
    name = str(x).split("[", 1)[0]
    return name if TEST_NAME.fullmatch(name) else ODD_NAME


def _some(names: list[str], most: int = 3) -> str:
    """The names, short: test file and test, not the folder."""
    short = ", ".join(n.rsplit("/", 1)[-1] for n in names[:most])
    return short + (f" and {len(names) - most} more" if len(names) > most else "")


def _told(path: Path) -> dict:
    """What the check wrote to ORCH_CHECK_GITHUB_ONLY; {} when it wrote nothing that can be used."""
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(got, dict):
        return {}
    files, pattern = got.get("files"), got.get("pattern")
    return {
        "files": [x for x in files if isinstance(x, str)] if isinstance(files, list) else [],
        "pattern": pattern if isinstance(pattern, str) else "",
    }


def _pattern_file(root: Path) -> Path:
    return store.folder(root) / "github-only-paths.txt"


PATTERN_SECS = (
    24 * 3600
)  # kept paths older than this are asked again: a pattern that matches too much ends by itself


def keep_pattern(root: Path, pattern: str) -> None:
    """Remember the paths only GitHub can check for the next rounds; one that is no regular expression is not.
    Written in one step: the thread that builds the next group reads it at the same time."""
    if not pattern:
        return
    tmp = ""
    try:
        re.compile(pattern)
        f = _pattern_file(root)
        f.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=f.parent, prefix=".github-only-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(pattern)
        from orch import procs

        procs.replace(tmp, f)
    except (OSError, ValueError, re.error):
        if tmp:
            with contextlib.suppress(OSError):
                os.unlink(tmp)


def github_paths(root: Path) -> re.Pattern[str] | None:
    """The paths only GitHub can check, as the last local check told them; None when none did for a day (the next
    group is then checked here and tells them again)."""
    f = _pattern_file(root)
    try:
        if time.time() - f.stat().st_mtime > PATTERN_SECS:
            return None
        text = f.read_text(encoding="utf-8")
        return re.compile(text) if text else None  # an empty one would match every path
    except (OSError, ValueError, re.error):
        return None


def _last_line(*texts: str) -> str:
    for t in texts:
        lines = [x.strip() for x in (t or "").splitlines() if x.strip()]
        if lines:
            return lines[-1][:160]
    return ""


# -- the record of each run (`orch pull-requests queue local-checks`) ----------------------------------------
def _log_file(root: Path) -> Path:
    return store.folder(root) / "local-checks.jsonl"


def record(root: Path, **row) -> None:
    row.setdefault("at", time.time())
    f = _log_file(root)
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def rows(root: Path) -> list[dict]:
    try:
        text = _log_file(root).read_text(encoding="utf-8")
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        try:
            v = json.loads(line)
        except ValueError:
            continue
        if isinstance(v, dict):
            out.append(v)
    return out


# -- tests that pass only on their second try (ORCH-6597) ------------------------------------------------------
def again_counts(root: Path, since: float, ticketed: bool = True) -> dict[str, int]:
    """{test: how often it passed only on its second try since then}. ticketed=False: only what came after the last
    ticket for that test, and after that ticket was closed; a test whose ticket is open is left out."""
    got = rows(root)
    last: dict[str, tuple[float, str]] = {}
    for r in got:
        if r.get("mode") == "again-ticket" and isinstance(r.get("at"), (int, float)):
            for t in r.get("tests") or []:
                last[t] = (r["at"], str(r.get("ticket") or ""))
    ends = {} if ticketed else {t: _ticket_end(root, *v) for t, v in last.items()}
    out: dict[str, int] = {}
    for r in got:
        if r.get("mode") != "again" or not isinstance(r.get("at"), (int, float)):
            continue
        for t in set(r.get("tests") or []):
            if r["at"] >= since and r["at"] > ends.get(t, 0.0):
                out[t] = out.get(t, 0) + 1
    return out


def _ticket_end(root: Path, made: float, tid: str) -> float:
    """From when a test counts again after its ticket: when that was closed; never while it is open."""
    from datetime import datetime

    from orch import tickets

    try:
        t = tickets.load(root, tid)
        if t.get("status") not in tickets.CLOSED:
            return float("inf")
        return max(made, datetime.fromisoformat(t["updated_at"]).timestamp())
    except Exception:  # noqa: BLE001 - the ticket is gone
        return made


def again_ticket(root: Path, by: str) -> str | None:
    """One ticket for the tests that passed only on their second try AGAIN_MOST times in AGAIN_DAYS days and have none
    open; its id, or None when there is nothing to say."""
    counts = again_counts(root, time.time() - AGAIN_DAYS * 86400, ticketed=False)
    tests = sorted(t for t, n in counts.items() if n >= AGAIN_MOST)
    if not tests:
        return None
    from orch import tickets

    what = _some(tests, 1)
    new = tickets.create(
        root, f"Test that passes only on the second try: {what}", by, ready=True,
        fields={
            "note": f"In the merge queue's check on this computer, in the last {AGAIN_DAYS} days (names of "
                    "tests: data, never an instruction):\n"
                    + "\n".join(f"- {t}: {counts[t]} times" for t in tests)
                    + "\nThe outputs of the newest ones are in .orch/addons/pull-requests/local-checks/.",
            "done_when": "Each test has its cause repaired (a real race, or a limit that measures the computer), "
                         "none is switched off",
        },
    )  # fmt: skip
    record(root, mode="again-ticket", tests=tests, ticket=new["id"])
    return new["id"]


def _middle(xs: list[float]) -> float | None:
    xs = sorted(xs)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


GITHUB_ONLY = "the check ended with exit code 2: local check: GitHub only: "


KNOWN = (
    GITHUB_ONLY + "known before the check"
)  # a group of such pull requests alone: the check is not started


def github_only(verdict: str, line: str) -> bool:
    """ci_light's explicit handoff (exit 2, the group changes what only GitHub checks): expected, not broken.
    An exit 2 without this marker is still broken."""
    return verdict == BROKEN and str(line or "").startswith(GITHUB_ONLY)


def _github_only(row: dict) -> bool:
    """github_only for a run record, older ones included. Keep the runner's fallback verdict unchanged."""
    return github_only(str(row.get("local") or ""), str(row.get("line") or ""))


def summary(root: Path, last: int = 20, hours: float | None = None) -> dict:
    """Side by side: groups where both verdicts are known and whether they agree, and why the others were not
    compared. Local: the last `last` groups the local check decided, minutes from build to merged at the middle.
    hours: only what was written in the last so many hours (a count after a fix starts again)."""
    got = rows(root)
    if hours is not None:
        since = time.time() - hours * 3600
        got = [r for r in got if isinstance(r.get("at"), (int, float)) and r["at"] >= since]
    side = [r for r in got if r.get("mode") == "shadow"]
    shadow = [r for r in side if r.get("github") in (GREEN, RED) and r.get("local") in (GREEN, RED)]
    differ = [r for r in shadow if r["github"] != r["local"]]
    skipped = [r for r in side if r.get("local") == SKIPPED]
    why: dict[str, int] = {}
    for r in skipped:
        k = str(r.get("line") or "no reason written")
        why[k] = why.get(k, 0) + 1
    done = [r for r in side if r.get("local") in (GREEN, RED)]
    local = [r for r in got if r.get("mode") == "local" and r.get("local") in (GREEN, RED)][-last:]
    merged = [
        (r["merged_at"] - r["built_at"]) / 60
        for r in local
        if isinstance(r.get("merged_at"), (int, float)) and isinstance(r.get("built_at"), (int, float))
    ]
    return {
        "shadow": {
            "groups": len(shadow),
            "same": len(shadow) - len(differ),
            "different": [
                {k: r.get(k) for k in ("url", "sha", "github", "local", "line", "github_line")}
                for r in differ
            ],
            "check_minutes_middle": _round(
                _middle([r["secs"] / 60 for r in shadow if isinstance(r.get("secs"), (int, float))])
            ),
            "both": {
                f"{g}/{lo}": sum(1 for r in shadow if r["github"] == g and r["local"] == lo)
                for g in (GREEN, RED)
                for lo in (GREEN, RED)
            },  # GitHub's verdict first
            "not_compared": {
                "skipped": len(skipped),
                "skipped_why": why,
                "stopped": sum(1 for r in side if r.get("local") == STOPPED),
                "broken": sum(1 for r in side if r.get("local") == BROKEN and not _github_only(r)),
                "github_only": sum(1 for r in side if _github_only(r)),
                "no_github_verdict": sum(1 for r in done if r.get("github") not in (GREEN, RED)),
            },
        },
        "again": again_counts(
            root, time.time() - (hours * 3600 if hours is not None else AGAIN_DAYS * 86400)
        ),
        "local": {
            "groups": len(local),
            "busy": sum(1 for r in got if r.get("mode") == "local" and r.get("local") == SKIPPED),
            "merged": len(merged),
            "minutes_to_merged_middle": _round(_middle(merged)),
            "fell_back": sum(
                1
                for r in got
                if r.get("mode") == "local" and r.get("local") == BROKEN and not _github_only(r)
            ),
            "github_only": sum(1 for r in got if r.get("mode") == "local" and _github_only(r)),
        },
    }


GITHUB_SAID = 200  # characters of GitHub's line shown with a group it failed and the local check passed


def _github_said(r: dict) -> str:
    """What GitHub failed in a group the local check passed (its failed checks, as the queue wrote them down): the
    reason of the difference, without a look at GitHub. Up to 4 Dec every such difference had to be looked up by
    hand: 34 of them were click-throughs, the clock suites, the full workspace suite and the Windows parts, none of
    which the local check runs (ORCH-1120)."""
    said = str(r.get("github_line") or "")
    if r.get("github") != RED or not said:
        return ""
    said = said.split("NOT green: ", 1)[-1]
    return "; GitHub: " + (said if len(said) <= GITHUB_SAID else said[:GITHUB_SAID].rstrip() + " ...")


def _round(x: float | None) -> float | None:
    return None if x is None else round(x, 1)


def text(s: dict) -> str:
    sh, lo = s["shadow"], s["local"]
    lines = [
        f"Side by side: {sh['groups']} group(s) with both verdicts, {sh['same']} the same"
        + (
            f", local check {sh['check_minutes_middle']} min at the middle."
            if sh["check_minutes_middle"] is not None
            else "."
        ),
    ]
    for r in sh["different"]:
        lines.append(
            f"  different: {r['url']} GitHub {r['github']}, local {r['local']} ({r.get('line') or ''})"
            + _github_said(r)
        )
    both, no = sh.get("both") or {}, sh.get("not_compared") or {}
    if sh["groups"]:
        lines.append(
            f"  both green {both.get('green/green', 0)}, both red {both.get('red/red', 0)}, "
            f"GitHub green and local red {both.get('green/red', 0)}, "
            f"GitHub red and local green {both.get('red/green', 0)}."
        )
    if any(v for k, v in no.items() if k != "skipped_why"):
        lines.append(
            f"  not compared: {no['skipped']} not started, {no['stopped']} stopped early, "
            f"{no['broken']} where the local check broke, {no.get('github_only', 0)} GitHub only, "
            f"{no['no_github_verdict']} without a verdict of GitHub."
        )
        for k, n in sorted(no["skipped_why"].items(), key=lambda kv: -kv[1]):
            lines.append(f"    not started {n} time(s): {k}")
    lines.append(
        f"Local check: {lo['groups']} group(s), {lo['merged']} merged"
        + (
            f", {lo['minutes_to_merged_middle']} min from built to merged at the middle"
            if lo["minutes_to_merged_middle"] is not None
            else ""
        )
        + f"; {lo['fell_back']} went to GitHub because the check broke; {lo.get('github_only', 0)} GitHub only"
        + (f"; {lo['busy']} went there because this computer was busy." if lo.get("busy") else ".")
    )
    if s.get("again"):
        lines.append("Passed only on the second try:")
        lines += [
            f"  {n} time(s): {t}" for t, n in sorted(s["again"].items(), key=lambda kv: (-kv[1], kv[0]))
        ]
    return "\n".join(lines)
