"""orch sends a waiting build ticket to a spare computer by itself (orch.spare_auto, ORCH-5363): which ticket,
the account and room limits, the sign-in from the key store, what is left goes on here."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time

import pytest
from test_spare_ticket import git, world  # noqa: F401 - the fixture: a spare computer, origin and gh

from orch import (
    adapters,
    brake,
    config,
    dispatcher,
    keystore,
    msgtrust,
    renew,
    runs,
    runs_live,
    spare,
    spare_auto,
    spare_ticket,
    tickets,
)
from orch.errors import Refused

# as in test_spare_ticket.py: the stand-in for the spare computer is a shell script
needs_sh = pytest.mark.skipif(os.name == "nt", reason="the stand-in spare computer needs sh")
KEY = "made-up-sign-in-0123456789"
HELPER = """cat > "$FAKE_SSH/brief"; echo "$1 ${SPARE_SIGN_IN:-none}" > "$FAKE_SSH/seen"
echo "said ${SPARE_SIGN_IN:-none}"
echo work > work.txt; git add -A; git commit -qm "The work"
echo "A title" > .spare-out/pr-title.txt; printf '0\\tpytest -q\\n' > .spare-out/checks.tsv
[ -f "$FAKE_SSH/half" ] || printf 'c1\\tthe file is there\\n' > .spare-out/steps.tsv
echo "All done" > .spare-out/ticket-summary.txt"""


def budget(root, week=10.0, short=5.0, label="second"):
    d = root / ".orch" / "addons" / "usage"
    d.mkdir(parents=True, exist_ok=True)
    row = {"account": label, "week_used": week, "week_cap": 100, "short_used": short, "short_cap": 100}
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    (d / "budget.json").write_text(json.dumps({"schema": "orch.budget/1", "at": at, "accounts": [row]}))


def chosen(root, **choice):
    spare_auto._file().write_text(json.dumps({config._perm_key(root): choice}))


@pytest.fixture
def setup(world, monkeypatch):  # noqa: F811
    fake, proj, origin, tid = world
    config.set_key(proj, "workspace", "agent", "generic")
    budget(proj)
    keystore.add(proj, "spare-key", "token", KEY)
    keystore.add(proj, "a-password", "password", "pw-0123456789abcdef")
    monkeypatch.setattr(tickets, "agent_tool", lambda *a, **kw: None)  # as in orch's own service
    chosen(proj, key="spare-key", account="second", base="main")
    real = adapters.load

    def load(name, root=None):
        return {
            **real(name, root),
            "spare": {"env": "SPARE_SIGN_IN", "argv": ["sh", "-c", HELPER, "x", "{model}"]},
        }

    monkeypatch.setattr(adapters, "load", load)
    t = tickets.load(proj, tid)
    t["status"], t["kind"] = "ready", {"name": "bug", "by": "human:tester"}
    tickets.save(proj, t)
    return fake, proj, origin, tid


def test_one_ready_build_ticket_is_next_and_each_limit_holds_it(setup, monkeypatch):
    _, proj, _, tid = setup

    assert spare_auto.next_ticket(proj)["ticket"] == tid
    assert spare_auto.next_ticket(proj, skip={tid}) is None

    for week, short, label in ((99.5, 5, "second"), (10, 91, "second"), (10, 5, "another")):
        budget(proj, week, short, label)
        assert spare_auto.next_ticket(proj) is None
    budget(proj)

    t = tickets.load(proj, tid)
    for kind in (None, {"name": "draft"}, {"name": "other"}):  # answers are needed, or nobody said what it is
        tickets.save(proj, {**tickets.load(proj, tid), "kind": kind})
        assert spare_auto.next_ticket(proj) is None
    tickets.save(proj, {**tickets.load(proj, tid), "kind": t["kind"]})
    assert spare_auto.next_ticket(proj)["ticket"] == tid

    brake.pause(proj, "human:tester")
    assert spare_auto.next_ticket(proj) is None


def test_off_without_a_sign_in_or_a_computer(setup, monkeypatch):
    _, proj, _, _ = setup
    spare.remove("one")
    assert spare_auto.next_ticket(proj) is None
    spare.add({"name": "one", "ssh": "one"})
    assert spare_auto.next_ticket(proj) is not None
    spare_auto.choose(proj, None)
    assert spare_auto.settings(proj) is None and spare_auto.next_ticket(proj) is None


def test_the_workspace_s_own_file_cannot_choose_the_key(setup, capsys):
    fake, proj, _, tid = setup
    keystore.add(proj, "other", "token", "another-made-up-value-0123")
    with config.path(proj).open("a") as f:
        f.write('\n[spare]\nkey = "other"\naccount = "second"\nbase = "main"\n')
    assert spare_auto.settings(proj)["key"] == "spare-key"

    spare_auto.choose(proj, None)

    assert spare_auto.next_ticket(proj) is None and spare_auto.offer(proj) is None
    assert spare_auto.main([str(proj), tid]) == spare.RC_HOLD and not (fake / "brief").exists()


def test_only_a_person_at_a_terminal_chooses(setup, monkeypatch, capsys):
    _, proj, _, _ = setup
    spare_auto.choose(proj, None)
    monkeypatch.chdir(proj)
    monkeypatch.setenv("ORCH_ROOT", str(proj))
    use = ["use", "spare-key", "second", "--base", "main"]

    assert spare.main(use) == spare.RC_HOLD and spare.main(["add", "two", "two"]) == spare.RC_HOLD
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    with monkeypatch.context() as m:
        m.setattr(tickets, "agent_tool", lambda *a, **kw: "some tool")
        assert spare.main(use) == spare.RC_HOLD and spare.main(["add", "two", "two"]) == spare.RC_HOLD
    monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))
    assert spare.main(use) == spare.RC_HOLD
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert spare.main(["use", "a-password", "second"]) == spare.RC_HOLD
    assert spare_auto.settings(proj) is None and [c["name"] for c in spare.load()[0]] == ["one"]

    assert spare.main(use) == 0
    want = {"key": "spare-key", "account": "second", "project": None, "base": "main"}
    assert spare_auto.settings(proj) == want
    assert "without asking first" in capsys.readouterr().err
    assert spare.main(["use", "--off"]) == 0 and spare_auto.settings(proj) is None


def test_off_keeps_the_choice_and_only_a_person_switches_on(setup, monkeypatch, capsys):
    _, proj, _, _ = setup
    spare_auto.choose(proj, None)
    assert spare_auto.settings(proj) is None and spare_auto.saved(proj)["on"] is False
    monkeypatch.chdir(proj)
    monkeypatch.setenv("ORCH_ROOT", str(proj))

    assert spare.main(["use", "--on"]) == spare.RC_HOLD and spare_auto.settings(proj) is None
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert spare.main(["use", "--on"]) == 0
    assert spare_auto.settings(proj)["key"] == "spare-key"


def test_the_dashboards_grant_stands_for_the_terminal_but_never_for_a_helper(setup, monkeypatch, capsys):
    _, proj, _, _ = setup
    monkeypatch.chdir(proj)
    monkeypatch.setenv("ORCH_ROOT", str(proj))
    use = ["use", "spare-key", "second", "--base", "other"]

    def hand_over():
        env = {}
        renew.hand_over(env, renew.GRANT_ENV, renew.grant(proj))
        for k, v in env.items():
            monkeypatch.setenv(k, v)

    hand_over()
    with monkeypatch.context() as m:
        m.setattr(tickets, "agent_tool", lambda *a, **kw: "some tool")
        assert spare.main(use) == spare.RC_HOLD
    assert spare_auto.settings(proj)["base"] == "main"

    hand_over()
    assert spare.main(use) == 0 and spare_auto.settings(proj)["base"] == "other"
    assert "[y/N]" not in capsys.readouterr().err
    assert spare.main(use) == spare.RC_HOLD  # the grant was used up


@pytest.mark.parametrize(
    ("working", "auto", "load", "sent"),
    [(2, "2", 1.0, True), (0, "2", 99.0, True), (0, "2", 1.0, False)],
    ids=["every place taken", "computer busy", "a place is free here"],
)
def test_the_dispatcher_offers_only_what_would_wait_here(setup, monkeypatch, working, auto, load, sent):
    _, proj, _, tid = setup
    offered = []
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)  # the load is what this one is about
    monkeypatch.setattr(spare_auto, "offer", lambda root, skip=(): offered.append(set(skip)))
    monkeypatch.setattr(dispatcher, "working", lambda root: working)
    for name in ("_pressure", "_full"):
        monkeypatch.setattr(runs_live, name, lambda root: None)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="": None)
    monkeypatch.setattr(runs, "start", lambda root, t, by, **kw: {"run": "r_fresh0001"})
    config.set_dispatcher(proj, True)
    config.set_auto_max(proj, auto)

    res = dispatcher.run(proj, load=lambda: (load, 8))

    assert bool(offered) == sent, res
    assert dispatcher.run(proj, dry_run=True, load=lambda: (load, 8)) and len(offered) == int(sent)


def test_an_offer_that_fails_says_why(setup, monkeypatch):
    """ORCH-5363: the refusal was hidden, so a ticket stayed in To do and nothing said why."""

    def refuse(root, skip=()):
        raise Refused("Not from inside a helper.")

    monkeypatch.setattr(
        dispatcher, "_pass",
        lambda *a: {
            "on": True, "running": 1, "started": [], "target": 1, "most": 1, "held": None, "why": "full",
        },
    )  # fmt: skip
    monkeypatch.setattr(spare_auto, "offer", refuse)
    res = dispatcher.run(setup)
    assert res["spare_error"] == "Not from inside a helper."
    assert "nothing sent to a spare computer: Not from inside a helper" in dispatcher.text(res)


def test_the_offer_starts_one_process_and_waits_before_the_next(setup, monkeypatch):
    _, proj, _, tid = setup
    calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: calls.append((argv, kw)))

    assert spare_auto.offer(proj)["ticket"] == tid
    assert spare_auto.offer(proj) is None

    ((argv, kw),) = calls
    assert argv[-2:] == [str(proj), tid] and "ORCH_RUN" not in kw["env"]


@needs_sh
@pytest.mark.parametrize("base", ["main", None])
def test_the_ticket_is_worked_on_there_with_the_stores_sign_in(setup, monkeypatch, capsys, base):
    fake, proj, origin, tid = setup
    chosen(proj, key="spare-key", account="second", base=base)  # None: the branch the folder is on
    # origin is newer than the person's folder: the work starts from there
    other = fake / "other"
    git(fake, "clone", "-q", "-b", "main", str(origin), str(other))
    git(
        other,
        "-c",
        "user.name=T",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "newer",
    )
    git(other, "push", "-q", "origin", "HEAD:main")
    seen = {}
    real = spare.run

    def run(*a, **kw):
        seen["held"] = [r["ticket"] for r in runs_live.oneshot_alive(proj)]
        seen["claimed"] = runs.snapshot(proj, tid).held
        return real(*a, **kw)

    monkeypatch.setattr(spare, "run", run)

    assert spare_auto.main([str(proj), tid]) == 0

    said = capsys.readouterr()
    assert (fake / "seen").read_text().split() == ["sonnet", KEY]
    assert KEY not in said.out + said.err + (fake / "log").read_text() and "said [hidden]" in said.out
    assert seen["claimed"] and seen["held"] == []  # it takes no helper place here
    branch = git(origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/orch")
    assert git(origin, "log", "--format=%s", branch).splitlines()[:2] == ["The work", "newer"]
    t = tickets.load(proj, tid)
    assert t["status"] == "review" and t["checklist"][0]["done"]
    assert runs.read(proj, tid) is None


@needs_sh
def test_the_built_in_line_lets_the_session_work_where_bubblewrap_is(tmp_path):
    """ORCH-5363, the first real ticket: with CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1 Claude Code drops its
    permission flag (as in ORCH-913), and nobody answers there. It was set where bubblewrap is installed."""
    said = tmp_path / "said"
    for name, text in {
        "bwrap": "exit 0",
        "claude": f'echo "scrub=$CLAUDE_CODE_SUBPROCESS_ENV_SCRUB $*" > "{said}"',
    }.items():
        f = tmp_path / name
        f.write_text(f"#!/bin/sh\n{text}\n")
        f.chmod(0o755)
    argv = [w.replace("{model}", "sonnet") for w in adapters.load("claude")["spare"]["argv"]]
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin", "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1"}
    subprocess.run(argv, env={**env, "CLAUDE_CODE_OAUTH_TOKEN": KEY}, check=True)
    got = said.read_text().split()
    assert got[0] == "scrub=0"
    assert "--dangerously-skip-permissions" in got and got[got.index("--model") + 1] == "sonnet"


# a stand-in for Claude Code, doing what its documentation says: the sign-in is in the environment or in
# the --settings file, read at the start; hooks run before the first tool; then a command looks for it
CLAUDE = """
import json, os, subprocess, sys
from pathlib import Path
f = Path(sys.argv[sys.argv.index("--settings") + 1]) if "--settings" in sys.argv else None
s = json.loads(f.read_text()) if f else {}
got = {"argv": sys.argv[1:], "file": str(f), "input": sys.stdin.read(),
       "token": {**os.environ, **s.get("env", {})}.get("CLAUDE_CODE_OAUTH_TOKEN"),
       "modes": [oct(p.stat().st_mode & 0o777) for p in (f, f.parent)] if f else []}
