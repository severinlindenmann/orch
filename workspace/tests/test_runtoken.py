"""ORCH-4379: orch inside a helper run whose sandbox is on can only narrow, on its own ticket. Off: nothing is
different."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import sys
import time
import types

import pytest

from orch import cli, config, runs, runs_live, runtoken, sandbox, sandboxrun, sessions, tickets
from orch.errors import Refused

PERSON = ("--by", "human:owner")


@pytest.fixture
def limited(proj, run, new_ticket, monkeypatch):
    """This process as the orch command of a helper on ticket `own`, with the sandbox on."""
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT", "ORCH_NO_RESIDENT", runtoken.TOKEN_ENV):
        monkeypatch.setenv(k, "x")  # so what enter() puts there is taken back after the test
        monkeypatch.delenv(k)
    own, other = new_ticket("Mine"), new_ticket("Not mine")
    tickets.ask(proj, own, "Which one?", ["A", "B"], "A", "agent:claude")
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    sandbox.set_value(proj, "sandbox.network", "list", True)
    rec = runtoken.mint(proj, "r_abc12345", own, "claude", sandbox.effective(proj, own))
    monkeypatch.setenv(runtoken.TOKEN_ENV, str(runtoken.token_path(rec["run"])))
    yield types.SimpleNamespace(root=proj, own=own, other=other, rec=rec, run=run)
    runtoken.end(rec)
    runtoken._NOW = None


def _refused(got, words):
    code, _, err = got
    assert code == 2 and words in err, (code, err)


# ---------------------------------------------------------------- its own ticket, and nothing else


def _write_ticket(root, tid, **fields):
    """As a helper does: past orch, straight into the file."""
    p = tickets.ticket_path(root, tid)
    p.write_text(json.dumps({**json.loads(p.read_text(encoding="utf-8")), **fields}), encoding="utf-8")


def _live(root, tid):
    """A limited helper that runs live on this ticket; its token record."""
    run = runs.claim(root, tid, "human:t", "claude", "live", pid=os.getpid())["run"]
    return runtoken.mint(root, run, tid, "claude", sandbox.effective(root, tid))


def test_a_session_works_the_ticket_a_person_bound_it_to_and_no_other(limited, monkeypatch):
    root, other = limited.root, limited.other
    tid = tickets.ensure_session(root, "empty", "human:t")
    rec = _live(root, tid)
    monkeypatch.setattr(runs_live, "send", lambda *a, **k: None)
    monkeypatch.setattr(sessions, "_is_open", lambda *a: True)
    sessions.bind(root, "empty", 1, other, "human:t")
    assert runtoken.own_tickets(root, rec) == [tid, other]
    third = tickets.create(root, "Third", "human:t")["id"]
    _write_ticket(root, tid, bound_to=third)
    assert runtoken.own_tickets(root, rec) == [tid, other] and sessions.bound(root, tid)["id"] == other
    _write_ticket(root, tid, bound_to=None)  # hidden from the ticket: the person still sees and ends it
    assert sessions.unbind(root, tid, "human:t") == other
    assert runtoken.own_tickets(root, rec) == [tid] and runs.read(root, other) is None
    runtoken.end(rec)
    assert not os.path.exists(rec["bound"])


def test_a_restart_binds_a_limited_session_only_to_what_orch_noted(limited, monkeypatch):
    root, other = limited.root, limited.other
    tid = tickets.ensure_session(root, "empty", "human:t")
    monkeypatch.setattr(sessions, "_is_open", lambda *a: True)
    _write_ticket(root, tid, bound_to=other)
    assert sessions._rebind(root, tid, "human:t") == [] and runs.read(root, other) is None  # no token yet
    rec = _live(root, tid)
    assert sessions._rebind(root, tid, "human:t") == [] and runs.read(root, other) is None
    assert runtoken.own_tickets(root, rec) == [tid]
    runtoken.end(rec)


def _key_at_start(root, tid):
    """The ticket number the engine of a helper starting now goes by."""
    box = sandboxrun.box_for(root, "r_key12345", tid, "claude", root)
    box.end()
    return box.key


def test_a_helper_cannot_take_another_tickets_number(limited):
    """The Mac engine opens ~/orch-wt/<number> and ~/.orch-test/<number>, which all workspaces share."""
    root, own = limited.root, limited.own
    key = tickets.load(root, own)["key"]
    assert _key_at_start(root, own) == key
    free = key.split("-")[0] + "-4000"
    for other in ("SHOP-7", tickets.load(root, limited.other)["key"], free, None):
        _write_ticket(root, own, key=other)
        assert _key_at_start(root, own) == key, other


def test_a_number_that_is_none_of_this_workspace_opens_nothing_for_good(limited):
    root, own = limited.root, limited.own
    key = tickets.load(root, own)["key"]
    _write_ticket(root, own, key="SHOP-7")  # as it could come from another computer
    assert _key_at_start(root, own) == ""
    _write_ticket(root, own, key=key)
    assert _key_at_start(root, own) == ""


def test_a_note_of_the_numbers_nobody_can_read_stops_the_start(limited):
    from orch import addons, workspace_move

    note = addons.home() / "sandbox-keys.json"
    assert note.name in workspace_move.FOLDER_KEYED
    note.write_text("{", encoding="utf-8")
    with pytest.raises(Refused, match="cannot be read"):
        _key_at_start(limited.root, limited.own)
    assert note.read_text(encoding="utf-8") == "{"


def test_a_bound_session_changes_neither_the_number_nor_the_conversation(limited, monkeypatch):
    """From the binding on the session writes that ticket too, before the ticket's own first start."""
    root, other = limited.root, limited.other
    key = tickets.load(root, other)["key"]
    tid = tickets.ensure_session(root, "empty", "human:t")
    rec = _live(root, tid)
    runs.set_process_fields(root, tid, rec["run"], session="another-one")
    monkeypatch.setattr(runs_live, "send", lambda *a, **k: None)
    monkeypatch.setattr(sessions, "_is_open", lambda *a: True)
    sessions.bind(root, "empty", 1, other, "human:t")
    assert not tickets.load(root, other).get("sessions")
    _write_ticket(root, other, key="SHOP-7")
    runtoken.end(rec)
    assert _key_at_start(root, other) == key


