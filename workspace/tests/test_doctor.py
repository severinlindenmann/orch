import json
import os
import shutil
import socket
import time

import pytest

from orch import adapters, addons, cli_leave, diag, diag_collect, procs, safegit, services

_REAL_UV_FAILS = cli_leave._uv_fails


@pytest.fixture(autouse=True)
def tools_found(monkeypatch):
    diag._dropped.clear()  # a process-wide counter other tests may have raised
    monkeypatch.setattr(
        adapters,
        "detect",
        lambda **_: [{"name": "claude", "label": "Claude", "found": True, "version": None}],
    )
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: f"/usr/bin/{n}")
    monkeypatch.setattr(addons, "_which_uv", lambda: "/usr/bin/uv")
    monkeypatch.setattr(procs, "launcher_problem", lambda: None)  # the faked orch works (ORCH-2138)
    monkeypatch.setattr(cli_leave, "_uv_fails", lambda uv: None)
    plenty = type("U", (), {"free": 10**11, "total": 10**12})()  # never the real (maybe full) disk
    monkeypatch.setattr(diag_collect.shutil, "disk_usage", lambda p: plenty)


def test_fresh_init_reports_nothing_wrong(proj, run):
    assert run("init")[0] == 0
    code, out, _ = run("doctor")
    assert code == 0 and "Nothing wrong." in out.splitlines()[-2:-1], out


def test_the_debug_logs_own_limit_is_nothing_to_fix(proj, run, monkeypatch):
    """ORCH-3152: quick page reloads sent more page events than the log takes per minute; doctor said
    "1 thing to fix" and named nothing a person could do. A line the log could not write still counts."""
    assert run("init")[0] == 0
    monkeypatch.setattr(diag, "SRC_EVENTS_PER_MIN", 5)
    for _ in range(9):
        diag.log_as("ui", "ui.fetch", "debug", root=proj, route="/x")
    code, out, _ = run("doctor")  # the dropped events are still only counted in this process
    assert code == 0 and "Nothing wrong." in out.splitlines()[-2:-1], out
    monkeypatch.setattr(diag, "SRC_EVENTS_PER_MIN", 1200)
    diag.log_as("ui", "ui.fetch", "debug", root=proj, route="/x")  # writes the diag.dropped line
    assert any(e["ev"] == "diag.dropped" for e in diag_collect.recent_events(proj, time.time() - 60))
    code, out, _ = run("doctor")
    assert code == 0 and "Nothing wrong." in out.splitlines()[-2:-1], out
    diag._drop("write")
    code, out, _ = run("doctor")
    assert "Debug log events were dropped" in out and "1 thing to fix." in out, out


def test_a_missing_skill_link_is_one_problem_with_a_next_step(proj, run):
    assert run("init")[0] == 0
    link = proj / ".agents/skills/orch"
    if link.is_symlink():
        link.unlink()
    else:  # Windows has no links here: the skill is a copy of the folder
        shutil.rmtree(link)
    code, out, _ = run("doctor")
    assert code == 0 and "1 thing to fix." in out
    assert "not linked" in out and "Run: orch init" in out


def test_doctor_in_a_folder_without_orch(proj, run):
    code, out, _ = run("doctor")
    assert code == 0 and "not set up" in out and "Run: orch init" in out


def test_doctor_json(proj, run, monkeypatch):
    assert run("init")[0] == 0
    calls = []
    detect = adapters.detect
    monkeypatch.setattr(adapters, "detect", lambda **k: calls.append(k.get("versions", True)) or detect(**k))
    code, out, _ = run("doctor", "--json")
    d = json.loads(out)
    assert code == 0 and d["ok"] and d["problems"] == 0, [r for r in d["checks"] if not r["ok"]]
    assert cli_leave.TOOL
    assert calls == [
        False,
        False,
    ]  # the skill links and the helper row; neither starts a tool for its version


# ORCH-1970: the top real failure modes, each one problem with a one-sentence fix


