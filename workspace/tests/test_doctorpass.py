"""The scheduled health checks and clean-up (doctorpass.py, `orch doctor pass|soon|setup|clean|...`):
one ticket per problem and none when all is fine, a full disk holds new helpers back, clean-up by exact
path only, and the schedule belongs to no ticket (ORCH-104)."""

import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from orch import brake, doctorpass, keystore, tickets

SETUP = {
    "disk": {"warn_gb": 20, "hold_gb": 10, "resume_gb": 12},
    "load_max": 30,
    "urls": [{"name": "dash", "label": "Dashboard front", "url": "http://127.0.0.1:1/"}],
    "processes": [{"name": "guard", "label": "Account guard", "match": "guard.sh", "count": 1}],
    "services": [{"name": "fwd", "label": "Port forwarder", "launch_agent": "x.fwd"}],
}
FINE = {
    "disk_free_gb": 100,
    "load": 1.0,
    "http": {},
    "procs": ["/bin/sh /x/guard.sh"],
    "launch_agents": {"x.fwd": True},
    "logins": [{"name": "claude", "label": "Claude", "state": "works"}],
    "background": [],
}


@pytest.fixture
def ws(proj, run):
    assert run("init")[0] == 0
    doctorpass.save_setup(proj, SETUP)
    return proj


def _pass(ws, **sim):
    return doctorpass.run_pass(ws, sim={**FINE, **sim}, cleanup=False)


def _titles(ws):
    return sorted(t["title"] for t in tickets.list_all(ws))


# ------------------------------------------------------------------ setup


def test_setup_lives_in_the_guarded_home_not_the_project(ws):
    assert keystore.record_read(ws, "watch")["urls"][0]["url"] == "http://127.0.0.1:1/"
    assert not any("watch" in p.name for p in (ws / ".orch").rglob("*") if p.is_file())
    assert doctorpass.setup(ws)["every_min"] == 15


@pytest.mark.parametrize(
    "bad",
    [
        {"nope": 1},
        {"urls": [{"name": "a", "label": "A", "url": "file:///etc/passwd"}]},
        {"urls": [{"name": "A!", "label": "A", "url": "http://x/"}]},
        {"urls": [{"name": "a", "label": "x\nInjected", "url": "http://x/"}]},
        {"disk": {"hold_gb": 15, "resume_gb": 12}},
        {"clean": {"test_roots": ["relative/path"]}},
        {"clean": {"test_roots": ["~"]}},
        {"clean": {"base": "--upload-pack=x"}},
        {"every_min": 1},
        {"urls": [{"name": "a", "label": "A", "url": "https://user:pw@x/"}]},
        {"urls": [{"name": "a", "label": "A", "url": "https://x/health?token=abc"}]},
    ],
)
def test_a_bad_setup_is_refused(ws, run, tmp_path, bad):
    f = tmp_path / "bad.json"
    f.write_text(json.dumps(bad))
    code, _, err = run("doctor", "setup", str(f), "--by", "human:Pat")
    assert code == 2, err
    assert doctorpass.setup(ws)["urls"][0]["name"] == "dash"  # the old one stays


def test_setup_off_stops_everything(ws, run):
    assert run("doctor", "setup", "--off", "--by", "human:Pat")[0] == 0
    assert doctorpass.setup(ws) is None and not doctorpass.due(ws)
    code, _, err = run("doctor", "pass")
    assert code == 2 and "not set up" in err


# ------------------------------------------------------------------ checks and tickets


def test_all_fine_makes_no_ticket(ws):
    res = _pass(ws)
    assert res["problems"] == [] and res["opened"] == [] and _titles(ws) == []


def test_one_ticket_per_problem_never_a_second_while_open(ws):
    res = _pass(ws, http={"http://127.0.0.1:1/": 0}, procs=[], launch_agents={"x.fwd": False})
    assert sorted(res["problems"]) == ["proc-guard", "svc-fwd", "url-dash"]
    assert _titles(ws) == [
        "Account guard is not running",
        "Dashboard front does not answer",
        "Port forwarder is not running",
    ]
    again = _pass(ws, http={"http://127.0.0.1:1/": 0}, procs=[], launch_agents={"x.fwd": False})
    assert again["opened"] == [] and len(again["kept"]) == 3 and len(_titles(ws)) == 3
    t = tickets.load(ws, res["opened"][0]["ticket"])
    assert "No second ticket" in t["note"] and t["history"][0]["by"] == doctorpass.BY


def test_a_closed_ticket_lets_a_new_one_open(ws):
    tid = _pass(ws, procs=[])["opened"][0]["ticket"]
    tickets.set_status(ws, tid, "dropped", "human:owner")
    res = _pass(ws, procs=[])
    assert res["opened"] and res["opened"][0]["ticket"] != tid


def test_a_problem_that_went_away_is_said_once_on_its_ticket(ws):
    tid = _pass(ws, procs=[])["opened"][0]["ticket"]
    _pass(ws)
    _pass(ws)
    said = [h for h in tickets.load(ws, tid)["history"] if "no longer see" in h.get("text", "")]
    assert len(said) == 1


def test_two_processes_where_one_is_wanted(ws):
    res = _pass(ws, procs=["sh guard.sh", "sh guard.sh"])
    assert res["problems"] == ["proc-guard"] and "runs 2 times" in res["opened"][0]["title"]


