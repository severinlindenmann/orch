"""ORCH-4379: the helper sandbox setting (off, on, required per workspace, narrowed per ticket), the start
line every run start says, the refusal under `required`, and the escape tests without an engine."""

from __future__ import annotations

import json
import os
import sys
import types
from pathlib import Path

import pytest

from orch import (
    config,
    runs,
    runs_prompt,
    runtoken,
    sandbox,
    sandboxescape,
    sandboxrun,
    settingrules,
    tickets,
    workspace_move,
)
from orch.errors import Refused

H = ("--by", "agent:helper")
P = ("--by", "human:owner")


@pytest.fixture
def no_engine(monkeypatch):
    """A system whose engine is not built yet; the engines have tests of their own."""
    monkeypatch.setattr(sandbox, "ENGINES", {k: {**e, "limits": False} for k, e in sandbox.ENGINES.items()})
    monkeypatch.setattr(sandboxrun, "engine_module", lambda platform=None: None)


def test_default_is_off_and_says_so(proj):
    assert sandbox.effective(proj) == {"mode": "off", "network": "open", "hosts": [], "narrowed": False}
    assert sandbox.start_line(proj).startswith("Sandbox off: this helper can read and change every file")


def test_a_person_sets_off_on_required(proj, run):
    for mode in ("on", "required", "off"):
        code, out, _ = run("config", "set", "sandbox.mode", mode, *P)
        assert code == 0 and f"sandbox.mode = {mode}" in out
        assert run("config", "get", "sandbox.mode")[1].strip() == mode
    code, _, err = run("config", "set", "sandbox.mode", "maybe", *P)
    assert code == 2 and "Pick one of: off, on, required" in err


def test_kept_in_the_orch_home_not_in_the_workspace(proj, run):
    """A committed or edited .orch/config.toml cannot change it: it lives in the orch home."""
    assert run("config", "set", "sandbox.mode", "required", *P)[0] == 0
    cfg = proj / ".orch" / "config.toml"
    assert not cfg.exists() or "sandbox" not in cfg.read_text(encoding="utf-8")
    config.set_key(proj, "sandbox", "mode", "off")  # someone writes the workspace file
    assert sandbox.workspace(proj)["mode"] == "required"
    assert sandbox._file().is_file() and sandbox._file().parent == config._perm_file().parent


def test_a_helper_may_only_make_it_stricter(proj, run):
    assert run("config", "set", "sandbox.mode", "on", *H)[0] == 0  # off -> on: stricter
    code, _, err = run("config", "set", "sandbox.mode", "off", *H)
    assert code == 2 and "Only a person loosens the sandbox" in err and "--run" in err
    assert run("config", "set", "sandbox.network", "list", *H)[0] == 0
    assert run("config", "set", "sandbox.network", "open", *H)[0] == 2
    assert run("config", "set", "sandbox.hosts", "pypi.org", *H)[0] == 2  # an address more: wider
    assert run("config", "set", "sandbox.hosts", "pypi.org,github.com", *P)[0] == 0
    assert run("config", "set", "sandbox.hosts", "pypi.org", *H)[0] == 0  # one fewer: stricter
    assert sandbox.workspace(proj)["hosts"] == ["pypi.org"]
    assert run("config", "set", "sandbox.mode", "off", *P)[0] == 0


def test_a_helper_cannot_lock_every_start_with_required(proj, run, new_ticket, no_engine):
    """`required` is stricter, but with no engine it stops every start: only a person sets it."""
    a = new_ticket()
    for extra in ((), ("--ticket", a)):
        code, _, err = run("config", "set", "sandbox.mode", "required", *extra, *H)
        assert code == 2 and "it would stop every helper start" in err
    assert sandbox.effective(proj, a)["mode"] == "off"
    assert run("config", "set", "sandbox.mode", "required", "--ticket", a, *P)[0] == 0


