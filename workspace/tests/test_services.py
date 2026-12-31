"""orch start / stop / status: background processes of active add-ons, registry of running workspaces."""

import contextlib
import io
import json
import os
import subprocess
import sys

import pytest
from test_addons import install, make_addon, uv_calls  # noqa: F401  (fixture)

from orch import addons, cli_status, diag, hider, services, skills

NO_WIN_LINKS = pytest.mark.skipif(os.name == "nt", reason="file symlinks need admin rights on Windows")

SVC_MAIN = """\
import json, os, sys
from pathlib import Path
f = Path(os.environ["ORCH_ROOT"], "svc.txt")
cmd = sys.argv[1]
if cmd == "start":
    if Path(os.environ["ORCH_ROOT"], "fail.txt").exists():
        said = Path(os.environ["ORCH_ROOT"], "fail.txt").read_text(encoding="utf-8")
        print("Refused: " + (said if len(said) > 1 else "port is busy\x1b]0;evil\x07"), file=sys.stderr)
        sys.exit(2)
    f.write_text("on", encoding="utf-8")
    pref = os.environ.get("ORCH_PREFERRED_PORT", "-")
    Path(os.environ["ORCH_ROOT"], "pref.txt").write_text(pref, encoding="utf-8")
    bad = Path(os.environ["ORCH_ROOT"], "bad.json")
    over = json.loads(bad.read_text(encoding="utf-8")) if bad.exists() else {}
    print(json.dumps({"running": True, "pid": int(os.environ["TEST_ALIVE_PID"]), "url": "http://127.0.0.1:18420",
                      **over}))
elif cmd == "stop":
    if Path(os.environ["ORCH_ROOT"], "stuck.txt").exists():  # a stop Windows refused (ORCH-3361)
        print(json.dumps({"stopped": False, "error": "The service could not be stopped. Try again."}))
        sys.exit(1)
    was = f.exists()
    f.unlink(missing_ok=True)
    print(json.dumps({"stopped": was}))
elif cmd == "status":
    on = {"pid": int(os.environ["TEST_ALIVE_PID"]), "url": "http://127.0.0.1:18420"} if f.exists() else {}
    print(json.dumps({"running": f.exists(), **on}))
    sys.exit(0 if on else 1)
"""


@pytest.fixture
def svc(proj, run, tmp_path, monkeypatch, request):
    """Add-on 'hello' with a background service, plus 'quiet' without one; both on in proj."""
    request.getfixturevalue("uv_calls")
    monkeypatch.setenv(
        "TEST_ALIVE_PID", str(os.getpid())
    )  # a pid that stays alive (getppid is a launcher on Windows)
    folder = make_addon(tmp_path / "s", bg=True)
    (folder / "src/orch_hello/__main__.py").write_text(SVC_MAIN, encoding="utf-8")
    quiet = make_addon(tmp_path / "q", name="quiet")
    for f in (folder, quiet):
        monkeypatch.syspath_prepend(str(f / "src"))
    monkeypatch.setenv("PYTHONPATH", f"{folder / 'src'}{__import__('os').pathsep}{quiet / 'src'}")
    monkeypatch.setattr(addons, "_entry_points", lambda: {"hello": "orch_hello", "quiet": "orch_quiet"})
    # these tests start the services themselves: the start right after an add (tested on its own) stays out
    monkeypatch.setattr(addons, "_start_added", lambda root, names: [])
    assert run("init")[0] == 0
    install(run, folder)
    install(run, quiet)
    return folder


def _second(run, monkeypatch, tmp_path, folder, name="other"):
    ws = tmp_path.parent / f"{tmp_path.name}-{name}" / name  # outside proj (proj is tmp_path)
    ws.mkdir(parents=True)
    monkeypatch.chdir(ws)
    assert run("init")[0] == 0
    install(run, folder)
    return ws


def test_start_starts_only_background_addons_and_records_them(svc, proj, run):
    code, out, err = run("start")
    assert code == 0, err
    assert f"Started in {proj.name}:" in out and "hello" in out and "http://127.0.0.1:18420" in out
    assert "quiet" not in out
    assert (proj / "svc.txt").exists()
    reg = json.loads(services.running_path().read_text(encoding="utf-8"))
    assert [(e["workspace"], e["name"], e["addon"]) for e in reg] == [
        (str(proj.resolve()), proj.name, "hello")
    ]
    code, out, _ = run("status", "--json")
    assert json.loads(out) == [
        {
            "workspace": str(proj.resolve()),
            "name": proj.name,
            "addons": [
                {
                    "addon": "hello",
                    "name": "hello",
                    "running": True,
                    "since": reg[0]["started_at"],
                    "last_seen": json.loads(out)[0]["addons"][0]["last_seen"],
                    "pid": reg[0]["pid"],
                    "url": "http://127.0.0.1:18420",
                }
            ],
            "icon": None,
            "color": None,
        }
    ]
    # ORCH-4116: the entry names the orch install that started it, so an update from another install (a
    # throwaway test one) lists it instead of restarting it onto its own build
    assert reg[0]["install"] == services.install_id()
    run("start")  # again: one entry, not two
    again = json.loads(services.running_path().read_text(encoding="utf-8"))
    assert len(again) == 1 and again[0]["install"] == services.install_id()


def test_start_with_a_name_starts_that_addon_only(svc, proj, run, monkeypatch):
    """ORCH-5049: Start on one add-on must not bring back another one that was stopped on purpose."""
    calls = []
    real = services._services
    monkeypatch.setattr(services, "_services", lambda root: {**real(root), "zother": {"background": True}})
    call = services._call

    def fake(root, name, m, sub, *a, **k):
        calls.append((name, sub))
        return call(root, name, m, sub, *a, **k) if name == "hello" else {"running": False}

    monkeypatch.setattr(services, "_call", fake)
    code, out, err = run("start", "hello", "--no-open")
    assert code == 0, err
    assert calls == [("hello", "start")] and "zother" not in out
    calls.clear()
    code, _, err = run("start", "quiet")  # on here, but nothing of it runs in the background
    assert code == 2 and "orch status" in err and calls == []
    # the Linux service starts every add-on, so it never goes with a name
    code, _, err = run("start", "hello", "--install-service", "--no-open")
    assert code == 2 and "without a name" in err and calls == []


def test_start_json_and_failure(svc, proj, run):
    (proj / "fail.txt").write_text("x", encoding="utf-8")
    code, out, err = run("start", "--json")
    assert code == 2 and "hello did not start" in err
    data = json.loads(out)  # one document (ORCH-5109)
    assert "hello did not start" in data["error"]
    assert data["addons"] == [
        {"addon": "hello", "running": False, "error": "port is busy]0;evil"}
    ]  # control chars gone
    assert services.status() == []