def test_a_process_can_be_an_add_ons_background_part(ws, monkeypatch):
    """ORCH-2454: the subscription guard moved from a hand-made script (stopped 18 Nov) into an add-on's
    background part, but the check still counted the script's command line and said "not running" for two
    weeks. A process can now name the add-on: it counts as running while orch's own list of running add-ons
    has it for this workspace (on Windows too, where no command line is read)."""
    from orch import services

    doctorpass.save_setup(
        ws, {**SETUP, "processes": [{"name": "guard", "label": "Subscription guard", "addon": "demo-guard"}]}
    )
    assert doctorpass.setup(ws)["processes"] == [
        {"name": "guard", "label": "Subscription guard", "addon": "demo-guard"}
    ]
    assert _pass(ws, procs=[], addons={"demo-guard": True})["problems"] == []
    assert _pass(ws, procs=["/bin/sh /x/guard.sh"], addons={})["problems"] == []  # once (ORCH-5617)
    res = _pass(ws, procs=["/bin/sh /x/guard.sh"], addons={})
    assert res["problems"] == ["proc-guard"]
    assert _titles(ws) == ["Subscription guard is not running"]
    note = tickets.load(ws, res["opened"][0]["ticket"])["note"]
    assert "demo-guard" in note and "orch start" in note
    # the real probe reads orch's list of running add-ons: only this workspace's entry counts
    other = ws.parent / "other-ws"
    rows = [{"workspace": str(other), "addon": "demo-guard", "pid": os.getpid()}]
    monkeypatch.setattr(services, "running", lambda **_: rows)
    probe = doctorpass.Probes(ws)
    assert probe.addon_runs("demo-guard") is False
    rows.append({"workspace": str(ws), "addon": "demo-guard", "pid": os.getpid()})
    assert probe.addon_runs("demo-guard") is True and probe.addon_runs("other") is False


NAMED = {**SETUP, "processes": [{"name": "guard", "label": "Subscription guard", "addon": "demo-guard"}]}


def _real_pass(ws):
    """A pass with the real list of running add-ons and the real rows (the test patches services)."""
    sim = {k: v for k, v in FINE.items() if k != "background"}
    return doctorpass.run_pass(ws, sim=sim, cleanup=False)


def test_a_named_add_on_started_by_hand_counts_as_running_by_its_heartbeat(ws, monkeypatch):
    """ORCH-5617: a loop started another way than `orch start` is not in orch's list; it touches
    .orch/run/<add-on>/alive and the pages call it running (ORCH-3906). The pass asked only the list for an
    add-on named in the setup and opened "<label> is not running" while the add-on worked."""
    from orch import services

    doctorpass.save_setup(ws, NAMED)
    monkeypatch.setattr(services, "_services", lambda root: {"demo-guard": {"background": True}})
    monkeypatch.setattr(services, "running", lambda **_: [])
    alive = ws / ".orch" / "run" / "demo-guard" / "alive"
    alive.parent.mkdir(parents=True, exist_ok=True)
    alive.touch()
    assert _real_pass(ws)["problems"] == [] and _real_pass(ws)["problems"] == []
    assert _titles(ws) == []


def test_one_busy_read_of_the_running_list_is_no_problem_for_a_named_add_on(ws, monkeypatch):
    """ORCH-5617: services.running() answers [] while running.json cannot be read for a moment (a Windows
    lock, ORCH-3981); that single pass opened the ticket for a named add-on."""
    from orch import services

    doctorpass.save_setup(ws, NAMED)
    monkeypatch.setattr(services, "_services", lambda root: {"demo-guard": {"background": True}})
    entry = [{"workspace": str(ws.resolve()), "addon": "demo-guard", "pid": os.getpid()}]
    busy = [False]

    def load(strict=False):
        if busy[0]:
            raise PermissionError(13, "busy")
        return list(entry)

    monkeypatch.setattr(services, "_load", load)
    assert _real_pass(ws)["problems"] == []
    busy[0] = True
    assert _real_pass(ws)["problems"] == []  # the one busy read
    busy[0] = False
    assert _real_pass(ws)["problems"] == []
    assert _titles(ws) == []


def test_a_named_add_on_that_is_really_down_is_said_with_the_setups_label(ws, monkeypatch):
    """ORCH-5617: down on two passes in a row (no line in the list, no fresh heartbeat) is the problem, once,
    under the label of the setup; off on purpose (idle) is none."""
    from orch import services

    doctorpass.save_setup(ws, NAMED)
    monkeypatch.setattr(services, "_services", lambda root: {"demo-guard": {"background": True}})
    monkeypatch.setattr(services, "running", lambda **_: [])
    alive = ws / ".orch" / "run" / "demo-guard" / "alive"
    alive.parent.mkdir(parents=True, exist_ok=True)
    alive.touch()
    old = time.time() - services.HEARTBEAT_MAX_S - 60
    os.utime(alive, (old, old))  # a heartbeat that stopped
    assert _real_pass(ws)["problems"] == []
    res = _real_pass(ws)
    assert res["problems"] == ["proc-guard"]
    assert _titles(ws) == ["Subscription guard is not running"]
    note = tickets.load(ws, res["opened"][0]["ticket"])["note"]
    assert "demo-guard" in note and "orch start" in note
    (alive.parent / "idle").write_text("", encoding="utf-8")
    assert _real_pass(ws)["problems"] == []


def test_a_background_part_that_is_down_is_found_without_a_setup_line(ws):
    """ORCH-3281: the subscription guard's job lives in an add-on's background part, but the setup on the
    computer still counted the retired script, so nothing watched the add-on. Every add-on that is on here
    and has a background part is checked by itself; a restart (an update) on one pass is not a problem."""
    down = [{"addon": "demo-guard", "running": False}]
    assert _pass(ws, background=down)["problems"] == []  # once: maybe an update restarting it
    res = _pass(ws, background=down)
    assert res["problems"] == ["bg-demo-guard"]
    assert _titles(ws) == ["The demo-guard add-on is not running"]
    note = tickets.load(ws, res["opened"][0]["ticket"])["note"]
    assert "orch start" in note
    assert _pass(ws, background=[{"addon": "demo-guard", "running": True}])["problems"] == []
    # down once more after running: again only on the second pass
    assert _pass(ws, background=down)["problems"] == []


def test_a_background_part_off_on_purpose_or_already_checked_is_not_said_twice(ws):
    idle = [{"addon": "demo-guard", "running": False, "idle": True}]
    assert _pass(ws, background=idle)["problems"] == [] and _pass(ws, background=idle)["problems"] == []
    doctorpass.save_setup(
        ws, {**SETUP, "processes": [{"name": "guard", "label": "Subscription guard", "addon": "demo-guard"}]}
    )
    down = [{"addon": "demo-guard", "running": False}]
    _pass(ws, background=down, addons={})
    assert _pass(ws, background=down, addons={})["problems"] == ["proc-guard"]


