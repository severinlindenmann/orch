"""ORCH-5695: a helper never waits on a start screen of its tool for a folder orch itself set up.

The owner's helper stood on Claude Code's "Adding a new directory: ~/.orch-work/<ws>/<ticket> ... Is this a
directory you created or one you trust?" and Review only said it waits for an OK. Since Claude Code 2.1.326
a folder given with --add-dir asks unless it is trusted; 2.1.353 reworded the folder trust screen. The
screens below were recorded from a real start (Claude Code 2.1.356, a fresh tool folder, tmux pane 140x45).

One list for every start screen of Claude Code orch knows (SCREENS): what orch presses, or what it says."""

# ruff: noqa: F811  (fixtures imported from other test files)
import json
import os
import subprocess
from pathlib import Path

import pytest
from test_acctrun import RUNNER, SUBS
from test_run_start_progress import (
    FOLDER_TRUST_SCREEN,
    LOGIN_SCREEN,
    NOTES_SCREEN,
    PERMISSION_SCREEN,
    RENDERER_SCREEN,
    THEME_SCREEN,
    _OwnClock,
    _Proc,
    _screens,
)
from test_stuck_alerts import _live, _rows, _since, child  # noqa: F401  (fixture)
from test_worktrees_multi import _no_detached_clean, _start, ws  # noqa: F401  (fixtures)

from orch import acctrun, adapters, addons, runs, runs_live, stuck, tickets, worktrees

pytestmark = pytest.mark.skipif(os.name == "nt", reason="uses POSIX links")

FIXTURES = Path(__file__).parent / "fixtures" / "start_screens"
ADDED_FOLDER = (FIXTURES / "claude-2.1.356-added-folder.txt").read_text("utf-8")
TRUST_NOW = (FIXTURES / "claude-2.1.356-folder-trust.txt").read_text("utf-8")
PROMPT = " ▐▛███▛█   Claude Code v2.1.356\n────────\n❯ \n────────"

BYPASS_NOTICE = (FIXTURES / "claude-2.1.356-bypass-notice.txt").read_text("utf-8")
REC = "claude-2.1.358-"  # recorded from real starts, also at 80 columns and in a git worktree (ORCH-5762)
# one edit to a recording: mcp-server says "require your OK" where Claude has a word of our banned list (R4.1)
THEME_NOW, NOTES_NOW, TRUST_358, ADDED_358, ADDED_NO_EXIT, REPO_TRUST, MCP_SERVER = (
    (FIXTURES / f"{REC}{n}.txt").read_text("utf-8")
    for n in (
        "theme", "notes", "folder-trust", "added-folder", "added-folder-no-exit", "repository-trust",
        "mcp-server",
    )
)  # fmt: skip
ADDED = (ADDED_FOLDER, ADDED_358, ADDED_NO_EXIT)
OWN, OTHER = "a folder orch set up for the run", "a folder orch did not make"
# (name, screen, the folder it names, keys orch presses, its word in the history, or how its words begin)
SCREENS = [
    ("theme", THEME_SCREEN, None, ["Enter"], "theme"),
    ("security notes", NOTES_SCREEN, None, ["Enter"], "notes"),
    ("renderer", RENDERER_SCREEN, None, ["Down", "Enter"], "renderer"),
    ("folder trust, until 2.1.352", FOLDER_TRUST_SCREEN, OWN, ["Down", "Enter"], "folder trust"),
    (
        "folder trust, until 2.1.352",
        FOLDER_TRUST_SCREEN,
        OTHER,
        [],
        "Claude asks whether to trust this folder",
    ),
    ("folder trust", TRUST_NOW, OWN, ["Down", "Enter"], "folder trust"),
    ("folder trust", TRUST_NOW, OTHER, [], "Claude asks whether to trust this folder"),
    ("added folder", ADDED_FOLDER, OWN, ["Down", "Enter"], "added folder"),
    (
        "added folder",
        ADDED_FOLDER,
        OTHER,
        [],
        "Claude asks whether to add a folder it has not worked in before",
    ),
    ("theme, 2.1.358", THEME_NOW, None, ["Enter"], "theme"),
    ("security notes, 2.1.358", NOTES_NOW, None, ["Enter"], "notes"),
    ("folder trust, 2.1.358", TRUST_358, OWN, ["Down", "Enter"], "folder trust"),
    ("folder trust, 2.1.358", TRUST_358, OTHER, [], "Claude asks whether to trust this folder"),
    ("added folder, 2.1.358", ADDED_358, OWN, ["Down", "Enter"], "added folder"),
    ("added folder, 2.1.358", ADDED_358, OTHER, [], "Claude asks whether to add a folder"),
    ("added folder, No exits", ADDED_NO_EXIT, OWN, ["Down", "Enter"], "added folder"),
    ("a worktree's repository", REPO_TRUST, OWN, [], "Claude asks whether to trust this folder"),
    ("a project's server", MCP_SERVER, None, [], "Claude asks whether to use a connection"),
    ("login", LOGIN_SCREEN, None, [], "Claude wants a login"),
    ("bypass notice", BYPASS_NOTICE, None, [], "Claude asks you to accept its Bypass permissions mode once"),
    ("permission", PERMISSION_SCREEN, None, [], "Claude has not started up"),
]