def test_a_failed_start_names_a_next_step_other_than_start(svc, proj, run):
    """ORCH-5109: `orch start` failed with "(see above)" and doctor said "Run: orch start": a circle."""
    (proj / "fail.txt").write_text("x", encoding="utf-8")
    code, out, err = run("start")
    assert code == 2 and "did not start: port is busy" in out
    assert "see above" not in err
    # ORCH-6486: the reason is in the refusal too: an update's log keeps only that line
    assert "hello did not start: port is busy" in err
    assert "orch report problem" in err and "orch addon remove hello" in err


def test_a_crashed_service_with_a_fresh_heartbeat_is_not_running(svc, proj, run):
    """ORCH-5109: after a kill -9 `orch status` said "running (pid None)" for two minutes."""
    assert run("start")[0] == 0
    entries = json.loads(services.running_path().read_text(encoding="utf-8"))
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    entries[0]["pid"] = gone.pid
    services.running_path().write_text(json.dumps(entries), encoding="utf-8")
    beat = proj / ".orch" / "run" / "hello" / "alive"
    beat.parent.mkdir(parents=True, exist_ok=True)
    beat.touch()
    for _ in range(2):  # also once the dead entry is out of the list
        out = run("status")[1]
        assert "not running" in out and "pid None" not in out, out
        assert "background of hello" in run("doctor", "--json")[1]
    beat.touch()  # a loop started by hand: running, with no pid to name
    out = run("status")[1]
    assert "not running" not in out and "running" in out and "pid" not in out, out


def test_a_service_started_by_its_own_command_counts_as_running(svc, proj, run):
    """#6761: `orch hello start` (and `restart`) wrote nothing into the list of running services, so status,
    the health check and Home said "not running" while it ran, and an update never restarted it."""
    from orch import needs

    assert run("hello", "start")[0] == 0
    row = services.workspace_rows(proj)[0]
    assert row["running"] is True and row["pid"] == os.getpid(), row
    assert row["since"] and row["url"] == "http://127.0.0.1:18420"
    assert "not running" not in run("status")[1]
    assert not any(r["id"] == "core:down:hello" for r in needs.core_rows(proj))
    entry = json.loads(services.running_path().read_text(encoding="utf-8"))
    assert run("start")[0] == 0  # the same record as `orch start` writes, and still one
    again = json.loads(services.running_path().read_text(encoding="utf-8"))
    assert [set(e) for e in entry] == [set(e) for e in again] and len(again) == 1


def test_a_restart_by_its_own_command_takes_the_new_process_into_the_list(svc, proj, run):
    """#6761: `orch dashboard restart` ended the listed process, and the new one was in no list."""
    assert run("start")[0] == 0
    entries = json.loads(services.running_path().read_text(encoding="utf-8"))
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    entries[0]["pid"] = gone.pid  # the process the restart ended
    services.running_path().write_text(json.dumps(entries), encoding="utf-8")
    services.note_started(proj, "hello")
    rows = json.loads(services.running_path().read_text(encoding="utf-8"))
    assert [e["pid"] for e in rows] == [os.getpid()]


def test_its_own_start_never_lists_what_does_not_run_or_waits_for_another_start(svc, proj, run, monkeypatch):
    services.note_started(proj, "hello")  # never started: its status says so
    assert services.running() == []
    (proj / "fail.txt").touch()
    assert run("hello", "start")[0] == 2 and services.running() == []
    (proj / "fail.txt").unlink()

    @contextlib.contextmanager
    def busy(timeout=180.0):
        assert timeout <= 10
        raise addons.Refused("Another orch start or stop is still running.")
        yield

    monkeypatch.setattr(services, "locked", busy)
    assert run("hello", "start")[0] == 0  # it runs: a busy list never turns the start into a failure


def test_a_failed_start_keeps_the_record_of_a_program_that_still_runs(svc, proj, run):
    """ORCH-6837: a start call that fails must not drop a live program from the list, else status and the
    health checks call it not running."""
    run("start")
    before = json.loads(services.running_path().read_text(encoding="utf-8"))
    (proj / "fail.txt").write_text("x", encoding="utf-8")
    code, _, err = run("start")
    assert code == 2 and "hello did not start" in err
    assert json.loads(services.running_path().read_text(encoding="utf-8")) == before
    assert [a["addon"] for w in services.status() for a in w["addons"]] == ["hello"]
    logged = [e for e in diag.read_events(proj) if e["ev"] == "services.start_failed"]
    assert [e["kv"] for e in logged] == [{"addon": "hello", "kept": True, "why": "port is busy]0;evil"}]


def test_a_failed_start_drops_the_record_of_a_program_that_is_gone(svc, proj, run):
    run("start")
    entries = json.loads(services.running_path().read_text(encoding="utf-8"))
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    entries[0]["pid"] = gone.pid
    services.running_path().write_text(json.dumps(entries), encoding="utf-8")
    (proj / "fail.txt").write_text("x", encoding="utf-8")
    assert run("start")[0] == 2
    assert services.status() == []


def test_a_failed_start_hides_a_key_before_the_error_is_cut(svc, proj, run):
    """ORCH-6837: cut first, a key across the terminal's 200-character cut would be logged in part."""
    key = "k-" + "9f3a7c1e" * 5
    (proj / "fail.txt").write_text("x" * 180 + key, encoding="utf-8")
    with hider.use_hider(hider.Hider({"api": key})):
        run("start")
    (logged,) = [e for e in diag.read_events(proj) if e["ev"] == "services.start_failed"]
    assert key[:12] not in logged["kv"]["why"] and "[hidden: api]" in logged["kv"]["why"]


def test_start_outside_a_workspace_is_refused(proj, run, tmp_path, monkeypatch):
    out = tmp_path.parent / f"{tmp_path.name}-plain"
    out.mkdir()
    monkeypatch.chdir(out)
    code, _, err = run("start")
    assert code == 2 and "No orch workspace here" in err


def test_nothing_to_start(proj, run):
    run("init")
    code, out, _ = run("start")
    assert code == 0 and "Nothing to start" in out


def test_stop_inside_a_workspace_stops_that_one(svc, proj, run, tmp_path, monkeypatch):
    run("start")
    ws2 = _second(run, monkeypatch, tmp_path, svc)
    run("start")
    monkeypatch.chdir(proj)
    code, out, _ = run("stop")
    assert code == 0 and f"Stopped in {proj.name}: hello" in out
    assert not (proj / "svc.txt").exists() and (ws2 / "svc.txt").exists()
    assert [w["name"] for w in services.status()] == ["other"]