def test_the_background_probe_reads_this_workspaces_running_add_ons(ws, monkeypatch):
    from orch import services

    monkeypatch.setattr(services, "_services", lambda root: {"demo-guard": {"background": True}})
    rows = [{"workspace": str(ws.parent / "other-ws"), "addon": "demo-guard", "pid": os.getpid()}]
    monkeypatch.setattr(services, "running", lambda **_: rows)
    probe = doctorpass.Probes(ws)
    assert [(r["addon"], r["running"]) for r in probe.background()] == [("demo-guard", False)]
    rows.append({"workspace": str(ws.resolve()), "addon": "demo-guard", "pid": os.getpid()})
    assert [(r["addon"], r["running"]) for r in probe.background()] == [("demo-guard", True)]


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "g", "label": "G", "addon": "Bad Name"},
        {"name": "g", "label": "G", "addon": "x", "match": "guard.sh"},
        {"name": "g", "label": "G", "addon": "x", "count": 2},
        {"name": "g", "label": "", "addon": "x"},
    ],
)
def test_a_bad_add_on_process_is_refused(ws, bad):
    with pytest.raises(doctorpass.Refused):
        doctorpass.clean_setup({**SETUP, "processes": [bad]})


def test_a_scripts_own_forked_shell_is_not_a_second_copy():
    rows = [
        "  100     1 /bin/zsh /x/guard.sh",
        "  200   100 /bin/zsh /x/guard.sh",  # its fork for a pipe or $(...)
        "  201   200 /bin/zsh /x/guard.sh",  # a fork inside the fork
        "  300   100 awk /lindenmann/",
        "  400     1 /bin/zsh /x/guard.sh",  # a real second copy
        "garbage",
    ]
    kept = doctorpass.drop_forks(rows)
    assert kept.count("/bin/zsh /x/guard.sh") == 2 and "awk /lindenmann/" in kept


def test_load_counts_only_on_two_passes_in_a_row(ws):
    assert _pass(ws, load=50)["problems"] == []
    assert _pass(ws, load=50)["problems"] == ["load"]
    assert _pass(ws, load=2)["problems"] == []


def test_a_login_running_out_is_a_problem_on_the_second_pass(ws):
    soon = [{"name": "claude", "label": "Claude", "state": "soon", "ends_at": "2026-11-18T10:00:00Z"}]
    assert _pass(ws, logins=soon)["problems"] == []
    res = _pass(ws, logins=soon)
    assert res["problems"] == ["login-claude"] and "2026-11-18 10:00" in res["opened"][0]["title"]


GH_BAD = [{"name": "github", "label": "GitHub", "state": "renew"}]
GH_OK = [{"name": "github", "label": "GitHub", "state": "works"}]


def test_a_login_that_fails_once_opens_no_ticket(ws):
    """ORCH-395: one failed status command at night opened 'GitHub login needs renewing' while it worked."""
    assert _pass(ws, logins=GH_BAD)["opened"] == []
    assert _pass(ws, logins=GH_OK)["problems"] == []
    assert _pass(ws, logins=GH_BAD)["opened"] == [] and _titles(ws) == []


def test_a_connection_that_was_not_checked_or_does_not_answer_is_never_a_login_to_renew(ws):
    """ORCH-3154: 'playwright login needs renewing' was opened for a local tool that works (no login)."""
    rows = [
        {"name": "connection-playwright", "label": "playwright", "kind": "connection", "state": "unchecked"},
        {"name": "connection-devtools", "label": "devtools", "kind": "connection", "state": "unreachable"},
        {"name": "connection-wiki", "label": "wiki", "kind": "connection", "state": "renew"},
    ]
    _pass(ws, logins=rows)
    res = _pass(ws, logins=rows)
    assert res["problems"] == ["login-connection-devtools", "login-connection-wiki"]
    titles = sorted(o["title"] for o in res["opened"])
    assert titles == ["devtools connection cannot be reached", "wiki connection needs a new sign-in"]
    text = " ".join(t["title"] + " " + (t.get("description") or "") for t in tickets.list_all(ws))
    assert "playwright" not in text and "login" not in text.replace("orch logins", "").lower()
    assert "renew" not in text.lower()


def test_a_login_that_never_worked_opens_not_signed_in_yet(ws):
    """ORCH-3402: a login that never passed its check here was never renewed; its ticket says sign in."""
    never = [{**GH_BAD[0], "kind": "login", "worked": False}]
    _pass(ws, logins=never)
    res = _pass(ws, logins=never)
    assert [o["title"] for o in res["opened"]] == ["GitHub is not signed in yet"]
    text = json.dumps(tickets.list_all(ws))
    assert "A person signs in." in text and "renews the login" not in text


def test_a_login_ticket_closes_by_itself_when_the_login_works_again(ws):
    _pass(ws, logins=GH_BAD)
    tid = _pass(ws, logins=GH_BAD)["opened"][0]["ticket"]
    _pass(ws, logins=GH_OK)
    t = tickets.load(ws, tid)
    assert t["status"] == "dropped" and any("works again" in h["text"] for h in t["history"])
    assert "login-github" not in doctorpass.last(ws)["problems"]


def test_a_login_ticket_someone_works_on_is_only_told(ws):
    _pass(ws, logins=GH_BAD)
    tid = _pass(ws, logins=GH_BAD)["opened"][0]["ticket"]
    tickets.set_status(ws, tid, "active", "human:owner")
    _pass(ws, logins=GH_OK)
    t = tickets.load(ws, tid)
    assert t["status"] == "active" and any("no longer see" in h["text"] for h in t["history"])