for event in ("SessionStart", "PreToolUse") if os.environ["HOOKS"] == "1" else ():
    for group in s.get("hooks", {}).get(event, []):
        for hook in group["hooks"]:
            subprocess.run(["sh", "-c", hook["command"]], check=True)
    got[event] = bool(f and f.parent.exists())
envs, pid = [repr(dict(os.environ))], os.getpid()
while Path(f"/proc/{pid}/environ").exists() and pid != int(os.environ["TOP"]):  # itself and what started it
    envs.append(Path(f"/proc/{pid}/environ").read_text())
    pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
got["seen"] = [i for i, e in enumerate(envs) if "made-up" in e]
Path(os.environ["SAID"]).write_text(json.dumps(got))
if os.environ["HOOKS"] == "stopped":
    os.killpg(0, 15)  # as orch stops a session there: the whole group
sys.exit(7)
"""


def built_in(tmp_path, hooks="1", key=KEY):
    """(exit code, error text, what the stand-in saw or None) of the built-in line for a spare computer."""
    (tmp_path / "claude.py").write_text(CLAUDE)
    exe = tmp_path / "claude"
    exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{tmp_path}/claude.py" "$@"\n')
    exe.chmod(0o755)
    said = tmp_path / "said.json"
    argv = [w.replace("{model}", "sonnet") for w in adapters.load("claude")["spare"]["argv"]]
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin", "TMPDIR": str(tmp_path), "SAID": str(said), "HOOKS": hooks}
    env |= {"TOP": str(os.getpid()), "CLAUDE_CODE_OAUTH_TOKEN": key}
    r = subprocess.run(argv, env=env, input="the brief", capture_output=True, text=True, check=False,
                       start_new_session=True)  # fmt: skip
    return r.returncode, r.stdout + r.stderr, json.loads(said.read_text()) if said.exists() else None


@needs_sh
def test_the_commands_of_a_session_there_cannot_read_its_sign_in(tmp_path):
    """ORCH-6774: Claude Code takes the sign-in out of what its commands inherit, but on Linux they still
    found it in /proc/<its number>/environ. It gets it in a file that is gone before the first tool runs."""
    rc, said, got = built_in(tmp_path)

    assert rc == 7  # the session's own code
    assert got["token"] == KEY and got["input"] == "the brief"  # it is signed in and has its job
    assert got["seen"] == []  # in no environment, neither its own nor of what started it
    assert KEY not in " ".join(got["argv"]) + said
    assert got["modes"] == ["0o600", "0o700"]  # nobody else on that computer, also in that short time
    assert got["SessionStart"] is False and got["PreToolUse"] is False


@needs_sh
@pytest.mark.parametrize("hooks", ["1", "0", "stopped"])  # no hook ran in the last two
def test_the_sign_in_file_never_outlives_the_session(tmp_path, hooks):
    rc, _, got = built_in(tmp_path, hooks)

    assert rc == (143 if hooks == "stopped" else 7)
    assert got["token"] == KEY and got["file"] != "None" and not os.path.lexists(os.path.dirname(got["file"]))


@needs_sh
@pytest.mark.parametrize("key", ['made-up"sign-in', "made-up\\sign-in"])
def test_a_sign_in_that_would_break_the_file_starts_no_session(tmp_path, key):
    rc, said, got = built_in(tmp_path, key=key)

    assert rc == 70 and got is None and "made-up" not in said


@needs_sh
def test_what_is_left_goes_on_here_and_is_not_sent_twice(setup):
    fake, proj, _, tid = setup
    (fake / "half").touch()

    assert spare_auto.main([str(proj), tid]) == 0

    t = tickets.load(proj, tid)
    assert t["status"] == "ready" and not t["checklist"][0].get("done")
    assert spare_auto.next_ticket(proj) is None and tid in spare_auto._state(proj)["sent"]


def test_no_room_leaves_the_ticket_as_it_was(setup, capsys):
    fake, proj, _, tid = setup
    (fake / "one").rmdir()  # not reached
    before = tickets.load(proj, tid)

    assert spare_auto.main([str(proj), tid]) == spare.RC_HOLD

    assert "not reached" in capsys.readouterr().err
    assert tickets.load(proj, tid) == before and runs.read(proj, tid) is None
    assert spare_auto.next_ticket(proj) is None  # not again at once
    assert spare_auto.next_ticket(proj, now=time.time() + spare_auto.NO_ROOM_S + 1)["ticket"] == tid
    assert tid not in spare_auto._state(proj)["sent"]


@needs_sh
def test_filled_up_at_the_last_moment_is_ready_again(setup, monkeypatch):
    _, proj, _, tid = setup
    monkeypatch.setattr(spare, "pick", lambda computers, job: (None, ["one: full"]))

    assert spare_auto.main([str(proj), tid]) == spare.RC_HOLD

    assert tickets.load(proj, tid)["status"] == "ready" and tid not in spare_auto._state(proj)["sent"]
    soon = time.time() + spare_auto.NO_ROOM_S + 1
    assert spare_auto.next_ticket(proj, now=soon) is None  # the other tickets go first


@needs_sh
def test_a_helper_cannot_ask_for_it_and_only_a_token_is_a_sign_in(setup, monkeypatch, capsys):
    fake, proj, _, tid = setup
    with monkeypatch.context() as m:
        m.setattr(tickets, "agent_tool", lambda *a, **kw: "some tool")
        assert spare_auto.main([str(proj), tid]) == spare.RC_HOLD
        with pytest.raises(Refused):
            spare_auto.offer(proj)

    chosen(proj, key="a-password", account="second", base="main")
    assert spare_auto.main([str(proj), tid]) == spare.RC_HOLD
    assert "no token named" in capsys.readouterr().err
    assert not (fake / "brief").exists()


@pytest.mark.parametrize(
    "path",
    [
        ".claude/settings.json",
        ".GitHub/workflows/x.yml",
        ".agents/skills/x/SKILL.md",
        "docs/AGENTS.md",
        "docs/.vscode/tasks.json",
        ".npmrc",
        ".env.local",
        ".circleci/config.yml",
        ".github/workflows/x.yml",
        "a.mcp.json",
    ],
)
def test_files_that_steer_a_helper_are_held(tmp_path, path):
    git(tmp_path, "init", "-q")
    me = (
        "-c",
        "user.name=T",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "x",
    )
    git(tmp_path, *me)
    f = tmp_path / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("x")
    git(tmp_path, "add", "-f", ".")
    git(tmp_path, *me)

    odd = [] if os.name == "nt" else [" "]  # Windows has no file with this name
    for name in odd:
        (tmp_path / name).write_text("a name that is only a space must not shift the list")
        git(tmp_path, "add", "-f", ".")
        git(tmp_path, *me, "--amend")

    held = spare_ticket.runs_itself(tmp_path, "HEAD~1..HEAD")  # an oddly spelled name is held itself
    assert sorted(held) == (odd if path == "a.mcp.json" else [*odd, path])
