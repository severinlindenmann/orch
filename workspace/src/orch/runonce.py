"""Run once, and the commands a helper may run without asking (ORCH-3274, plan approved 6 Dec).

Run once: a run card with a command orch did not check (class "copy": a shell script, a build tool) gets
Run once in the dashboard. The person's click (the one-time person grant, as for Run it now) with `confirmed`
and the card's digest starts ONE job of the job runner (orch.localrun, ORCH-3272): the exact argument list,
no shell, in the workspace folder, orch's small fixed environment, stdin closed, its own process group, at
most 10 minutes. The chat shows its output live. Ended with exit 0, the card is answered "I ran it" with the
exit code and the last lines as proof (the helper reads that answer); otherwise the card stays open with the
error. The phone never runs it.

Allowed without asking (the words the owner picked, q2 6 Dec): after a Run once that ended with exit 0 its
line offers "Allow without asking next time". Only the person adds or removes an entry, by a click in
the signed-in dashboard (the person grant; never a helper, a script or a token-login browser). An entry is
(workspace folder, program by absolute path, exact argument list, for a script file the sha256 of its
content). A helper runs it with `orch run allowed <ticket> -- <argv...>`: orch finds the entry, reads the
script once, checks its hash, runs THAT content from a private copy and shows the run in the chat like Run
once. An edited script, another argument or another folder is refused with the way to ask instead.

Only a script of this workspace is offered for the list (an interpreter with a workspace script file, or a
workspace script run directly), and every other argument that names a workspace file is hashed and copied too.
Not offered (Run once only), with orch's reason on the card: any system program on its own (its behaviour
depends on files orch does not hash), an argument that is a link or a path outside the workspace, a command
that reaches another
computer (ssh, scp, rsync, a host:path argument) or names a deploy, sudo and other rights changers, `rm -r`,
secrets tools, orch itself (its own commands have their own cards), code written on the line (`-c`, `-e`), and
a script that is not a file of this workspace. These words are warnings, not the boundary: the boundary is the
exact argument list plus the person's click.

What the list is: it saves the person the OK click for commands they trust. It is not a sandbox. The command
has the person's account's rights, as the helper's own permission screen would give it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
from datetime import UTC, datetime
from pathlib import Path

from orch import procs
from orch.errors import Refused

POLICY = 1  # bump when the rules below change: entries made under older rules are not used
LIST_FILE = "allowed-commands.json"
ENTRIES_MAX = 200
SCRIPT_MAX = 256 * 1024  # bytes of a script file that is hashed and copied
INTERPRETERS = ("sh", "bash", "zsh", "dash", "fish", "ksh", "python3", "python", "node", "ruby", "perl")
INTERPRETER = re.compile(
    r"^(?:[a-z]*sh|python[\d.]*|pypy[\d.]*|node(js)?|bun|deno|ruby[\d.]*|perl[\d.]*|"
    r"php[\d.]*|lua[\d.]*|rscript|tclsh|osascript|pwsh|powershell)$",
    re.I,
)
# programs that run what a build or project file says: an edit of that file would change what runs
RUNNERS = (
    "make",
    "gmake",
    "npm",
    "npx",
    "pnpm",
    "yarn",
    "cargo",
    "uv",
    "uvx",
    "poetry",
    "pipenv",
    "just",
    "task",
    "gradle",
    "gradlew",
    "mvn",
    "go",
    "dotnet",
    "bundle",
    "rake",
    "tox",
    "nox",
    "invoke",
    "pip",
    "pip3",
)
INLINE = ("-c", "-e", "--eval", "-E", "-r", "--exec", "-x")  # code on the line (any interpreter)
REMOTE = ("ssh", "scp", "sftp", "rsync", "mosh", "telnet", "ftp", "rclone")
RIGHTS = ("sudo", "doas", "su", "pkexec", "runas", "chown", "chmod", "launchctl", "crontab")
WRAPPERS = ("env", "eval", "exec", "xargs", "nohup", "time", "nice", "timeout", "command", "builtin")
SECRETS = ("security", "pass-cli", "op", "gpg", "keychain", "bw", "vault")
DEPLOY = re.compile(r"(?i)deploy|publish|release|\bprod(uction)?\b")
HOST_ARG = re.compile(r"^[\w.-]+@[\w.-]+(:|$)|^[\w-]+(\.[\w-]+)+:\S")  # user@host, host.domain:path
SCRIPT_REMOTE = re.compile(r"(?m)(^|[\s;|&(`])(ssh|scp|sftp|rsync|sudo|doas)\s")
ORCH_REFUSAL = (  # ORCH-4903: an orch command never runs by a click alone
    "An orch command does not run with Run once: use Run in terminal on the card and press Enter there."
)
PERSON_REFUSAL = "Only you can do this, with a click in the signed-in dashboard."
LIST_REFUSAL = (
    "Only you add or remove commands allowed without asking, with a click in the dashboard. "
    "A helper never can."
)
SCOPE_WORDS = (
    "Runs without asking; it has your account's rights. For a script, orch checks that file's content "
    "only, not what it calls."
)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _path_dirs() -> list[str]:
    from orch import runcard

    extra = ("~/.local/bin", "~/.cargo/bin", "~/.npm-global/bin", "~/.bun/bin")
    return [*runcard.SAFE_DIRS, *(os.path.expanduser(x) for x in extra)]


def job_env(root: Path) -> dict:
    """orch's small fixed environment (as run cards use): no helper marks, no loader or startup settings."""
    from orch import runcard

    env = runcard._env(root)  # noqa: SLF001 - the one fixed environment of commands orch runs for the person
    env["PATH"] = os.pathsep.join(_path_dirs())
    return env


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _workspace_file(root: Path, name: str) -> Path:
    """A script file of this workspace: a plain file inside the folder, never a link. Refused otherwise."""
    root = Path(os.path.realpath(root))
    p = Path(name)
    cand = p if p.is_absolute() else root / p
    if cand.is_symlink():
        raise Refused(f"{name} is a link. Give the script file itself.")
    real = Path(os.path.realpath(cand))
    if not _inside(real, root):
        raise Refused(f"{name} is not a file of this workspace.")
    if not real.is_file():
        raise Refused(f"{name} is not a file in this workspace.")
    if real.stat().st_size > SCRIPT_MAX:
        raise Refused(f"{name} is larger than {SCRIPT_MAX // 1024} KB.")
    return real