def test_a_failed_stop_says_so_and_keeps_the_record(svc, proj, run):
    """ORCH-3361: the add-on still runs (its stop was refused): orch stop must not say "nothing was running"
    nor forget it, so orch status still shows it and the next orch stop tries again."""
    run("start")
    (proj / "stuck.txt").write_text("x", encoding="utf-8")
    code, out, _ = run("stop")
    assert code == 1
    assert "nothing was running" not in out
    assert f"Could not stop hello in {proj.name}: The service could not be stopped. Try again." in out
    assert [a["addon"] for w in services.status() for a in w["addons"]] == ["hello"]
    code, out, _ = run("stop", "--json")
    assert code == 1
    assert json.loads(out)[0]["addons"] == [
        {
            "addon": "hello",
            "stopped": False,
            "error": "The service could not be stopped. Try again.",
        }
    ]
    (proj / "stuck.txt").unlink()
    code, out, _ = run("stop")
    assert code == 0 and f"Stopped in {proj.name}: hello" in out
    assert services.status() == []


def test_a_restart_whose_stop_failed_says_so_and_exits_1(svc, proj, run):
    run("start")
    (proj / "stuck.txt").write_text("x", encoding="utf-8")
    code, out, _ = run("restart")
    assert code == 1 and f"Could not stop hello in {proj.name}:" in out


def test_stop_by_name_path_and_all(svc, proj, run, tmp_path, monkeypatch):
    run("start")
    ws2 = _second(run, monkeypatch, tmp_path, svc)
    run("start")
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    monkeypatch.chdir(outside)
    assert run("stop", "nosuch")[0] == 2
    code, out, _ = run("stop", "other")
    assert code == 0 and not (ws2 / "svc.txt").exists() and (proj / "svc.txt").exists()
    code, out, _ = run("stop", "--all", "--json")
    assert code == 0 and [d["workspace"] for d in json.loads(out)] == [str(proj.resolve())]
    assert not (proj / "svc.txt").exists() and services.status() == []
    code, out, _ = run("status")
    # known workspaces (consent records) are still listed, as "nothing running" (#268)
    assert "nothing running" in out and "hello" not in out


def test_stop_outside_asks_which(svc, proj, run, tmp_path, monkeypatch):
    run("start")
    ws2 = _second(run, monkeypatch, tmp_path, svc)
    run("start")
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    monkeypatch.chdir(outside)
    code, _, err = run("stop")  # no terminal: refused with the non-interactive forms
    assert code == 2 and "orch stop --all" in err

    class Tty(io.StringIO):
        def isatty(self):
            return True

    names = sorted([proj.name, "other"], key=str.lower)
    monkeypatch.setattr(sys, "stdin", Tty(f"{names.index('other') + 1}\n"))
    code, out, _ = run("stop")
    assert code == 0 and "Running workspaces:" in out and "  1  " in out and "  2  " in out
    assert "Stopped in other: hello" in out and not (ws2 / "svc.txt").exists() and (proj / "svc.txt").exists()
    monkeypatch.setattr(sys, "stdin", Tty("\n"))
    code, out, _ = run("stop")
    assert code == 0 and "Nothing was stopped" in out and (proj / "svc.txt").exists()
    monkeypatch.setattr(sys, "stdin", Tty("all\n"))
    assert run("stop")[0] == 0 and services.status() == []


def test_pick_inside_a_workspace(svc, proj, run, monkeypatch):
    run("start")

    class Tty(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr(sys, "stdin", Tty("1\n"))
    code, out, _ = run("stop", "--pick")
    assert code == 0 and "Running workspaces:" in out and not (proj / "svc.txt").exists()


def test_dead_pids_are_pruned(proj):
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    services._save(
        [
            {"workspace": str(proj), "name": "x", "addon": "hello", "pid": p.pid},
            {"workspace": str(proj), "name": "x", "addon": "keep", "pid": __import__("os").getpid()},
        ]
    )
    assert [e["addon"] for e in services.running()] == ["keep"]
    assert len(json.loads(services.running_path().read_text(encoding="utf-8"))) == 1


def test_start_stop_restart_status_are_reserved_names():
    assert {"start", "stop", "restart", "status"} <= addons.RESERVED


def test_restart_stops_then_starts_this_workspace_only(svc, proj, run, tmp_path, monkeypatch):
    run("start")
    ws2 = _second(run, monkeypatch, tmp_path, svc)
    run("start")
    monkeypatch.chdir(proj)
    seen = []
    real_stop = services.stop
    monkeypatch.setattr(services, "stop", lambda root, only=None: seen.append(root) or real_stop(root, only))
    code, out, err = run("restart")
    assert code == 0, err
    assert f"Stopped in {proj.name}: hello" in out and f"Started in {proj.name}:" in out
    assert seen == [proj.resolve()]  # the other workspace is left alone
    assert (proj / "svc.txt").exists() and (ws2 / "svc.txt").exists()
    code, out, _ = run("restart", "--json")
    assert code == 0 and json.loads(out)["addons"][0]["addon"] == "hello"


def test_restart_with_a_settings_file_that_cannot_be_read_stops_nothing(svc, proj, run):
    """ORCH-5110: it stopped everything, then the start refused, so nothing ran any more."""
    run("start")
    cfg = proj / ".orch" / "config.toml"
    good = cfg.read_text(encoding="utf-8") if cfg.exists() else ""
    cfg.write_text("[workspace\n" + good, encoding="utf-8")
    code, out, err = run("restart")
    assert code == 2 and "Stopped" not in out
    assert "line 1 is not valid. Nothing was stopped. Correct line 1" in err
    assert (proj / "svc.txt").exists()
    assert [a["addon"] for w in services.status() for a in w["addons"]] == ["hello"]
    cfg.write_text(good, encoding="utf-8")
    assert run("restart")[0] == 0


def test_restart_outside_a_workspace_is_refused(proj, run, tmp_path, monkeypatch):
    out = tmp_path.parent / f"{tmp_path.name}-plain2"
    out.mkdir()
    monkeypatch.chdir(out)
    code, _, err = run("restart")
    assert code == 2 and "No orch workspace here" in err


@pytest.mark.parametrize(
    "url",
    [
        "http://evil.example:80/",
        "https://127.0.0.1:8420",
        "http://127.0.0.1:8420/\x1b[2J",
        "javascript:alert(1)",
        42,
    ],
)
def test_only_local_urls_are_printed_or_opened(svc, proj, run, monkeypatch, url):
    (proj / "bad.json").write_text(json.dumps({"url": url}), encoding="utf-8")
    # on a Linux server start also names the page about staying on after a restart (ORCH-4979)
    monkeypatch.setattr(cli_status, "restart_hint", lambda **_: None)
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda u: opened.append(u))
    code, out, _ = run("start")
    assert code == 0 and "running (pid " in out and "\x1b" not in out
    # a non-text url (42) is checked by shape: its digits can legitimately occur in a pid or a path
    assert "://" not in out and (not isinstance(url, str) or url not in out)
    assert opened == [] and all("url" not in a for w in services.status() for a in w["addons"])