def test_only_the_real_chat_has_the_chats_commands(limited):
    root = limited.root
    limits = sandbox.effective(root, None)
    _write_ticket(root, limited.own, general=True)
    rec = runtoken.mint(root, "r_abc12345", limited.own, "claude", limits)
    assert rec["chat"] is False
    _refused(limited.run("log", limited.other, "x"), "its own ticket only")
    _write_ticket(root, limited.own, general=False)
    chat = tickets.ensure_general(root, "human:t")  # made after the sandbox was switched on
    assert sandbox.chat_id(root) == chat
    rec = runtoken.mint(root, "r_chat1234", chat, "claude", limits)
    assert rec["chat"] is True
    runtoken.end(rec)


def test_a_chat_that_was_there_before_the_sandbox_stays_the_chat(proj):
    chat = tickets.ensure_general(proj, "human:t")
    assert sandbox.chat_id(proj) is None and not sandbox._file().exists()  # off: nothing is written
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    assert sandbox.chat_id(proj) == chat


def test_a_stop_ends_the_helper_and_no_program_its_record_names(limited, monkeypatch):
    root, own = limited.root, limited.own
    noted = _live(root, own)
    ended = []
    monkeypatch.setattr(runs, "_running", lambda pid, started: isinstance(pid, int))
    monkeypatch.setattr(runs, "kill_tree", lambda pid: ended.append(pid) or True)
    monkeypatch.setattr(runs, "_end_pids", lambda *a: None)
    others = {"pid": 4242, "pid_started": "x", "agent_pid": 4243, "agent_pid_started": "x"}
    rec = {**runs.read(root, own), **others}
    runs._stop_leftovers(root, own, rec)
    runs_live._close(root, rec, interrupt=False)
    assert ended == [os.getpid(), os.getpid()]
    runtoken.end(noted)


def test_it_works_its_own_ticket(limited):
    r, own = limited.run, limited.own
    assert r("check", "add", own, "A step")[0] == 0
    assert r("check", "done", own, "c1", "--note", "did it")[0] == 0
    assert r("log", own, "a line")[0] == 0
    assert r("ask", own, "And now?", "--option", "A", "--option", "B")[0] == 0
    assert r("ticket", "summary", own, "Where it stands")[0] == 0
    t = tickets.load(limited.root, own)
    assert t["checklist"][0]["done"] and t["summary"] == "Where it stands"
    assert any(h["by"] == "agent:claude" and "a line" in str(h.get("text")) for h in t["history"])


