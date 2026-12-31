"""iOS builds in CI only (ORCH-2601): a helper's command that starts an iOS Simulator or an Xcode build on
this computer is refused, with the CI workflow to use instead.

A person turns it on for the workspace: `orch config set workspace.ios_builds ci` (back: `here`, the
default). A simulator and an Xcode build take most of a computer for minutes; with several helpers at work
that overloads it, so the iOS app is built and tested in CI.

Two parts, both only while the setting is on:
  - the rule is one line of every helper's start text (prompt_lines), whatever tool it is, in a workspace
    that holds an iPhone app (ios_app);
  - the before-tool hook of the tools that have one (the same hook as the protected machines, see
    protected.hook_answer) reads the command about to run and refuses `xcodebuild` (but not its questions
    such as -version or -list), `simctl boot|bootstatus|create|clone|install|launch` and opening the
    Simulator app. The refusal names the workflow in .github/workflows that runs xcodebuild.

Light, like the protected machines: a guard against a helper's mistake. The command is read as text, the
way a shell reads it: words inside quotes (a search pattern, a commit message, the text of a pull request)
and the lines of a here-document are not commands (ORCH-5615). A script or a make target that runs
xcodebuild is not seen.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# words in front of the real command: a wrapper, a shell that runs the text, a shell keyword
_BEFORE = frozenset(
    "env sudo time nice caffeinate arch exec command nohup timeout gtimeout stdbuf xargs bash sh zsh "
    "if then else elif do while until ! {".split()
)
_SHELLS = frozenset({"bash", "sh", "zsh"})
# xcodebuild only answers a question: nothing is built
_ASKS = frozenset(
    "-version -showsdks -list -showbuildsettings -showdestinations -showtestplans -help -usage "
    "-checkfirstlaunchstatus".split()
)
_SIM_STARTS = frozenset({"boot", "bootstatus", "create", "clone", "install", "launch"})
SIMULATOR = "an iOS Simulator"
BUILD = "an Xcode build"
MAX_WORKFLOWS = 60
MAX_BYTES = 300_000
MAX_DEPTH = 6  # a command text inside a command text (bash -c "...", $(...)): how deep it is read


_HEREDOC = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|\\?([^\s;|&()<>`\"']+))")


def _scan(text: str, i: int, cmds: list[list[str]], inner: list[str], closer: str = "") -> int:
    """Read a shell text from place i the way a shell reads it (ORCH-5615) and add each command, as its
    words, to cmds: ; | & ( ) and a new line end a command only outside quotes, a quoted text is one word,
    a comment and the lines of a here-document are no command. $(...) and `...` are read as commands too,
    also inside double quotes. A here-document handed to a shell is a command text of its own: it goes to
    inner. Stops after the `closer` that ends a $(...) or `...`; gives the place it stopped at."""
    n = len(text)
    words: list[str] = []
    cur: list[str] | None = None
    docs: list[tuple[str, bool, list[str]]] = []  # here-documents that start after this line
    depth = 0

    def put(s: str) -> None:
        nonlocal cur
        if cur is None:
            cur = []
        cur.append(s)

    def end_word() -> None:
        nonlocal cur
        if cur is not None:
            words.append("".join(cur))
            cur = None

    def end_command() -> None:
        nonlocal words
        end_word()
        if words:
            cmds.append(words)
        words = []

    def substitution(at: int) -> int:  # text[at] is '`' or the '$' of '$(': the place after its end
        put("$()")
        if text[at] == "`":
            return _scan(text, at + 1, cmds, inner, "`")
        return _scan(text, at + 2, cmds, inner, ")")

    def starts_substitution(at: int) -> bool:
        return (text[at] == "`" and closer != "`") or text.startswith("$(", at)

    while i < n:
        c = text[i]
        if c == closer and depth == 0:
            i += 1
            break
        if c == "\\":
            if text[i + 1 : i + 2] != "\n":  # a line that goes on: nothing
                put(text[i + 1 : i + 2])
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            j = n if j < 0 else j
            put(text[i + 1 : j])
            i = j + 1
        elif c == '"':
            put("")
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "\\":
                    put(text[i + 1 : i + 2])
                    i += 2
                elif starts_substitution(i):
                    i = substitution(i)
                else:
                    put(text[i])
                    i += 1
            i += 1
        elif starts_substitution(i):
            i = substitution(i)
        elif c == "#" and cur is None:
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("<<", i) and not text.startswith("<<<", i):
            end_word()
            m = _HEREDOC.match(text, i)
            if m is None:
                i += 2
                continue
            docs.append((next(g for g in m.groups()[1:] if g is not None), bool(m.group(1)), words))
            i = m.end()
        elif c == "\n":
            end_command()
            i += 1
            for mark, tabs, owner in docs:
                body: list[str] = []
                while i < n:
                    j = text.find("\n", i)
                    j = n if j < 0 else j
                    line = text[i:j].rstrip("\r")
                    i = min(j + 1, n)
                    if (line.lstrip("\t") if tabs else line) == mark:
                        break
                    body.append(line)
                if _command(owner)[2]:
                    inner.append("\n".join(body))
            docs = []
        elif c in ";|&()":
            depth += (c == "(") - (c == ")" and depth > 0)
            end_command()
            i += 1
        elif c in " \t\r<>":
            end_word()
            i += 1
        else:
            put(c)
            i += 1
    end_command()
    return i


def _command(words: list[str]) -> tuple[str, list[str], bool]:
    """(the program this piece of a command line runs, its arguments, a shell stands in front of it):
    leading VAR=value words, wrappers (env, time, sudo, bash ...) and their flags are skipped."""
    i = 0
    shell = False
    while i < len(words):
        w = words[i]
        base = os.path.basename(w)
        if _ASSIGN.match(w) or w.startswith("-") or w.isdigit() or base in _BEFORE:
            shell = shell or base in _SHELLS
            i += 1
            continue
        break
    if i >= len(words):
        return "", [], shell
    return os.path.basename(words[i]).lower(), words[i + 1 :], shell


def _run_text(words: list[str]) -> str | None:
    """The command text these words hand to a shell: bash -c "<text>" (also -lc) or eval <text>."""
    for i, w in enumerate(words):
        base = os.path.basename(w)
        if base == "eval":
            return " ".join(words[i + 1 :])
        if base in _SHELLS:
            for j in range(i + 1, len(words) - 1):
                if re.fullmatch(r"-[A-Za-z]*c", words[j]):
                    return words[j + 1]
            return None
        if not (_ASSIGN.match(w) or w.startswith("-") or w.isdigit() or base in _BEFORE):
            return None
    return None


def find_start(command: str, _depth: int = 0) -> str | None:
    """What this command line would start on this computer: SIMULATOR, BUILD, or None."""
    cmds: list[list[str]] = []
    inner: list[str] = []
    _scan(command or "", 0, cmds, inner)
    for words in cmds:
        text = _run_text(words)
        if text is not None:
            inner.append(text)
            continue
        name, args, _ = _command(words)
        if name == "xcrun":  # xcrun [--sdk x] simctl ... / xcrun xcodebuild ...
            at = next(
                (i for i, a in enumerate(args) if os.path.basename(a).lower() in ("simctl", "xcodebuild")),
                None,
            )
            if at is None:
                continue
            name, args = os.path.basename(args[at]).lower(), args[at + 1 :]
        if name == "xcodebuild":
            if not any(a.lower() in _ASKS for a in args):
                return BUILD
        elif name == "simctl":
            sub = next((a.lower() for a in args if not a.startswith("-")), "")
            if sub in _SIM_STARTS:
                return SIMULATOR
        elif name == "open":
            if any(a == "Simulator" or a.rstrip("/").endswith("Simulator.app") for a in args):
                return SIMULATOR
        elif name == "simulator":  # .../Simulator.app/Contents/MacOS/Simulator
            return SIMULATOR
    if _depth < MAX_DEPTH:
        for text in inner:
            what = find_start(text, _depth + 1)
            if what is not None:
                return what
    return None


def ci_workflow(start: Path | None) -> tuple[str, bool] | None:
    """(".github/workflows/<file>", it can be started by hand) of the CI workflow that builds the iOS app:
    the first workflow file with xcodebuild in it, in the nearest .github/workflows at or above `start`."""
    if start is None:
        return None
    try:
        here = Path(start).resolve()
    except OSError:
        return None
    for folder in [here, *here.parents][:12]:
        flows = folder / ".github" / "workflows"
        if not flows.is_dir():
            continue
        return _workflow_in(flows)  # the project's workflows: the one that builds the iOS app, or None
    return None


def _workflow_in(flows: Path) -> tuple[str, bool] | None:
    try:
        files = sorted(p for p in flows.iterdir() if p.suffix in (".yml", ".yaml"))[:MAX_WORKFLOWS]
    except OSError:
        return None
    for p in files:
        try:
            with p.open("rb") as f:
                text = f.read(MAX_BYTES).decode("utf-8", "replace")
        except OSError:
            continue
        if "xcodebuild" in text:
            return f".github/workflows/{p.name}", "workflow_dispatch" in text
    return None


# folders never looked into for an iPhone app: tools, caches and build output
_SKIP = frozenset("node_modules build dist target DerivedData Pods venv __pycache__ site-packages".split())
DEPTH = 3
MAX_ENTRIES = 4000


def ios_app(root: Path | None) -> tuple[bool, tuple[str, bool] | None]:
    """(the workspace holds an iPhone app, its CI workflow) (ORCH-4576). An app is an .xcodeproj or
    .xcworkspace folder, or a CI workflow that runs xcodebuild: at or above the workspace, or in a folder
    up to DEPTH levels below it (a workspace of several git projects). A bounded look, no git: a look cut
    short at MAX_ENTRIES counts as an app, so a big workspace keeps the line (the old behaviour)."""
    if root is None:
        return False, None
    flow = ci_workflow(root)
    if flow is not None:
        return True, flow
    found_app = False
    seen = 0
    level = [Path(root)]
    for _ in range(DEPTH):
        below: list[Path] = []
        for folder in level:
            try:
                with os.scandir(folder) as it:
                    for e in it:
                        seen += 1
                        if seen > MAX_ENTRIES:
                            return True, None  # not sure: keep the line
                        try:
                            if not e.is_dir():  # a linked project folder counts; DEPTH bounds the look
                                continue
                        except OSError:
                            continue
                        if e.name.endswith((".xcodeproj", ".xcworkspace")):
                            found_app = True
                        elif e.name == ".github":
                            flow = _workflow_in(Path(e.path) / "workflows")
                            if flow is not None:
                                return True, flow
                        elif not e.name.startswith(".") and e.name not in _SKIP:
                            below.append(Path(e.path))
            except OSError:
                continue
        level = below
    return found_app, None


def rule(flow: tuple[str, bool] | None) -> str:
    """The rule and what to do instead, for the start text and the refusal."""
    if flow is None:
        where = (
            "Push your branch and let the project's CI build and test the iOS app; if it has no such "
            'workflow, ask the person (orch ask <id> "<question>" --option A --option B).'
        )
    else:
        name = flow[0].rsplit("/", 1)[-1]
        by_hand = f" (start it for your branch: gh workflow run {name} --ref <branch>)" if flow[1] else ""
        where = f"Push your branch and let CI build and test it: {flow[0]}{by_hand}, then read its result."
    return (
        "Builds and tests of the iOS app run in CI only (the person set workspace.ios_builds to ci): "
        f"never start an iOS Simulator or an Xcode build on this computer. {where} For how a screen "
        "looks, read the code and the screenshots that exist."
    )


def reason(what: str, flow: tuple[str, bool] | None) -> str:
    return f"This would start {what} on this computer. {rule(flow)}"


def on(root: Path | None) -> bool:
    from orch import config

    return config.ios_builds(root) == "ci"


def verdict(root: Path | None, command: str, cwd: Path | None = None) -> str | None:
    """The refusal sentence for this command, or None when it may run."""
    what = find_start(command)
    if what is None or not on(root):
        return None
    return reason(what, ci_workflow(cwd) or ci_workflow(root))


def prompt_lines(root: Path | None) -> list[str]:
    """The rule as one paragraph of a helper's start text; nothing while the setting is off or while the
    workspace holds no iPhone app (ORCH-4576). The hook's refusal stays on either way."""
    try:
        if not on(root):
            return []
        has_app, flow = ios_app(root)
        return [rule(flow)] if has_app else []  # no iPhone app here: the line would only confuse
    except Exception:  # noqa: BLE001 - a start never fails on this line
        return []