def _problems(proj):
    return [r for r in cli_leave.doctor(proj)["checks"] if not r["ok"]]


def _only(proj, name):
    (r,) = [r for r in _problems(proj) if r["name"] == name]
    assert r["next"] and r["next"].count(". ") == 0 and r["next"].endswith((".", "start")), r
    return r


def test_missing_git_in_a_git_folder(proj, run, monkeypatch):
    assert run("init")[0] == 0
    (proj / ".git").mkdir(exist_ok=True)
    monkeypatch.setattr(safegit, "have_git", lambda *a, **k: False)
    assert "Install git" in _only(proj, "git")["next"]


def test_unreadable_ticket_json(proj, run):
    assert run("init")[0] == 0
    tid = json.loads(run("ticket", "new", "T", "--json")[1])["id"]
    assert not _problems(proj)
    (proj / f".orch/tickets/{tid}.json").write_text('{"id": "', encoding="utf-8")
    r = _only(proj, f"ticket file {tid}.json")
    assert f"{tid}.json" in r["fact"] and "fix the json" in r["next"].lower()


def test_a_cut_short_ticket_file_is_one_problem(proj, run):
    """ORCH-3404: a cut-short ticket file showed as two rows (the ticket files check and ORCH-2019's
    per-file row) and doctor said "2 things to fix". One row per broken file; a file that is valid JSON
    but no ticket (its id does not match the name) is still named by the ticket files check."""
    assert run("init")[0] == 0
    a, b = (json.loads(run("ticket", "new", t, "--json")[1])["id"] for t in ("A", "B"))
    (proj / f".orch/tickets/{a}.json").write_text('{"id": "', encoding="utf-8")
    probs = _problems(proj)
    assert [r["name"] for r in probs] == [f"ticket file {a}.json"], probs
    code, out, _ = run("doctor")
    assert out.count(f"{a}.json") == 1 and "1 thing to fix." in out, out
    (proj / f".orch/tickets/{b}.json").write_text('{"id": "', encoding="utf-8")
    assert sorted(r["name"] for r in _problems(proj)) == sorted(f"ticket file {t}.json" for t in (a, b))
    (proj / f".orch/tickets/{b}.json").write_text('{"id": "t_other"}', encoding="utf-8")
    names = sorted(r["name"] for r in _problems(proj))
    assert names == sorted([f"ticket file {a}.json", "ticket files"]), names
    assert f"{b}.json" in _only(proj, "ticket files")["fact"]


def test_stale_ticket_lock(proj, run):
    assert run("init")[0] == 0
    lock = proj / ".orch/tickets/.lock-t_abc123"
    lock.write_text("99999999 -", encoding="utf-8")
    assert not _problems(proj)  # a fresh lock is a write in progress
    old = time.time() - 600
    os.utime(lock, (old, old))
    r = _only(proj, "ticket locks")
    assert "10 min old" in r["fact"] and ".lock-t_abc123" in r["next"]


def test_port_in_use(proj, run, monkeypatch):
    assert run("init")[0] == 0
    monkeypatch.setattr(addons, "active", lambda root: {"fake": {}})
    monkeypatch.setattr(addons, "discover", lambda: {"fake": {"run": "json", "background": True}})
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        monkeypatch.setattr(services, "last_port", lambda root, name: port)
        r = _only(proj, "port of fake")
        assert f"port {port}" in r["next"]
    # the other program is gone: the port is free again; only "not running" is left (ORCH-3403)
    assert [r["name"] for r in _problems(proj)] == ["background of fake"]


def test_addon_import_error(proj, run, monkeypatch):
    assert run("init")[0] == 0
    monkeypatch.setattr(addons, "active", lambda root: {"fake": {}})
    monkeypatch.setattr(
        addons, "discover", lambda: {"fake": {"run": "orch_no_such_pkg", "background": False}}
    )
    r = _only(proj, "add-on fake")
    assert "ModuleNotFoundError" in r["fact"] and "orch addon add fake" in r["next"]
    monkeypatch.setattr(addons, "discover", lambda: {})
    assert "not installed" in _only(proj, "add-on fake")["fact"]