@pytest.mark.parametrize("pid", [-1, 0, 1, True, "12"])
def test_bad_pids_from_an_addon_are_not_recorded(svc, proj, run, pid):
    (proj / "bad.json").write_text(json.dumps({"pid": pid}), encoding="utf-8")
    assert run("start")[0] == 0
    assert services.status() == []
    assert not any(services.pid_alive(p) for p in (-1, 0, 1))


def test_add_on_error_text_has_no_escape_sequences(svc, proj, run):
    (proj / "fail.txt").write_text("x", encoding="utf-8")
    code, out, err = run("start")
    assert code == 2 and "port is busy" in out and "\x1b" not in out and "\x07" not in out


def test_start_keeps_runtime_files_out_of_git(svc, proj, run):
    run("start")
    assert "run/" in (proj / ".orch/.gitignore").read_text(encoding="utf-8").splitlines()
    assert not (proj / ".gitignore").exists()  # the team's .gitignore is not orch's


@NO_WIN_LINKS
@pytest.mark.parametrize("name", [".orch/.gitignore", "CLAUDE.local.md"])
def test_local_files_never_written_through_a_link(proj, tmp_path, name):

    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    (proj / ".orch").mkdir()
    (proj / name).symlink_to(victim)
    skills.set_block(proj, "orch", "x")
    try:
        skills.apply_agent_files(proj)
    except skills.Refused:
        pass
    assert victim.read_text(encoding="utf-8") == "keep"


@NO_WIN_LINKS
def test_a_link_for_orch_gitignore_makes_orch_refuse_secrets_without_git(proj, tmp_path):
    from orch import net

    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    (proj / ".orch").mkdir()
    (proj / ".orch/.gitignore").symlink_to(victim)
    with pytest.raises(skills.Refused, match="Nothing was stored"):
        net.write_json(proj / ".orch/secrets/x.json", {"t": 1}, True)
    assert victim.read_text(encoding="utf-8") == "keep"


def test_status_says_when_an_addon_is_not_running(svc, proj, run):
    run("start")
    run("stop")
    code, out, _ = run("status", "--json")
    row = json.loads(out)[0]["addons"][0]
    assert row["name"] == "hello" and row["running"] is False and row["since"] is None and row["last_seen"]
    code, out, _ = run("status")
    assert "hello" in out and "not running (last seen just now) - start it: orch start" in out


def test_an_addon_that_is_off_on_purpose_is_not_a_problem(svc, proj, run):
    # owner feedback 14 Nov (W6): sync is off by default; `orch start` left it "not running" and the
    # dashboard asked the person to start it for ever. The add-on says "off is meant": run/<name>/idle.
    from orch import needs

    run("start")
    run("stop")
    assert any(r["id"] == "core:down:hello" for r in needs.core_rows(proj))
    idle = proj / ".orch/run/hello/idle"
    idle.parent.mkdir(parents=True, exist_ok=True)
    idle.write_text("", encoding="utf-8")
    row = json.loads(run("status", "--json")[1])[0]["addons"][0]
    assert row["running"] is False and row["idle"] is True
    assert not any(r["id"] == "core:down:hello" for r in needs.core_rows(proj))
    assert "off here" in run("status")[1]
    run("start")  # running again: the mark does not matter
    row = json.loads(run("status", "--json")[1])[0]["addons"][0]
    assert row["running"] is True and "idle" not in row


def test_start_says_when_a_running_addon_runs_older_files(svc, proj, run, monkeypatch):
    # #1391: a file of the add-on changed by hand while it ran; `orch start` left it on the old code, silently
    import time

    from orch import procs

    started = time.time() - 600
    monkeypatch.setattr(
        procs, "pid_started", lambda pid: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started))
    )
    pkg = svc / "src" / "orch_hello"
    for f in pkg.rglob("*"):
        os.utime(f, (started - 60, started - 60))
    assert run("start")[0] == 0
    code, _out, err = run("start")
    assert code == 0 and "older files" not in err
    cache = pkg / "__pycache__"
    cache.mkdir(exist_ok=True)
    (cache / "x.pyc").write_bytes(b"")  # a compiled cache is not a changed file
    assert "older files" not in run("start")[2]
    (pkg / "__main__.py").write_text(SVC_MAIN + "\n# fixed by hand\n", encoding="utf-8")
    # here the package is its own source folder; a real install is a copy
    addons.record_consent(proj, "hello")
    code, out, err = run("start", "--json")
    assert code == 0, err
    want = f"Warning: hello runs older files than are installed; run orch stop, then orch start, in {proj}"
    assert want in err
    assert "older files" in json.loads(out)["addons"][0]["warning"]


def test_adding_two_addons_leaves_no_older_files_warning(svc, proj, run, tmp_path, monkeypatch):
    # ORCH-3744 (UX audit 10 Dec): every `orch addon add` reinstalls all add-ons. One whose code did not
    # change is not restarted (ORCH-2744), but the reinstall wrote its files again, so `orch start` said "runs
    # older files than are installed; run orch stop, then orch start" though it runs the installed code.
    import time

    from orch import procs

    started = time.time() - 600
    monkeypatch.setattr(
        procs, "pid_started", lambda pid: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started))
    )
    pkg = svc / "src" / "orch_hello"
    for f in pkg.rglob("*"):
        os.utime(f, (started - 60, started - 60))
    assert run("start")[0] == 0

    def reinstall(args):  # what uv does: the same files written again, with new times
        for f in pkg.rglob("*.py"):
            f.write_bytes(f.read_bytes())

    monkeypatch.setattr(addons, "run_uv", reinstall)
    # the detached restart helper waits for this process to end, so it would outlive the test
    monkeypatch.setattr(addons, "_restart_later", lambda *a, **k: None)
    names = {"hello": "orch_hello", "quiet": "orch_quiet"}
    for name in ("alpha", "beta"):
        folder = make_addon(tmp_path / name, name=name)
        monkeypatch.syspath_prepend(str(folder / "src"))
        names[name] = f"orch_{name}"
        monkeypatch.setattr(addons, "_entry_points", lambda: dict(names))
        install(run, folder)
    assert any(f.stat().st_mtime > started for f in pkg.rglob("*.py"))  # the files are newer than the process
    code, out, err = run("start", "--json")
    assert code == 0, err
    assert "older files" not in err and "older files" not in out
    (pkg / "__main__.py").write_text(SVC_MAIN + "\n# fixed by hand\n", encoding="utf-8")
    addons.record_consent(proj, "hello")
    assert "hello runs older files than are installed" in run("start")[2]  # a real change still says it


