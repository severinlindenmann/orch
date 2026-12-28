"""Protected machines: a helper's command that connects to a production machine is refused.

The workspace lists its production machines (`orch config set workspace.protected_machines "<name>,..."`,
set by a person; a name is an ssh name or an address). A tool's before-tool hook
(`orch protected-check --hook <tool>`) reads the command about to run. When it is ssh, scp, sftp, rsync or
mosh to a listed machine, the hook answers with a refusal and a plain reason. Only a step that is a release
or deploy step (its text starts with "Release" or "Deploy") may connect.

The same hook also keeps simulator and Xcode starts off this computer when the workspace says phone
builds run in CI only (orch.iosbuilds, ORCH-2601), and refuses a `git push` to a held branch (orch.pushhold).

Only a tool with a before-tool hook has it (guard_hooks in agents/reminder.json), and the step's text is
the helper's own to write (R5.3).

Light security: a guard against a helper's mistake, not against a person or a malicious helper. The command
is read as text; a name inside a script file is not seen. Aliases of ~/.ssh/config are followed both ways
(an alias and its HostName count as the same machine).
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from orch import iosbuilds, pushhold

REMOTE_TOOLS = frozenset({"ssh", "scp", "sftp", "rsync", "mosh", "autossh", "ssh-copy-id"})
_SEGMENT = re.compile(r"[;|&\n]+")
_WORD = re.compile(r"[^\s'\"`()<>{}]+")
# ORCH-5662: programs whose words are only text to them (a message, a search), and programs that store or show
# what they are handed and never run it. Everything else may run a text, so it is read strictly.
_TEXT_TOOLS = frozenset({"echo", "printf", "rg", "grep", "egrep", "fgrep"})
_TEXT_SUBS = {
    "git": frozenset({"commit", "log", "tag", "notes"}),
    "gh": frozenset({"pr", "issue", "release"}),
    "orch": frozenset({"ask", "check", "evidence", "log", "note", "ticket"}),
}
_STORES = frozenset({"cat", "tee", "cd", "ls", "head", "tail", "wc", "mkdir", "pwd", "true"})
_GIT_STORES = frozenset({"add", "push", "status", "diff", "fetch", "pull", "show", "switch", "checkout"})
_FLOW = re.compile(r"[|>]|<<|<\(")  # a text may go from one program of the line to another
# shell forms the one shell reader does not know, and a file git itself runs or reads
_UNREAD = re.compile(r"\$'|\$\{|<<<|\bcase\b|\\`|`[^`]*#|\.git/|\.husky|hooks")
_DOC = re.compile(r"<<(-?)[ \t]*(['\"]?)(\w+)\2(?=[\s;|&)]|$)")  # a here-document with a plain mark
_DEPLOY = re.compile(r"^\s*(release|deploy)\b", re.IGNORECASE)


def _ssh_aliases(home: Path | None = None) -> dict[str, str]:
    """{alias: HostName} from ~/.ssh/config (simple `Host` / `HostName` lines; no Include, no wildcards)."""
    cfg = (home or Path.home()) / ".ssh" / "config"
    try:
        lines = cfg.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    out: dict[str, str] = {}
    names: list[str] = []
    for line in lines:
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        key, val = parts[0].lower(), parts[1].strip()
        if key == "host":
            names = [n.lower() for n in val.split() if not any(c in n for c in "*?!")]
        elif key == "hostname":
            for n in names:
                out.setdefault(n, val.lower())
    return out


def expand(machines: list[str], home: Path | None = None) -> set[str]:
    """The listed names plus every other name for the same machine in ~/.ssh/config."""
    names = {m.lower() for m in machines}
    aliases = _ssh_aliases(home)
    for _ in range(2):
        for alias, host in aliases.items():
            if alias in names or host in names:
                names |= {alias, host}
    return names


def _host_of(word: str) -> str:
    w = word.lower()
    if w.startswith("ssh://"):
        w = w[6:]
    w = w.rsplit("@", 1)[-1]  # user@host
    if w.startswith("["):  # [v6]:path
        return w[1:].split("]", 1)[0]
    return w.split(":", 1)[0].split("/", 1)[0]


def _connects(words: list[str], names: set[str]) -> str | None:
    """The listed machine that stands anywhere after a remote tool in these words."""
    for i, w in enumerate(words):
        if os.path.basename(w) in REMOTE_TOOLS:
            for arg in words[i + 1 :]:
                host = _host_of(arg)
                if host in names:
                    return host
                # -oHostName=x / -o HostName=x is rare; a plain scp "host:path" is covered above
    return None


def _plain(text: str, names: set[str]) -> str | None:
    """The strict reading: every word counts, also one inside quotes."""
    found = (_connects(_WORD.findall(seg), names) for seg in _SEGMENT.split(text))
    return next((host for host in found if host), None)


def _kind(name: str, args: list[str]) -> str:
    """ "text": the words are only text to this program; "stores": it runs nothing it is handed; else ""."""
    if name in _TEXT_TOOLS:
        return "" if any(a.startswith("--pre") for a in args) else "text"  # rg --pre <program>
    if name in _STORES:
        return "stores"
    if name == "git":
        while args[:1] == ["-C"]:
            args = args[2:]
    sub = args[0] if args else ""
    if sub in _TEXT_SUBS.get(name, ()):
        return "text"
    return "stores" if name == "git" and sub in _GIT_STORES else ""


def _docs_read(command: str) -> bool:
    """Is every here-document of the line one whose text surely is only text: its mark is plain, its end is
    there, and the shell runs no $(...) in it?"""
    docs = list(_DOC.finditer(command))
    if len(docs) != command.count("<<"):
        return False
    for m in docs:
        rest = command[m.end() :]
        if not re.search(rf"^\t*{m[3]}\r?$", rest, re.MULTILINE):
            return False
        if not m[2] and ("$(" in rest or "`" in rest):
            return False
    return True


def find_target(command: str, machines: list[str], home: Path | None = None) -> str | None:
    """The listed machine this command connects to, or None. ORCH-5662: a tool and a machine that are only
    named in a message, a search, a comment or a here-document for a file are no connection. As soon as
    another program of the line could run that text, the strict reading stays."""
    names = expand(machines, home)
    strict = _plain(command or "", names) if names else None
    if strict is None:
        return None
    cmds: list[list[str]] = []
    iosbuilds._scan(command, 0, cmds, [])  # noqa: SLF001 - the one shell reader
    if _UNREAD.search(command) or not _docs_read(command):
        return strict
    flows = _FLOW.search(command) is not None
    for words in cmds:
        if all(w.isdigit() for w in words):  # what the reader leaves of 2>&1
            continue
        name, args, shell = iosbuilds._command(words)  # noqa: SLF001
        kind = "" if shell else _kind(name, args)
        if not kind and (flows or any("$" in w for w in words)):
            return strict
        front = words[: len(words) - len(args)]  # VAR=value and wrappers in front of the program
        read = " ".join(front if kind == "text" else words)
        if _plain(re.sub("[=,]", " ", read), names):
            return strict
    return None


def is_deploy_step(root: Path, ticket: str | None) -> bool:
    """True when the step the run is working on is a release or deploy step."""
    if not ticket:
        return False
    try:
        from orch import tickets

        t = tickets.load(root, ticket)
    except Exception:  # noqa: BLE001 - a hook never fails the tool; unknown = not a deploy step
        return False
    for c in t.get("checklist") or []:
        if c.get("state") == "doing" and _DEPLOY.match(str(c.get("text") or c.get("title") or "")):
            return True
    return False


def reason(host: str) -> str:
    return (
        f"{host} is a protected machine (production). A helper does not connect to it outside a release or "
        "deploy step. Run the test in CI or on a throwaway server instead, or ask the owner."
    )


def verdict(root: Path, command: str, ticket: str | None, home: Path | None = None) -> str | None:
    """The refusal sentence for this command, or None when it may run."""
    from orch import config

    host = find_target(command, config.protected_machines(root), home)
    if host is None or is_deploy_step(root, ticket):
        return None
    return reason(host)


def hook_answer(data) -> str | None:
    """The before-tool refusal for one tool payload (a dict), as the one JSON line the tool reads, or None
    when the command may run. Never raises (a hook never gets in the agent's way)."""
    try:
        if not isinstance(data, dict) or data.get("tool_name") != "Bash":
            return None
        command = (data.get("tool_input") or {}).get("command")
        if not isinstance(command, str):
            return None
        from orch import workcheck

        env = os.environ.get("ORCH_ROOT")  # a run in its own copy sits outside the workspace folder
        root = Path(env) if env else workcheck.find_root(Path(data.get("cwd") or os.getcwd()))
        why = verdict(root, command, os.environ.get("ORCH_TICKET"))
        if not why:  # ORCH-2601: with "iOS builds in CI only" on, no simulator and no Xcode build here
            cwd = data.get("cwd")
            why = iosbuilds.verdict(root, command, Path(cwd) if isinstance(cwd, str) and cwd else None)
        if not why:  # a branch that is being checked takes no push (orch.pushhold)
            cwd = data.get("cwd")
            why = pushhold.verdict(root, command, Path(cwd) if isinstance(cwd, str) and cwd else Path.cwd())
        if not why:
            return None
        return json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": why,
                }
            }
        )
    except BaseException:  # noqa: BLE001
        return None


def hook_main(argv: list[str] | None = None, watchdog=None) -> int:
    """`orch protected-check --hook <tool>`: exit 0 always. When the command is refused, stdout carries the
    tool's one JSON refusal (the before-tool refusal: `permissionDecision: deny`)."""
    if watchdog is not None:
        watchdog.cancel()
    try:
        line = hook_answer(json.loads(sys.stdin.read(1024 * 1024) or "{}"))
        if line:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
    except BaseException:  # noqa: BLE001
        pass
    return 0
