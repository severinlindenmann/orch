"""Agent tool adapters: the only code (with agents/) that knows tool names and how a tool is run.

agents/ holds the built-in adapters (contracts/agent-adapter.schema.json). A user entry in
.orch/config.toml ([agents.<name>] with adapter, command, interactive) picks one of them; the generic
adapter turns any command line into an agent. Callers ask for argv and capabilities, never for a name.
"""

from __future__ import annotations

import contextlib
import copy
import functools
import importlib
import json
import os
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
import unicodedata
from collections.abc import Callable, Mapping
from pathlib import Path

from orch import agentsdata, config, launchenv, procs
from orch.errors import Refused
from orch.session_ids import SESSION_ID_RE, valid_session_id

SESSION_RE = SESSION_ID_RE
_SESSION_ARG = re.compile(r"^(\{session\}|--[a-z][a-z0-9-]*=\{session\})$")
_PLACEHOLDER = re.compile(r"\{(prompt|session|new_session|orch_hooks_file|allow)\}")
_VERSION = re.compile(r"\d+(?:\.\d+)+\S*")


# ---------------------------------------------------------------- the registry


def argv_errors(doc: Mapping) -> list[str]:
    """Order rules JSON Schema cannot express: {prompt} is a whole item after '--', {session} a whole item
    or --flag={session} (same rules as contracts/validate.py)."""
    out = []
    for name, a in (doc.get("adapters") or {}).items():
        for mode in ("oneshot", "live", "answer"):
            for key, argv in (a.get(mode) or {}).items():
                if not isinstance(argv, list):
                    continue
                for i, item in enumerate(argv):
                    where = f"{name}.{mode}.{key}[{i}]"
                    if "{prompt}" in item and (item != "{prompt}" or "--" not in argv[:i]):
                        out.append(f"{where}: {{prompt}} must be a whole item after '--'")
                    if "{session}" in item and not _SESSION_ARG.match(item):
                        out.append(f"{where}: {{session}} must be a whole item or --flag={{session}}")
    return out


@functools.cache
def _registry() -> dict:
    doc = agentsdata.load()
    errs = argv_errors(doc)
    if errs:
        raise RuntimeError("agents/: " + "; ".join(errs))
    return doc["adapters"]


_warned: set[str] = set()


# Names (case-folded path components) that steer a built-in agent tool from inside a project: its settings,
# hooks and MCP folders and its instruction files. Bringing back work that touches one needs a person's
# review (worktrees._control_paths); the tool names live here, not in the copies code.
AGENT_CONTROL_NAMES = frozenset({".claude", ".codex", "claude.md", "claude.local.md"})
# The guide files agents read in a project, in the order a profile proposal reads them (profile_propose.py).
GUIDE_FILES = ("AGENTS.md", "CLAUDE.md")
# Every file name (case-folded) an agent tool reads as its own guide, in any folder it works in.
GUIDE_NAMES = AGENT_CONTROL_NAMES | {g.lower() for g in GUIDE_FILES} | {"agents.override.md", "gemini.md"}


def outside_name(name: str) -> str:
    """The name a file from outside is saved under: one an agent tool would read as its guide gets
    `received-` in front (ORCH-4702). Give it the FINAL name, after all cleaning: a name checked before the
    cleaning can still turn into a guide's. Compared as a file system that ignores case sees it."""
    seen = unicodedata.normalize("NFKC", name).casefold().strip(" .")
    return f"received-{name}" if seen in GUIDE_NAMES else name


def builtin_names() -> list[str]:
    return list(_registry())


def notice_label(fmt: str) -> str:
    """The label of the built-in agent tool whose session tells of its background work in notices of this
    format (session.notices, e.g. "task-notification"); "" when none does. The Chat's subagent card names its
    engine with it (ORCH-3564), so the dashboard never names a tool itself."""
    for a in _registry().values():
        if (a.get("session") or {}).get("notices") == fmt:
            return str(a.get("label") or "")
    return ""


def load(name: str, root: Path | None = None) -> dict:
    """The adapter for an agent name: the built-in one, or the one a [agents.<name>] entry picks, with the
    user's command and interactive command added."""
    entry = config.agent_entries(root).get(name) if root is not None else None
    if entry and name in _registry():
        if name not in _warned:
            _warned.add(name)
            print(
                f"This folder's settings define an agent called '{name}'; pick another name. "
                "Using the built-in one.",
                file=sys.stderr,
            )
        entry = None
    base = entry["adapter"] if entry else name
    reg = _registry()
    if base not in reg:
        for pend in config.pending_agents(root) if root is not None else []:
            if pend["name"] == name:
                raise Refused(
                    f"This workspace asks to run an agent '{name}'. "
                    "Allow it on this machine first (Settings, or: orch private)."
                )
        raise Refused(f"No helper called '{name}'. See what is available: orch agents")
    a = copy.deepcopy(reg[base])
    a["name"], a["adapter"] = name, base
    a["label"] = a["label"].replace("{name}", name)
    a["command"] = (entry or {}).get("command")
    a["interactive"] = (entry or {}).get("interactive")
    if (entry or {}).get("prompt") in ("arg", "stdin") and base == "generic":
        a["prompt_via"] = entry["prompt"]
    a["from_settings"] = bool(entry and (entry.get("command") or entry.get("interactive")))
    if base == "generic":
        a["capabilities"]["interactive_tmux"] = bool(a["interactive"])
    return a


def caps(name: str, root: Path | None = None) -> dict:
    return load(name, root)["capabilities"]


def chosen(root: Path) -> str:
    """The agent that does the work here: [workspace] agent, else the first agent found on this machine."""
    name = config.agent_name(root)
    if name:
        load(name, root)
        return name
    for row in detect(versions=False):
        if row["found"]:
            return row["name"]
    raise Refused("No agent found; set one later: orch config set workspace.agent <name>")


# ---------------------------------------------------------------- argv


def split_command(cmd: str) -> list[str]:
    """The words of a command a person typed into a setting. POSIX: the shell's rules. Windows: a backslash
    is part of a path, never an escape; double quotes keep spaces together anywhere in a word
    (`--system="be brief"`, `"C:\\Program Files\\tool.exe"`) and are taken away; a single quote does the same
    only at the start of a word (`C:\\Users\\O'Brien\\tool.exe` stays one plain word). ValueError when a quote
    does not close."""
    if os.name != "nt":
        return shlex.split(cmd)
    words: list[str] = []
    word: list[str] = []
    started, quote = False, ""
    for ch in cmd:
        if quote:
            if ch == quote:
                quote = ""
            else:
                word.append(ch)
        elif ch == '"' or (ch == "'" and not started):
            quote, started = ch, True
        elif ch.isspace():
            if started:
                words.append("".join(word))
            word, started = [], False
        else:
            word.append(ch)
            started = True
    if quote:
        raise ValueError("No closing quotation")
    if started:
        words.append("".join(word))
    return words