def test_broken_uv(proj, run, monkeypatch):
    assert run("init")[0] == 0
    monkeypatch.setattr(cli_leave, "_uv_fails", _REAL_UV_FAILS)
    bad = proj / "uv-broken"
    bad.write_text("not a program", encoding="utf-8")
    monkeypatch.setattr(addons, "_which_uv", lambda: str(bad))  # a uv left behind that does not run
    r = _only(proj, "uv")
    assert "does not run" in r["fact"] and "install line" in r["next"]
    assert _REAL_UV_FAILS(str(proj / "gone")) == "FileNotFoundError"


def test_full_disk(proj, run, monkeypatch):
    assert run("init")[0] == 0
    monkeypatch.setattr(
        diag_collect.shutil, "disk_usage", lambda p: type("U", (), {"free": 1024, "total": 10**9})()
    )
    r = _only(proj, "disk_low")
    assert r["fact"].startswith("The disk is nearly full: 0 MB free") and "Free some disk space" in r["next"]


def test_clock_skew(proj, run):
    assert run("init")[0] == 0
    tid = json.loads(run("ticket", "new", "T", "--json")[1])["id"]
    p = proj / f".orch/tickets/{tid}.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t["status"] = "active"  # the run checks look at Working tickets
    t["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
    p.write_text(json.dumps(t), encoding="utf-8")
    r = _only(proj, "clock_skew")
    assert "in the future" in r["fact"] and "date and time" in r["next"]


def test_a_stopped_background_part_is_one_problem_with_orch_start(proj, run, monkeypatch):
    """ORCH-3403: the dashboard process was stopped; plain doctor said "Nothing wrong" (twice)."""
    assert run("init")[0] == 0
    rows = [{"addon": "dashboard", "name": "dashboard", "running": False, "last_seen": None}]
    monkeypatch.setattr(services, "workspace_rows", lambda root: rows)
    r = _only(proj, "background of dashboard")
    assert "dashboard" in r["fact"] and "not running" in r["fact"]
    assert r["next"].startswith("Run: orch start (if it does not start")
    # ORCH-5109: a step for when that start fails too
    assert "orch report problem" in r["next"] and "orch addon remove dashboard" in r["next"]
    code, out, _ = run("doctor")
    assert "1 thing to fix." in out and "Nothing wrong." not in out, out
    assert [ln for ln in out.splitlines() if "dashboard" in ln and "orch start" in ln], out
    rows[0]["idle"] = True  # the person turned it off: nothing to fix
    assert not _problems(proj)
    rows[0].pop("idle")
    rows[0]["running"] = True
    assert not _problems(proj)


def test_doctor_names_what_a_running_part_could_not_open(proj, run, monkeypatch):
    """ORCH-4446: the dashboard runs, but its port for other computers is held by another program."""
    assert run("init")[0] == 0
    rows = [{"addon": "dashboard", "name": "dashboard", "running": True, "pid": 4242}]
    monkeypatch.setattr(services, "workspace_rows", lambda root: rows)
    f = proj / ".orch" / "run" / "dashboard" / "problems.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    fact = "The dashboard could not listen on 100.64.0.9:8791 for other computers: ssh (pid 7) uses it."
    f.write_text(json.dumps({"pid": 4242, "problems": [{"fact": fact, "next": "Stop that program."}]}))
    r = _only(proj, "start of dashboard")
    assert r["fact"] == fact and r["next"] == "Stop that program."
    rows[0]["pid"] = 4243  # it was started again: what an earlier process said is over
    assert not _problems(proj)


def test_a_background_part_with_a_load_problem_has_one_row(proj, run, monkeypatch):
    assert run("init")[0] == 0
    monkeypatch.setattr(addons, "active", lambda root: {"fake": {}})
    monkeypatch.setattr(addons, "discover", lambda: {})
    monkeypatch.setattr(
        services, "workspace_rows", lambda root: [{"addon": "fake", "name": "fake", "running": False}]
    )
    assert [r["name"] for r in _problems(proj)] == ["add-on fake"]


def _saved_logins(monkeypatch, items):
    from orch import health

    monkeypatch.setattr(health, "last", lambda root: {"schema": "orch.health/1", "items": items})


def test_a_failing_helper_login_is_one_problem_with_its_fix_command(proj, run, monkeypatch):
    """ORCH-3403: with the helper login failing, Home said "Blocked now 1"; plain doctor said "Nothing
    wrong". Doctor reads the same saved result Home shows and names the command that signs in again."""
    assert run("init")[0] == 0
    item = {"name": "claude", "state": "renew", "helper": "claude", "chosen": True, "stops": []}
    _saved_logins(monkeypatch, [item])
    (r,) = _problems(proj)
    assert r["name"] == "login claude"
    assert "no longer works" in r["fact"] and "No new work starts" in r["fact"], r
    assert r["next"].endswith("run: claude auth login"), r
    code, out, _ = run("doctor")
    assert "1 thing to fix." in out and "claude auth login" in out, out
    _saved_logins(monkeypatch, [{**item, "name": "codex", "helper": "codex"}])
    (r,) = _problems(proj)
    # ORCH-5353: without the dashboard there is no button to press, so doctor names the terminal only
    assert r["next"] == "Open a terminal and run: codex login", r
    monkeypatch.setattr(cli_leave, "_page_on", lambda root: True)
    (r,) = _problems(proj)
    # ORCH-3732: Codex signs in from the dashboard too (login.json renew), so doctor names that first
    assert r["next"] == "Press Renew on dashboard Home, or open a terminal and run: codex login", r
    # ORCH-4891: another helper is chosen here: nobody uses this tool, so there is nothing to fix (as on Home)
    _saved_logins(monkeypatch, [{**item, "name": "codex", "helper": "codex", "chosen": False}])
    assert not _problems(proj)
    # a check of the workspace's own (no helper tool) always counts
    _saved_logins(monkeypatch, [{"name": "claude", "state": "renew", "helper": None, "chosen": False}])
    assert len(_problems(proj)) == 1
    for state in ("works", "soon", "unchecked"):
        _saved_logins(monkeypatch, [{**item, "state": state}])
        assert not _problems(proj), state
    _saved_logins(monkeypatch, [])
    assert not _problems(proj)


def test_a_never_signed_in_helper_login_says_not_signed_in_yet(proj, run, monkeypatch):
    """ORCH-4159 (e2e r12 #4): a login that never worked here is "not signed in yet", as Home says
    (ORCH-3402), never "no longer works"."""
    assert run("init")[0] == 0
    item = {
        "name": "codex",
        "label": "Codex",
        "state": "renew",
        "helper": "codex",
        "chosen": True,
        "worked": False,
        "stops": [],
    }
    monkeypatch.setattr(cli_leave, "_page_on", lambda root: True)  # the dashboard is on here
    _saved_logins(monkeypatch, [item])
    (r,) = _problems(proj)
    assert r["fact"].startswith("Codex is not signed in yet"), r
    assert "no longer works" not in r["fact"] and "until you sign in" in r["fact"], r
    # ORCH-4891: the button on Home reads "Sign in" the first time, "Renew" later (renew.js)
    assert r["next"].startswith("Press Sign in on dashboard Home, or open a terminal"), r
    _saved_logins(monkeypatch, [{**item, "worked": True}])
    (r,) = _problems(proj)
    assert "no longer works" in r["fact"] and r["next"].startswith("Press Renew on dashboard Home"), r


def test_a_background_add_on_with_no_process_reads_from_the_real_list(proj, run, monkeypatch):
    """The same list orch status reads (services.workspace_rows): on here, nothing in the running list."""
    assert run("init")[0] == 0
    monkeypatch.setattr(addons, "active_manifests", lambda root: {"dashboard": {"background": True}})
    monkeypatch.setattr(services, "running", lambda **_: [])
    r = _only(proj, "background of dashboard")
    assert r["next"].startswith("Run: orch start (if it does not start")
    here = str(proj.resolve())
    rows = [{"addon": "dashboard", "workspace": here, "pid": 1}]
    monkeypatch.setattr(services, "running", lambda **_: rows)
    assert not _problems(proj)


def test_doctor_names_no_dashboard_button_where_the_dashboard_is_off(proj, run, monkeypatch):
    """ORCH-5353 (first-start walk, 24 Dec): after a plain `orch init` there is no dashboard, but doctor said
    "Press Sign in on dashboard Home". It names the dashboard only in a workspace that has it turned on."""
    assert run("init")[0] == 0
    item = {"name": "claude", "label": "Claude", "state": "renew", "helper": "claude", "chosen": True}
    _saved_logins(monkeypatch, [{**item, "worked": False, "stops": []}])
    monkeypatch.setattr(cli_leave.addons, "active", lambda root: {})
    (r,) = [r for r in _problems(proj) if r["name"] == "login claude"]
    assert r["next"] == "Open a terminal and run: claude auth login", r
    code, out, _ = run("doctor")
    assert "dashboard" not in out and "run: claude auth login" in out, out
    from orch import pagelaunch

    monkeypatch.setattr(cli_leave.addons, "active", lambda root: {pagelaunch.LAUNCH_SERVERS[0]: {}})
    monkeypatch.setattr(cli_leave, "addon_checks", lambda root: [])
    (r,) = [r for r in _problems(proj) if r["name"] == "login claude"]
    assert r["next"] == "Press Sign in on dashboard Home, or open a terminal and run: claude auth login", r


def _settings(proj, text):
    (proj / ".orch/config.toml").write_text(text, encoding="utf-8")


def _checks_now(run):
    code, out, err = run("doctor", "--json")
    assert code == 0, err
    return [r for r in json.loads(out)["checks"] if not r["ok"]], json.loads(out)["checks"]


def test_a_settings_file_that_cannot_be_read_is_one_row_of_the_check_list(proj, run):
    """ORCH-5110: doctor printed one Refused line and no check list."""
    assert run("init")[0] == 0
    before = [r for r in _checks_now(run)[1] if r["name"] != "setup"]  # those rows say what the file holds
    _settings(proj, '[workspace\nagent = "claude"\n')
    bad, rows = _checks_now(run)
    assert [r["name"] for r in bad] == ["settings file"], bad
    assert bad[0]["fact"] == "The settings file .orch/config.toml cannot be read: line 1 is not valid."
    assert "Correct line 1" in bad[0]["next"]
    assert len(rows) == len(before) + 1  # every other check still ran
    code, out, _ = run("doctor")
    assert code == 0 and "1 thing to fix." in out and "orch is set up in this folder" in out
    (proj / ".orch/config.toml").write_bytes(b'[workspace]\nname = "\xff"\n')
    assert "UTF-8" in _checks_now(run)[0][0]["next"]


def test_a_setting_orch_does_not_use_is_a_problem(proj, run):
    assert run("init")[0] == 0
    _settings(
        proj, '[workspace]\nauto_max = "many"\nlive_max = 0\n[workflow]\nreviewer = "on"\n[mine]\nx = 1\n'
    )
    bad, _ = _checks_now(run)
    assert [r["name"] for r in bad] == ["setting workspace.auto_max", "setting workflow.reviewer"]
    assert bad[0]["fact"] == (
        "orch does not use auto_max under [workspace] in .orch/config.toml: "
        "it must be a whole number from 1 to 20."
    )
    _settings(proj, "[workspace]\nauto_max = 21\n")
    assert [r["name"] for r in _checks_now(run)[0]] == ["setting workspace.auto_max"]
    _settings(proj, "[workspace]\nauto_max = 2\n")
    assert _checks_now(run)[0] == []


def test_every_setting_kept_in_the_file_has_a_check():
    """A new `orch config` key gets its rule in settingsfile.checks, or a place here: kept per computer."""
    from orch import cli_config, config, settingsfile

    elsewhere = {
        "workspace.tool_mcp",
        "workspace.account_connectors",
        "workspace.personal_skills",
        "workspace.permissions",
        "workflow.copies",
        "workflow.copies_max",
        "workflow.copy_setup",
        "diag.enabled",
        "update.auto",
        "github.accounts",
        *cli_config.ghlimit.SETTING_KEYS,
        *cli_config.sandbox.KEYS,
    }
    here = {".".join(config.INSIGHTS_KEYS.get(k, (k,))) for k in set(cli_config.KEYS) - elsewhere}
    assert here <= {".".join(k) for k in settingsfile.checks()}


def test_what_orch_config_set_writes_is_never_a_problem(proj, run):
    from orch import config, settingsfile

    assert run("init")[0] == 0
    config.set_reviewer_kinds(proj, "none")
    config.set_sort_on(proj, "none")
    config.set_sort_sure(proj, "80, phone:70")
    config.set_quiet_hours(proj, "22:00-07:00")
    config.set_background_load(proj, "2")
    config.set_workspace_tags(proj, "a,b")
    config.set_model_rule(proj, "bug", "opus")
    config.set_code(proj, "abc")
    assert settingsfile.ignored(proj) == []


def test_a_helper_whose_program_is_gone_has_its_own_row(proj, run, monkeypatch):
    """ORCH-5111: doctor said nothing although no helper could start."""
    from orch import config

    assert run("init")[0] == 0
    config.add_agent(proj, "fake", "/no/such/fake-agent.sh {prompt}", approve=True)
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None if "fake-agent" in n else f"/usr/bin/{n}")
    r = _only(proj, "helper fake")
    assert "/no/such/fake-agent.sh" in r["fact"] and "orch config set workspace.agent" in r["next"]
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: f"/usr/bin/{n}")
    assert not [r for r in _problems(proj) if r["name"] == "helper fake"]


