"""A release walk run as a script first (ORCH-3321), instead of a helper run for every walk.

When `github.release_walk_call` names a command, the release keeper still opens one ticket per walk in
`github.release_walks`, but starts no helper on it. It starts this module in its own process (spawn), one
walk at a time. It:
  1. runs the command once, in a fresh results folder, with {commit}, {walk} and {out} filled in, GitHub
     tokens dropped, stdin closed, for at most WALK_TIMEOUT (its whole process group is stopped after that);
  2. keeps the evidence on the ticket's files: the steps (walk-steps.md), the findings (walk-findings.json),
     the end of the output (walk.log, with the guard line), and the text files of the results' evidence/
     folder (walk-evidence-*.txt, e.g. the test home's terminal screens); each is secret-scanned first;
  3. the command ended with 0, wrote findings.json as a list with no finding (entries marked "good" are
     not findings) and wrote steps.md: the walk is recorded as passed for exactly that commit
     (releasekeeper.record_walk), two tasks are done with their evidence and the ticket is finished;
     no helper;
  4. anything else (a finding, a non-zero end, no readable results, too long): the helper is started on the
     ticket. It starts on Sonnet (the walk ticket's small hint) and moves up when the work turns hard.
Its own record (release-walk-calls/<n>-<walk>.json: sha, pid, state) lets the keeper start the helper when
this process died without an answer, and start the next walk only when this one ended. The keeper never
waits.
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
import time
from pathlib import Path

from orch import adapters, runs, tickets
from orch.errors import Refused

WALK_TIMEOUT = 90 * 60  # seconds; a full walk takes 15 to 25 minutes
LOG_KEEP = 8 * 1024  # of the walk's output kept on the ticket
FILE_MAX = 256 * 1024  # a results file bigger than this stays out of the ticket
EVIDENCE_MAX = 10  # text files of the evidence folder copied to the ticket
BY = "agent:release-keeper"
DROP_ENV = (
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "GH_ENTERPRISE_TOKEN",
    "GITHUB_ENTERPRISE_TOKEN",
    "ORCH_RUN",
    "ORCH_TICKET",
    "ORCH_VIA",
    "ORCH_AGENT",
)
GUARD_RE = re.compile(r"GUARD (OK|FAIL)[^\n]*")
STEPS_RE = re.compile(r"(\d+) PASS / (\d+) FAIL of (\d+)")
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}$")


# ---------------------------------------------------------------- the setting


def command(spec: str | None) -> list[str]:
    """argv of the walk command ([] when none is set or it cannot be read); ~ expanded."""
    try:
        argv = adapters.split_command(str(spec or "").strip())
    except ValueError:
        return []
    if argv:
        argv[0] = os.path.expanduser(argv[0])
    return argv


def check_command(value: str) -> str:
    v = " ".join(str(value or "").split())
    try:
        argv = adapters.split_command(v)
    except ValueError:
        raise Refused(f"This command could not be read: {v[:80]}") from None
    exe = Path(os.path.expanduser(argv[0])) if argv else Path()
    if not argv or not exe.is_absolute() or not exe.is_file() or not os.access(exe, os.X_OK):
        raise Refused("Start the command with the full path of a program, e.g. /path/walk.sh {commit} {out}")
    if not any("{out}" in a for a in argv):
        raise Refused("Name the results folder as {out}: the walk writes findings.json and steps.md there.")
    return v


# ---------------------------------------------------------------- the call's own record


def _key(n: int, walk: str) -> str:
    if not NAME_RE.match(walk):
        raise Refused(f"{walk} is not a walk name.")
    return f"{int(n)}-{walk}"


def _path(root: Path, n: int, walk: str) -> Path:
    return runs.run_dir(root) / "release-walk-calls" / f"{_key(n, walk)}.json"


def out_dir(root: Path, n: int, walk: str) -> Path:
    return runs.run_dir(root) / "release-walk-calls" / _key(n, walk)


def _write(root: Path, n: int, walk: str, rec: dict) -> None:
    p = _path(root, n, walk)
    p.parent.mkdir(parents=True, exist_ok=True)
    runs._atomic(p, json.dumps(rec) + "\n")


def _alive(pid) -> bool:
    from orch import services

    return services.pid_alive(pid) if isinstance(pid, int) else False


def state(root: Path, n: int, walk: str) -> dict:
    try:
        rec = json.loads(_path(root, n, walk).read_text(encoding="utf-8"))
    except (OSError, ValueError, Refused):
        return {}
    if not isinstance(rec, dict):
        return {}
    return {**rec, "alive": _alive(rec.get("pid"))}


def _env() -> dict:
    return {k: v for k, v in os.environ.items() if k not in DROP_ENV}


def spawn(root: Path, tid: str, n: int, walk: str, sha: str) -> str:
    """Starts the walk in its own process (the keeper does not wait). Refused/OSError when it cannot start."""
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise Refused("The release commit is not a full commit id.")
    log = _path(root, n, walk).with_suffix(".log")
    log.parent.mkdir(parents=True, exist_ok=True)
    argv = [sys.executable, "-I", "-P", "-m", "orch.walkcall", str(root), tid, str(int(n)), walk, sha]
    with open(log, "ab") as out:
        p = subprocess.Popen(  # noqa: S603 - fixed argv
            argv,
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            env=_env(),
            start_new_session=os.name != "nt",
        )
    _write(root, n, walk, {"sha": sha, "pid": p.pid, "state": "running", "tid": tid, "at": tickets.now()})
    return "the walk script started (a helper only when it finds something)"


# ---------------------------------------------------------------- the run


def run_command(argv: list[str], out: Path, timeout: int | None = None) -> tuple[int | None, str]:
    """(exit code or None when it did not end in time / could not start, its output)."""
    timeout = timeout or WALK_TIMEOUT
    log = out / "walk-output.log"
    try:
        with open(log, "wb") as fh:
            p = subprocess.Popen(  # noqa: S603 - the owner's configured command
                argv,
                cwd=out,
                stdin=subprocess.DEVNULL,
                stdout=fh,
                stderr=subprocess.STDOUT,
                env=_env(),
                start_new_session=os.name != "nt",
            )
            try:
                rc: int | None = p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    if os.name != "nt":
                        os.killpg(p.pid, signal.SIGKILL)  # the walk's browser and servers too
                    else:
                        p.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    p.wait(timeout=30)
                rc = None
    except OSError as ex:
        return None, f"could not start: {ex}"
    try:
        text = log.read_bytes()[-LOG_KEEP:].decode("utf-8", "replace")
    except OSError:
        text = ""
    return rc, text


def findings(out: Path) -> list | None:
    """The real findings of findings.json (entries marked "good" left out); None when it is missing or not a
    list."""
    try:
        data = json.loads((out / "findings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    return [f for f in data if not (isinstance(f, dict) and str(f.get("severity") or "") == "good")]


def summary(steps: str, log: str) -> str:
    """'16 of 16 steps pass, GUARD OK: ...' from the steps table and the walk's output (what is there)."""
    parts = []
    m = STEPS_RE.search(steps)
    if m:
        parts.append(f"{m.group(1)} of {m.group(3)} steps pass")
    g = list(GUARD_RE.finditer(log))
    if g:
        parts.append(g[-1].group(0).strip()[:120])
    return ", ".join(parts)