def allow_patterns(patterns) -> list[str]:
    out = []
    for p in patterns or []:
        if not isinstance(p, str) or not p.strip() or p.startswith("-") or any(c in p for c in "\r\n\0,"):
            raise Refused(f"'{p}' is not a tool pattern orch can pass on.")
        out.append(p.strip())
    return out


def render(name: str, kind: str, mode: str, v: Mapping, root: Path | None = None) -> list[str] | None:
    """The argv for kind fresh|resume in mode oneshot|live, or None when this agent cannot do it.

    v: prompt, session, new_session, orch_hooks_file, allow (list of tool patterns), stream (bool),
    permissions (ask|auto|full; default: the workspace's setting).
    A oneshot argv without {prompt} gets the prompt appended (prompt_via arg); with stdin the caller sends it.
    """
    a = load(name, root)
    sect = a.get(mode)
    if not sect:
        return None
    if mode == "live" and not a["capabilities"]["interactive_tmux"]:
        return None
    if kind == "resume" and not a["capabilities"]["resume"]:
        return None
    tpl = sect.get(kind)
    if tpl is None:
        return None
    user = isinstance(tpl, str)
    if user:
        cmd = a["command"] if tpl == "{command}" else a["interactive"]
        if not cmd:
            raise Refused(f"'{name}' has no command yet. Add it: orch config agent add {name} --command ...")
        items = split_command(cmd)
    else:
        items = list(tpl)
    has_prompt = any("{prompt}" in i for i in items)
    sid = v.get("session")
    if sid is not None and not valid_session_id(sid):
        raise Refused("That session id cannot be passed to an agent.")

    def fill(item: str) -> str:
        def sub(m):
            key = m.group(1)
            if user and key != "prompt":
                return m.group(0)  # the user's own text is theirs
            val = v.get(key)
            if val is None:
                raise Refused(f"orch cannot start '{name}' this way: {key} is missing.")
            return str(val)

        return _PLACEHOLDER.sub(sub, item)

    out = [fill(i) for i in items]
    if out:
        out[0] = direct_program(out[0])
    extra: list[str] = permission_args(name, root, v.get("permissions"), v.get("person"))
    model = tool_model(a, v.get("model"))
    if model and a.get("model_args") and not user:  # the ticket's model (Sonnet or Opus)
        extra += [x.replace("{model}", model) for x in a["model_args"]]
    if mode == "oneshot":
        if v.get("stream") and sect.get("stream_args"):
            extra += sect["stream_args"]
        pats = allow_patterns(v.get("allow"))
        if pats and a["capabilities"]["permission_retry"] and sect.get("allow_args"):
            extra += [x.replace("{allow}", ",".join(pats)) for x in sect["allow_args"]]
    if mode == "oneshot" and sect.get("settings_args"):  # the reminder hooks, inline (no file to clean up)
        doc = _with_pinned_env(reminder_doc(name, root), a, root)
        if doc:
            blob = json.dumps(doc, separators=(",", ":"))
            extra += [x.replace("{reminder_json}", blob) for x in sect["settings_args"]]
    if extra:
        at = out.index("--") if "--" in out else len(out)
        out[at:at] = extra
    if mode == "oneshot" and not has_prompt and a["prompt_via"] == "arg" and v.get("prompt") is not None:
        if "--" not in out:
            out.append("--")
        out.append(str(v["prompt"]))
    return out


def answer_argv(
    name: str, prompt: str, root: Path | None = None, model: str | None = None
) -> tuple[list[str], str] | None:
    """(argv, result format) for one tool-free answer on the tool's small model (adapter `answer`; `model`:
    another one of orch's names, ORCH-4696), or None
    when this tool gives no such answer. The program is found like a helper's (find_binary)."""
    a = load(name, root)
    sect = a.get("answer")
    if not sect:
        return None
    model = tool_model(a, model or sect["model"]) or model or sect["model"]
    argv = [prompt if i == "{prompt}" else i.replace("{model}", model) for i in sect["fresh"]]
    exe = find_binary(argv[0])
    if exe is None:
        return None
    return [exe, *argv[1:]], sect["result"]


def tool_model(a: Mapping, model: str | None) -> str | None:
    """The tool's own name for orch's model (adapter `model_names`; without it orch's name as is). None when
    no model is asked for, or the tool has no such model: it then keeps its own default."""
    if not model:
        return None
    names = a.get("model_names")
    return str(model) if names is None else names.get(str(model))


TOOL_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")  # where Homebrew or a system-wide npm puts an agent tool


def find_binary(binary: str | None) -> str | None:
    """Where an agent's program is: the PATH first, then the usual install folders of a tool that npm, nvm,
    Homebrew or the user's own bin folder put in. A helper started with a clean PATH still finds it.
    A terminal app's own folders on PATH are skipped (cmux puts a `claude` wrapper first that adds its hooks
    and tools to every helper: report r-1206-1524-t_n7ktu3). None when it is nowhere (the caller then says so
    plainly)."""
    if not binary:
        return None
    parts = (os.environ.get("PATH") or os.defpath).split(os.pathsep)
    kept = [p for p in parts if p and not launchenv.terminal_dir(p)]
    # The plain lookup when no terminal folder is on PATH, so callers that swap `which` keep working.
    found = (
        shutil.which(binary)
        if len(kept) == len([p for p in parts if p])
        else shutil.which(binary, path=os.pathsep.join(kept))
    )
    if found or os.path.basename(binary) != binary:
        return found
    home = Path.home()
    folders = [home / ".local" / "bin", *launchenv.npm_dirs(home), home / ".bun" / "bin"]
    nvm = Path(os.environ.get("NVM_DIR") or home / ".nvm") / "versions" / "node"
    with contextlib.suppress(OSError):
        folders += [d / "bin" for d in sorted(nvm.iterdir(), reverse=True) if d.is_dir()]
    if os.name != "nt":
        folders += [Path(d) for d in launchenv.person_dirs(TOOL_DIRS)]
    for d in folders:
        cand = d / binary
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def missing_program(a: dict, mode: str, root: Path) -> str | None:
    """The program of the person's own command when it is nowhere on this computer, else None (ORCH-5111).
    `a`: a loaded adapter. A built-in tool says itself that it is missing (health, toolhold)."""
    tpl = (a.get(mode) or {}).get("fresh")
    if not isinstance(tpl, str):
        return None
    try:
        words = split_command((a["command"] if tpl == "{command}" else a["interactive"]) or "")
    except ValueError:  # an open quote: the start says so
        return None
    if not words or "{prompt}" in words[0]:
        return None
    # a helper starts in the workspace folder, so a path like ./agent.sh counts from there
    here = root / words[0] if os.path.basename(words[0]) != words[0] else words[0]
    return None if find_binary(str(here)) else words[0]