def plan(root: Path, argv: list[str]) -> dict:
    """What runs for an argument list: {argv, exe, cwd, script?: {index, path, sha256}}. Refused when the
    program cannot be found or the script is not a plain file of the workspace."""
    root = Path(os.path.realpath(root))
    if not argv or not all(isinstance(a, str) and a for a in argv):
        raise Refused("Give the command to run.")
    prog = argv[0]
    out: dict = {"argv": list(argv), "exe": None, "cwd": str(root), "script": None}
    idx = None
    if "/" in prog:
        cand = Path(prog) if Path(prog).is_absolute() else root / prog
        if _inside(Path(os.path.realpath(cand)), root) or not Path(prog).is_absolute():
            idx = 0  # a script file of the workspace, run directly
        elif cand.is_file() and os.access(cand, os.X_OK):
            out["exe"] = os.path.realpath(cand)
        else:
            raise Refused(f"{prog} is not a program on this computer.")
    else:
        found = shutil.which(prog, path=os.pathsep.join(_path_dirs()))
        if not found:
            raise Refused(f"{prog} is not installed in the usual folders of this computer.")
        out["exe"] = os.path.realpath(found)
        base = Path(prog).name
        if INTERPRETER.match(base) and len(argv) > 1 and not argv[1].startswith("-"):
            idx = 1
    if idx is not None:
        f = _workspace_file(root, argv[idx])
        if idx == 0 and not os.access(f, os.X_OK):
            raise Refused(f"{prog} cannot be run directly: run it with its program, e.g. sh {prog}.")
        out["script"] = {"index": idx, "path": str(f.relative_to(root)), "sha256": _sha(f.read_bytes())}
    # every other argument that names a file of the workspace is hashed too: an edit of it asks again
    files = []
    for i, a in enumerate(argv[1:], start=1):
        if i == idx or a.startswith("-"):
            continue
        cand = Path(a) if Path(a).is_absolute() else root / a
        with contextlib.suppress(OSError, ValueError):
            if not (cand.is_symlink() or cand.exists()):
                continue
            if cand.is_symlink() or not _inside(Path(os.path.realpath(cand)), root) or not cand.is_file():
                out["loose"] = True  # a link, a folder or a path outside the workspace: never on the list
                continue
            f = _workspace_file(root, a)
            files.append({"index": i, "path": str(f.relative_to(root)), "sha256": _sha(f.read_bytes())})
    out["files"] = files
    return out


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def job_argv(root: Path, d: Path, rec: dict) -> list[str]:
    """The argument list a job runs. A script is read ONCE, its hash checked against the one shown or
    allowed, and that content runs from a private copy in the job's folder (a swap after the check cannot
    win). Refused when the script changed."""
    argv = list(rec["argv"])
    for f in rec.get("files") or []:  # each hashed file is read once and the command reads that copy
        data = _workspace_file(Path(rec.get("folder") or root), f["path"]).read_bytes()
        if _sha(data) != f.get("sha256"):
            raise Refused(f"{f['path']} changed after it was shown. Nothing ran.")
        copy = d / f"arg{int(f['index'])}{Path(f['path']).suffix[:12]}"
        fd = os.open(copy, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        argv[int(f["index"])] = str(copy)
    sc = rec.get("script")
    if isinstance(sc, dict):
        f = _workspace_file(Path(rec.get("folder") or root), sc["path"])
        data = f.read_bytes()
        if _sha(data) != sc.get("sha256"):
            raise Refused("the script changed after it was shown. Nothing ran.")
        copy = d / "script"
        fd = os.open(copy, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o700)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        argv[sc["index"]] = str(copy)
    if rec.get("exe") and (not isinstance(sc, dict) or sc.get("index") != 0):
        argv[0] = rec["exe"]
    return argv


def allow_why(root: Path, p: dict) -> str | None:
    """Why this command is never offered for the list (orch's words), or None when it may be."""
    argv = p["argv"]
    base = Path(argv[0]).name
    words = [base, *argv[1:]]
    if base in REMOTE or any(HOST_ARG.match(a) for a in argv[1:]):
        return "It reaches another computer, so it asks every time."
    if base in RIGHTS:
        return "It changes rights, so it asks every time."
    if base in WRAPPERS:
        return "It starts another command, so it asks every time."
    if base in SECRETS:
        return "It handles secrets, so it asks every time."
    if base == "orch":
        return "orch's own commands have their own cards."
    if base == "rm" and any(
        a.startswith("-") and ("r" in a or "f" in a or a in ("--recursive", "--force")) for a in argv[1:]
    ):
        return "It deletes with -r or -f, so it asks every time."
    if base in RUNNERS:
        return "It runs what a project file says, so it asks every time."
    if INTERPRETER.match(base) and len(argv) > 1 and p.get("script") is None:
        if argv[1] in INLINE or argv[1].startswith("-"):
            return "It runs code written on the line, so it asks every time."
        return "Its script is not a file of this workspace, so it asks every time."
    if INTERPRETER.match(base) and len(argv) == 1:
        return "It reads code from its input, so it asks every time."
    if any(DEPLOY.search(w) for w in words) or (p.get("script") and DEPLOY.search(p["script"]["path"])):
        return "A deploy asks every time."
    sc = p.get("script")
    # allow-only (security review 6 Dec): a system program's behaviour depends on files orch does not hash
    if not sc:
        return "Only a script of this workspace can be allowed without asking. This one asks every time."
    if p.get("loose"):
        return "It names a link or a file outside this workspace, so it asks every time."
    if sc:
        with contextlib.suppress(OSError, Refused):
            text = _workspace_file(root, sc["path"]).read_text("utf-8", "replace")
            if SCRIPT_REMOTE.search(text):
                return "The script reaches another computer or asks for more rights, so it asks every time."
    return None


# ------------------------------------------------------------------ the list


def _list_path(root: Path) -> Path:
    from orch import home

    return home.guarded_home(root) / LIST_FILE


def _load(root: Path) -> list[dict]:
    try:
        v = json.loads(_list_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = v.get("entries") if isinstance(v, dict) else None
    return [r for r in rows if isinstance(r, dict) and r.get("v") == POLICY] if isinstance(rows, list) else []


def _save(root: Path, rows: list[dict]) -> None:
    p = _list_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{secrets.token_hex(4)}.tmp")  # own name per write, never another's
    try:
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"entries": rows[-ENTRIES_MAX:]}, fh, ensure_ascii=False, indent=1)
        procs.replace(tmp, p)  # waits out a Windows reader holding the list open
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def _list_lock(root: Path, timeout: float = 10.0):
    """One lock around every read-modify-write of the list (outside review, 6 Dec): a helper's run that
    counts a use must never write back an entry the person just removed."""
    import time

    p = _list_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p.with_name(f".{p.name}.lock"), "a+b") as f:
        end = time.monotonic() + timeout
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > end:
                    raise Refused("The list of commands allowed without asking is busy. Try again.") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                if os.name == "nt":
                    import msvcrt

                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def _key(p: dict) -> str:
    sc = p.get("script") or {}
    files = [[f.get("index"), f.get("path"), f.get("sha256")] for f in p.get("files") or []]
    raw = json.dumps(
        [p["cwd"], p["argv"], p.get("exe"), sc.get("path"), sc.get("sha256"), files], ensure_ascii=False
    )
    return _sha(raw.encode("utf-8"))