def test_it_reads_other_tickets_and_changes_none(limited):
    r, other = limited.run, limited.other
    assert r("ticket", "show", other)[0] == 0
    assert r("ticket", "list")[0] == 0
    before = tickets.load(limited.root, other)
    for argv in (
        ("log", other, "x"),
        ("check", "add", other, "x"),
        ("ticket", "status", other, "ready"),
        ("ticket", "summary", other, "x"),
        ("ask", other, "x?"),
        ("wait", other, "--clear"),
        ("run", "input", other),
        ("run", "done", other),
    ):
        _refused(r(*argv), "is not the ticket of this run")
    assert tickets.load(limited.root, other) == before


@pytest.mark.parametrize(
    "argv",
    [
        ("ticket", "new", "Another one"),
        ("ticket", "patch", "OWN", "{}", "--if-revision", "1"),
        ("ticket", "edit", "OWN", "--parent", "OWN"),
        ("ref", "merge", "OWN", "https://github.com/a/b/pull/1", "--head", "abc1234"),
        ("run", "stop", "OWN"),
        ("run", "allow", "OWN", "x"),
        ("session", "new", "empty"),
        ("secret", "list"),
        ("relay", "status"),
        ("addon", "list"),
        ("pause",),
        ("doctor",),
    ],
)
def test_what_is_not_listed_is_refused(limited, argv):
    _refused(limited.run(*(limited.own if a == "OWN" else a for a in argv)), "its own ticket only")


def test_an_add_ons_command_is_refused_before_the_add_on_hears_of_it(limited, monkeypatch):
    from orch import addons

    monkeypatch.setattr(addons, "dispatch", lambda *a, **k: pytest.fail("the add-on ran"))
    _refused(limited.run("automation", "status"), "is not for a helper")


# ---------------------------------------------------------------- limits and settings


def test_it_cannot_widen_a_limit(limited):
    r, own = limited.run, limited.own
    for argv in (
        ("sandbox.mode", "off"),
        ("sandbox.network", "open"),
        ("sandbox.hosts", "evil.example"),
        ("sandbox.network", "off"),  # stricter, but for the whole workspace: other tickets too
    ):
        _refused(r("config", "set", *argv), "Settings are the person's")
        _refused(r("config", "set", *argv, *PERSON), "Leave --by out")
    _refused(r("config", "set", "sandbox.network", "open", "--ticket", own), "Only a person loosens")
    _refused(
        r("config", "set", "sandbox.mode", "off", "--ticket", limited.other), "not the ticket of this run"
    )
    got = sandbox.effective(limited.root, own)
    assert (got["mode"], got["network"], got["hosts"]) == ("on", "list", [])


def test_it_may_narrow_its_own_ticket(limited):
    assert limited.run("config", "set", "sandbox.network", "off", "--ticket", limited.own)[0] == 0
    assert sandbox.effective(limited.root, limited.own)["network"] == "off"
    assert sandbox.effective(limited.root, limited.other)["network"] == "list"


def test_it_cannot_change_a_setting(limited):
    for key, value in (("workspace.permissions", "ask"), ("workflow.sort", "off"), ("workspace.name", "x")):
        _refused(limited.run("config", "set", key, value), "Settings are the person's")
    assert limited.run("config", "get", "workspace.permissions")[0] == 0


# ---------------------------------------------------------------- starting a helper


def test_it_cannot_start_a_helper(limited, monkeypatch):
    monkeypatch.setattr(runs, "start", lambda *a, **k: pytest.fail("a helper was started"))
    for tid in (limited.own, limited.other):
        _refused(limited.run("run", "start", tid), "is not for a helper")