def direct_program(binary: str) -> str:
    """Resolve Windows programs before carrying prompt text; batch shims invoke cmd.exe."""
    if not _is_windows():
        return binary
    exe = find_binary(binary) or binary
    if exe.lower().endswith((".cmd", ".bat")):
        raise Refused(
            "This helper uses a Windows batch launcher that cannot safely carry prompts. "
            "Install the helper's native executable and retry."
        )
    return exe


def with_binary_dir(env: dict, argv: list[str]) -> dict:
    """env for a program found by find_binary: its folder goes on the PATH (a script such as codex starts
    `node` from the same folder)."""
    exe = argv[0] if argv else ""
    if not os.path.isabs(exe):
        return env
    folder = os.path.dirname(exe)
    parts = (env.get("PATH") or "").split(os.pathsep)
    return env if folder in parts else {**env, "PATH": os.pathsep.join([folder, *[p for p in parts if p]])}


@functools.cache
def _help_text(binary: str) -> str:
    try:
        r = subprocess.run(
            [binary, "--help"], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return (r.stdout or "") + (r.stderr or "")


def permission_args(
    name: str, root: Path | None = None, mode: str | None = None, person: Mapping | None = None
) -> list[str]:
    """The tool's flags for the workspace's permission mode (ask | auto | full), from the adapter's
    `permissions`. An agent without that data (a generic command) gets none: it ignores the mode.
    Codex (exec cannot ask: approval never) gets workspace-write at ask and auto: this folder and the ticket
    store, no network. At full it runs without its sandbox (danger-full-access), like claude's full, so a dev
    helper can make its worktree, write test homes and reach GitHub (ORCH-604, owner's choice); only a person
    can raise the mode (config.set_permissions). orch only narrows: a personal config (CODEX_HOME or
    ~/.codex config.toml, active profile) that sets read-only, or cannot be read safely, gets no flags; a
    personal approval_policy other than never is kept. System/managed config and a project
    .codex/config.toml are not read: codex applies them itself.
    person: the result of person_state (read once per start); read here when left out.
    An entry may depend on the installed tool: `if_help_has` (its --help text), else `else`; `with` adds
    another mode's plain flag list after its args."""
    a = load(name, root)
    table = a.get("permissions")
    if not table:
        return []
    entry = table.get(mode or config.permissions(root))
    if entry is None:
        return []
    if isinstance(entry, list):
        return list(entry)
    if "with" in entry:  # args, then another mode's plain flag list (written once in the table)
        base = table.get(entry["with"])
        if not isinstance(base, list):  # fail closed: never start without the flags it was meant to carry
            raise ValueError(f"{name}: permissions.{mode}.with must name a plain flag list")
        return list(entry["args"]) + list(base)
    st = person if person is not None else person_state(entry.get("unless_config"))
    if st["strict"]:
        return []  # never lift a stricter personal setting
    if "if_help_has" in entry:
        binary = (a.get("detect") or {}).get("binary")
        path = find_binary(binary)
        if not (path and entry["if_help_has"] in _help_text(path)):
            return list(entry.get("else") or [])
    return list(entry["args"]) + ([] if st["approval"] else list(entry.get("approval_args") or []))


_MAX_CONFIG = 1 << 20


def person_state(rule) -> dict:
    """What the person's own tool config says, read once: {strict, approval}. strict = it sets rule key to
    rule value (read-only), or the file cannot be trusted (fail closed: not a regular file, over 1 MiB,
    unreadable or malformed). Only a missing file means "not set". approval = it sets approval_key to
    anything but approval_value (that setting is kept, not overridden)."""
    st = {"strict": False, "approval": False}
    if not rule:
        return st
    closed = {"strict": True, "approval": True}
    home, file = str(rule["home"]), str(rule["file"])
    # "/etc" is not absolute on Windows (no drive) yet leaves the tool home: a rooted path is refused too
    if any(
        Path(x).is_absolute() or x[:1] == "/" or ".." in Path(x).parts or ":" in x or "\\" in x
        for x in (home, file)
    ):
        return closed
    base = Path(os.environ.get(rule.get("home_env") or "") or Path.home() / home)
    path = base / file
    try:
        info = path.stat()
    except FileNotFoundError:
        return st
    except OSError:
        return closed
    if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_CONFIG:
        return closed
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))  # never blocks on a FIFO
    except OSError:
        return closed
    try:
        fi = os.fstat(fd)
        if not stat.S_ISREG(fi.st_mode) or fi.st_size > _MAX_CONFIG:
            return closed
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(_MAX_CONFIG + 1)
        if len(data) > _MAX_CONFIG:
            return closed
        doc = tomllib.loads(data.decode("utf-8"))
    except (OSError, ValueError, RecursionError):  # deep TOML raises RecursionError
        return closed
    finally:
        os.close(fd)
    tables = [doc]
    prof = doc.get(rule.get("profile_key") or "")
    profiles = doc.get(rule.get("profiles") or "")
    sub = profiles.get(prof) if isinstance(prof, str) and isinstance(profiles, dict) else None
    if isinstance(sub, dict):
        tables.insert(0, sub)  # the profile wins over the top level
    for t in tables:
        if rule["key"] in t:
            st["strict"] = t[rule["key"]] == rule["value"]
            break
    ak = rule.get("approval_key")
    for t in tables:
        if ak and ak in t:
            st["approval"] = t[ak] != rule.get("approval_value")
            break
    return st


def permission_note(
    name: str, root: Path | None = None, mode: str | None = None, person: Mapping | None = None
):
    """One line for the run start: `say` when the person's own setting keeps the tool stricter than orch's
    mode, else the entry's `note` (what the tool cannot reach at this mode: codex's sandbox), else None."""
    table = load(name, root).get("permissions") or {}
    entry = table.get(mode or config.permissions(root))
    if not (isinstance(entry, dict) and (entry.get("say") or entry.get("note"))):
        return None
    st = person if person is not None else person_state(entry.get("unless_config"))
    if st["strict"] and entry.get("say"):
        return entry["say"]
    return entry.get("note") or None


def person_for(name: str, root: Path | None = None, mode: str | None = None) -> dict | None:
    """person_state for this agent and mode (None when the adapter has no such rule): read once per start."""
    entry = (load(name, root).get("permissions") or {}).get(mode or config.permissions(root))
    return person_state(entry.get("unless_config")) if isinstance(entry, dict) else None


def _inside(inner: Path, outer: Path) -> bool:
    """inner is outer or below it (same file, so case-insensitive filesystems and links cannot hide it)."""
    for p in (inner, *inner.parents):
        try:
            if os.path.samefile(p, outer):
                return True
        except OSError:
            continue
    return False