def _mine(root: Path, rows: list[dict]) -> list[dict]:
    here = os.path.realpath(root)
    return [r for r in rows if r.get("cwd") == here]


def _public(r: dict) -> dict:
    sc = r.get("script") or None
    return {
        "id": r.get("id"), "command": r.get("command"), "added": r.get("added"), "by": r.get("by"),
        "last_used": r.get("last_used"), "uses": r.get("uses") or 0,
        "script": {"path": sc.get("path"), "sha256": sc.get("sha256")} if isinstance(sc, dict) else None,
    }  # fmt: skip


def listing(root: Path) -> list[dict]:
    """The commands allowed without asking in this workspace, newest first. Refused when the list is there but
    cannot be read: never an empty list then (ORCH-4924)."""
    try:
        p = _list_path(root)
    except Refused:
        return []
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
        broken = not isinstance(v, dict) or not isinstance(v.get("entries"), list)
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        broken = True
    if broken:
        raise Refused(
            "The list of commands allowed without asking could not be read. "
            f"Repair or remove {p}, then try again."
        )
    rows = _mine(root, _load(root))
    return [_public(r) for r in reversed(rows)]


def _person(by: str, person: bool, msg: str = PERSON_REFUSAL) -> None:
    from orch import localrun, tickets

    if not person or not by.startswith("human:") or localrun._token_browser() or tickets.agent_tool():  # noqa: SLF001
        raise Refused(msg)