def test_start_never_calls_a_stopped_addon_running():
    from orch import cli_status

    assert "running" not in cli_status._service_line({"addon": "sync", "running": False, "idle": True})
    assert "off here" in cli_status._service_line({"addon": "sync", "running": False, "idle": True})
    assert "not running" in cli_status._service_line({"addon": "sync", "running": False})
    assert "running (pid 5)" in cli_status._service_line({"addon": "sync", "running": True, "pid": 5})
    # a name longer than the column keeps a space before the text (release 35: 'pull-requestsrunning')
    assert "pull-requests  running (pid 5)" in cli_status._service_line({"addon": "pull-requests", "pid": 5})
    long_bad = cli_status._service_line({"addon": "dashboard-tester", "error": "x"})
    assert "dashboard-tester  did not start" in long_bad
    assert cli_status._service_line({"addon": "sync", "pid": 5}, 15) == "  sync           running (pid 5)"


def test_status_line_says_running_and_how_to_open():
    """ORCH-4900: no address (it only leads to the sign-in page) and no process number."""
    from orch import cli_status

    page = {"addon": "dashboard", "running": True, "pid": 5, "url": "http://127.0.0.1:28849"}
    assert cli_status._status_line(page, 12, True) == "  dashboard   running   open it: orch login"
    assert cli_status._status_line(page, 12) == "  dashboard   running"  # another workspace's page
    assert (
        cli_status._status_line({"addon": "monitor", "url": page["url"]}, 12, True) == "  monitor     running"
    )
    assert "not running" in cli_status._status_line({"addon": "sync", "running": False}, 12, True)
    assert "did not start: x" in cli_status._status_line({"addon": "sync", "error": "x"}, 12, True)


def test_ago_words():
    assert services.ago(None) == "never seen"
    from datetime import UTC, datetime, timedelta

    def at(**kw):
        return (datetime.now(UTC) - timedelta(**kw)).strftime("%Y-%m-%dT%H:%M:%SZ")

    assert services.ago(at(hours=3)) == "3 h ago"
    assert services.ago(at(minutes=10)) == "10 min ago"
    assert services.ago(at(days=3)) == "3 d ago"


def test_restart_reuses_the_last_port(svc, proj, run):
    pref = proj / "pref.txt"
    assert run("start")[0] == 0
    assert pref.read_text() == "-"  # first start: no history
    assert services.last_port(proj, "hello") == 18420
    assert run("stop")[0] == 0
    assert services.last_port(proj, "hello") == 18420  # kept across stop
    assert run("start")[0] == 0
    assert pref.read_text() == "18420"


def test_sticky_port_follows_the_port_it_really_got(svc, proj, run):
    assert run("start")[0] == 0
    run("stop")
    (proj / "bad.json").write_text(json.dumps({"url": "http://127.0.0.1:19999"}), encoding="utf-8")
    assert run("start")[0] == 0  # the old one was taken: the add-on fell back to another
    assert services.last_port(proj, "hello") == 19999
    run("stop")
    (proj / "bad.json").unlink()
    assert run("start")[0] == 0
    assert (proj / "pref.txt").read_text() == "19999"


def test_bad_port_file_is_ignored(svc, proj, run):
    services._ports_path().parent.mkdir(parents=True, exist_ok=True)
    services._ports_path().write_text(json.dumps({services._port_key(proj, "hello"): 22}), encoding="utf-8")
    assert services.last_port(proj, "hello") is None
    services._ports_path().write_text("not json", encoding="utf-8")
    assert services.last_port(proj, "hello") is None
    assert run("start")[0] == 0
    assert (proj / "pref.txt").read_text() == "-"


def test_status_lists_known_workspaces_that_run_nothing(svc, proj, run, tmp_path):
    # #268: the switcher lists the person's known workspaces, not only running ones
    known = tmp_path / "Known"
    (known / ".orch").mkdir(parents=True)
    plain = tmp_path / "NoOrch"
    plain.mkdir()
    gone = tmp_path / "Gone"
    addons._write_consents([{"workspace": str(p)} for p in (known, plain, gone, known)])
    rows = json.loads(run("status", "--json")[1])
    by = {r["name"]: r for r in rows}
    assert by["Known"]["addons"] == [] and by["Known"]["workspace"] == str(known.resolve())
    assert [r["name"] for r in rows].count("Known") == 1
    assert "NoOrch" not in by and "Gone" not in by
    assert rows == sorted(rows, key=lambda r: (r["name"].lower(), r["workspace"]))
    assert "Known" in run("status")[1] and "nothing running" in run("status")[1]


def _sleeper(*args):
    """The pid of a detached process (not this test's child, as the old server is not orch's) whose command
    line ends with these words (Python takes the words after -c as its argv)."""
    code = (
        "import subprocess as s, sys; "
        f"p = s.Popen([sys.executable, '-c', 'import time; time.sleep(60)', *{list(args)!r}], "
        "stdin=s.DEVNULL, stdout=s.DEVNULL, stderr=s.DEVNULL, start_new_session=True); "
        "print(p.pid)"
    )
    pid = int(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout)
    import time

    end = time.time() + 10  # until it shows its own command line (not its parent's, before the exec)
    while time.time() < end and not (services._command_line(pid) or "").endswith(" ".join(args)):
        time.sleep(0.05)
    return pid


def _gone(pid, seconds=5.0):
    import time

    end = time.time() + seconds
    while time.time() < end:
        if not services.pid_alive(pid):
            return True
        time.sleep(0.1)
    return False


@pytest.mark.skipif(os.name == "nt", reason="POSIX command line check; Windows reads it through PowerShell")
def test_an_old_page_server_of_an_addon_that_no_longer_runs_in_the_background_is_stopped(proj, monkeypatch):
    """ORCH-816: after an update Focus has no server; the old one (release 34) still runs and holds its port.
    It is stopped on start, stop and update, only when its own command line names that add-on's server for
    this folder."""
    root = proj.resolve()
    old = _sleeper("-m", "orch_focus", "--dir", str(root), "serve")
    other = _sleeper("-m", "orch_focus", "--dir", str(root) + "2", "serve")  # another folder: never touched
    kept = _sleeper("-m", "orch_lessons", "--dir", str(root), "serve")  # still a background add-on here
    try:
        monkeypatch.setattr(services, "_services", lambda r: {"lessons": {}})
        services._save(
            [
                {"workspace": str(root), "name": root.name, "addon": "focus", "pid": old},
                {"workspace": str(root), "name": root.name, "addon": "notes", "pid": other},
                {"workspace": str(root), "name": root.name, "addon": "lessons", "pid": kept},
            ]
        )
        lines = services._retire(root)
        assert lines == [f"Stopped the old focus page of {root.name}: it is now part of the dashboard."]
        assert _gone(old)
        assert services.pid_alive(other) and services.pid_alive(kept)
        assert [e["addon"] for e in services.running()] == ["notes", "lessons"]
        assert services._retire(root) == []  # nothing more to do
    finally:
        for pid in (old, other, kept):
            with contextlib.suppress(OSError):
                os.kill(pid, 9)