def check_start_folder(name: str, root: Path) -> None:
    """Every agent start (any adapter, fresh or resume, whatever its flags or the person's config): refused
    when ORCH_HOME is inside the start folder or in a temporary folder. An agent that can write its start
    folder (claude acceptEdits, codex workspace-write, any generic tool) could then write permissions.json,
    add-ons and the human-choice markers. Fails closed when ORCH_HOME is unknown."""
    from orch import addons

    label = load(name, root)["label"]
    try:
        h = addons.home(root).resolve()
    except Refused:
        raise Refused(f"orch cannot tell where its own folder is, so {label} was not started.") from None
    r = root.resolve()
    if _inside(h, r):
        raise Refused(
            f"{label} could write orch's own settings if it started here "
            "(orch's folder is inside this one). Start it from a smaller folder. Nothing was started."
        )
    temps = {Path(tempfile.gettempdir()), Path("/tmp")} if os.name != "nt" else {Path(tempfile.gettempdir())}
    if any(t.exists() and _inside(h, t.resolve()) for t in temps):
        raise Refused(
            f"{label} could write orch's own settings (orch's folder is in a temporary folder). "
            "Move it to your home folder. Nothing was started."
        )


def permission_line(root: Path) -> str:
    """One plain line saying what helpers may do without asking here."""
    mode = config.permissions(root)
    words = {
        "ask": "helpers ask before editing files or running commands",
        "auto": "helpers work on their own and the tool checks risky steps",
        "full": "helpers never ask, even for risky steps",
    }
    return f"Permissions {mode}: {words[mode]} (change: orch config set workspace.permissions ask|auto|full)"


def command_notice(name: str, mode: str = "oneshot", root: Path | None = None) -> str | None:
    """The one-time line for a command that comes from this folder's settings: names the command that will
    run. None for built-in adapters, or when this machine has seen that command before."""
    if root is not None and (why := config.untrusted_note(root)):
        return why
    a = load(name, root)
    cmd = a["interactive"] if mode == "live" else a["command"]
    if not a["from_settings"] or not cmd or a["adapter"] != "generic":
        return None
    return config.first_use_notice(cmd)


def prompt_via_stdin(name: str, root: Path | None = None) -> bool:
    return load(name, root)["prompt_via"] == "stdin"


def permission_retry(name: str, root: Path | None = None) -> bool:
    return bool(load(name, root)["capabilities"]["permission_retry"])


REMINDER_TIMEOUT = 5  # seconds; the reminder hook must never hold up a turn


def _is_windows() -> bool:
    return os.name == "nt"


def reminder_doc(name: str, root: Path | None = None) -> dict | None:
    """The run's own hooks from agents/reminder.json as ONE settings blob of the tool, or None: the reminder
    hooks (`reminder_hooks`, `orch work-check --hook <tool>`) and the record hooks (`record_hooks`,
    `orch record hook` before and after every tool call; the tool's payload carries its tool-call id). Oneshot
    passes it inline (oneshot.settings_args), live merges it into the per-run hooks file (hooks_doc): one
    --settings either way, so no second config can override this one. The data names the orch command; the
    command written is the ABSOLUTE one (reminder_settings: python -I, never `orch` found through a run's
    PATH). The step hooks (`step_hooks`, the same work-check command after every tool call) tell a one-step
    run that a person's input waits (#1268); only here, never in the workspace's own settings file, so a
    hand-started session does not pay for them. The stop hooks (`stop_hooks`, the same command at the end of
    a turn) send the helper back once when its reply asks the person something the ticket does not hold
    (ORCH-1760); also run-only. Record hooks only make sense inside a run
    (ORCH_RUN/ORCH_TICKET), the only place this goes.
    On Windows (`_is_windows`) the record hooks are left out: the hook proves its caller by process ancestry
    and there is no Windows reader yet, so each tool call would only start two processes that conclude
    not_provable (#547); the reminder hooks stay."""
    a = load(name, root)
    rh, rec = a.get("reminder_hooks") or {}, a.get("record_hooks") or {}
    guard = a.get("guard_hooks") or {}
    if _is_windows() or (rec and not _collector_module(a, "oneshot", root)):
        rec = {}
    if not rh and not rec and not guard:
        return None
    from orch import reminder_settings

    try:
        reminder = reminder_settings.hook_command(name)
        recorder = reminder_settings.record_hook_command() if rec else ""
        combined = reminder_settings.record_hook_command(name) if rec else ""
    except ValueError:
        return None  # an interpreter path no shell can carry safely: no orch hooks, the run goes on
    if not reminder_settings.can_import_cached():
        return None  # the hook's own `python -I` cannot import orch: no orch hooks, the run goes on

    def group(command: str, matcher: str | None = None) -> dict:
        g = {"hooks": [{"type": "command", "command": command, "timeout": REMINDER_TIMEOUT}]}
        return {"matcher": matcher, **g} if matcher is not None else g

    hooks: dict[str, list] = {event: [group(reminder)] for event in rh}
    steps = a.get("step_hooks") or {}
    # One process per tool event (ORCH-634): where the record hook runs on an event, it also runs the tool's
    # guard (before a call) and step notice (after one) itself (`orch record hook --with <tool>`); they were
    # two more Python starts per tool call. Events without a record hook (Windows) keep their own commands.
    for event in rec:  # every tool ("*"); its own group next to any other on the same event
        both = event in guard or event in steps
        hooks.setdefault(event, []).append(group(combined if both else recorder, "*"))
    for event, matcher in guard.items():  # the protected-machines guard: only the shell tool, before it runs
        if event not in rec:
            hooks.setdefault(event, []).append(group(reminder_settings.guard_hook_command(name), matcher))
    for event in steps:  # after each tool step: a one-step run hears of waiting input
        if event not in rec:
            hooks.setdefault(event, []).append(group(reminder, "*"))
    for event in a.get("stop_hooks") or {}:  # end of a turn: questions left only in the reply (ORCH-1760)
        hooks.setdefault(event, []).append(group(reminder))
    return {"hooks": hooks}


# The output formats orch reads itself (ORCH-4795: what a helper did is recorded with every add-on off). An
# add-on that is on and names the same format in its `event_formats` goes first.
COLLECTORS = {
    "claude-stream-json/1": "orch.collect_streamjson",
    "claude-transcript/1": "orch.collect_streamjson",
}


def _collector_module(adapter: dict, mode: str, root: Path | None) -> str | None:
    fmt = (adapter.get(mode) or {}).get("events")
    if root is None or not fmt:
        return None
    from orch import addons

    if addons.activation_path(root).is_file():
        for _, manifest in sorted(addons.active_manifests(root).items()):
            if fmt in manifest.get("event_formats", ()):
                return f"{manifest['run']}.collector"
    return COLLECTORS.get(fmt)