def allow_offer(rec: dict) -> dict:
    """Whether a Run once job's line offers "Allow without asking next time" ({"ok"} or {"ok": False,
    why})."""
    root = Path(rec.get("folder") or ".")
    try:
        p = plan(root, rec.get("argv") or [])
        sc, was = p.get("script"), rec.get("script")
        if isinstance(was, dict) and (not sc or sc.get("sha256") != was.get("sha256")):
            return {"ok": False, "why": "The script changed after it ran."}
        if (p.get("files") or []) != (rec.get("files") or []):
            return {"ok": False, "why": "A file it reads changed after it ran."}
        if shown_command(rec) != rec.get("command"):
            return {"ok": False, "why": "This command cannot be allowed."}
        why = allow_why(root, p)
        if why:
            return {"ok": False, "why": why}
        if any(r.get("key") == _key(p) for r in _load(root)):
            return {"ok": False, "on": True, "why": "Allowed without asking already."}
    except Refused as e:
        return {"ok": False, "why": str(e)}
    return {"ok": True, "scope": SCOPE_WORDS}


def add(root: Path, tid: str, job: str, by: str, *, person: bool, shown: str | None = None) -> dict:
    """Allow without asking next time, from a Run once job of this ticket that ended with exit 0. `shown` is
    the
    command the person saw in the confirm (outside review, 6 Dec): a job edited after the sheet opened is
    refused,
    and so is a script that changed since it ran."""
    from orch import localrun, phone_results, tickets

    _person(by, person, LIST_REFUSAL)
    tickets.load(root, tid)
    d = localrun._job_dir(root, tid, job)  # noqa: SLF001
    rec = localrun._read(d)  # noqa: SLF001
    if (rec.get("kind") != "once" or rec.get("state") != "done" or rec.get("exit") != 0
            or not str(rec.get("by") or "").startswith("human:")):  # fmt: skip
        raise Refused("Only a command you ran once, that ended with exit 0, can be allowed without asking.")
    offer = allow_offer(rec)
    if not offer["ok"]:
        raise Refused(offer["why"])
    if shown is not None and shown != shown_command(rec):
        raise Refused("The command changed since you looked at it. Nothing was added.")
    p = plan(root, rec["argv"])
    if any((p.get(k) or None) != (rec.get(k) or None) for k in ("argv", "exe", "script", "files")):
        raise Refused("The script changed since it ran, so it was not added. Run it once again first.")
    entry = {
        "v": POLICY, "id": "a_" + secrets.token_hex(5), "key": _key(p), "cwd": p["cwd"], "argv": p["argv"],
        "exe": p.get("exe"), "script": p.get("script"), "files": p.get("files") or [],
        "command": shown_command({"argv": p["argv"]}), "added": _now(),
        "by": by, "ticket": tid, "last_used": None, "uses": 0,
    }  # fmt: skip
    with _list_lock(root):
        _save(root, [*_load(root), entry])
    with contextlib.suppress(Exception):
        shown = phone_results.cut_hidden(root, str(rec.get("command")), 200)
        tickets.note_history(root, tid, by, f"You allowed without asking: {shown}")
    return _public(entry)