def test_dry_run_opens_nothing_and_keeps_no_state(ws):
    res = doctorpass.run_pass(ws, sim={**FINE, "procs": []}, apply=False, cleanup=False)
    assert res["opened"][0]["ticket"] is None and _titles(ws) == [] and doctorpass.last(ws) == {}


def test_dry_run_says_would_open_and_never_opened(ws):
    """ORCH-5697: the summary line of a dry run counted what it would open as "ticket(s) opened"."""
    from orch import cli_leave

    dry = cli_leave._pass_text(
        doctorpass.run_pass(ws, sim={**FINE, "procs": []}, apply=False, cleanup=False), dry_run=True
    )
    assert "1 ticket(s) would open" in dry and "opened" not in dry
    real = cli_leave._pass_text(_pass(ws, procs=[]))
    assert "1 ticket(s) opened" in real and "would open" not in real
    res = doctorpass.run_pass(ws, sim={**FINE, "procs": []}, apply=False, cleanup=False)
    none_new = cli_leave._pass_text(res, dry_run=True)  # the problem has its ticket already
    assert "0 ticket(s) would open, 1 already open" in none_new and "opened" not in none_new


def test_problem_tickets_go_under_the_parent_when_set(ws):
    parent = tickets.create(ws, "Machine health", "human:owner")
    doctorpass.save_setup(ws, {**SETUP, "parent": parent["key"]})
    tid = _pass(ws, procs=[])["opened"][0]["ticket"]
    assert tickets.load(ws, tid)["parent"] == parent["id"]


# ------------------------------------------------------------------ full disk


def test_full_disk_holds_helpers_and_lets_go_only_when_it_held_them(ws):
    res = _pass(ws, disk_free_gb=8)
    assert res["hold"] == "paused" and brake.paused(ws)["by"] == doctorpass.BY
    assert "Disk almost full: 8 GB free" in _titles(ws)
    assert _pass(ws, disk_free_gb=11)["hold"] is None and brake.paused(ws)  # between hold and resume: stays
    assert _pass(ws, disk_free_gb=13)["hold"] == "resumed" and brake.paused(ws) is None


def test_the_pause_it_lifts_itself_names_the_health_check(ws, run):
    """ORCH-5636: `orch status` said 'turned back on by unknown' after the health check lifted its pause."""
    _pass(ws, disk_free_gb=8)
    assert _pass(ws, disk_free_gb=13)["hold"] == "resumed"
    rec = brake.resumed(ws)
    assert rec["by"] == doctorpass.BY and rec["paused_by"] == doctorpass.BY
    out = run("status")[1]
    assert f"Automation was turned back on by {doctorpass.BY} on " in out and "by unknown" not in out


def test_a_person_s_pause_is_never_lifted(ws):
    brake.pause(ws, "human:owner", "holiday")
    assert _pass(ws, disk_free_gb=8)["hold"] is None
    assert _pass(ws, disk_free_gb=50)["hold"] is None and brake.paused(ws)["by"] == "human:owner"


def test_warning_without_hold_between_the_limits(ws):
    res = _pass(ws, disk_free_gb=15)
    assert res["problems"] == ["disk"] and res["hold"] is None and brake.paused(ws) is None


# ------------------------------------------------------------------ the schedule


def test_due_after_every_min_and_soon_starts_one_background_pass(ws, monkeypatch):
    assert doctorpass.due(ws)
    _pass(ws)
    assert not doctorpass.due(ws)
    assert doctorpass.due(ws, now=time.time() + 15 * 60 + 1)
    started = []
    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK")
    monkeypatch.setattr(doctorpass.subprocess, "Popen", lambda argv, **kw: started.append((argv, kw)))
    later = time.time() + 16 * 60
    assert doctorpass.soon(ws, now=later)
    assert not doctorpass.soon(ws, now=later + 5)  # at most once a minute
    assert len(started) == 1 and started[0][0][-3:] == ["doctor", "pass", "--json"]
    assert started[0][1]["env"]["ORCH_ROOT"] == str(ws)


def test_soon_does_nothing_without_a_setup(proj, run, monkeypatch):
    assert run("init")[0] == 0
    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK")
    monkeypatch.setattr(doctorpass.subprocess, "Popen", lambda *a, **k: pytest.fail("started"))
    assert doctorpass.soon(proj) is False


def test_the_schedule_ignores_ticket_status_and_pause(ws, monkeypatch):
    """No ticket or repeat carries the checks: all tickets closed and automation paused, a pass is due."""
    t = tickets.create(ws, "Old keeper ticket", "human:owner")
    tickets.set_status(ws, t["id"], "dropped", "human:owner")
    brake.pause(ws, "human:owner")
    assert doctorpass.due(ws)


def test_doctor_shows_when_the_scheduled_checks_stopped(ws, run, monkeypatch):
    from orch import cli_diag

    many = [{"name": f"c{i}", "verdict": "ok", "fact": "fine"} for i in range(5)]
    monkeypatch.setattr(cli_diag, "inspect", lambda root: {"checks": many})
    _pass(ws)
    d = json.loads(run("doctor", "--json")[1])
    assert [r["name"] for r in d["checks"]].count("scheduled checks") == 1  # once, whatever the run checks
    row = next(r for r in d["checks"] if r["name"] == "scheduled checks")
    assert row["ok"]
    old = doctorpass.last(ws)
    old["last_pass"]["at"] = "2020-01-01T00:00:00Z"
    doctorpass.net.write_json(doctorpass._path(ws), old)
    d = json.loads(run("doctor", "--json")[1])
    row = next(r for r in d["checks"] if r["name"] == "scheduled checks")
    assert not row["ok"] and row["next"] == "Run: orch start"


def test_pass_cli_with_simulate(ws, run, tmp_path):
    f = tmp_path / "sim.json"
    f.write_text(json.dumps({**FINE, "procs": []}))
    code, out, _ = run("doctor", "pass", "--simulate", str(f), "--json")
    d = json.loads(out)
    assert code == 0 and d["problems"] == ["proc-guard"] and d["opened"][0]["ticket"]


# ------------------------------------------------------------------ clean-up


def _git(*a, cwd):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