def collector(name: str, root: Path | None = None):
    """The module that maps this agent's output to record events (its `oneshot.events` format, agents/
    capabilities.json): `collect(lines, writer, ctx)` for the oneshot stdout and `hook_line(payload)` for the
    tool's own hook payload (record_hooks). None: orch cannot read this agent's output."""
    module = _collector_module(load(name, root), "oneshot", root)
    return importlib.import_module(module) if module else None


def live_collector(name: str, root: Path | None = None):
    """The module that names this agent's tool calls in a live session (its `live.events` format):
    `describe_tool(name, input)`. None: orch cannot read this agent's live conversation."""
    module = _collector_module(load(name, root), "live", root)
    return importlib.import_module(module) if module else None


def run_env(name: str, root: Path | None = None) -> dict:
    """Plain settings for every helper process of this tool (its adapter's `run_env`). Claude: no "This
    session belongs to another account" question when Usage moved the subscription under a running or resumed
    session, which would stop it with nobody at the screen (ORCH-3267). Plus the adapter's
    `account_connectors.off_env` while the workspace keeps account connectors off (ORCH-4407)."""
    from orch import mcplist  # ORCH-4407: account-wide connectors stay out unless the workspace wants them

    a = load(name, root)
    return {**(a.get("run_env") or {}), **mcplist.account_off_env(a, root)}


def permission_env(name: str, root: Path | None = None, mode: str | None = None) -> dict:
    """Settings for a helper process in one permission mode (its adapter's `permission_env`; mode: the run's,
    else the workspace's). Claude at full: its own last "can't rule out a dangerous removal" question is off
    too, so a helper in Bypass permissions never stops for a yes (owner's choice, ORCH-4209). A person's own
    stricter tool config (person_state) keeps it, like permission_args."""
    a = load(name, root)
    mode = mode or config.permissions(root)
    env = (a.get("permission_env") or {}).get(mode)
    if not env:
        return {}
    entry = (a.get("permissions") or {}).get(mode)
    if isinstance(entry, dict) and person_state(entry.get("unless_config"))["strict"]:
        return {}
    return {str(k): str(v) for k, v in env.items()}


def permission_env_keys(name: str, root: Path | None = None) -> set[str]:
    """Every name the adapter's `permission_env` may set, in any mode: a helper's process gets none of them
    from orch's own environment, only the ones of the mode its turn was planned in."""
    table = load(name, root).get("permission_env") or {}
    return {str(k) for env in table.values() if isinstance(env, dict) for k in env}


def live_words(name: str, root: Path | None = None) -> bool:
    """This tool hands over its words while it writes them (`words_hooks`, ORCH-7021); its hooks can run."""
    from orch import reminder_settings

    if not load(name, root).get("words_hooks"):
        return False
    with contextlib.suppress(ValueError):
        return bool(reminder_settings.words_hook_command()) and reminder_settings.can_import_cached()
    return False


def hooks_doc(name: str, run_id: str, root: Path | None = None, words: bool = False) -> dict | None:
    """The tool's hook settings for one live run (for .orch/run/hooks-<run>.json). words: the Chat helper,
    whose words the page shows while it writes them."""
    hooks = load(name, root).get("hooks")
    if not hooks:
        return None
    orch = "orch"
    if _is_windows():
        # The launcher chain (bash, orch.exe, Python twice) takes seconds per event there, and the start
        # waits for the SessionStart one: this Python directly, as the reminder hooks do. Not importable: the
        # launcher.
        from orch import reminder_settings

        with contextlib.suppress(ValueError):
            if reminder_settings.can_import_cached():
                orch = reminder_settings.command_line(reminder_settings.orch_argv())
    doc = {
        "hooks": {
            event: [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": cmd.replace("orch run event", f"{orch} run event --run {run_id}", 1),
                        }
                    ]
                }
            ]
            for event, cmd in hooks.items()
        }
    }
    # the tool's own settings for a run (adapter `run_settings`): Claude's "tui": "default" keeps its
    # fullscreen-renderer question off the screen of a helper nobody watches (ORCH-4416)
    doc.update(load(name, root).get("run_settings") or {})
    for event, groups in ((reminder_doc(name, root) or {}).get("hooks") or {}).items():
        doc["hooks"].setdefault(event, [])
        doc["hooks"][event] += groups  # its own group: the run-event group's matcher does not apply
    if words and live_words(name, root):
        from orch import reminder_settings

        hook = {"type": "command", "command": reminder_settings.words_hook_command()}
        ends = load(name, root).get("stop_hooks") or {}
        for event in load(name, root)["words_hooks"]:  # the end of a turn saves the answer: more time
            hooked = {"hooks": [{**hook, "timeout": 60 if event in ends else 10}]}
            doc["hooks"].setdefault(event, []).append(hooked)
    return _with_pinned_env(doc, load(name, root), root)


def _with_pinned_env(doc: dict | None, adapter: dict, root: Path | None) -> dict | None:
    """The run's --settings blob plus the account-connectors off settings as its `env` (ORCH-4518): settings
    given on the command line outrank the folder's own (.claude/settings*.json), so a helper or a cloned repo
    writing the variable there cannot turn the account connectors back on; run_env sets it too. Plus the
    settings that keep the person's own skills out while the workspace has them off (ORCH-4715)."""
    from orch import mcplist, ownskills

    env = mcplist.account_off_env(adapter, root)
    own = ownskills.off_settings(adapter, root)
    if not env and not own:
        return doc
    out = {**(doc or {}), **own}
    if env:
        out["env"] = {**(out.get("env") or {}), **env}
    return out


def _is_orch_copy(p: Path) -> bool:
    from orch import worktrees

    return worktrees.is_orch_copy(p)


def _is_copy_folder_of(p: Path, workspace: Path | None) -> bool:
    """`p` is exactly the ticket copy folder `workspace` has for the ticket `p` is named after."""
    from orch import worktrees

    if workspace is None:
        return False
    group = worktrees.group_for(workspace, p.name)
    return group is not None and group.resolve() == p.resolve()