@pytest.mark.skipif(os.name == "nt", reason="POSIX command line check; Windows reads it through PowerShell")
def test_stop_ends_a_listed_process_of_an_addon_whose_package_is_gone(proj, monkeypatch):
    """ORCH-1878: a reinstall could not put the add-ons back; automation is still on and its old scheduler
    still runs (listed by orch status). orch stop stops it by the recorded pid, not 'nothing was running'."""
    root = proj.resolve()
    old = _sleeper("-m", "orch_automation", "--dir", str(root), "run")
    try:
        monkeypatch.setattr(services, "_services", lambda r: {})  # the package is gone
        monkeypatch.setattr(services.addons, "active", lambda r: {"automation": {}})  # still on here
        services._save([{"workspace": str(root), "name": root.name, "addon": "automation", "pid": old}])
        assert services.stop(root) == [{"addon": "automation", "stopped": True}]
        assert _gone(old)
        assert services.running() == []
    finally:
        with contextlib.suppress(OSError):
            os.kill(old, 9)


def test_only_the_stop_of_a_restart_tells_the_addon_it_comes_back(tmp_path, monkeypatch):
    """ORCH-1443: an add-on install restarts the services; Focus keeps the runs it started on such a stop."""
    seen = []

    def run(argv, **kw):
        seen.append((argv[-2], kw["env"].get(services.RESTART_ENV)))
        return subprocess.CompletedProcess(argv, 0, '{"stopped": true}', "")

    monkeypatch.setattr(services.subprocess, "run", run)
    monkeypatch.setattr(services, "WINDOWS", False)  # the fake above stands in for the call
    monkeypatch.setenv(services.RESTART_ENV, "1")  # never inherited from the caller
    m = {"run": "x_addon"}
    services._call(tmp_path, "focus", m, "stop")
    services._call(tmp_path, "focus", m, "stop", restart=True)
    services._call(tmp_path, "focus", m, "start", restart=True)
    assert seen == [("stop", None), ("stop", "1"), ("start", None)]


def _tmux_dir(tmp_path, name="brew"):
    d = tmp_path / name
    d.mkdir()
    (d / "tmux").write_text("#!/bin/sh\n")
    (d / "tmux").chmod(0o755)
    return str(d)


@pytest.mark.skipif(os.name == "nt", reason="no tmux on Windows")
def test_a_service_started_with_a_short_path_still_finds_an_installed_tmux(tmp_path, monkeypatch):
    """ORCH-2367 (report r-1127-1221-t_7eoocm): the dashboard, started with a PATH that does not lead to tmux,
    started every helper in the background: no terminal on the ticket although tmux was installed. The start
    of a service puts the folder of an installed tmux at the end of PATH; nothing else in PATH changes."""
    from orch import launchenv

    brew, empty, other = _tmux_dir(tmp_path), str(tmp_path / "none"), _tmux_dir(tmp_path, "own")
    for name in (
        "a",
        "b",
    ):  # a short PATH without tmux (never /usr/bin: Linux has tmux there)
        (tmp_path / name).mkdir()
    short = os.pathsep.join([str(tmp_path / "a"), str(tmp_path / "b")])
    assert launchenv.with_tmux({"PATH": short}, (empty, brew))["PATH"] == os.pathsep.join([short, brew])
    # PATH already leads to a tmux (the person's own, or a stand-in): untouched, the same object
    env = {"PATH": os.pathsep.join([other, str(tmp_path / "a")])}
    assert launchenv.with_tmux(env, (brew,)) is env
    # no tmux anywhere: untouched; orch then says truthfully that tmux is not installed
    env = {"PATH": short}
    assert launchenv.with_tmux(env, (empty,)) is env
    assert launchenv.with_tmux({}, (brew,))["PATH"] == brew
    # a file that cannot be run is no tmux
    (tmp_path / "plain").mkdir()
    (tmp_path / "plain" / "tmux").write_text("x")
    (tmp_path / "plain" / "tmux").chmod(0o644)
    assert launchenv.with_tmux(env, (str(tmp_path / "plain"),)) is env

    # the start of a service uses it; a stop does not need it
    seen = {}

    def run(argv, **kw):
        seen[argv[-2]] = kw["env"]["PATH"]
        return subprocess.CompletedProcess(argv, 0, "{}", "")

    monkeypatch.setattr(services.subprocess, "run", run)
    monkeypatch.setattr(services, "WINDOWS", False)  # the fake stands in for the call
    monkeypatch.setattr(launchenv, "TMUX_DIRS", (brew,))
    monkeypatch.setenv("PATH", short)
    services._call(tmp_path, "dashboard", {"run": "x_addon"}, "start")
    services._call(tmp_path, "dashboard", {"run": "x_addon"}, "stop")
    assert seen == {"start": os.pathsep.join([short, brew]), "stop": short}


def test_restart_hint_only_on_a_linux_server():
    """ORCH-2919: a Linux server is told that nothing comes back after a restart, and where the fix is."""
    from orch import cli_status

    hint = cli_status.restart_hint
    assert cli_status.SERVER_DOC in hint({}, "linux")  # no desktop: a server
    assert hint({"DISPLAY": ":0", "SSH_CONNECTION": "1 2 3 4"}, "linux")  # signed in over ssh
    assert hint({"WAYLAND_DISPLAY": "wayland-0"}, "linux") is None  # a Linux laptop or desktop
    assert hint({"INVOCATION_ID": "abc"}, "linux") is None  # systemd started it: set up already
    assert hint({}, "darwin") is None and hint({}, "win32") is None


def test_start_prints_the_restart_hint(svc, proj, run, monkeypatch):
    from orch import cli_status

    monkeypatch.setattr(cli_status, "restart_hint", lambda root=None: "After a restart of this server ...")
    code, out, err = run("start")
    assert code == 0, err
    assert out.index("Stop: orch stop") < out.index("After a restart of this server")