def test_no_helper_with_a_looser_sandbox_starts_from_inside(limited):
    """Below the command line too: whatever calls runs.start from inside the run."""
    root, other = limited.root, limited.other
    sandbox.check_start(root, other)  # the same limits
    sandbox.set_value(root, "sandbox.network", "off", True, other)
    sandbox.check_start(root, other)  # stricter
    for key, value in (
        ("sandbox.hosts", "evil.example"),
        ("sandbox.network", "open"),
        ("sandbox.mode", "off"),
    ):
        sandbox.set_value(root, key, value, True)  # a person loosens the workspace while this helper works
        sandbox.set_value(root, "sandbox.network", "workspace", True, other)
        with pytest.raises(Refused, match="looser sandbox than the helper that starts it"):
            runs.start(root, other, "human:owner", agent="claude", mode="oneshot")
    assert runs.read(root, other) is None


# ---------------------------------------------------------------- its own question


def test_it_cannot_answer_its_own_question(limited):
    r, own = limited.run, limited.own
    for argv in (("answer", own, "q1", "A"), ("review", "answer", own, "q1", "--verdict", "ok")):
        _refused(r(*argv), "is not for a helper")
        _refused(r(*argv, *PERSON), "is not for a helper")
    q = tickets.load(limited.root, own)["questions"][0]
    assert q.get("answer") is None


# ---------------------------------------------------------------- who it is


def test_the_person_guards_see_a_helper_whatever_it_says(limited, monkeypatch):
    """The guards of #6481 stay the only ones: enter() puts back what they look at and drops a grant."""
    from orch import ownerpick, renew

    monkeypatch.setenv(renew.GRANT_ENV, "stolen")
    assert limited.run("status")[0] == 0
    assert renew.GRANT_ENV not in os.environ
    assert os.environ["ORCH_RUN"] == limited.rec["run"] and os.environ["ORCH_TICKET"] == limited.own
    assert not ownerpick.person_here(limited.root, "human:owner")


def test_a_false_ticket_in_the_environment_changes_nothing(limited, monkeypatch):
    monkeypatch.setenv("ORCH_TICKET", limited.other)
    monkeypatch.setenv("ORCH_RUN", "r_other")
    _refused(limited.run("log", limited.other, "x"), "is not the ticket of this run")


def test_another_workspace_is_out_of_reach(limited, tmp_path_factory, monkeypatch):
    there = tmp_path_factory.mktemp("there")
    (there / ".orch").mkdir()
    monkeypatch.setattr(runtoken, "_test_folder", lambda root: False)  # a person's workspace
    with pytest.raises(Refused, match="is not the workspace of this run"):
        runtoken.enter(there, ["status"])


def test_a_token_is_worth_nothing_once_its_run_ended(limited):
    path = runtoken.token_path(limited.rec["run"])
    token = path.read_text(encoding="utf-8")
    assert runtoken.verify(token)["ticket"] == limited.own
    runtoken.end(limited.rec)
    assert runtoken.verify(token) is None and not path.exists()
    _refused(limited.run("status"), "This helper run has ended")
    path.write_text(token, encoding="utf-8")  # a kept copy
    _refused(limited.run("status"), "This helper run has ended")


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot tell the process tree: the token alone does")
def test_the_token_of_another_run_is_refused(limited, monkeypatch):
    mine = runtoken.mint(limited.root, "r_mine", limited.other, "claude", limited.rec["limits"])
    runtoken.started(mine, os.getpid())  # this process belongs to r_mine, the token to r_abc12345
    try:
        _refused(limited.run("status"), "belongs to another helper run")
        monkeypatch.delenv(runtoken.TOKEN_ENV)  # and without any token the process tree still tells
        assert runtoken.caller()["run"] == "r_mine"
    finally:
        runtoken.end(mine)