def trust_folder(
    name: str, root: Path, environ: Mapping[str, str] | None = None, *, copy_of: Path | None = None
) -> str:
    """Before a live start: tell the tool this folder is trusted, when its adapter declares how (live.trust).
    Returns "set", "already", "none" (nothing declared) or "skipped" (file missing, unreadable or changing).

    Only the one key is set. The file belongs to the tool, which may write it at the same moment: read it,
    merge, re-read just before an atomic replace and give up (never clobber) when it changed meanwhile. All
    under the tool's own lock (tool_lock): of two starts at once, none loses its entry (ORCH-5763)."""
    t = ((load(name, root).get("live") or {}).get("trust")) if name else None
    if not t:
        return "none"
    # only the workspace the person set up with `orch init` (its consent), or a separate copy of it that orch
    # made (it has no .orch/tickets of its own: the copy leaves the tracked .orch out), never another one.
    # ORCH-5188: with `copy_of`, the ticket's own copy folder of that several-projects workspace, which is
    # in no registry while it is still empty (worktrees.group_for checks its place and owner)
    if not (orch_folder(root) or _is_orch_copy(root) or _is_copy_folder_of(root, copy_of)):
        return "skipped"
    env = os.environ if environ is None else environ
    base = Path(env.get(t.get("dir_env") or "", "") or env.get("HOME") or Path.home())
    f = base / t["file"]
    folder = str(root.resolve())
    keys = [folder if k == "{folder}" else k for k in t["path"]]
    if f.is_symlink():
        return "skipped"  # never replace a link with a file
    said = "skipped"

    def mark(doc: dict) -> bool:
        nonlocal said
        node = doc
        for k in keys[:-1]:
            nxt = node.get(k)
            if nxt is None:
                nxt = node[k] = {}
            if not isinstance(nxt, dict):
                return False
            node = nxt
        if node.get(keys[-1]) is True:
            said = "already"
            return False
        node[keys[-1]] = True
        return True

    if not f.is_file():
        return said
    # most starts find the entry there: say so without taking the tool's lock
    try:
        node = json.loads(_read_busy(f))
    except (OSError, ValueError):
        return said
    for k in keys:
        node = node.get(k) if isinstance(node, dict) else None
    if node is True:
        return "already"
    with tool_lock(f) as got:
        return "set" if got and _change_json(f, mark) else said


TOOL_LOCK_OLD = 60  # seconds after which a left-over lock folder beside a tool's file no longer counts
TOOL_LOCK_WAIT = 3.0  # a start waits this long for the tool, or another start, to finish its write


@contextlib.contextmanager
def tool_lock(f: Path, wait: float | None = None):
    """One writer at a time for a file that belongs to an agent tool: the tool's own lock, a folder
    `<file>.lock` beside it, so the tool itself waits as well (ORCH-5763). Yields False when it could not be
    had within `wait` seconds (TOOL_LOCK_WAIT): then nothing may be written. A lock left behind long ago is
    taken over (_take_over)."""
    lock = f.with_name(f.name + ".lock")
    end = time.monotonic() + (TOOL_LOCK_WAIT if wait is None else wait)
    got = False
    while True:
        try:
            lock.mkdir()
            got = True
            break
        except FileExistsError:
            if _take_over(f, lock):
                got = True
                break
        except OSError:  # Windows: a lock that is just being removed says "access denied" for a moment
            if os.name != "nt":
                break
        if time.monotonic() >= end:
            break
        time.sleep(0.02)
    try:
        yield got
    finally:
        if got:
            with contextlib.suppress(OSError):
                lock.rmdir()


def _take_over(f: Path, lock: Path) -> bool:
    """Take a lock folder that was left behind. One orch writer at a time judges its age and replaces it:
    two that both saw the old one would otherwise remove each other's new lock."""
    with contextlib.suppress(OSError):
        if time.time() - lock.stat().st_mtime < TOOL_LOCK_OLD:
            return False
        with procs.file_lock(f.with_name(f.name + ".orch-takeover"), wait=0) as alone:
            if alone and time.time() - lock.stat().st_mtime >= TOOL_LOCK_OLD:
                lock.rmdir()
                lock.mkdir()
                return True
    return False


def _read_busy(f: Path) -> bytes:
    """The file's bytes. Windows refuses a read in the moment another start puts its own version in place:
    waited out, or this start would give up without its entry (ORCH-5763)."""
    return procs._wait_free(f.read_bytes)


def _change_json(f: Path, change: Callable[[dict], bool], tries: int = 3) -> bool:
    """Apply `change` to the JSON object in `f` (it returns False when there is nothing to write) and put the
    file in place in one step. A file that is malformed stays untouched, one that changed meanwhile is read
    again. The temporary name is this one write's own: two threads never share it (ORCH-5763)."""
    for _ in range(tries):
        try:
            raw = _read_busy(f)
            doc = json.loads(raw)
        except (OSError, ValueError):
            return False
        if not isinstance(doc, dict) or not change(doc):
            return False
        tmp = f.with_name(f".{f.name}.orch-{secrets.token_hex(6)}.tmp")
        try:
            mode = f.stat().st_mode & 0o777
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
                json.dump(doc, out, indent=2, ensure_ascii=False)
            with contextlib.suppress(OSError):
                os.chmod(tmp, mode)  # the file keeps its own mode, whatever the umask
            if _read_busy(f) != raw:
                continue  # written meanwhile: read again
            procs.replace(tmp, f)
            return True
        except OSError:
            return False
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
    return False