def test_a_computer_without_any_helper_tool_is_one_problem(proj, run, monkeypatch):
    """ORCH-6915: no Claude, Codex or other tool here, and doctor said "Nothing wrong"."""
    from orch import config

    assert run("init")[0] == 0
    none = [{"name": "claude", "label": "Claude", "found": False, "version": None}]
    monkeypatch.setattr(adapters, "detect", lambda **_: none)
    monkeypatch.setattr(cli_leave, "_page_on", lambda root: True)
    r = _only(proj, "helper tool")
    assert r["fact"] == "No helper tool is found on this computer."
    assert r["next"] == "Install one, then pick it in Settings > Your helper."
    monkeypatch.setattr(
        cli_leave, "_page_on", lambda root: False
    )  # no dashboard here: no Settings page to name
    _, out, _ = run("doctor")
    assert "Install one, then run: orch config set workspace.agent <name>" in out and "Settings" not in out
    assert "1 thing to fix." in out and "Nothing wrong." not in out
    config.add_agent(proj, "mine", "mytool {prompt}", approve=True)  # a tool of the person's own is one too
    assert not [r for r in _problems(proj) if r["name"] == "helper tool"]


def test_an_old_lock_of_a_helper_run_is_named_too(proj, run):
    """ORCH-5111: only the lock next to the ticket was looked at, not the one of its helper runs."""
    assert run("init")[0] == 0
    lock = proj / ".orch/run/tickets/t_abc123.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("not a holder", encoding="utf-8")
    assert not _problems(proj)
    old = time.time() - 600
    os.utime(lock, (old, old))
    r = _only(proj, "ticket locks")
    assert ".orch/run/tickets/t_abc123.lock" in r["next"] and "10 min old" in r["fact"]