def test_an_unreadable_running_list_keeps_the_other_workspaces_entries(svc, proj, run, tmp_path, monkeypatch):
    """ORCH-3981: running.json read as [] on a sharing violation, and workspace B's start then saved only its
    own entry: A's service was forgotten and not started again after an update. Now B's start refuses before
    anything starts, the file stays as it was, and once it can be read both are listed."""
    from pathlib import Path

    assert run("start")[0] == 0
    p = services.running_path()
    before = p.read_bytes()
    ws2 = _second(run, monkeypatch, tmp_path, svc)
    real = Path.read_text

    def locked(self, *a, **kw):
        if self == p:
            raise PermissionError(13, "The process cannot access the file", str(self))
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", locked)
    code, out, err = run("start")
    assert code != 0 and "could not read" in out + err
    assert services.running() == []  # a view only shows less, and never rewrites it
    assert p.read_bytes() == before and not (ws2 / "svc.txt").exists()
    monkeypatch.setattr(Path, "read_text", real)
    assert run("start")[0] == 0
    listed = {(e["workspace"], e["addon"]) for e in services.running()}
    assert listed == {(str(proj.resolve()), "hello"), (str(ws2.resolve()), "hello")}


def test_a_stop_while_the_running_list_is_unreadable_stops_and_never_saves_over(svc, proj, run, monkeypatch):
    """ORCH-3981 review: the stop must not refuse after its services were stopped, and must not save over a
    list it could not read; the dead entry drops by itself once the list can be read again."""
    from pathlib import Path

    assert run("start")[0] == 0
    p = services.running_path()
    before = p.read_bytes()
    real = Path.read_text

    def locked(self, *a, **kw):
        if self == p:
            raise PermissionError(13, "The process cannot access the file", str(self))
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", locked)
    code, _, err = run("stop")
    assert code == 0, err
    assert not (proj / "svc.txt").exists() and p.read_bytes() == before


def test_status_and_stop_work_on_a_full_disk(svc, proj, run, monkeypatch):
    """A full disk refused `orch stop` (and status, once a listed process had ended): the list of running
    services could not be tidied. The stop is done, and the dead entries drop on a later look."""
    import errno

    assert run("start")[0] == 0
    p = services.running_path()
    dead = {"workspace": str(proj), "addon": "gone", "pid": 2**22 + 1}
    p.write_text(json.dumps([*json.loads(p.read_text()), dead]))
    before = p.read_bytes()
    real = services.procs.write_text_atomic

    def full(path, *a, **kw):
        if path == p:
            raise OSError(errno.ENOSPC, "No space left on device", str(path))
        return real(path, *a, **kw)

    monkeypatch.setattr(services.procs, "write_text_atomic", full)
    assert "gone" not in {e["addon"] for e in services.running()}
    code, _, err = run("stop")
    assert code == 0, err
    assert not (proj / "svc.txt").exists() and p.read_bytes() == before
    monkeypatch.setattr(services.procs, "write_text_atomic", real)
    services.running()  # the next look tidies the list
    assert "gone" not in {e["addon"] for e in json.loads(p.read_text())}


def test_answer_reads_an_answer_over_several_lines():
    """ORCH-4099: an add-on that prints its JSON indented is still read (only its last line was: '}')."""
    out = json.dumps({"running": True, "pid": 7, "url": "http://127.0.0.1:8441"}, indent=1) + "\n"
    assert services._answer(0, out, "", "start") == {
        "running": True,
        "pid": 7,
        "url": "http://127.0.0.1:8441",
    }
    two = 'starting\n{"running": true, "pid": 7}\n'
    assert services._answer(0, two, "", "start") == {"running": True, "pid": 7}
    assert services._answer(1, "not json\n", "Refused: no", "start") == {"error": "no"}