def keep_evidence(root: Path, tid: str, out: Path, log: str) -> list[str]:
    """Copies what the walk left into the ticket's files, each secret-scanned. Returns the names kept."""
    from orch import secretscan

    arts = tickets.artifacts_dir(root, tid)
    arts.mkdir(parents=True, exist_ok=True)
    items: list[tuple[str, Path | str]] = [
        ("walk-steps.md", out / "steps.md"),
        ("walk-findings.json", out / "findings.json"),
        ("walk.log", log),
    ]
    ev = out / "evidence"
    if ev.is_dir() and not ev.is_symlink():
        base = ev.resolve()
        txt = sorted(  # its own text files only: no link, nothing outside the folder
            p
            for p in ev.iterdir()
            if p.suffix == ".txt" and not p.is_symlink() and p.is_file() and p.resolve().parent == base
        )
        items += [(f"walk-evidence-{p.name}", p) for p in txt[:EVIDENCE_MAX]]
    kept = []
    for name, src in items:
        if isinstance(src, Path):
            try:
                if src.is_symlink() or not src.is_file() or src.stat().st_size > FILE_MAX:
                    continue
                text = src.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
        else:
            text = src
        if not text.strip():
            continue
        if secretscan.find(text, root):
            text = f"(Left out: {name} looked like it holds a secret. The walk's own folder still has it.)\n"
        with contextlib.suppress(OSError):
            (arts / name).write_text(text, encoding="utf-8")
            kept.append(name)
    return kept


def _closed(root: Path, tid: str) -> bool:
    try:
        st = str(tickets.load(root, tid).get("status") or "")
    except (Refused, OSError, ValueError):
        return True
    return st in ("done", "dropped")