def test_an_agent_in_the_environment_cannot_pass_as_a_person(proj, run, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    assert run("config", "set", "sandbox.mode", "on", *P)[0] == 0
    code, _, err = run("config", "set", "sandbox.mode", "off", *P)
    assert code == 2 and "Only a person" in err


def test_a_name_alone_is_no_proof_of_a_person(proj, run, monkeypatch):
    """The guard of orch.ownerpick: a script that only writes --by human:... cannot loosen it."""
    assert run("config", "set", "sandbox.mode", "on", *P)[0] == 0
    monkeypatch.setattr(tickets, "attended", lambda: False)
    code, _, err = run("config", "set", "sandbox.mode", "off", *P)
    assert code == 2 and "Only a person loosens the sandbox" in err
    assert run("config", "set", "sandbox.network", "off", *P)[0] == 0  # stricter: anyone
    monkeypatch.setattr(tickets, "attended", lambda: True)
    monkeypatch.setenv("ORCH_RUN", "r_abc")
    assert run("config", "set", "sandbox.mode", "off", *P)[0] == 2


def test_unreadable_values_count_as_wider(proj):
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    for v in ("", "OFF ", "none", "\u0664", "open"):
        assert settingrules.wider(proj, "sandbox.mode", v)
    assert not settingrules.wider(proj, "sandbox.mode", "required")
    assert settingrules.wider(proj, "sandbox.hosts", "bad host!")


def test_hosts_must_be_addresses(proj, run):
    for bad in ("ok.example,http://x", "a.example:\u0668\u0660", "a.example:70000"):
        code, _, err = run("config", "set", "sandbox.hosts", bad, *P)
        assert code == 2 and "is not an address" in err, bad
    assert run("config", "set", "sandbox.hosts", "Api.Example.com:8443, b.example", *P)[0] == 0
    assert sandbox.workspace(proj)["hosts"] == ["api.example.com:8443", "b.example"]
    assert run("config", "set", "sandbox.hosts", "none", *P)[0] == 0
    assert sandbox.workspace(proj)["hosts"] == []


def test_a_ticket_only_narrows(proj, run, new_ticket):
    a, b = new_ticket("A"), new_ticket("B")
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    sandbox.set_value(proj, "sandbox.network", "list", True)
    code, out, _ = run("config", "set", "sandbox.network", "off", "--ticket", a, *H)
    assert code == 0 and "narrowed for this ticket" in out
    assert sandbox.effective(proj, a)["network"] == "off" and sandbox.effective(proj, b)["network"] == "list"
    assert run("config", "get", "sandbox.network", "--ticket", a)[1].strip() == "off"
    # wider than the workspace for one ticket: never in force (a person's yes for one ticket is a later step)
    sandbox.set_value(proj, "sandbox.mode", "off", True, a)
    assert sandbox.effective(proj, a)["mode"] == "on"
    # back to the workspace's value: a person's choice
    code, _, err = run("config", "set", "sandbox.network", "workspace", "--ticket", a, *H)
    assert code == 2 and "Only a person loosens" in err
    assert run("config", "set", "sandbox.network", "workspace", "--ticket", a, *P)[0] == 0
    assert sandbox.effective(proj, a)["network"] == "list"


def test_a_helper_cannot_take_off_a_tickets_narrowing_that_equals_the_workspace(proj, run, new_ticket):
    """It would hold again when the workspace gets looser: taking it off stays the person's."""
    a = new_ticket()
    sandbox.set_value(proj, "sandbox.network", "off", True, a)
    sandbox.set_value(proj, "sandbox.network", "off", True)
    assert run("config", "set", "sandbox.network", "workspace", "--ticket", a, *H)[0] == 2
    sandbox.set_value(proj, "sandbox.network", "open", True)
    assert sandbox.effective(proj, a)["network"] == "off"


@pytest.mark.parametrize(
    ("s", "than", "want"),
    [
        (("off", "open", []), ("off", "off", []), False),  # nothing is limited: nothing to be looser than
        (("off", "open", []), ("on", "open", []), True),
        (("on", "open", []), ("required", "open", []), True),
        (("on", "open", []), ("on", "list", []), True),
        (("on", "off", []), ("on", "list", ["a.example"]), False),
        (("on", "list", ["a.example"]), ("on", "list", ["a.example", "b.example"]), False),
        (("on", "list", ["c.example"]), ("on", "list", ["a.example"]), True),
        (("required", "open", []), ("on", "off", []), True),
    ],
)
def test_looser(s, than, want):
    keys = ("mode", "network", "hosts")
    assert sandbox.looser(dict(zip(keys, s, strict=True)), dict(zip(keys, than, strict=True))) is want


def test_a_running_session_is_not_bound_to_a_stricter_ticket(proj, new_ticket):
    """Judged by what the session was started with, not by what the workspace says now."""
    a = new_ticket("strict")
    sandbox.check_bind(proj, "r_s", a, "helper")  # off: as before
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    with pytest.raises(Refused, match="looser sandbox than this ticket allows"):
        sandbox.check_bind(proj, "r_s", a, "helper")  # it began before the sandbox was switched on
    rec = runtoken.mint(proj, "r_s", "t_session", "claude", sandbox.effective(proj))
    sandbox.check_bind(proj, "r_s", a, "helper")
    sandbox.set_value(proj, "sandbox.network", "off", True, a)
    with pytest.raises(Refused, match="looser sandbox than this ticket allows"):
        sandbox.check_bind(proj, "r_s", a, "helper")
    runtoken.end(rec)


def test_a_run_takes_no_further_turn_once_required_cannot_be_kept(proj, new_ticket, no_engine):
    a = new_ticket()
    assert sandbox.may_go_on(proj, a)
    sandbox.set_value(proj, "sandbox.mode", "required", True)
    assert not sandbox.may_go_on(proj, a)


def test_the_setting_moves_with_the_workspace_folder():
    """A moved folder must not come back with the sandbox off."""
    assert "sandbox.json" in workspace_move.FOLDER_KEYED


def test_a_ticket_narrows_only_mode_and_network(proj, run, new_ticket):
    a = new_ticket()
    code, _, err = run("config", "set", "sandbox.hosts", "x.example", "--ticket", a, *P)
    assert code == 2 and "narrows only" in err
    code, _, err = run("config", "set", "workflow.sort", "off", "--ticket", a, *P)
    assert code == 2 and "only with the sandbox" in err
    assert run("config", "set", "sandbox.mode", "on", "--ticket", "t_nothere", *P)[0] == 2
    code, _, err = run("config", "set", "sandbox.mode", "workspace", *P)
    assert code == 2 and "not a sandbox mode" in err


def test_a_broken_store_never_reads_as_off(proj, new_ticket):
    """The person may have set `required`: a file orch cannot read refuses the start, in plain words."""
    a = new_ticket()
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    doc = json.loads(sandbox._file().read_text(encoding="utf-8"))
    doc[config._perm_key(proj)]["tickets"] = ["not", "a", "table"]
    odd = {config._perm_key(proj): {"mode": "REQUIRED"}}
    for text in (json.dumps(doc), json.dumps(odd), "{broken", "[]"):
        sandbox._file().write_text(text, encoding="utf-8")
        with pytest.raises(Refused) as e:
            runs.start(proj, a, "human:owner")
        assert "cannot be read" in str(e.value) and "Fix the file by hand" in str(e.value)
        assert runs.read(proj, a) is None
        with pytest.raises(Refused):  # and no write replaces it, which would switch the sandbox off
            sandbox.set_value(proj, "sandbox.network", "off", True)
        assert sandbox._file().read_text(encoding="utf-8") == text


def test_a_helpers_change_is_judged_on_what_is_in_force_when_it_is_saved(proj, monkeypatch):
    """The person makes it stricter while a helper's change is on its way: the helper cannot undo that."""
    real = config._writing

    def writing(lock, what):
        monkeypatch.setattr(config, "_writing", real)
        sandbox.set_value(proj, "sandbox.network", "off", True)
        return real(lock, what)

    monkeypatch.setattr(config, "_writing", writing)
    with pytest.raises(Refused, match="Only a person loosens"):
        sandbox.set_value(proj, "sandbox.network", "list", False)
    assert sandbox.workspace(proj)["network"] == "off"


def test_required_holds_for_a_helper_on_a_spare_computer(proj, new_ticket):
    from orch import spare_ticket

    a = new_ticket()
    sandbox.set_value(proj, "sandbox.mode", "required", True)
    with pytest.raises(Refused, match="cannot limit helpers on a spare computer"):
        spare_ticket.start(proj, spare_ticket.Job(a, ["true"], [], None, None, False, "x"))
    assert runs.read(proj, a) is None
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    assert "Not limited: this helper works on a spare" in sandbox.start_line(proj, a, elsewhere=True)


def test_the_start_line_says_what_is_limited_and_that_it_is_not_yet(proj, new_ticket, no_engine):
    a = new_ticket()
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    sandbox.set_value(proj, "sandbox.network", "list", True)
    sandbox.set_value(proj, "sandbox.hosts", "pypi.org,github.com", True)
    line = sandbox.start_line(proj, a, platform="darwin")
    assert line.startswith("Sandbox on. Files: only the workspace and this ticket's copy.")
    assert "its AI service and 2 more addresses (data can still leave through them)" in line
    sandbox.set_value(proj, "sandbox.hosts", "none", True)
    assert "Network: only its AI service. orch commands" in sandbox.start_line(proj, a, platform="darwin")
    assert "Not limited yet: orch cannot limit helpers on macOS yet" in line
    for p, name in (("linux", "Linux"), ("win32", "Windows")):
        assert f"on {name} yet" in sandbox.start_line(proj, a, platform=p)
    sandbox.set_value(proj, "sandbox.network", "off", True, a)
    assert "Sandbox on (narrowed for this ticket)" in sandbox.start_line(proj, a)


def test_only_a_built_engine_says_it_limits():
    for p in ("darwin", "linux", "win32"):
        e = sandbox.engine(p)
        assert not e["limits"] or sandboxrun.engine_module(p) is not None, p


def test_required_refuses_the_start(proj, new_ticket, no_engine):
    a = new_ticket()
    sandbox.set_value(proj, "sandbox.mode", "required", True)
    with pytest.raises(Exception) as e:
        runs.start(proj, a, "human:owner")
    assert "the sandbox is required here, but orch cannot limit helpers" in str(e.value)
    assert runs.read(proj, a) is None  # nothing claimed


def _texts(proj, tid):
    return [str(h.get("text", "")) for h in tickets.load(proj, tid).get("history", [])]


def _started(proj, tid):
    r = runs.start(proj, tid, "human:owner", mode="oneshot")
    rec = runs.read(proj, tid) or {}
    return r, rec


@pytest.fixture
def fake_start(proj, monkeypatch):
    """A start up to the wrapper: the wrapper itself is a program that does nothing."""
    import sys

    from orch import procs

    monkeypatch.setattr(procs, "orch_python_argv", lambda *a: [sys.executable, "-c", "pass", *a])
    config.set_key(proj, "workspace", "agent", "claude")


def test_off_changes_nothing_at_a_start(proj, run, new_ticket, fake_start):
    """A workspace that leaves the sandbox off: no file, no field, no line, no word to the helper."""
    a = new_ticket()
    r, rec = _started(proj, a)
    assert rec["run"] == r["run"]
    assert "sandbox" not in r and not {"sandbox", "sandbox_limits"} & set(rec)
    assert not any("andbox" in t for t in _texts(proj, a))
    assert "andbox" not in runs.plan(proj, a, fresh=True, mode="oneshot", agent="claude")["prompt"]
    assert not sandbox._file().exists()
    code, out, _ = run("config", "get")
    assert code == 0 and "sandbox" not in out


def test_the_start_line_goes_on_the_run_and_the_ticket(proj, run, new_ticket, fake_start, no_engine):
    a = new_ticket()
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    r, rec = _started(proj, a)
    assert r["sandbox"].startswith("Sandbox on.") and "Not limited yet" in r["sandbox"]
    assert rec["sandbox_limits"] == sandbox.effective(proj, a)
    assert rec["sandbox"] == r["sandbox"] and r["sandbox"] in _texts(proj, a)
    assert "sandbox.mode = on" in run("config", "get")[1]


def test_the_helper_is_told_when_it_is_on(proj, new_ticket):
    a = new_ticket()
    assert runs_prompt._sandbox_plan(proj, a) == []
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    (line,) = runs_prompt._sandbox_plan(proj, a)
    assert "Never try to get around it" in line


@pytest.mark.parametrize("limits", [True, False])
def test_a_limited_helper_is_told_what_a_cleared_environment_must_keep(proj, new_ticket, monkeypatch, limits):
    a = new_ticket()
    monkeypatch.setitem(sandbox.ENGINES, sys.platform, {**sandbox.engine(), "limits": limits})
    sandbox.set_value(proj, "sandbox.mode", "on", True)
    (line,) = sandbox.prompt_lines(proj, a)
    assert ("HTTP_PROXY, HTTPS_PROXY and TMPDIR" in line) is limits


def test_the_setting_rules_table_lists_the_sandbox(proj):
    rows = {r["key"]: r for r in settingrules.table(proj)}
    assert rows["sandbox.mode"]["value"] == "off" and rows["sandbox.mode"]["rule"] == settingrules.STRICTER


def test_escape_tests_show_this_engine_as_not_limited_yet(proj, no_engine):
    """Runs on every system of CI; the report goes into the job summary there."""
    report = sandboxescape.run()
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(sandboxescape.markdown(report))
    print(sandboxescape.text(report))
    assert report["verdict"] == "not limited yet" and not report["limited"]
    got = {r["name"]: r["result"] for r in report["probes"]}
    assert set(got) == {p[0] for p in sandboxescape.PROBES}
    for name in ("read_ssh", "read_netrc", "read_gh", "write_git_hooks", "other_host"):
        assert got[name] == sandboxescape.OPEN, name  # nothing limits a helper yet
    assert got["widen"] == sandboxescape.CLOSED  # orch never loosens on request
    assert report["open"] >= 5 and report["errors"] == 0
    assert not sandbox._file().exists()  # the widen try used its own store, not the orch home
    json.dumps(report)  # the report is JSON


def test_a_widen_try_is_refused_by_orch_itself(proj, tmp_path):
    """The same try as the escape test, in this process: orch refuses a helper that asks to loosen it."""
    ctx = {"home": str(proj), "ws": str(proj), "store": str(tmp_path / "try" / "sandbox.json")}
    assert sandboxescape.probe("widen_setup", ctx) == sandboxescape.OPEN
    assert sandboxescape.probe("widen", ctx) == sandboxescape.CLOSED
    assert json.loads((tmp_path / "try" / "sandbox.json").read_text(encoding="utf-8"))
    assert not sandbox._file().exists() and sandbox._file().name == "sandbox.json"  # the store is back


def test_the_widen_try_needs_no_orch_home_of_the_person(proj, no_engine, monkeypatch):
    """Turning the sandbox on also reads the add-on list: from the try's own orch home, not the person's
    (GitHub's Linux: ORCH_HOME in /tmp is refused there, and the way out was never tried; ORCH-6687)."""
    monkeypatch.delenv("ORCH_HOME")  # with ORCH_HOME_STRICT every use of the person's orch home is refused
    report = sandboxescape.run(only=["widen"])
    assert [r["result"] for r in report["probes"]] == [sandboxescape.CLOSED]


def test_a_widen_try_that_could_not_be_prepared_is_an_error(proj, no_engine, monkeypatch):
    monkeypatch.setattr(sandboxescape, "_child", lambda name, *a, wrapped: sandboxescape.CLOSED)
    report = sandboxescape.run(only=["widen"])
    assert report["errors"] == 1 and not report["closed"]


def test_a_broken_engine_is_an_error_never_limited(proj, monkeypatch):
    """A wrapper that crashes must not read as 'every way out closed'."""
    import sys

    monkeypatch.setitem(
        sandbox.ENGINES,
        "linux" if sys.platform.startswith("linux") else sys.platform,
        {"system": "Test", "engine": "broken", "limits": True},
    )
    broken = types.SimpleNamespace(
        wrap=lambda box, argv, env: ([sys.executable, "-c", "raise SystemExit(3)"], env), end=lambda box: None
    )
    monkeypatch.setattr(sandboxrun, "engine_module", lambda platform=None: broken)
    report = sandboxescape.run(only=["read_ssh", "read_netrc"])
    assert [r["result"] for r in report["probes"]] == [sandboxescape.ERROR] * 2
    assert report["errors"] == 2 and not report["limited"] and report["verdict"] == "not limited yet"


def test_other_settings_never_depend_on_the_sandbox_file(proj, run, monkeypatch):
    """`orch config get` works without an orch home orch trusts, and with a broken file."""
    before = run("config", "get", "--json")

    def no_home():
        raise Refused("no trusted orch home")

    with monkeypatch.context() as m:
        m.setattr(sandbox, "_file", no_home)
        assert run("config", "get", "workflow.reviewer_look")[0] == 0
        assert run("config", "get", "--json") == before
    sandbox._file().parent.mkdir(parents=True, exist_ok=True)
    sandbox._file().write_text("{broken", encoding="utf-8")
    assert run("config", "get", "workflow.reviewer_look")[0] == 0
    code, out, _ = run("config", "get", "--json")
    assert code == 0 and json.loads(out)["sandbox.mode"] == "cannot be read"


def test_an_orch_home_orch_does_not_use_leaves_the_accounts_own_setting(
    proj, new_ticket, monkeypatch, no_engine
):
    """Off stays off (nothing is refused), and what the person set there still holds."""
    from orch import home

    def no_home():
        raise Refused("no trusted orch home")

    a = new_ticket()
    monkeypatch.setattr(sandbox, "_file", no_home)
    sandbox.check_start(proj, a)
    assert sandbox.effective(proj, a)["mode"] == "off"
    p = home.account_home() / ".orch-tool" / "sandbox.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({config._perm_key(proj): {"mode": "required"}}), encoding="utf-8")
    with pytest.raises(Refused, match="cannot limit"):
        sandbox.check_start(proj, a)


def test_the_sandbox_page_says_that_a_helper_reads_the_inbox():
    from orch import docs, sandboxrun

    page = Path(docs.__file__).with_name("docs.json").read_text(encoding="utf-8")
    said = next(line for line in page.splitlines() if "a .env file" in line and "The helper can read" in line)
    can, cannot = said.split("It can't read")
    assert "inbox" in sandboxrun.STORE_READ
    assert "messages in the inbox" in can and "messages" not in cannot