# Windows CPython has no lutimes: follow_symlinks=False raises NotImplementedError there, so a link's own
# time is left alone and its target gets the age (the target is aged anyway when it sits inside the copy).
_NOFOLLOW = {"follow_symlinks": False} if os.utime in os.supports_follow_symlinks else {}


def _age(path: Path, hours: float):
    t = time.time() - hours * 3600
    for p in [path, *path.rglob("*")]:
        os.utime(p, (t, t), **_NOFOLLOW)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repository with an origin/develop and three copies: merged and idle, changed, and merged but busy."""
    # Windows: safegit trusts the running python as `true` only outside the current folder, and the test
    # python sits in the project's .venv. Run from the temp folder (orch itself never runs from its venv).
    monkeypatch.chdir(tmp_path)
    origin = tmp_path / "origin.git"
    _git("init", "-q", "--bare", "-b", "develop", str(origin), cwd=tmp_path)
    main = tmp_path / "main"
    _git("clone", "-q", str(origin), str(main), cwd=tmp_path)
    for k, v in (("user.email", "t@example.com"), ("user.name", "t")):
        _git("config", k, v, cwd=main)
    (main / "a.txt").write_text("a")
    _git("add", ".", cwd=main)
    _git("commit", "-q", "-m", "a", cwd=main)
    _git("push", "-q", "origin", "HEAD:develop", cwd=main)
    copies = tmp_path / "copies"
    copies.mkdir()
    for name in ("done", "dirty", "fresh"):
        _git("worktree", "add", "-q", str(copies / name), "-b", name, "origin/develop", cwd=main)
    (copies / "dirty" / "new.txt").write_text("x")
    for name in ("done", "dirty"):
        _age(copies / name, 5)
    build = copies / "dirty" / "target"
    build.mkdir()
    (build / "CACHEDIR.TAG").write_text("cache tag")
    _age(copies / "dirty", 30)
    return main, copies


def test_clean_removes_only_finished_idle_copies(repo, tmp_path, monkeypatch):
    main, copies = repo
    monkeypatch.setattr(doctorpass, "process_dirs", lambda: [])
    cfg = doctorpass.clean_setup({"clean": {"repos": [str(main)], "worktree_roots": [str(copies)]}})
    listed = doctorpass.clean(cfg, apply=False)
    assert any("would remove finished copy" in x and x.split()[4].endswith("done") for x in listed), listed
    assert (copies / "done").is_dir()
    done = doctorpass.clean(cfg, apply=True)
    assert not (copies / "done").exists()
    assert (copies / "dirty" / "new.txt").is_file() and (copies / "fresh").is_dir()  # changed / recent: kept
    assert not (copies / "dirty" / "target").exists() and any("build output" in x for x in done)


def test_clean_keeps_a_copy_a_process_works_in(repo, monkeypatch):
    main, copies = repo
    monkeypatch.setattr(doctorpass, "process_dirs", lambda: [str((copies / "done").resolve() / "sub")])
    cfg = doctorpass.clean_setup({"clean": {"repos": [str(main)], "worktree_roots": [str(copies)]}})
    doctorpass.clean(cfg, apply=True)
    assert (copies / "done").is_dir()


def test_in_use_matches_the_folder_and_below_only():
    base = os.path.join(os.sep, "w", "copies", "done")
    assert doctorpass._in_use(Path(base), [base, os.path.join(os.sep, "other")])
    assert doctorpass._in_use(Path(base), [os.path.join(base, "sub", "deep")])
    assert not doctorpass._in_use(Path(base), [base + "-2", os.path.join(os.sep, "w", "copies")])


def test_clean_keeps_everything_when_process_folders_are_unknown(repo, monkeypatch):
    main, copies = repo
    monkeypatch.setattr(doctorpass, "process_dirs", lambda: None)
    cfg = doctorpass.clean_setup({"clean": {"repos": [str(main)], "worktree_roots": [str(copies)]}})
    doctorpass.clean(cfg, apply=True)
    assert (copies / "done").is_dir()


def test_clean_removes_old_mktemp_test_folders_only(tmp_path):
    root = tmp_path / "tests"
    root.mkdir()
    old, new, named, gitty = root / "o104.AbC1", root / "o104.XyZ2", root / "keepme", root / "x.Gh3j"
    for d in (old, new, named, gitty):
        (d / "deep").mkdir(parents=True)
    (gitty / ".git").mkdir()
    for d in (old, named, gitty):
        _age(d, 30)
    cfg = doctorpass.clean_setup({"clean": {"test_roots": [str(root)]}})
    doctorpass.clean(cfg, apply=True)
    assert not old.exists() and new.is_dir() and named.is_dir() and gitty.is_dir()


def test_clean_works_without_the_du_program(tmp_path, monkeypatch):
    """Windows has no `du`: the size falls back to a walk and the clean-up still removes (ORCH-253)."""
    root = tmp_path / "tests"
    old = root / "o104.AbC1"
    (old / "deep").mkdir(parents=True)
    (old / "deep" / "f.bin").write_bytes(b"x" * 5000)
    _age(old, 30)
    assert doctorpass._du(old) >= 5000
    real = subprocess.run

    def no_du(args, *a, **k):
        if args[0] == "du":
            raise FileNotFoundError(2, "The system cannot find the file specified")
        return real(args, *a, **k)

    monkeypatch.setattr(doctorpass.subprocess, "run", no_du)
    assert doctorpass._du(old) == 5000
    cfg = doctorpass.clean_setup({"clean": {"test_roots": [str(root)]}})
    assert doctorpass.clean(cfg, apply=True) == [f"removed test folder {old} (0 MB)"]
    assert not old.exists()


# ------------------------------------------------------------------ by hand: temp folders and processes


def test_remove_temp_only_own_mktemp_paths(proj, run, tmp_path, monkeypatch):
    assert run("init")[0] == 0
    tmp = tmp_path / "tmproot"
    tmp.mkdir()
    monkeypatch.setattr(doctorpass.tempfile, "gettempdir", lambda: str(tmp))
    mine = tmp / "lane.Ab12"
    (mine / "x").mkdir(parents=True)
    plain = tmp / "important"
    plain.mkdir()
    deep = mine / "x" / "a.Bc34"
    deep.mkdir()
    link = tmp / "link.Cd56"
    link.symlink_to(plain)
    res = {
        r["path"]: r
        for r in doctorpass.remove_temp(proj, [str(plain), str(deep), str(link), str(mine) + "/"])
    }
    assert res[str(plain)]["result"] == "refused" and plain.is_dir()
    assert res[str(deep)]["result"] == "refused"
    assert res[str(link)]["result"] == "refused" and link.is_symlink()
    assert res[str(mine) + "/"]["result"] == "removed" and not mine.exists()


def test_remove_temp_refuses_the_folder_you_stand_in(proj, run, tmp_path, monkeypatch):
    assert run("init")[0] == 0
    tmp = tmp_path / "tmproot"
    here = tmp / "lane.Ab12" / "sub"
    here.mkdir(parents=True)
    monkeypatch.setattr(doctorpass.tempfile, "gettempdir", lambda: str(tmp))
    monkeypatch.chdir(here)
    assert doctorpass.remove_temp(proj, [str(tmp / "lane.Ab12")])[0]["result"] == "refused"


def test_remove_temp_cli_exits_1_on_a_refusal(proj, run, tmp_path):
    assert run("init")[0] == 0
    code, out, _ = run("doctor", "remove-temp", str(tmp_path))
    assert code == 1 and "refused" in out


def _orphan(code: str) -> int:
    """A process that is not our child (as in real use): its parent shell exits at once, so it is never a
    zombie of the test that would still answer kill -0."""
    out = subprocess.run(
        ["sh", "-c", f'{sys.executable} -c "{code}" >/dev/null 2>&1 & echo $!'],
        capture_output=True,
        text=True,
    )
    return int(out.stdout.strip())


def _gone(pid: int) -> bool:
    return not doctorpass._alive(pid)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_stop_pids_stops_exactly_the_given_processes():
    keep = _orphan("import time; time.sleep(60)")
    stop = _orphan("import time; time.sleep(60)")
    try:
        res = doctorpass.stop_pids([str(stop), f"{keep} {stop}", "abc", str(os.getpid())])
        assert [r["result"] for r in res] == ["stopped", "refused", "refused", "refused"]
        assert _gone(stop) and not _gone(keep)
        assert doctorpass.stop_pids([str(stop)])[0]["result"] == "not running"
    finally:
        doctorpass.stop_pids([str(keep)], wait=1)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_stop_pids_kills_one_that_ignores_term():
    pid = _orphan("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)")
    time.sleep(0.5)  # the handler is set
    res = doctorpass.stop_pids([str(pid)], wait=0.4)
    assert res[0]["result"] == "stopped" and _gone(pid)


def test_stop_never_asks_with_signal_0_on_windows(monkeypatch):
    """On Windows `os.kill(pid, 0)` is no question: signal 0 is Ctrl+C there, sent to the console orch itself
    runs in. `orch doctor stop` asks the way every other part of orch does (services.pid_alive)."""
    from orch import services

    sent, asked = [], []
    monkeypatch.setattr(doctorpass, "_WINDOWS", True, raising=False)
    monkeypatch.setattr(doctorpass.os, "kill", lambda pid, sig: sent.append((pid, sig)))
    monkeypatch.setattr(services, "pid_alive", lambda pid: asked.append(pid) or len(asked) == 1)
    res = doctorpass.stop_pids(["4242"], wait=0.1, sleep=lambda s: None)
    assert res == [{"pid": "4242", "result": "stopped"}]
    assert sent == [(4242, signal.SIGTERM)]


def test_at_is_utc_text(ws):
    at = _pass(ws)["at"]
    assert datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) <= datetime.now(UTC)


def test_a_failing_address_shows_only_its_host_on_the_ticket(ws):
    doctorpass.save_setup(
        ws, {**SETUP, "urls": [{"name": "h", "label": "Health", "url": "https://x.example/t0k3n/h"}]}
    )
    tid = _pass(ws, http={"https://x.example/t0k3n/h": 500})["opened"][0]["ticket"]
    note = tickets.load(ws, tid)["note"]
    assert "x.example gave 500" in note and "t0k3n" not in note


def test_a_last_pass_in_the_future_is_not_believed(ws, run):
    _pass(ws)
    old = doctorpass.last(ws)
    old["last_pass"]["at"] = "2099-01-01T00:00:00Z"
    doctorpass.net.write_json(doctorpass._path(ws), old)
    assert doctorpass.due(ws)
    d = json.loads(run("doctor", "--json")[1])
    assert not next(r for r in d["checks"] if r["name"] == "scheduled checks")["ok"]


@pytest.mark.parametrize("tool", [None, "claude"])
def test_setup_is_a_person_s_step(ws, run, tmp_path, monkeypatch, tool):
    f = tmp_path / "s.json"
    f.write_text(json.dumps(SETUP))
    monkeypatch.setattr(tickets, "agent_tool", lambda: tool)
    monkeypatch.setattr(tickets, "attended", lambda: False)  # None: an unattended script
    assert run("doctor", "setup", str(f))[0] == 2
    assert run("doctor", "setup", "--off")[0] == 2 and doctorpass.setup(ws)
    assert run("doctor", "setup")[0] == 0  # showing it is fine


def test_build_output_behind_a_link_is_never_removed(repo, tmp_path, monkeypatch):
    main, copies = repo
    outside = tmp_path / "elsewhere"
    (outside / "target").mkdir(parents=True)
    (outside / "target" / "CACHEDIR.TAG").write_text("cache tag")
    (copies / "dirty" / "relay").symlink_to(outside, target_is_directory=True)
    _age(copies / "dirty", 30)
    monkeypatch.setattr(doctorpass, "process_dirs", lambda: [])
    cfg = doctorpass.clean_setup({"clean": {"repos": [str(main)], "worktree_roots": [str(copies)]}})
    doctorpass.clean(cfg, apply=True)
    assert (outside / "target" / "CACHEDIR.TAG").is_file()


# ------------------------------------------------------------------ repeats that stopped (ORCH-119)

NOW = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)


def _rep(tid, next_run, last_run=None, status="open", **more):
    a = {"recurring": True, "cron": "*/15 * * * *", "next_run": next_run, **more}
    if last_run:
        a["last_run"] = last_run
    return {"id": tid, "key": "DM1-9", "title": "Demo update", "status": status, "ext": {"automation": a}}


def test_a_repeat_late_by_more_than_its_slack_is_overdue():
    on_time = _rep("t_a", "2026-11-17T11:45:00Z", "2026-11-17T11:30:00Z")  # 15 min late: fine
    late = _rep("t_b", "2026-11-17T11:30:00Z", "2026-11-17T11:15:00Z")  # 30 min late, last run 45 min ago
    got = doctorpass.overdue_repeats([on_time, late], NOW, 30)
    assert [r["ticket"] for r in got] == ["t_b"]


def test_a_slow_repeat_gets_one_interval_capped_at_a_day():
    hourly = _rep("t_h", "2026-11-17T11:00:00Z", "2026-11-17T10:00:00Z")  # 1 h late, 1 h interval: overdue
    weekly = _rep("t_w", "2026-11-16T13:00:00Z", "2026-11-09T13:00:00Z")  # 23 h late: not yet
    weekly_late = _rep("t_x", "2026-11-16T11:00:00Z", "2026-11-09T11:00:00Z")  # a day late: overdue
    hourly_ok = _rep("t_k", "2026-11-17T11:30:00Z", "2026-11-17T10:30:00Z")  # 30 min late of an hour
    got = doctorpass.overdue_repeats([hourly, weekly, weekly_late, hourly_ok], NOW, 30)
    assert sorted(r["ticket"] for r in got) == ["t_h", "t_x"]


def test_paused_closed_unplanned_and_not_repeating_are_left_out():
    old = "2026-11-10T00:00:00Z"
    rows = [
        _rep("t_p", old, paused=True),
        _rep("t_d", old, status="dropped"),
        _rep("t_n", None),
        {"id": "t_r", "status": "open", "ext": {"automation": {"cron": "* * * * *", "last_run": old}}},
        _rep("t_f", "not a time"),
        {"id": "t_plain", "status": "open"},
        _rep("t_done", old, status="done"),  # a finished repeat still runs again: counted
    ]
    assert [r["ticket"] for r in doctorpass.overdue_repeats(rows, NOW, 30)] == ["t_done"]


def test_a_repeat_that_was_switched_off_is_not_stopped(ws, monkeypatch):
    """ORCH-2356: a repeat turned off on purpose still carried its old time plan, and the health check opened
    a "Repeat stopped" ticket for it every 15 minutes. The add-on's own ticket data schema says which field
    switches its repeat off (x-orch-off); the core names no field of an add-on."""
    from orch import addons

    schema = {
        "properties": {
            "paused": {"type": "boolean", "x-orch-off": True},
            "recurring": {"type": "boolean", "x-orch-off": False},
            "cron": {"type": "string"},
        }
    }
    asked: list[str] = []
    monkeypatch.setattr(addons, "active_ext_schema", lambda root, name: asked.append(name) or schema)
    old = "2026-11-17T08:00:00Z"
    rows = [
        _rep("t_off", old, old, status="done", recurring=False),
        _rep("t_off2", old, old, recurring=False),
        _rep("t_on", old, old),
    ]
    assert [r["ticket"] for r in doctorpass.overdue_repeats(rows, NOW, 30, ws)] == ["t_on"]
    assert asked == ["automation"]  # the schema is read once, not per ticket
    # an add-on that is not on here (no schema) or declares no off switch: counted as before
    monkeypatch.setattr(addons, "active_ext_schema", lambda root, name: None)
    assert [r["ticket"] for r in doctorpass.overdue_repeats(rows, NOW, 30, ws)] == ["t_off", "t_off2", "t_on"]


def test_a_repeat_whose_add_on_started_it_after_the_planned_time_is_not_stopped(ws):
    """ORCH-395: the add-on started the 23:00 run but its last/next run write was lost; the run shows."""
    planned = "2026-11-17T10:00:00Z"
    ran = _rep("t_ran", planned, "2026-11-17T09:45:00Z")
    ran["history"] = [
        {"at": "2026-11-17T09:45:10Z", "by": "agent:automation", "text": "Set ext.automation"},
        {"at": "2026-11-17T10:00:31Z", "by": "agent:automation", "text": "Automation started an agent run"},
        {"at": "2026-11-17T10:20:00Z", "by": "agent:claude", "text": "Check c1 done"},
    ]
    other = _rep("t_other", planned, "2026-11-17T09:45:00Z")  # only someone else wrote after the planned time
    other["history"] = [
        {"at": "2026-11-17T09:45:10Z", "by": "agent:automation", "text": "Set ext.automation"},
        {"at": "2026-11-17T10:20:00Z", "by": "human:owner", "text": "Edited note"},
    ]
    assert [r["ticket"] for r in doctorpass.overdue_repeats([ran, other], NOW, 30, ws)] == ["t_other"]


def test_the_pass_opens_one_ticket_for_a_stopped_repeat(ws):
    rows = [_rep("t_b", "2026-11-17T11:00:00Z", "2026-11-17T10:45:00Z")]
    res = doctorpass.run_pass(ws, sim={**FINE, "repeats": rows}, cleanup=False, now=NOW)
    assert res["problems"] == ["repeat-t_b"]
    assert _titles(ws) == ["Repeat stopped: Demo update"]
    t = tickets.load(ws, res["opened"][0]["ticket"])
    assert "2026-11-17 11:00 UTC" in t["note"] and "2026-11-17 10:45 UTC" in t["note"]
    again = doctorpass.run_pass(ws, sim={**FINE, "repeats": rows}, cleanup=False, now=NOW)
    assert again["opened"] == [] and len(_titles(ws)) == 1


def test_the_pass_reads_repeats_from_the_real_tickets(ws):
    t = tickets.create(ws, "Report watcher", "human:owner")
    a = {"recurring": True, "cron": "*/15 * * * *", "next_run": "2026-11-17T10:00:00Z"}
    tickets.ext_set(ws, t["id"], "automation", json.dumps(a), "human:owner")
    res = doctorpass.run_pass(ws, sim=FINE, cleanup=False, now=NOW)
    assert res["problems"] == [f"repeat-{t['id']}"]
    later = datetime(2026, 11, 17, 10, 10, tzinfo=UTC)  # before the planned time passed long: nothing
    assert doctorpass.checks(doctorpass.setup(ws), doctorpass.Probes(ws, FINE, later), {}) == []


def test_no_repeat_counts_as_stopped_while_automation_is_paused(ws):
    """ORCH-2404: while `orch pause` was on (28 Nov - 2 Dec, several hours each time) no repeat ran, as the
    pause says, and every pass called each repeat stopped and opened "Repeat stopped" tickets. The pause is
    the cause and the person set it: no repeat counts as stopped while it is on, and the check comes back
    after `orch resume`."""
    from orch import brake

    rows = [_rep("t_b", "2026-11-17T11:00:00Z", "2026-11-17T10:45:00Z")]
    brake.pause(ws, "human:owner")
    res = doctorpass.run_pass(ws, sim={**FINE, "repeats": rows}, cleanup=False, now=NOW)
    assert res["problems"] == [] and _titles(ws) == []
    brake.resume(ws, "human:owner")
    res = doctorpass.run_pass(ws, sim={**FINE, "repeats": rows}, cleanup=False, now=NOW)
    assert res["problems"] == ["repeat-t_b"]


def test_late_min_comes_from_the_setup(ws):
    doctorpass.save_setup(ws, {**SETUP, "repeats": {"late_min": 120}})
    rows = [_rep("t_b", "2026-11-17T11:00:00Z", "2026-11-17T10:45:00Z")]  # 1 h late < 2 h
    assert doctorpass.run_pass(ws, sim={**FINE, "repeats": rows}, cleanup=False, now=NOW)["problems"] == []


# ------------------------------------------------------------------ weekly account use (ORCH-119)

ACC = {"command": ["cswap", "list", "--json"], "cap_pct": 95}


def _switcher(*pcts):
    return {
        "schemaVersion": 1,
        "accounts": [
            {"number": i, "usage": {"sevenDay": {"pct": p, "resetsAt": f"2026-11-1{8 + i}T20:00:00+00:00"}}}
            for i, p in enumerate(pcts)
        ],
    }


def test_week_use_reads_both_shapes_and_skips_the_rest():
    assert [w["pct"] for w in doctorpass.week_use(_switcher(100.0, 96))] == [100.0, 96.0]
    own = {"accounts": [{"week_pct": 97, "week_resets_at": "2026-11-18T20:00:00Z"}, {"week_pct": "x"}]}
    assert [w["pct"] for w in doctorpass.week_use(own)] == [97.0]
    assert doctorpass.week_use([{"week_pct": 50, "disabled": True}, {"usage": None}, 3]) == []
    assert doctorpass.week_use(None) == [] and doctorpass.week_use("text for people") == []


def test_every_account_used_up_opens_one_ticket(ws):
    doctorpass.save_setup(ws, {**SETUP, "accounts": ACC})
    res = _pass(ws, accounts=_switcher(100.0, 95.0))
    assert res["problems"] == ["accounts-week"]
    t = tickets.load(ws, res["opened"][0]["ticket"])
    assert t["title"] == "Every account has used up its week"
    assert "100%, 95%" in t["note"] and "2026-11-18 20:00 UTC" in t["note"]


def test_one_account_with_room_or_no_reading_is_no_problem(ws):
    doctorpass.save_setup(ws, {**SETUP, "accounts": ACC})
    assert _pass(ws, accounts=_switcher(100.0, 94.0))["problems"] == []
    assert _pass(ws, accounts=None)["problems"] == []
    assert _pass(ws, accounts={"accounts": []})["problems"] == []


def test_without_an_account_command_nothing_is_read(ws):
    assert "accounts" not in doctorpass.setup(ws)
    assert _pass(ws, accounts=_switcher(100.0))["problems"] == []


def test_the_account_command_runs_without_a_shell(ws, tmp_path):
    out = tmp_path / "use.json"
    out.write_text(json.dumps({"accounts": [{"week_pct": 99}, {"week_pct": 98}]}))
    code = f"import sys; sys.stdout.write(open({str(out)!r}).read())"
    doctorpass.save_setup(ws, {**SETUP, "accounts": {"command": [sys.executable, "-c", code]}})
    p = doctorpass.Probes(ws, FINE)
    assert [
        w["pct"] for w in doctorpass.week_use(p.accounts(doctorpass.setup(ws)["accounts"]["command"]))
    ] == [
        99.0,
        98.0,
    ]
    assert p.accounts(["no-such-command-orch-119"]) is None
    assert (
        p.accounts([sys.executable, "-c", "print('Account 1: 99%')"]) is None
    )  # text for people is not read
    assert p.accounts([sys.executable, "-c", "raise SystemExit(3)"]) is None


@pytest.mark.parametrize(
    "bad",
    [
        {"accounts": {"command": "cswap list --json"}},
        {"accounts": {"command": []}},
        {"accounts": {"command": ["cswap"], "cap_pct": 0}},
        {"accounts": {"command": ["cswap"], "other": 1}},
        {"repeats": {"late_min": 1}},
        {"repeats": {"every": 5}},
    ],
)
def test_a_bad_repeats_or_accounts_setup_is_refused(bad):
    with pytest.raises(doctorpass.Refused):
        doctorpass.clean_setup({**SETUP, **bad})
