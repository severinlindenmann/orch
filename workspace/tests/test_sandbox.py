"""ORCH-4378: the helper sandbox setting (off, on, required per workspace, narrowed per ticket), the start
line every run start says, the refusal under `required`, and the escape tests (every engine: not limited
yet)."""

from __future__ import annotations

import json
import os

import pytest

from orch import config, runs, sandbox, sandboxescape, settingrules, tickets

H = ("--by", "agent:helper")
P = ("--by", "human:owner")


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


def test_a_helper_cannot_lock_every_start_with_required(proj, run, new_ticket):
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


def test_unreadable_values_count_as_wider(proj):
    sandbox.set_value(proj, "sandbox.mode", "on", "human:owner")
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
    sandbox.set_value(proj, "sandbox.mode", "on", "human:owner")
    sandbox.set_value(proj, "sandbox.network", "list", "human:owner")
    code, out, _ = run("config", "set", "sandbox.network", "off", "--ticket", a, *H)
    assert code == 0 and "narrowed for this ticket" in out
    assert sandbox.effective(proj, a)["network"] == "off" and sandbox.effective(proj, b)["network"] == "list"
    assert run("config", "get", "sandbox.network", "--ticket", a)[1].strip() == "off"
    # wider than the workspace for one ticket: never in force (a person's yes for one ticket is a later step)
    sandbox.set_value(proj, "sandbox.mode", "off", "human:owner", a)
    assert sandbox.effective(proj, a)["mode"] == "on"
    # back to the workspace's value: a person's choice
    code, _, err = run("config", "set", "sandbox.network", "workspace", "--ticket", a, *H)
    assert code == 2 and "Only a person loosens" in err
    assert run("config", "set", "sandbox.network", "workspace", "--ticket", a, *P)[0] == 0
    assert sandbox.effective(proj, a)["network"] == "list"


def test_a_ticket_narrows_only_mode_and_network(proj, run, new_ticket):
    a = new_ticket()
    code, _, err = run("config", "set", "sandbox.hosts", "x.example", "--ticket", a, *P)
    assert code == 2 and "narrows only" in err
    code, _, err = run("config", "set", "workflow.sort", "off", "--ticket", a, *P)
    assert code == 2 and "only with the sandbox" in err
    assert run("config", "set", "sandbox.mode", "on", "--ticket", "t_nothere", *P)[0] == 2
    code, _, err = run("config", "set", "sandbox.mode", "workspace", *P)
    assert code == 2 and "not a sandbox mode" in err


def test_a_broken_store_reads_as_the_defaults(proj, new_ticket):
    a = new_ticket()
    sandbox.set_value(proj, "sandbox.mode", "on", "human:owner")
    doc = json.loads(sandbox._file().read_text(encoding="utf-8"))
    doc[config._perm_key(proj)]["tickets"] = ["not", "a", "table"]
    sandbox._file().write_text(json.dumps(doc), encoding="utf-8")
    assert sandbox.effective(proj, a)["mode"] == "on"
    sandbox._file().write_text("{broken", encoding="utf-8")
    assert sandbox.effective(proj, a)["mode"] == "off"


def test_the_start_line_says_what_is_limited_and_that_it_is_not_yet(proj, new_ticket):
    a = new_ticket()
    sandbox.set_value(proj, "sandbox.mode", "on", "human:owner")
    sandbox.set_value(proj, "sandbox.network", "list", "human:owner")
    sandbox.set_value(proj, "sandbox.hosts", "pypi.org,github.com", "human:owner")
    line = sandbox.start_line(proj, a, platform="darwin")
    assert line.startswith("Sandbox on. Files: only the workspace and this ticket's copy.")
    assert "its AI service and 2 more addresses (data can still leave through them)" in line
    assert "Not limited yet: orch cannot limit helpers on macOS yet" in line
    for p, name in (("linux", "Linux"), ("win32", "Windows")):
        assert f"on {name} yet" in sandbox.start_line(proj, a, platform=p)
    sandbox.set_value(proj, "sandbox.network", "off", "human:owner", a)
    assert "Sandbox on (narrowed for this ticket)" in sandbox.start_line(proj, a)


def test_every_engine_says_not_limited_yet():
    for p in ("darwin", "linux", "win32"):
        assert sandbox.engine(p)["limits"] is False
    assert sandbox.wrap(["a", "b"], None) == ["a", "b"]


def test_required_refuses_the_start(proj, new_ticket):
    a = new_ticket()
    sandbox.set_value(proj, "sandbox.mode", "required", "human:owner")
    with pytest.raises(Exception) as e:
        runs.start(proj, a, "human:owner")
    assert "the sandbox is required here, but orch cannot limit helpers" in str(e.value)
    assert runs.read(proj, a) is None  # nothing claimed


def test_the_start_line_goes_on_the_run_and_the_ticket(proj, new_ticket, monkeypatch):
    a = new_ticket()
    fields = {}
    monkeypatch.setattr(runs, "set_process_fields", lambda root, tid, run, **f: fields.update(f))
    assert runs._say_sandbox(proj, a, "r_x").startswith("Sandbox off")
    assert fields["sandbox"].startswith("Sandbox off")
    texts = [h.get("text", "") for h in tickets.load(proj, a).get("history", [])]
    assert not any(t.startswith("Sandbox") for t in texts)  # off: the default, not on every ticket
    sandbox.set_value(proj, "sandbox.mode", "on", "human:owner")
    runs._say_sandbox(proj, a, "r_x")
    texts = [h.get("text", "") for h in tickets.load(proj, a).get("history", [])]
    assert any(t.startswith("Sandbox on.") and "Not limited yet" in t for t in texts)


def test_the_helper_is_told_when_it_is_on(proj, new_ticket):
    a = new_ticket()
    assert runs._sandbox_plan(proj, a) == []
    sandbox.set_value(proj, "sandbox.mode", "on", "human:owner")
    (line,) = runs._sandbox_plan(proj, a)
    assert "Never try to get around it" in line


def test_the_setting_rules_table_lists_the_sandbox(proj):
    rows = {r["key"]: r for r in settingrules.table(proj)}
    assert rows["sandbox.mode"]["value"] == "off" and rows["sandbox.mode"]["rule"] == settingrules.STRICTER


def test_escape_tests_show_this_engine_as_not_limited_yet(proj):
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


def test_a_broken_engine_is_an_error_never_limited(proj, monkeypatch):
    """A wrapper that crashes must not read as 'every way out closed'."""
    import sys

    monkeypatch.setitem(
        sandbox.ENGINES,
        "linux" if sys.platform.startswith("linux") else sys.platform,
        {"system": "Test", "engine": "broken", "limits": True},
    )
    monkeypatch.setattr(
        sandbox, "wrap", lambda argv, root, tid=None: [sys.executable, "-c", "raise SystemExit(3)"]
    )
    report = sandboxescape.run(only=["read_ssh", "read_netrc"])
    assert [r["result"] for r in report["probes"]] == [sandboxescape.ERROR] * 2
    assert report["errors"] == 2 and not report["limited"] and report["verdict"] == "not limited yet"