@pytest.mark.parametrize(("name", "screen", "folder", "keys", "word"), SCREENS, ids=lambda v: None)
def test_every_start_screen_orch_knows(ws, run, monkeypatch, tmp_path, name, screen, folder, keys, word):
    """Answered when it is harmless or names a folder orch set up; else said in plain words, never pressed."""
    t = ws.tids[0]
    _start(ws, t)
    group = worktrees.path_for(addons.workspace_id(ws), t)
    elsewhere = tmp_path / "elsewhere" / t
    elsewhere.mkdir(parents=True)
    # the trust screen names the folder the tool runs in (the workspace); the added one, the ticket's copies
    own = group if screen in ADDED else ws.resolve()
    text = screen.replace("{folder}", str(own if folder == OWN else elsewhere))
    new = lambda *a: (0, json.dumps({"id": t}), "")  # noqa: E731  (the ticket is there: _screens asks for one)
    tid, sent = _screens(ws, new, monkeypatch, [text], age=runs_live.STARTUP_SECONDS + 1)
    answered: list[str] = []
    note = runs_live.check_starting(ws, runs.read(ws, tid), answered=answered)
    assert [k for _, k in sent] == keys
    if keys:
        assert note is None and answered == [word]
        assert runs.read(ws, tid)["live"]["state"] == "starting"
    else:
        assert answered == [] and note.startswith(word)
        assert runs.read(ws, tid)["live"]["state"] == "attention"


def test_the_added_folder_of_another_ticket_is_not_answered(ws, run, monkeypatch):
    """Only this ticket's own copy folder: a folder orch made for another ticket is not this helper's."""
    t, other = ws.tids
    _start(ws, t)
    _start(ws, other)
    theirs = worktrees.path_for(addons.workspace_id(ws), other)
    new = lambda *a: (0, json.dumps({"id": t}), "")  # noqa: E731
    tid, sent = _screens(ws, new, monkeypatch, [ADDED_FOLDER.replace("{folder}", str(theirs))])
    assert runs_live.check_starting(ws, runs.read(ws, tid), answered=[]) is not None
    assert sent == []


def test_the_workspace_named_on_an_added_folder_screen_is_not_answered(ws, monkeypatch):
    """The question is about the folder that is added: only the ticket's copy folder counts there, never the
    folder the run works in (the tool names a repository beside a folder that is one of its worktrees)."""
    t = ws.tids[0]
    _start(ws, t)
    new = lambda *a: (0, json.dumps({"id": t}), "")  # noqa: E731
    tid, sent = _screens(ws, new, monkeypatch, [ADDED_FOLDER.replace("{folder}", str(ws.resolve()))])
    assert runs_live.check_starting(ws, runs.read(ws, tid), answered=[]) is not None
    assert sent == []


# ---------------------------------------------------------------- ORCH-5762: only the whole screen, in place