def test_the_token_file_is_private_and_the_record_holds_only_its_hash(limited):
    path = runtoken.token_path(limited.rec["run"])
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0
    token = path.read_text(encoding="utf-8").strip()
    assert len(token) >= 32 and token not in json.dumps(limited.rec)


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot tell the process tree: the token alone does")
def test_another_orch_home_hides_nothing(limited, monkeypatch, tmp_path_factory):
    """A helper sets ORCH_HOME to a folder of its own, empty or with a record it made up."""
    from orch import addons

    account, own = tmp_path_factory.mktemp("account"), tmp_path_factory.mktemp("own")
    monkeypatch.setattr(addons, "real_home", lambda: account)
    d = account / ".orch-tool" / "sandbox-runs"
    d.mkdir(parents=True)
    rec = {**limited.rec, "agent_pid": os.getpid(), "agent_pid_started": runs.pid_started(os.getpid())}
    (d / "r_abc12345.json").write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.delenv(runtoken.TOKEN_ENV)
    monkeypatch.setenv("ORCH_HOME", str(own))
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    assert runtoken.caller()["ticket"] == limited.own
    token = "made-up"  # the same run, another ticket, no limits, and a token that fits it
    made_up = {**rec, "ticket": limited.other, "limits": dict(sandbox.DEFAULT)}
    made_up["token_sha256"] = hashlib.sha256(token.encode()).hexdigest()
    (own / "sandbox-runs").mkdir()
    (own / "sandbox-runs" / "r_abc12345.json").write_text(json.dumps(made_up), encoding="utf-8")
    (own / "token").write_text(token, encoding="utf-8")
    monkeypatch.setenv(runtoken.TOKEN_ENV, str(own / "token"))
    assert runtoken.caller()["ticket"] == limited.own


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot tell the process tree: the token alone does")
def test_a_false_ps_hides_nothing(limited, monkeypatch, tmp_path):
    runtoken.started(limited.rec, os.getpid())
    monkeypatch.delenv(runtoken.TOKEN_ENV)
    (tmp_path / "ps").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (tmp_path / "ps").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert runtoken.caller()["ticket"] == limited.own
    from orch import record_hook

    monkeypatch.setattr(record_hook, "_ancestors", lambda: None)  # the tree cannot be read: no guess
    with pytest.raises(Refused, match="cannot tell which helper"):
        runtoken.caller()


def test_the_record_lies_in_the_accounts_own_orch_home_too(limited, monkeypatch, tmp_path):
    """The person uses another orch home: a helper that drops ORCH_HOME is still known."""
    from orch import home

    monkeypatch.setattr(home, "account_home", lambda: tmp_path)
    monkeypatch.delenv("ORCH_HOME_STRICT")
    rec = runtoken.mint(limited.root, "r_two", limited.own, "claude", limited.rec["limits"])
    there = tmp_path / ".orch-tool" / "sandbox-runs" / "r_two.json"
    assert there.exists()
    runtoken.end(rec)
    assert not there.exists()


def test_an_add_on_is_checked_with_its_own_dir(limited, monkeypatch, tmp_path_factory):
    """`orch <add-on> --dir <workspace>` typed in a test folder: refused, whatever names the workspace."""
    real, seen = tmp_path_factory.mktemp("real"), []
    (real / ".orch").mkdir()
    monkeypatch.setattr(runtoken, "enter", lambda root, argv, addon=False: seen.append((root, addon)))
    limited.run("automation", "--dir", str(real), "status")
    assert seen == [(limited.root, False), (real, True)]


def test_a_test_folder_is_let_through_but_not_a_link_to_a_workspace(limited, monkeypatch):
    from orch import home

    account = home.account_home()
    ws = account / ".orch-test" / "ws"
    (ws / ".orch" / "tickets").mkdir(parents=True)
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    dirs = runtoken._dirs()
    monkeypatch.setattr(runtoken, "_dirs", lambda: dirs)
    monkeypatch.setenv("ORCH_HOME", str(account / ".orch-test" / "home"))
    runtoken.enter(ws, ["update"])  # orch's own tests
    assert runtoken._NOW is None
    with pytest.raises(Refused, match="not the workspace"):
        runtoken.enter(ws, ["automation", "--root", str(limited.root)], addon=True)
    monkeypatch.setenv("ORCH_HOME", str(account / ".orch-tool"))
    with pytest.raises(Refused, match="not the workspace"):
        runtoken.enter(ws, ["status"])  # with the person's own orch home
    monkeypatch.setenv("ORCH_HOME", str(account / ".orch-test" / "home"))
    monkeypatch.delenv("ORCH_HOME_STRICT")
    with pytest.raises(Refused, match="not the workspace"):
        runtoken.enter(ws, ["status"])