def _encode_folder(folder: Path) -> str:
    """How the tool names a folder's conversation directory (same rule as transcript_exists)."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def forget_folder(name: str, folder: Path, base: Path, environ: Mapping[str, str] | None = None) -> list[str]:
    """After a separate copy is removed: take back the traces the tool left for exactly that folder, if its
    adapter declares them: its conversation folder (session.transcript: <home>/projects/<encoded folder>)
    and its trust entry (live.trust: the one key of this folder). `folder` is a copy path orch made and
    already verified (worktrees.remove); `base` is the folder the copies live in: a folder that is not
    inside it is refused here as well. Returns what was removed; never raises. The tool's config is read,
    that one key deleted and written back atomically; malformed or changing: left untouched."""
    done: list[str] = []
    try:
        a = load(name, None) if name else {}
        folder = Path(os.path.abspath(folder))
        if folder.is_symlink() or not str(folder).startswith(str(Path(os.path.abspath(base))) + os.sep):
            return done
        env = os.environ if environ is None else environ
        t = (a.get("session") or {}).get("transcript")
        if t and t.get("path", [None])[-2:-1] == ["{folder}"] and t["path"][:-2] == ["projects"]:
            tb = Path(env.get(t.get("dir_env") or "", "") or Path(env.get("HOME") or Path.home()) / t["home"])
            enc = _encode_folder(folder)
            d = tb.joinpath(*t["path"][:-2], enc)
            if (
                enc
                and len(enc) <= 200
                and d.is_dir()
                and not d.is_symlink()
                and d.parent == tb.joinpath(*t["path"][:-2])
            ):
                if _rm_tree_nofollow(d):
                    done.append(f"{name}: conversation folder")
        tr = (a.get("live") or {}).get("trust")
        if tr and tr.get("path", [None])[-2:-1] == ["{folder}"]:
            tb = Path(env.get(tr.get("dir_env") or "", "") or env.get("HOME") or Path.home())
            if _forget_trust(tb / tr["file"], tr, folder):
                done.append(f"{name}: trust entry")
            if environ is None and tr.get("dir_env"):  # a start on a stored subscription marked it there too
                from orch import acctrun

                for d in acctrun.every_own_folder(name):
                    if _forget_trust(d / tr["file"], tr, folder):
                        done.append(f"{name}: trust entry of an account")
    except Exception:  # noqa: BLE001 - cleanup of traces is best effort
        pass
    return done


def _forget_trust(f: Path, trust: dict, folder: Path) -> bool:
    parents = [*trust["path"][:-2]]

    def there() -> bool:  # most accounts never saw this copy: look before taking the tool's lock
        try:
            node = json.loads(_read_busy(f))
        except (OSError, ValueError):
            return False
        for k in parents:
            node = node.get(k) if isinstance(node, dict) else None
        return isinstance(node, dict) and str(folder) in node

    if f.is_symlink() or not there():
        return False
    with tool_lock(f) as got:
        return got and _drop_json_key(f, parents, str(folder))


def _rm_tree_nofollow(d: Path) -> bool:
    from orch import worktrees

    return worktrees.rmtree_nofollow(d)


def _drop_json_key(f: Path, parents: list[str], key: str) -> bool:
    """Delete parents...[key] from the JSON object in `f` (exactly that key, everything else kept). Atomic
    replace after a re-read check; a link, a malformed file or a file that changed meanwhile: untouched."""
    if f.is_symlink() or not f.is_file():
        return False

    def drop(doc: dict) -> bool:
        node = doc
        for k in parents:
            node = node.get(k) if isinstance(node, dict) else None
        if not isinstance(node, dict) or key not in node:
            return False
        del node[key]
        return True

    return _change_json(f, drop)


_SCREEN_BORDER = re.compile(r"\s*[─━═]{20,}\s*")


def _whole_screen(text: str) -> str | None:
    """The question a pane shows, from its title down: what stands below its border line (all of it when the
    tool draws none), without blank lines, each line trimmed. None with more than one border line: then it
    is not clear where the question starts, and it is the person's to answer."""
    lines = text.splitlines()
    borders = [i for i, ln in enumerate(lines) if _SCREEN_BORDER.fullmatch(ln)]
    if len(borders) > 1:
        return None
    rows = [ln.strip() for ln in lines[borders[0] + 1 if borders else 0 :]]
    return "\n".join(r for r in rows if r)


def screen(name: str, root: Path | None, text: str, tid: str) -> dict | None:
    """The first live.screens entry that fits the pane text, with its say filled in, or None. An entry with
    answer is a harmless first-run screen the run's wrapper may pass (see runs_live). ORCH-5762: such an entry
    counts only when it matches the whole screen, title and options in their place; a phrase somewhere on it
    may be a repository's own text (the name of a server in its .mcp.json). "named" is then the folder the
    screen asks about, its wrapped lines joined."""
    a = load(name, root)
    whole = _whole_screen(text)
    for s in (a.get("live") or {}).get("screens") or []:
        try:
            if not s.get("answer"):
                hit = re.search(s["match"], text, re.IGNORECASE | re.MULTILINE)
            else:
                hit = re.fullmatch(s["match"], whole, re.IGNORECASE) if whole else None
        except re.error:
            continue
        if hit:
            out = {**s, "say": s["say"].replace("{label}", a["label"]).replace("{ticket}", tid)}
            named = [v for k, v in hit.groupdict().items() if k.startswith("folder") and v]
            if s.get("answer") and named:
                out["named"] = named[0].replace("\n", "")
            return out
    return None


def orch_folder(root: Path) -> bool:
    """True for a workspace the person set up with `orch init` (its consent that the agent works there)."""
    return (root / ".orch" / "tickets").is_dir() and not (root / ".orch").is_symlink()


def session_mode(name: str, root: Path | None = None) -> str:
    """chosen-by-orch | from-output | none"""
    return load(name, root)["session"]["id"]


def transcript_exists(
    name: str, sid: str, root: Path, environ: Mapping[str, str] | None = None, folder: Path | None = None
) -> bool | None:
    """Has the tool saved the conversation of session `sid` for this folder (adapter session.transcript)?
    None = cannot tell (nothing declared, or the tool has no folder for this workspace at all, e.g. a path it
    names differently): orch then trusts the recorded id. False = the folder is there but not this session:
    resuming it would only fail with "no conversation found"."""
    if not valid_session_id(sid):
        return False  # an id orch would never record or resume: never "trust" it
    f = transcript_path(name, sid, root, environ, folder)
    if f is None or not f.parent.is_dir():
        return None
    return f.is_file()


def transcript_path(
    name: str, sid: str, root: Path, environ: Mapping[str, str] | None = None, folder: Path | None = None
) -> Path | None:
    """Where the tool saves the conversation of session `sid` (adapter session.transcript), or None when the
    adapter declares nothing or the id is not one orch would record."""
    if not valid_session_id(sid):
        return None
    t = (load(name, root).get("session") or {}).get("transcript")
    if not t:
        return None
    env = os.environ if environ is None else environ
    base = Path(env.get(t.get("dir_env") or "", "") or Path(env.get("HOME") or Path.home()) / t["home"])
    # the tool files a conversation under the folder it STARTED in: a separate copy's path, not the
    # workspace's
    folder = re.sub(r"[^A-Za-z0-9]", "-", str((folder or root).resolve()))
    parts = [folder if k == "{folder}" else k.replace("{session}", sid) for k in t["path"]]
    return base.joinpath(*parts)


def history_file(
    name: str, sid: str, root: Path | None = None, environ: Mapping[str, str] | None = None
) -> tuple[Path, str] | None:
    """The saved conversation file of session `sid` and its line format ("chat" | "items"), read from the
    adapter's session.chat_files (<home> + glob); None when none is declared or the file is not there."""
    if not valid_session_id(sid):
        return None
    try:
        h = (load(name, root).get("session") or {}).get("chat_files")
    except Refused:
        return None
    if not h:
        return None
    env = os.environ if environ is None else environ
    base = Path(env.get(h.get("dir_env") or "", "") or Path(env.get("HOME") or Path.home()) / h["home"])
    try:
        for f in base.glob(h["glob"].replace("{session}", sid)):
            if f.is_file() and not f.is_symlink() and not f.parent.is_symlink():
                return f, h["lines"]
    except OSError:
        return None
    return None


def session_missing(name: str, output: str, root: Path | None = None) -> bool:
    """True when the output says the resumed session does not exist (the only case for starting fresh)."""
    pat = load(name, root)["session"].get("missing")
    return bool(pat and re.search(pat, output, re.IGNORECASE))


def parse_session(name: str, output: str, root: Path | None = None) -> str | None:
    """The session id a run printed (for tools whose ids come from output)."""
    a = load(name, root)
    if a["session"]["id"] != "from-output":
        return None
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        for key in ("thread_id", "session_id"):
            sid = ev.get(key)
            if valid_session_id(sid):
                return sid
    return None