def _cut_the_list(proj) -> bytes:
    """.orch/addons.json cut in half, as a half synced file or a git conflict leaves it."""
    p = proj / ".orch" / "addons.json"
    whole = p.read_bytes()
    p.write_bytes(whole[: len(whole) // 2])
    return whole


LIST_BAD = "The add-on list .orch/addons.json cannot be read: it is cut off or not complete."
LIST_FIX = "Bring back a good copy of it (from git or a backup), or delete it and turn your add-ons on again"


def test_a_damaged_add_on_list_is_named_and_never_saved_over(svc, proj, run):
    """ORCH-5552: every add-on read as off without a word, and `orch addon add` saved the list with only
    the one add-on, so the others were gone."""
    p = proj / ".orch" / "addons.json"
    whole = _cut_the_list(proj)
    cut = p.read_bytes()
    code, out, err = run("addon", "list")
    assert code == 0 and LIST_BAD in err and "every add-on shows as off" in err and LIST_FIX in err
    for cmd in (("addon", "add", "quiet", "--yes"), ("addon", "add", str(svc), "--yes")):
        code, out, err = run(*cmd)
        assert code == 2 and f"{LIST_BAD} Nothing was changed. {LIST_FIX}" in err, (cmd, err)
    code, out, err = run("addon", "remove", "hello")  # "not listed" must not uninstall it either
    assert code == 2 and LIST_BAD in err and "uninstalled" not in out
    with pytest.raises(addons.Refused, match="cannot be read"):
        addons._save_active(proj, {})
    assert p.read_bytes() == cut  # nothing wrote over it
    assert any(e["name"] == "hello" for e in addons.registry())
    code, out, _ = run("doctor", "--json")
    bad = [r for r in json.loads(out)["checks"] if not r["ok"] and r["name"] == "add-on list"]
    assert code == 0 and bad and bad[0]["fact"] == LIST_BAD and bad[0]["next"].startswith(LIST_FIX)
    p.write_bytes(whole)  # the way back the message names
    assert sorted(addons.active(proj)) == ["hello", "quiet"]
    assert addons.list_problem(proj) is None and "cannot be read" not in run("addon", "list")[2]
    assert not [r for r in json.loads(run("doctor", "--json")[1])["checks"] if r["name"] == "add-on list"]


def test_a_damaged_add_on_list_stops_no_running_process(svc, proj, run, monkeypatch):
    """ORCH-5552: `orch start` said 'Nothing to start', took every running process for one of an add-on that
    is off and stopped it, and the add-ons' own loops ended because they read 'turned off'."""
    assert run("start")[0] == 0
    whole = _cut_the_list(proj)
    for cmd, word in (("start", "Nothing was started."), ("restart", "Nothing was stopped.")):
        code, out, err = run(cmd)
        assert code == 2 and f"{LIST_BAD} {word} {LIST_FIX}" in err, (cmd, out, err)
        assert "Nothing to start" not in out and "Stopped" not in out
    code, out, _ = run("stop")  # it stopped none, said "nothing was running" and forgot all of them
    assert code == 1 and f"Could not stop hello in {proj.name}: {LIST_BAD} {LIST_FIX}" in out
    with pytest.raises(addons.Refused, match="Nothing was stopped"):
        services.stop(proj)
    assert (proj / "svc.txt").exists()
    assert [a["addon"] for w in services.status() for a in w["addons"]] == ["hello"]
    with monkeypatch.context() as m:  # a process whose command line says it is this add-on's: still not ended

        def no_kill(*a, **k):
            raise AssertionError("a running process was stopped")

        m.setattr(services, "_command_line", lambda pid: f"python -m orch_hello --dir {proj.resolve()} serve")
        m.setattr(services.os, "kill", no_kill)
        m.setattr(services.subprocess, "run", no_kill)
        assert services._retire(proj) == []
    assert addons.still_on(proj, "hello")  # what an add-on's own loop asks: not known is not "off"
    (proj / ".orch" / "addons.json").write_bytes(whole)
    assert addons.still_on(proj, "hello") and not addons.still_on(proj, "nope")
    assert run("restart")[0] == 0 and (proj / "svc.txt").exists()
    assert run("addon", "remove", "hello")[0] == 0
    assert not addons.still_on(proj, "hello")


def _damage_consents(how: str = "half") -> tuple[bytes, bytes]:
    """The record of the add-ons turned on on this computer, damaged: cut in its last entry, or empty."""
    p = addons.consent_path()
    whole = p.read_bytes()
    p.write_bytes(whole[: whole.rindex(b'"name"')] if how == "half" else b"")
    return whole, p.read_bytes()


def test_a_damaged_consent_file_keeps_what_can_still_be_read(svc, proj, run, tmp_path, monkeypatch):
    """ORCH-5696: one half written file turned every add-on off in every workspace, without a word."""
    ws2 = _second(run, monkeypatch, tmp_path, svc)
    assert run("addon", "list")[2] == ""
    _damage_consents()  # the cut entry is the second workspace's hello
    assert sorted(addons.active(proj)) == ["hello", "quiet"]  # whole entries still count
    assert addons.active(ws2) == {}
    for cmd in (("addon", "list"), ("status",)):
        code, out, err = run(*cmd)
        said = out + err
        assert code == 0 and "consent.json" in said and "damaged" in said, (cmd, said)
        assert "Off here because of it: hello." in said and "orch addon add hello" in said, (cmd, said)
    bad = [r for r in json.loads(run("doctor", "--json")[1])["checks"] if r["name"] == "add-on record"]
    assert bad and not bad[0]["ok"] and "consent.json" in bad[0]["fact"]
    assert "orch addon add hello" in bad[0]["next"]
    assert "consent.json" in addons.not_on_message(ws2, "hello")
    assert isinstance(json.loads(run("status", "--json")[1]), list)


def test_turning_an_add_on_on_never_loses_the_other_answers(svc, proj, run, tmp_path, monkeypatch):
    """ORCH-5696: `orch addon add` saved one entry over the damaged file; all the others were gone."""
    ws2 = _second(run, monkeypatch, tmp_path, svc)
    _, cut = _damage_consents()
    addons.record_consent(ws2, "hello")
    assert sorted(addons.active(proj)) == ["hello", "quiet"] and sorted(addons.active(ws2)) == ["hello"]
    kept = addons.consent_path().with_name("consent.json.damaged")
    assert kept.read_bytes() == cut
    assert addons.consent_problem(ws2) is None and addons.consent_problem(proj) is None  # all is on again
    addons.consent_path().write_bytes(b"[")  # damaged a second time: the first copy stays as it is
    addons.record_consent(ws2, "hello")
    assert kept.read_bytes() == cut
    assert kept.with_name("consent.json.damaged-2").read_bytes() == b"["


def test_after_the_repair_a_workspace_still_says_what_went_off(svc, proj, run, tmp_path, monkeypatch):
    ws2 = _second(run, monkeypatch, tmp_path, svc)
    _damage_consents("empty")
    addons.record_consent(ws2, "hello")
    bad = addons.consent_problem(proj)
    assert bad["off"] == ["hello", "quiet"] and "consent.json.damaged" in bad["text"]
    assert "orch addon add hello quiet" in bad["fix"]
    monkeypatch.chdir(proj)
    assert run("addon", "remove", "quiet")[0] == 0  # not needed any more: no longer named
    assert addons.consent_problem(proj)["off"] == ["hello"]
    addons.record_consent(proj, "hello")
    assert addons.consent_problem(proj) is None


def test_a_consent_file_that_cannot_be_opened_is_not_written_over(svc, proj, monkeypatch):
    p = addons.consent_path()
    whole = p.read_bytes()
    real = type(p).read_bytes

    def held(self):
        if self == p:
            raise PermissionError(13, "Permission denied")
        return real(self)

    with monkeypatch.context() as m:
        m.setattr(type(p), "read_bytes", held)
        assert "Permission denied" in addons.consent_problem(proj)["text"]
        for change in (addons.record_consent, addons.drop_consent, addons.remove):
            with pytest.raises(addons.Refused, match="Nothing was changed"):
                change(proj, "hello")
    assert p.read_bytes() == whole and sorted(addons.active(proj)) == ["hello", "quiet"]


def test_a_damaged_consent_file_stops_no_running_process(svc, proj, run, monkeypatch):
    assert run("start")[0] == 0
    _damage_consents("empty")

    def no_kill(pid, sig=None, *a, **k):
        assert sig == 0, "a running process was stopped"  # 0 only looks whether it runs

    monkeypatch.setattr(
        services, "_command_line", lambda pid: f"python -m orch_hello --dir {proj.resolve()} serve"
    )
    monkeypatch.setattr(services.os, "kill", no_kill)
    monkeypatch.setattr(services.subprocess, "run", no_kill)
    assert services._retire(proj) == []


def test_no_consent_file_is_no_problem(svc, proj):
    addons.consent_path().unlink()
    assert addons.consent_problem(proj) is None


def test_a_consent_file_held_for_a_moment_costs_no_answer(svc, proj, monkeypatch):
    """Another program holds the file only for the first read: that read must not count as "no entries"."""
    p = addons.consent_path()
    whole = p.read_bytes()
    real, reads = type(p).read_bytes, []

    def held_once(self):
        if self == p:
            reads.append(1)
            if len(reads) == 1:
                raise PermissionError(13, "Permission denied")
        return real(self)

    for change in (addons.record_consent, addons.drop_consent):
        reads.clear()
        with monkeypatch.context() as m:
            m.setattr(type(p), "read_bytes", held_once)
            with pytest.raises(addons.Refused, match="Nothing was changed"):
                change(proj, "hello")
        assert p.read_bytes() == whole


def test_up_names_only_what_runs_now(tmp_path, monkeypatch):
    """ORCH-6950: listed here or a fresh heartbeat; another workspace's process does not count."""
    root = tmp_path.resolve()
    listed = [{"workspace": str(root), "addon": "monitor"}, {"workspace": "/elsewhere", "addon": "sync"}]
    monkeypatch.setattr(services, "running", lambda strict=False: listed)
    alive = root / ".orch" / "run" / "relay" / "alive"
    alive.parent.mkdir(parents=True)
    alive.touch()
    assert services.up(root, ["monitor", "sync", "relay"]) == {"monitor", "relay"}