def remove(root: Path, entry: str, by: str, *, person: bool) -> dict:
    _person(by, person, LIST_REFUSAL)
    with _list_lock(root):
        rows = _load(root)
        mine = {r.get("id") for r in _mine(root, rows)}
        if not isinstance(entry, str) or entry not in mine:
            raise Refused("That command is not on the list of this workspace.")
        _save(root, [r for r in rows if r.get("id") != entry])
    return {"id": entry, "removed": True}


def _find(root: Path, p: dict) -> dict | None:
    k = _key(p)
    return next((r for r in _mine(root, _load(root)) if r.get("key") == k), None)


def _touch(root: Path, entry_id: str) -> None:
    with contextlib.suppress(Exception), _list_lock(root):
        rows = _load(root)
        if not any(r.get("id") == entry_id for r in rows):
            return
        for r in rows:
            if r.get("id") == entry_id:
                r["last_used"], r["uses"] = _now(), int(r.get("uses") or 0) + 1
        _save(root, rows)


def start_allowed(root: Path, tid: str, by: str, argv: list[str]) -> dict:
    """`orch run allowed`: a helper runs a command the person allowed without asking. Refused with the way to
    ask when it is not on the list, or its script changed."""
    from orch import localrun, tickets

    t = tickets.load(root, tid)
    if not argv:
        raise Refused("Give the command after --, e.g. orch run allowed <ticket> -- sh tools/check.sh")
    ask = f'Ask the person instead: orch ask {tid} "<why>" --run "<the command>"'
    try:
        p = plan(root, argv)
    except Refused as e:
        raise Refused(f"{e} {ask}") from None
    entry = _find(root, p)
    if entry is None:
        same = [r for r in _mine(root, _load(root)) if r.get("argv") == p["argv"]]
        if same and p.get("script"):
            raise Refused(f"The script changed since the person allowed it, so it asks again. {ask}")
        raise Refused(f"This command is not on the list of commands allowed without asking. {ask}")
    command = shown_command({"argv": p["argv"]})
    extra = {"kind": "allowed", "argv": p["argv"], "exe": p.get("exe"), "script": p.get("script"),
             "files": p.get("files") or [], "allowed": entry["id"],
             "allowed_on": entry.get("added")}  # fmt: skip
    with localrun._admit(root, tid):  # noqa: SLF001
        doc = localrun._start(root, t, by, command, extra)  # noqa: SLF001
    _touch(root, entry["id"])
    return doc