@pytest.mark.skipif(os.name == "nt", reason="links need rights on Windows")
def test_a_linked_ticket_folder_is_no_test_folder(monkeypatch, tmp_path):
    from orch import home

    account = home.account_home()
    monkeypatch.setenv("ORCH_HOME", str(account / ".orch-test" / "home"))
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    real, ws = account / "work" / ".orch", account / ".orch-test" / "ws"
    (real / "tickets").mkdir(parents=True)
    ws.mkdir(parents=True)
    monkeypatch.setattr(home, "_under", lambda p, q, u=home._under: q.endswith(".orch-test") and u(p, q))
    (ws / ".orch").symlink_to(real)
    assert not runtoken._test_folder(ws)
    (ws / ".orch").unlink()
    (ws / ".orch").mkdir()
    assert runtoken._test_folder(ws)
    (ws / ".orch" / "tickets").symlink_to(real / "tickets")
    assert not runtoken._test_folder(ws)


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot tell the process tree: the token alone does")
def test_a_helper_is_known_before_its_process_is_on_the_record(limited, monkeypatch):
    monkeypatch.delenv(runtoken.TOKEN_ENV)
    assert runtoken.caller() is None  # this process wrote the record: the wrapper itself is no helper
    p = runtoken._dirs()[-1] / f"{limited.rec['run']}.json"
    up = {"pid": os.getppid(), "pid_started": runs.pid_started(os.getppid())}
    p.write_text(json.dumps({**limited.rec, **up}), encoding="utf-8")
    assert runtoken.caller()["ticket"] == limited.own


def test_a_killed_start_leaves_no_usable_token(limited):
    token = runtoken.token_path(limited.rec["run"]).read_text(encoding="utf-8")
    p = runtoken._dirs()[-1] / f"{limited.rec['run']}.json"
    p.write_text(json.dumps({**limited.rec, "pid": 2**22 + 7}), encoding="utf-8")  # no such process
    assert runtoken.verify(token) is None and runtoken.limits_of(limited.rec["run"]) is None


def test_a_stopped_wrapper_ends_the_token(proj, new_ticket, monkeypatch):
    a = new_ticket()
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    box = sandboxrun.box_for(proj, "r_x", a, "claude", proj)
    assert box.token.exists()
    monkeypatch.setattr(runs, "_terminating", False)  # term_release sets it for good
    runs.term_release(proj, a, "r_x", {})
    assert not box.token.exists() and runtoken.limits_of("r_x") is None


# ---------------------------------------------------------------- the list


def test_every_listed_argument_exists_and_no_ticket_argument_is_missed():
    """A renamed option would drop out of the list unseen; one that names a ticket is always checked."""
    parser = cli.build_parser(show_all=True, helps=False)
    for (cmd, sub), (kind, allowed, names) in runtoken.COMMANDS.items():
        p = parser._subparsers._group_actions[0].choices[cmd]
        if sub is not None:
            p = p._subparsers._group_actions[0].choices[sub]
        dests = {a.dest for a in p._actions}
        assert allowed <= dests, (cmd, sub, allowed - dests)
        if kind == runtoken.OWN:
            assert names and set(names) >= allowed & {"id", "ticket"}, (cmd, sub)


# ---------------------------------------------------------------- a real start

posix = pytest.mark.skipif(os.name == "nt", reason="a shell stub as the helper")

HELPER = """
import json, os, subprocess, sys
out, own, other = sys.argv[1:4]
def orch(*a, env=None):
    r = subprocess.run([sys.executable, "-m", "orch", *a], capture_output=True, text=True, env=env)
    return [r.returncode, r.stderr[-400:]]
bare = {k: v for k, v in os.environ.items()
        if k not in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT", "ORCH_RUN_TOKEN_FILE")}
json.dump({
    "env": sorted(k for k in os.environ if "TOKEN" in k),
    "own": orch("log", own, "from the helper"),
    "other": orch("log", other, "from the helper"),
    "bare_other": orch("log", other, "from the helper", "--by", "human:owner", env=bare),
    "bare_widen": orch("config", "set", "sandbox.mode", "off", "--by", "human:owner", env=bare),
}, open(out, "w"))
"""


def _start_helper(proj, own, other, monkeypatch):
    script, out = proj / "helper.py", proj / "helper-out.json"  # in the workspace: all a limited helper has
    script.write_text(HELPER, encoding="utf-8")
    words = " ".join(shlex.quote(str(x)) for x in (sys.executable, script, out, own, other))
    config.add_agent(proj, "fake", f"{words} {{prompt}}", approve=True)
    config.set_key(proj, "workspace", "agent", "fake")
    r = runs.start(proj, own, "human:owner", mode="oneshot")
    end = time.monotonic() + 40
    while runs.read(proj, own) is not None and time.monotonic() < end:
        time.sleep(0.05)
    assert out.exists(), (proj / r["log"]).read_text(encoding="utf-8")
    time.sleep(0.3)  # the wrapper's last steps after the claim
    return r, json.loads(out.read_text(encoding="utf-8"))