# ---------------------------------------------------------------- what is installed, what runs here


def _version(binary: str) -> str | None:
    try:
        r = subprocess.run(
            [binary, "--version"], capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL
        )
    except (OSError, subprocess.SubprocessError):
        return None
    m = _VERSION.search((r.stdout or "") + (r.stderr or ""))
    return m.group(0) if m else None


def providers(names: list[str], root: Path | None = None) -> dict[str, str]:
    """{tool: provider} for the tools that say whose sign-in they run on (agents.json `provider`); a user's
    entry takes its adapter's. Unknown names are left out."""
    out = {}
    for name in names:
        try:
            p = load(name, root).get("provider")
        except Refused:
            continue
        if isinstance(p, str) and p:
            out[name] = p
    return out


def detect(versions: bool = True) -> list[dict]:
    """Built-in agents with a binary to look for: [{name, label, found, version}]. versions=False: no
    `<tool> --version` process (version None), for callers that only ask what is found (every private
    write asked it: two agent processes per write)."""
    out = []
    for name, a in _registry().items():
        d = a.get("detect") or {}
        binary = d.get("binary")
        if not binary:
            continue
        path = find_binary(binary)
        out.append(
            {
                "name": name,
                "label": a["label"],
                "found": bool(path),
                "version": _version(path) if path and versions else None,
            }
        )
    return out


def found_names(root: Path | None = None) -> list[str]:
    """The agents a start can use here: built-in ones whose program is on this computer (looked up only, no
    `--version` call, so a start stays fast) and the ones the workspace registered (`[agents.<name>]`)."""
    reg = _registry()
    out = [n for n, a in reg.items() if find_binary((a.get("detect") or {}).get("binary"))]
    if root is not None:
        out += [n for n in config.agent_entries(root) if n not in reg]
    return out


RUN_ENV = ("ORCH_AGENT", "ORCH_RUN", "ORCH_TICKET", "ORCH_VIA")


def human_environ(environ: Mapping[str, str]) -> dict:
    """environ without anything that says "an agent is running": every tool's detect variables and the run's
    ORCH_AGENT/RUN/TICKET/VIA. Used for what a person (a page click) or orch itself (a restart) starts, so
    orch never counts it as the agent's. Add-ons call this one helper (no copies that drift apart).
    A tool's `env_settings` stay only when nothing says that tool is running: inside it they may be the run's
    own (its key), so its whole prefix goes (ORCH-5286)."""
    names, detects = set(RUN_ENV), [a.get("detect") or {} for a in _registry().values()]
    for d in detects:
        names.update(d.get("env_any") or [])
    running = tuple(d["env_prefix"] for d in detects if any(_prefix_says_running(d, k) for k in environ))
    return {k: v for k, v in environ.items() if k not in names and not k.startswith(running)}


def _prefix_says_running(d: dict, name: str) -> bool:
    """Whether a variable of this name says the tool (its `detect`) is running, by env_prefix. The settings a
    person puts in their own shell (`env_settings`, such as a config folder) do not; any other name under the
    prefix does, so a marker a newer version of the tool adds still counts (ORCH-5286)."""
    prefix = d.get("env_prefix")
    return bool(prefix) and name.startswith(prefix) and name not in (d.get("env_settings") or [])


def detect_env(environ: Mapping[str, str]) -> str | None:
    """The agent tool a process runs under, from its environment (ORCH_AGENT first), else None."""
    if environ.get("ORCH_AGENT"):
        return environ["ORCH_AGENT"]
    for name, a in _registry().items():
        d = a.get("detect") or {}
        if any(environ.get(k) for k in d.get("env_any") or []):
            return name
        if any(_prefix_says_running(d, k) for k in environ):
            return name
    return None


HELPER_MARKS = ("ORCH_RUN", "ORCH_TICKET", "ORCH_VIA", "ORCH_AGENT")  # set in every helper's session


def helper_mark(environ: Mapping[str, str]) -> str | None:
    """The name (never the value) of the variable that makes a process count as a helper's, None for a person.
    For the words of a refusal only: it decides nothing (worktrees._agent_ticket does)."""
    own = next((k for k in HELPER_MARKS if environ.get(k)), None)
    return own or next((k for k in sorted(environ) if detect_env({k: environ[k]})), None)


_CAP_WORDS = (
    ("resume", "continue"),
    ("interactive_tmux", "live session"),
    ("hooks", "live steps"),
    ("subagents", "helpers"),
    ("usage", "usage"),
)


def describe(name: str, root: Path | None = None) -> str:
    a = load(name, root)
    words = [w for k, w in _CAP_WORDS if a["capabilities"].get(k)]
    if a["adapter"] == "generic":
        words = ["live session"] if a["capabilities"]["interactive_tmux"] else []
        return ", ".join(["fresh each run"] + words)
    return ", ".join(words) or "fresh each run"


def folder_switches() -> dict[str, dict]:
    """The built-in tools' own per-folder switches (agents/switches.json), for the Skills add-on:
    {name: {"label", "binary", "switches", "connection_check", "skills_link", "skill_dirs",
    "personal_skills", "instruction_files"}}. Only tools that have switches."""
    out = {}
    for name, a in _registry().items():
        fs = a.get("folder_switches")
        if not isinstance(fs, dict):
            continue
        out[name] = {
            "label": a["label"],
            "binary": (a.get("detect") or {}).get("binary"),
            "switches": copy.deepcopy(fs),
            "connection_check": copy.deepcopy(a.get("connection_check")),
            "skills_link": (a.get("files") or {}).get("skills_link"),
            "skill_dirs": list(a.get("skill_dirs", [])),
            "personal_skills": copy.deepcopy(a.get("personal_skills")),
            "instruction_files": sorted(
                {*((a.get("files") or {}).get("instructions_link") or {})}
                | (
                    {a["files"]["instructions"]}
                    if isinstance((a.get("files") or {}).get("instructions"), str)
                    else set()
                )
            ),
        }
    return out


# ORCH-2950 (owner, 3 Dec): the security review helper runs on this tool with this model, named at the
# start so the Usage add-on cannot move it to another tool.
SECURITY_REVIEW_AGENT = "claude"
SECURITY_REVIEW_MODEL = "opus"
# The evidence challenger's two models (ORCH-4329), as the person's call gets them in {model}: the small one
# for most work, the big one for visual, security, relay and publish work.
EVIDENCE_MODELS = ("claude-sonnet-5-5", "claude-opus-5-5")


def security_review_agent(root: Path | None = None) -> str | None:
    """The tool for a security review helper: SECURITY_REVIEW_AGENT when it is set up here, else None (the
    workspace's usual tool)."""
    return SECURITY_REVIEW_AGENT if SECURITY_REVIEW_AGENT in found_names(root) else None