def _quote(a: str) -> str:
    import shlex

    return shlex.quote(a)


def shown_command(rec: dict) -> str:
    """The command words of a job as orch shows them, rebuilt from its argument list (never stored text)."""
    import shlex

    argv = rec.get("argv") or []
    return shlex.join(argv) if all(isinstance(a, str) for a in argv) else ""


def verify(root: Path, rec: dict) -> None:
    """The watcher's check before a Run once or allowed job runs (security review, 6 Dec): the job record
    lives in
    the workspace a helper can write, so what runs is checked again against what the person approved: for Run
    once the card's own command (parsed again), for an allowed command its entry on the list. Refused
    otherwise."""
    from orch import runcard, tickets

    argv = rec.get("argv")
    if isinstance(argv, list) and runcard.runs_orch([str(a) for a in argv]):  # also behind sudo, sh -c
        raise Refused(ORCH_REFUSAL)
    p = plan(root, argv or [])
    same = ("argv", "exe", "script", "files", "loose")
    if any((p.get(k) or None) != (rec.get(k) or None) for k in same):
        raise Refused("what was approved changed before it ran. Nothing ran.")
    if not str(rec.get("by") or "").startswith("human:") and rec.get("kind") == "once":
        raise Refused("only the person runs a card's command. Nothing ran.")
    if rec.get("kind") == "allowed":
        entry = _find(root, p)
        if entry is None or entry.get("id") != rec.get("allowed"):
            raise Refused("it is not on the list of commands allowed without asking. Nothing ran.")
        return
    card = rec.get("card") if isinstance(rec.get("card"), dict) else {}
    questions = tickets.load(root, rec["ticket"]).get("questions") or []
    q = next((x for x in questions if x.get("id") == card.get("q")), None)
    spec = runcard.check_spec(root, (runcard.card_of(q) or {}).get("run")) if q else None
    if not spec or spec["argv"] != p["argv"] or tickets.question_digest(q) != card.get("digest"):
        raise Refused("the card changed before it ran. Nothing ran.")


# ------------------------------------------------------------------ Run once on a card


def card_running(root: Path, tid: str, qid: str) -> bool:
    from orch import localrun

    return any(
        r.get("state") == "running" and isinstance(r.get("card"), dict) and r["card"].get("q") == qid
        for r in localrun._list(root, tid)  # noqa: SLF001
    )