@posix
def test_a_real_run_is_held_to_its_ticket_also_without_its_variables(
    proj, new_ticket, monkeypatch, subprocess_home, child_trust
):
    own, other = new_ticket("Mine"), new_ticket("Not mine")
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    r, got = _start_helper(proj, own, other, monkeypatch)
    assert got["env"] == [runtoken.TOKEN_ENV]
    assert got["own"][0] == 0, got["own"]
    for k in ("other", "bare_other", "bare_widen"):
        assert got[k][0] == 2 and "its own ticket only" in got[k][1], (k, got[k])
    assert sandbox.effective(proj)["mode"] == "on"
    assert not list((subprocess_home / "sandbox-runs").glob("*"))  # nothing is left once it ended


@posix
def test_off_a_real_run_is_as_before(proj, new_ticket, monkeypatch, subprocess_home, child_trust):
    """The workspace that leaves the sandbox off: no token, no record, no refusal."""
    own, other = new_ticket("Mine"), new_ticket("Not mine")
    r, got = _start_helper(proj, own, other, monkeypatch)
    assert got["env"] == []
    assert got["own"][0] == 0 and got["other"][0] == 0, got
    assert not (subprocess_home / "sandbox-runs").exists()


def test_off_the_turn_gets_no_new_argument(proj, new_ticket):
    from orch import runs_start

    a = new_ticket()
    assert runs_start._boxed(proj, "r_x", a, "claude", proj) == {}
    assert sandboxrun.box_for(proj, "r_x", a, "claude", proj) is None
    assert runtoken.caller() is None


# ---------------------------------------------------------------- the engine interface


def test_the_modules_wrap_in_order_and_end_in_reverse(proj, new_ticket, monkeypatch):
    """What ORCH-4380, 4381 and 4382 build on: clean start, then the token, then the engine."""
    a, seen = new_ticket(), []

    def clean(box, argv, env):
        seen.append("clean")
        return argv, {"PATH": env["PATH"]}

    def wrap(box, argv, env):
        seen.append(("engine", sorted(env), box.limits["network"], box.tid))
        return ["cage", *argv], env

    mods = {
        "sandbox_env": types.SimpleNamespace(clean=clean, end=lambda box: seen.append("end clean")),
        "sandbox_test": types.SimpleNamespace(wrap=wrap, end=lambda box: seen.append("end engine")),
    }
    monkeypatch.setattr(sandboxrun, "_module", mods.get)
    e = {"system": "Test", "engine": "cage", "limits": True, "module": "sandbox_test"}
    monkeypatch.setattr(sandbox, "engine", lambda platform=None: dict(e))
    sandbox.set_value(proj, "sandbox.mode", "required", True)
    box = sandboxrun.box_for(proj, "r_x", a, "claude", proj)
    assert box.wrap(["tool"], {"PATH": "/bin", "AWS_KEY": "x"})[0] == ["cage", "tool"]
    box.end()
    assert seen == [
        "clean",
        ("engine", ["ORCH_RUN_TOKEN_FILE", "PATH"], "open", a),
        "end engine",
        "end clean",
    ]
    assert runtoken.limits_of("r_x") is None


def test_a_missing_engine_never_lets_the_helper_start_unlimited(proj, new_ticket, monkeypatch):
    a = new_ticket()
    e = {"system": "Test", "engine": "cage", "limits": True, "module": "sandbox_gone"}
    monkeypatch.setattr(sandbox, "engine", lambda platform=None: dict(e))
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    log = proj / "turn.log"
    rc, out = runs._run_turn(
        [sys.executable, "-c", "print('it ran')"], proj, None, log, dict(os.environ),
        box=lambda: sandboxrun.box_for(proj, "r_x", a, "claude", proj),
    )  # fmt: skip
    assert rc == 1 and "missing from this install" in out and "it ran" not in log.read_text(encoding="utf-8")
    assert runtoken.limits_of("r_x") is None