def _finish_pass(root: Path, tid: str, n: int, walk: str, sha: str, line: str, kept: list[str]) -> bool:
    from orch import releasekeeper

    try:
        releasekeeper.record_walk(root, n, walk, "pass", line, BY, sha[:12])
    except (Refused, OSError, ValueError):
        return False
    files = ", ".join(kept) or "none"
    with contextlib.suppress(Refused, OSError, ValueError):
        for text, ref in (
            (
                "Run the walk script on the release commit",
                f"Walk script on {sha[:12]}: {line}. Files: {files}",
            ),
            ("Record the walk result", f"orch github release-walk {n} {walk} pass --commit {sha[:12]}"),
        ):
            _, item = tickets.check_add(root, tid, text, BY)
            ev = {"type": "note", "ref": ref[:400]}
            tickets.check_done(root, tid, item["id"], [json.dumps(ev)], BY)
        tickets.set_summary(
            root, tid, f"Release {n} {walk} walk passed by script, no helper: {line}"[:300], BY
        )
    with contextlib.suppress(Refused, OSError, ValueError):
        tickets.set_status(root, tid, "done", BY)
    return True


def start_helper(root: Path, tid: str) -> str:
    try:
        runs.start(root, tid, BY, priority="normal")
    except Exception as ex:  # noqa: BLE001 - busy, paused or no agent: the ticket waits in line
        return f"helper not started yet ({' '.join(str(ex).split())[:100]})"
    return "helper started"


def main(root: Path, tid: str, n: int, walk: str, sha: str) -> int:
    from orch import releasekeeper

    _write(
        root, n, walk, {"sha": sha, "pid": os.getpid(), "state": "running", "tid": tid, "at": tickets.now()}
    )

    def end(word: str, line: str = "") -> int:
        if word == "helper" and not _closed(root, tid):
            with contextlib.suppress(Refused, OSError, ValueError):
                tickets.log(root, tid, line[:400], BY)
            how = start_helper(root, tid)
            if how != "helper started":
                with contextlib.suppress(Refused, OSError, ValueError):
                    tickets.log(root, tid, how[:300], BY)
        _write(
            root, n, walk, {"sha": sha, "pid": os.getpid(), "state": word, "tid": tid, "at": tickets.now()}
        )
        return 0

    if _closed(root, tid):
        return end("dropped")
    argv = command(releasekeeper.Cfg(root).walk_call)
    if not argv:
        return end("helper", "No walk script is set (github.release_walk_call): the helper walks.")
    out = out_dir(root, n, walk)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    fill = {"{commit}": sha, "{walk}": walk, "{out}": str(out), "{n}": str(int(n))}
    for k, v in fill.items():
        argv = [a.replace(k, v) for a in argv]
    started = time.monotonic()
    rc, log = run_command(argv, out)
    took = int((time.monotonic() - started) // 60)
    if _closed(root, tid):  # the release was dropped while it walked
        return end("dropped")
    kept = keep_evidence(root, tid, out, log)
    found = findings(out)
    try:
        steps = (out / "steps.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        steps = ""
    files = f" Its output is in this ticket's files ({', '.join(kept)})." if kept else ""
    if rc is None:
        why = "did not end in time" if "could not start" not in log else log.strip()[:120]
        return end("helper", f"The walk script {why} (after {took} min): the helper walks.{files}")
    if rc != 0:
        guard = " GUARD FAIL: the real install changed, look at it first." if "GUARD FAIL" in log else ""
        return end("helper", f"The walk script ended with exit {rc}.{guard} The helper looks at it.{files}")
    if found is None or not steps.strip():
        return end("helper", f"The walk script wrote no findings.json or steps.md: the helper walks.{files}")
    if found:
        first = found[0] if isinstance(found[0], dict) else {}
        what = " ".join(str(first.get("title") or first.get("now") or "a finding").split())[:160]
        return end(
            "helper",
            f"The walk script found {len(found)} thing(s), first: {what}. The helper looks at each, opens "
            f"one ticket per real bug and records the result.{files}",
        )
    line = summary(steps, log) or "every step passed"
    line = f"walk script in a test home, no helper: {line}, no findings"
    if _finish_pass(root, tid, n, walk, sha, line, kept):
        return end("pass")
    return end("helper", f"The walk passed ({line}) but orch could not record it: the helper records it.")


if __name__ == "__main__":  # started by spawn(): root tid n walk sha
    a = sys.argv[1:]
    if (
        len(a) != 5
        or not a[2].isdigit()
        or not NAME_RE.match(a[3])
        or not re.fullmatch(r"[0-9a-f]{40}", a[4])
    ):
        sys.exit("usage: python -m orch.walkcall <root> <ticket> <n> <walk> <sha>")
    sys.exit(main(Path(a[0]), a[1], int(a[2]), a[3], a[4]))