def once(
    root: Path, tid: str, qid: str, digest: str | None, *, by: str, person: bool, via: str, confirmed: bool
) -> dict:
    """Run once on a run card with a command orch did not check: starts its job; the card is answered when
    it ends with exit 0 (ended)."""
    from orch import localrun, runcard, startnote, tickets

    attempt = {"at": _now(), "by": by, "via": via, "ticket": tid, "question": qid, "once": True}
    try:
        _person(by, person, runcard.PERSON_REFUSAL)
        if via == "phone":
            raise Refused("The phone runs only orch's own commands. Run this one at your computer.")
        t = tickets.load(root, tid)
        q = next((x for x in t.get("questions") or [] if x.get("id") == qid), None)
        if q is None:
            raise Refused(f"Ticket {tickets.called(t)} has no question {qid}.")
        tickets.refuse_if_taken_back(q)
        card = runcard.card_of(q)
        if card is None:
            raise Refused("That card has no command to run.")
        if q.get("answer") is not None:
            raise Refused(f"{qid} is answered already.")
        if digest is None or tickets.question_digest(q) != digest:
            raise Refused(runcard.CHANGED)
        startnote.question_here(root, t["id"], q)
        spec = runcard.check_spec(root, card.get("run"))
        if spec["class"] != "copy":
            raise Refused("This card has Run it now: use that.")
        if runcard.is_orch(spec["argv"]):
            raise Refused(ORCH_REFUSAL)
        if not confirmed:
            raise Refused("orch did not check this command: confirm it first (it runs exactly as shown).")
        p = plan(root, spec["argv"])
        extra = {"kind": "once", "argv": p["argv"], "exe": p.get("exe"), "script": p.get("script"),
                 "files": p.get("files") or [], "card": {"q": qid, "digest": digest},
                 **({"loose": True} if p.get("loose") else {})}  # fmt: skip
        with localrun._admit(root, tid):  # noqa: SLF001
            if card_running(root, tid, qid):
                raise Refused("It is running already. Wait for it to finish.")
            doc = localrun._start(root, t, by, shown_command(p), extra)  # noqa: SLF001
    except Refused as e:
        runcard._log(root, {**attempt, "refused": str(e)})  # noqa: SLF001
        raise
    runcard._log(root, {**attempt, "job": doc["id"], "argv": p["argv"]})  # noqa: SLF001
    return doc


def ended(root: Path, tid: str, rec: dict, word: str, tail: list[str]) -> None:
    """The end of a Run once or allowed job (called by the job's watcher): the ticket's line, and for a card
    its answer with the exit code and last lines as proof (exit 0) or the failed try (anything else)."""
    from orch import phone_results, runcard, tickets

    cmd = phone_results.cut_hidden(root, str(rec.get("command") or ""), 200)
    if rec.get("kind") == "allowed":
        with contextlib.suppress(Exception):
            tickets.note_history(root, tid, rec["by"], f"Ran without asking (you allowed it): {cmd} · {word}")
        return
    with contextlib.suppress(Exception):
        tickets.note_history(root, tid, rec["by"], f"You ran it once: {cmd} · {word}")
    card = rec.get("card") if isinstance(rec.get("card"), dict) else None
    if not card:
        return
    out = "\n".join(x[:300] for x in tail)
    secs = None
    with contextlib.suppress(Exception):
        secs = round(datetime.fromisoformat(rec["ended"]).timestamp() - float(rec["t0"]), 1)
    at = rec.get("at") or _now()
    ok = rec.get("state") == "done" and rec.get("exit") == 0
    attempt = {"at": at, "by": rec["by"], "exit": rec.get("exit"), "secs": secs, "ok": ok, "output": out,
               "reason": None if ok else ("exit" if rec.get("state") == "done" else "timeout")}  # fmt: skip
    entry = {**attempt, "ticket": tid, "question": card.get("q"), "job": rec.get("id"), "once": True}
    runcard._log(root, entry)  # noqa: SLF001
    if not ok:
        runcard._save_attempt(root, tid, card["q"], attempt, None)  # noqa: SLF001
        return
    d = {
        "action": "approve", "picked": None, "allows": runcard.OK_LABEL, "changes": [], "words": {"text": ""},
        "pins": [], "replaces": None, "replaced_by": None, "summary": runcard.OK_LABEL,
        "ran": {"at": at, "exit": 0, "secs": secs, "output": out, "digest": card.get("digest"), "once": True},
    }  # fmt: skip
    try:
        # the record read back at the end could have been edited meanwhile
        verify(root, {**rec, "ticket": tid})
        tickets.answer(root, tid, card["q"], runcard.OK_LABEL, rec["by"], "dashboard",
                       expected_question_digest=card.get("digest"), decision=d, person=True,
                       ran=True)  # fmt: skip
        runcard._save_attempt(root, tid, card["q"], attempt, None)  # noqa: SLF001
    except Refused as e:  # the card changed or was answered meanwhile: the run stays in the chat
        runcard._log(root, {"at": _now(), "ticket": tid, "question": card.get("q"), "refused": str(e)})  # noqa: SLF001