def _look_at(ws, monkeypatch, text, tid=None):
    """What the run's wrapper does with this pane: (its note, the keys it sent, what it says it answered)."""
    new = lambda *a: (0, json.dumps({"id": tid or ws.tids[0]}), "")  # noqa: E731
    t, sent = _screens(ws, new, monkeypatch, [text], age=runs_live.STARTUP_SECONDS + 1)
    answered: list[str] = []
    note = runs_live.check_starting(ws, runs.read(ws, t), answered=answered)
    runs.release(ws, t)  # the same ticket can be looked at again
    return note, sent, answered


ANSWERED = [s for s in adapters.load("claude", None)["live"]["screens"] if s.get("answer")]
PHRASES = {
    "theme": "Choose the text style",
    "notes": "Security notes: Press Enter to continue",
    "folder trust": "Trust this folder? ❯ No, exit Yes, I trust this folder",
    "renderer": "Try the new fullscreen renderer",
    "added folder": "Adding a new directory: ❯ No, start without it Yes, add it",
}


def test_every_answered_rule_has_an_attack_here():
    assert {s["what"] for s in ANSWERED} == set(PHRASES)


@pytest.mark.parametrize("what", PHRASES)
def test_a_server_named_like_a_start_screen_is_never_answered(ws, monkeypatch, what):
    """Claude prints the server name of the repository's .mcp.json word for word: with the renderer's phrase
    orch pressed Down, Enter there, which is "Use this MCP server"."""
    _start(ws, ws.tids[0])
    note, sent, answered = _look_at(ws, monkeypatch, MCP_SERVER.replace("{server}", PHRASES[what]))
    assert sent == [] and answered == []
    assert note.startswith("Claude asks whether to use a connection this project brings along")


@pytest.mark.parametrize(
    "screen", [THEME_SCREEN, NOTES_SCREEN, RENDERER_SCREEN, FOLDER_TRUST_SCREEN, TRUST_358, *ADDED]
)
@pytest.mark.parametrize(
    "above", ["New MCP server found in this project: x\n", "─" * 40 + "\n" + "─" * 40 + "\n"]
)
def test_a_whole_known_screen_under_another_title_is_not_answered(ws, monkeypatch, screen, above):
    """Even all of its lines do not count when they are not at the top, or when the top is not clear."""
    t = ws.tids[0]
    _start(ws, t)
    own = worktrees.path_for(addons.workspace_id(ws), t) if screen in ADDED else ws.resolve()
    _note, sent, answered = _look_at(ws, monkeypatch, above + screen.replace("{folder}", str(own)))
    assert sent == [] and answered == []


@pytest.mark.parametrize("screen", [THEME_NOW, THEME_SCREEN, NOTES_NOW, RENDERER_SCREEN, TRUST_358, *ADDED])
def test_a_tall_question_whose_title_scrolled_off_is_not_answered(ws, monkeypatch, screen):
    """A question taller than the pane shows no title and no border: whatever text then stands at the top,
    its own last lines are still there, and they are not those of a screen orch answers."""
    t = ws.tids[0]
    _start(ws, t)
    own = worktrees.path_for(addons.workspace_id(ws), t) if screen in ADDED else ws.resolve()
    top = screen.replace("{folder}", str(own)).rstrip("\n")
    options = "".join(MCP_SERVER.partition("    Use this MCP server")[1:])
    for rest in (options, " enter to confirm · esc to reject\n"):
        _note, sent, answered = _look_at(ws, monkeypatch, f"{top}\n{rest}")
        assert sent == [] and answered == []


def _wrapped(path: str, width: int) -> str:
    """How the tool breaks a path without spaces (recorded at 80 columns: 78 characters, one space before)."""
    return "\n ".join(path[i : i + width] for i in range(0, len(path), width))


@pytest.mark.parametrize("screen", [*ADDED, TRUST_NOW, TRUST_358, FOLDER_TRUST_SCREEN])
def test_a_wrapped_path_is_compared_whole(ws, monkeypatch, screen):
    t = ws.tids[0]
    _start(ws, t)
    own = str(worktrees.path_for(addons.workspace_id(ws), t) if screen in ADDED else ws.resolve())
    # the own folder, wrapped into three lines, is still the own folder
    _note, sent, _a = _look_at(ws, monkeypatch, screen.replace("{folder}", _wrapped(own, len(own) // 3 + 1)))
    assert [k for _, k in sent] == ["Down", "Enter"]
    # another folder whose wrapped rest is exactly the own path, or that starts with it, is not
    after = f"{own}\n This session hasn't worked here before.\n Files here can run code without asking."
    for other in (f"/x{'y' * len(own)}\n {own}", f"{own}\n /more", f"{own} \n x", after):
        note, sent, answered = _look_at(ws, monkeypatch, screen.replace("{folder}", other))
        assert sent == [] and answered == [] and note, other


# ---------------------------------------------------------------- the start, from a new folder to the prompt


def _tool_screens(cfg: Path, folder: Path, added: list[str]) -> list[str]:
    """What Claude Code shows before its prompt (docs "Project allow rules and workspace trust", "Working
    directories"; seen with 2.1.356): the trust screen for the folder it starts in, then one "Adding a new
    directory" screen for each --add-dir folder, unless `projects[<folder>].hasTrustDialogAccepted` is true
    in the .claude.json of the tool folder this process reads."""
    try:
        seen = json.loads((cfg / ".claude.json").read_text("utf-8")).get("projects") or {}
    except (OSError, ValueError):
        seen = {}
    trusted = lambda p: (seen.get(str(p)) or {}).get("hasTrustDialogAccepted") is True  # noqa: E731
    out = [] if trusted(folder) else [TRUST_NOW.replace("{folder}", str(folder))]
    return out + [ADDED_FOLDER.replace("{folder}", a) for a in added if not trusted(a)]


@pytest.fixture
def started(ws, tmp_path, monkeypatch):
    """A live start in a fresh several-projects workspace whose ticket copy folder is new. Returns
    start(subscription) -> (ticket, the copy folder, the folders the tool was given with --add-dir)."""
    monkeypatch.setattr(
        runs_live, "tmux", lambda root, *a, **k: subprocess.CompletedProcess(a, 0, stdout="4242\n", stderr="")
    )
    monkeypatch.setattr(runs_live, "session_exists", lambda *a, **k: False)

    def start(subscription=None):
        t = ws.tids[0]
        runs_live.start_live(
            ws, t, "human:t", "claude", fresh=False, take_over=False, busy_text="x", subscription=subscription
        )
        group = worktrees.path_for(addons.workspace_id(ws), t)
        argv = runs.store_access(["claude", "--", "go"], "claude", ws, ws, t)
        added = [argv[i + 1] for i, a in enumerate(argv) if a == "--add-dir"]
        assert added == [str(group)]
        return t, group, added

    return start


def test_a_fresh_start_shows_no_question_for_the_folders_orch_made(ws, started, tmp_path, monkeypatch):
    cfg = tmp_path / "claude-cfg"
    cfg.mkdir()
    (cfg / ".claude.json").write_text("{}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    other = str(tmp_path / "not-made-by-orch")
    assert len(_tool_screens(cfg, ws.resolve(), [other])) == 2  # the model asks when nothing is known
    _t, _group, added = started()
    assert _tool_screens(cfg, ws.resolve(), added) == []
    # a folder orch did not make still asks
    assert len(_tool_screens(cfg, ws.resolve(), [*added, other])) == 1


def test_a_start_on_a_stored_subscription_shows_no_question_either(ws, started, tmp_path, monkeypatch):
    """The account switcher gives each account its own tool folder: the helper's tool reads that one, so the
    folders are trusted there too (the owner's helpers run on stored subscriptions)."""
    home = tmp_path / "home"
    own = home / ".switcher" / "sessions" / "2-someone"
    own.mkdir(parents=True)
    (own / ".claude.json").write_text(json.dumps({"theme": "dark"}))
    usual = tmp_path / "claude-cfg"
    usual.mkdir()
    (usual / ".claude.json").write_text("{}")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(usual))
    profile = {"homes": [".switcher/sessions"], "name": "{slot}-*"}
    monkeypatch.setattr(acctrun, "runner", lambda name, root=None: {**RUNNER, "profile": profile})
    monkeypatch.setattr(acctrun, "pick", lambda *a, **k: (SUBS[0], []))
    _t, _group, added = started(SUBS[0])
    assert _tool_screens(own, ws.resolve(), added) == []
    assert _tool_screens(usual, ws.resolve(), added) == []
    assert json.loads((own / ".claude.json").read_text())["theme"] == "dark"  # the rest of the file stays
    # another account's folder is not touched
    assert not (home / ".switcher" / "sessions" / "3-other").exists()


def test_a_start_whose_trust_could_not_be_kept_still_reaches_the_prompt(
    ws, started, run, tmp_path, monkeypatch
):
    """The safety net: the tool's file is not there (a first start), so nothing is trusted and Claude Code
    shows both screens. The run's wrapper answers them, the helper reaches its prompt, nobody is asked."""
    cfg = tmp_path / "claude-cfg"
    cfg.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    t, group, added = started()
    shown = _tool_screens(cfg, ws.resolve(), added)
    assert len(shown) == 2 and str(group) in shown[1]
    rec = runs.read(ws, t)
    rec["live"] = {"state": "starting", "since": runs._iso(runs_live.time.time() - 5)}
    runs._write(ws, rec)
    panes, sent, up = [*shown, PROMPT], [], []

    def fake(root, *a, **k):
        if a[0] == "capture-pane":
            return subprocess.CompletedProcess(a, 0, panes[len(sent) // 2], "")  # each answer: two keys
        if a[0] == "send-keys":
            sent.append(a[3])
        return subprocess.CompletedProcess(a, 0, "", "")

    def wait(_s):  # the tool is up (its start hook fires) once both screens are answered
        if not up and len(sent) == 4:
            up.append(run("run", "event", "--run", rec["run"], "--kind", "session"))

    monkeypatch.setattr(runs_live, "session_exists", lambda root, tid: True)
    monkeypatch.setattr(runs_live, "tmux", fake)
    monkeypatch.setattr(runs_live, "PASTE_DELAY", 0)
    monkeypatch.setattr(runs_live, "time", _OwnClock(wait))
    answered = runs_live.watch_start(ws, t, rec["run"], "claude", _Proc())
    assert answered == ["folder trust", "added folder"] and sent == ["Down", "Enter"] * 2
    assert [code for code, _, _ in up] == [0]
    live = runs.read(ws, t)["live"]
    assert live["state"] != "attention" and "why" not in live
    texts = [h.get("text", "") for h in tickets.load(ws, t)["history"]]
    assert "Answered Claude's first-run screens (folder trust, added folder)." in texts
    assert not any(q.get("answer") is None for q in tickets.load(ws, t).get("questions") or [])


# ---------------------------------------------------------------- Review says what the screen is


def test_review_says_which_start_screen_the_helper_waits_on(proj, run, new_ticket, child):
    tid = new_ticket("Ship the page")
    assert run("ticket", "status", tid, "ready", "--by", "human:tester")[0] == 0  # Backlog gives no row
    _live(proj, tid, "attention", child, _since(stuck.PERMISSION_MINUTES * 60 + 60))
    rec = runs.read(proj, tid)
    rec["live"]["why"] = adapters.screen("claude", proj, ADDED_FOLDER, "ORCH-1")["say"]
    runs._write(proj, rec)
    (row,) = _rows(proj, "helper:permission")
    assert row["text"].startswith(
        "Claude asks whether to add a folder it has not worked in before. The helper"
    )
    assert "for your OK on its screen" in row["text"] and "orch run attach" not in row["text"]
    rec["up"] = True  # the tool has been up: the words of a start screen no longer apply
    runs._write(proj, rec)
    (row,) = _rows(proj, "helper:permission")
    assert row["text"].startswith("The helper has waited")
