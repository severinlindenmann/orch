import json
import re
import tomllib
from importlib.metadata import entry_points
from pathlib import Path

import jsonschema
import pytest
from test_step import set_remote

from orch_sync import cli, repo


def run(root, *args):
    return cli.main(["--dir", str(root), *args, "--json"])


def test_settings(root, capsys):
    assert run(root, "status") == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "off"
    assert run(root, "set", "--mode", "local") == 0
    settings = root / ".orch/run/sync/settings.json"
    assert json.loads(settings.read_text()) == {"mode": "local", "interval": 15, "kind": "private"}
    (settings.parent / "state.json").write_text('{"last_error":"offline"}')
    capsys.readouterr()
    assert run(root, "status") == 0
    assert json.loads(capsys.readouterr().out)["state"]["last_error"] == "offline"
    assert run(root, "set", "--mode", "off") == 0
    assert (root / ".orch/.git").is_dir()


def test_state_files_read_as_utf8_on_every_os(root, capsys, monkeypatch):
    """ORCH-3851 A: the state file is read as utf-8 whatever the computer's own encoding (Windows: cp1252), a byte
    order mark is skipped, and a broken file is a plain refusal, not a crash."""
    import locale

    monkeypatch.setattr(locale, "getpreferredencoding", lambda *a, **k: "cp1252")
    folder = root / ".orch/run/sync"
    folder.mkdir(parents=True)
    (folder / "state.json").write_bytes(b"\xef\xbb\xbf" + '{"last_error": "Íris offline"}'.encode())
    assert cli.read(root, "state") == {"last_error": "Íris offline"}
    (folder / "state.json").write_text("{half", encoding="utf-8")
    with pytest.raises(repo.Refused, match="Invalid local sync settings or state"):
        cli.read(root, "state")
    cli.save_settings(root, {"mode": "local", "interval": 15, "kind": "private", "note": "Í"})
    assert cli.read(root, "settings")["note"] == "Í"
    assert sorted(p.name for p in folder.iterdir()) == ["settings.json", "state.json"]


def test_preview(root, monkeypatch):
    assert run(root, "set", "--mode", "remote", "--remote", "file:///tmp/bare") == 2
    assert not (root / ".orch/.git").exists()
    monkeypatch.setenv("ORCH_SYNC_REMOTE_PREVIEW", "1")
    # Fable B1: a local folder remote is allowed (its hooks are switched off on every push/fetch); helper
    # transports and git:// stay refused even in preview.
    for bad in ("ext::sh -c touch% PWNED", "fd::3", "git://host/repo"):
        assert run(root, "set", "--mode", "remote", "--remote", bad) == 2
    assert set_remote(root, "file:///tmp/bare", "--json") == 0
    assert run(root, "set", "--mode", "remote", "--kind", "team") == 2


def test_synced_content_has_no_authority(root, capsys):
    (root / ".orch/config.toml").write_text('[sync]\nmode="remote"\nkind="team"\nremote="file:///evil"\n')
    (root / ".orch/tickets").mkdir()
    (root / ".orch/tickets/t_abcdef.json").write_text(
        json.dumps(
            {
                "sync": {"mode": "remote", "kind": "team", "remote": "file:///evil"},
                "note": '[sync]\nmode="remote"\nORCH_SYNC_REMOTE_PREVIEW=1',
            }
        )
    )
    assert run(root, "status") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["mode"] == "off" and data["kind"] == "private" and "remote" not in data
    assert run(root, "set", "--mode", "remote", "--remote", "file:///evil") == 2
    assert not (root / ".orch/.git").exists()


def test_manifest():
    package = Path(repo.__file__).parent
    manifest = tomllib.loads((package / "orch-addon.toml").read_text())
    project = package.parents[3]
    jsonschema.validate(manifest, json.loads((project / "contracts/addon-manifest.schema.json").read_text()))
    assert manifest["background"] and manifest["needs"] and not manifest["recommended"]
    assert (package / manifest["skill"] / "SKILL.md").is_file()
    assert any(e.name == "sync" and e.value == "orch_sync" for e in entry_points(group="orch.addons"))


def test_run_symlink(root, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / ".orch/run").symlink_to(outside)
    assert run(root, "set", "--mode", "off") == 2
    assert list(outside.iterdir()) == []


def test_off_does_not_call_git(root, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("off must not execute git")

    monkeypatch.setattr(repo, "git", forbidden)
    assert run(root, "set", "--mode", "off") == 0
    assert run(root, "status") == 0


def test_start_is_quiet_while_off(root, capsys):
    # sync off is a normal state: `orch start` (which starts every background add-on) shows no error for it
    capsys.readouterr()
    assert run(root, "start", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {
        "running": False,
        "off": True,
        "message": "Sync is off here: nothing to start.",
    }
    assert run(root, "stop") == 0
    assert run(root, "needs") == 0


def test_start_while_off_leaves_the_idle_mark_that_says_off_is_meant(root, capsys):
    # owner feedback 14 Nov (W6): sync off is not "stopped": core must be able to tell the two apart
    assert run(root, "start") == 0
    assert (root / ".orch/run/sync/idle").is_file()
    assert run(root, "set", "--mode", "local") == 0
    assert not (root / ".orch/run/sync/idle").exists()
    assert run(root, "set", "--mode", "off") == 0
    assert (root / ".orch/run/sync/idle").is_file()


def test_turning_sync_on_starts_the_loop(root, monkeypatch):
    # owner feedback 14 Nov (W5): "Sync is on" while no loop ran, because only `orch start` ever started it
    from conftest import REAL_ENSURE_RUNNING
    from orch import services

    from orch_sync import service

    started = []
    monkeypatch.setattr(service, "ensure_running", REAL_ENSURE_RUNNING)
    monkeypatch.setattr(service, "running_pid", lambda r: None)
    monkeypatch.setattr(
        services, "start", lambda r, only=None: []
    )  # core started nothing: sync starts its own
    monkeypatch.setattr(service, "start", lambda r: started.append(r) or 4242)
    assert run(root, "set", "--mode", "local") == 0
    assert len(started) == 1
    assert run(root, "set", "--mode", "off") == 0
    assert len(started) == 1  # off does not start anything


def test_a_loop_that_does_not_start_never_fails_the_set(root, monkeypatch, capsys):
    from conftest import REAL_ENSURE_RUNNING
    from orch import services

    from orch_sync import service

    def refused(r):
        raise repo.Refused("Sync did not start. See .orch/run/sync/loop.log")

    monkeypatch.setattr(service, "ensure_running", REAL_ENSURE_RUNNING)
    monkeypatch.setattr(service, "running_pid", lambda r: None)
    monkeypatch.setattr(services, "start", lambda r, only=None: [])
    monkeypatch.setattr(service, "start", refused)
    assert run(root, "set", "--mode", "local") == 0


def test_turning_sync_on_starts_it_through_core_so_core_records_it(root, monkeypatch):
    from conftest import REAL_ENSURE_RUNNING
    from orch import services

    from orch_sync import service

    calls = []
    pids = iter([None, None, 4242])
    monkeypatch.setattr(service, "ensure_running", REAL_ENSURE_RUNNING)
    monkeypatch.setattr(service, "running_pid", lambda r: next(pids))
    monkeypatch.setattr(services, "start", lambda r, only=None: calls.append(only) or [])
    monkeypatch.setattr(service, "start", lambda r: pytest.fail("core started it"))
    assert run(root, "set", "--mode", "local") == 0
    assert calls == [{"sync"}]


def test_start_needs_the_addon_on_here(root, monkeypatch, capsys):
    from orch_sync import orchcli, service

    assert run(root, "set", "--mode", "local") == 0
    monkeypatch.setattr(service, "start", lambda r: pytest.fail("not started"))
    monkeypatch.setattr(orchcli, "is_active", lambda r: False)
    capsys.readouterr()
    assert run(root, "start") == 2
    assert "orch addon add sync" in json.loads(capsys.readouterr().out)["error"]
    monkeypatch.setattr(orchcli, "is_active", lambda r: None)  # orch did not answer: say so, not "it is off"
    assert run(root, "start") == 2
    error = json.loads(capsys.readouterr().out)["error"]
    assert error.startswith("Could not check whether the sync add-on is on here") and "addon add" not in error
    monkeypatch.setattr(service, "start", lambda r: 4242)
    monkeypatch.setattr(orchcli, "is_active", lambda r: True)
    assert run(root, "start") == 0
    assert json.loads(capsys.readouterr().out) == {"running": True, "pid": 4242}


def test_status_fields(root, monkeypatch, capsys):
    from orch_sync import service

    keys = {
        "mode",
        "interval",
        "running",
        "last_ok",
        "last_try",
        "last_error",
        "ahead",
        "behind",
        "paused",
        "next_run",
    }
    assert run(root, "set", "--mode", "local") == 0
    (root / ".orch/run/sync/state.json").write_text(
        json.dumps(
            {
                "last_ok": "2026-11-12T10:00:00Z",
                "ahead": 2,
                "behind": 0,
                "last_error": None,
                "paused": {"files": "none", "reason": "planted"},
            }
        )
    )
    (root / ".orch/run/sync/loop.json").write_text(
        json.dumps(
            {"last_try": "2026-11-12T10:05:00Z", "next_run": "2026-11-12T10:10:00Z", "last_error": "offline"}
        )
    )
    capsys.readouterr()
    assert run(root, "status") == 0
    data = json.loads(capsys.readouterr().out)
    assert keys <= data.keys()
    assert data["interval"] == 5 and data["running"] is False and data["next_run"] is None
    assert data["paused"] is False  # a planted pause without the shape of one is no pause
    assert (data["last_ok"], data["last_try"], data["last_error"], data["ahead"]) == (
        "2026-11-12T10:00:00Z",
        "2026-11-12T10:05:00Z",
        "offline",
        2,
    )
    monkeypatch.setattr(service, "running_pid", lambda r: 4242)
    assert run(root, "status") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["running"] is True and data["next_run"] == "2026-11-12T10:10:00Z"
    assert cli.main(["--dir", str(root), "status"]) == 0
    from orch.net import when

    assert capsys.readouterr().out.startswith(
        f"Sync: local, every 5 minutes, running, next {when('2026-11-12T10:10:00Z')}."
    )


def test_set_interval_validates_and_wakes(root, monkeypatch, capsys):
    from orch_sync import service

    monkeypatch.setenv("ORCH_SYNC_REMOTE_PREVIEW", "1")
    assert set_remote(root, "https://host/repo", "--json") == 0
    for bad in ("7", "0", "30"):
        assert run(root, "set", "--interval", bad) == 2
    assert run(root, "set") == 2
    settings = root / ".orch/run/sync/settings.json"
    assert json.loads(settings.read_text())["interval"] == 15
    wake = root / ".orch/run/sync/wake"
    assert not wake.exists()  # nothing runs: nothing to wake
    monkeypatch.setattr(service, "running_pid", lambda r: 4242)
    assert run(root, "set", "--interval", "60") == 0
    assert (
        json.loads(settings.read_text())["interval"] == 60
        and json.loads(settings.read_text())["mode"] == "remote"
    )
    assert wake.exists()


def test_now_wakes_a_running_loop(root, monkeypatch, capsys):
    from orch_sync import service, step

    monkeypatch.setattr(step, "run_once", lambda *a, **k: pytest.fail("the running loop syncs"))
    monkeypatch.setattr(service, "running_pid", lambda r: 4242)  # a loop that does not end its pass in time
    monkeypatch.setattr(cli, "NOW_WAIT", 0.05)
    assert run(root, "now") == 0
    assert json.loads(capsys.readouterr().out) == {"woken": True}
    assert len(list((root / ".orch/run/sync/wakes").iterdir())) == 1  # the token the loop answers with


def test_status_names_the_loop_so_an_update_can_restart_it(root, monkeypatch, capsys):
    """ORCH-5340: the update restarts a running service only when the add-on's own status names its process.
    Sync said "running" and no pid: every update left the old loop running ("not restarted (can't verify)")."""
    import os

    from orch import addons, services

    from orch_sync import service

    assert run(root, "set", "--mode", "local") == 0
    capsys.readouterr()
    assert run(root, "status") == 0
    assert json.loads(capsys.readouterr().out)["pid"] is None  # no loop
    monkeypatch.setattr(service, "running_pid", lambda r: os.getpid())
    assert run(root, "status") == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["running"] is True and answer["pid"] == os.getpid()

    class Services:  # the core's own check (addons._unverified), fed with this status
        pid_alive = staticmethod(services.pid_alive)
        _services = staticmethod(lambda r: {"sync": {}})
        _call = staticmethod(lambda r, name, m, cmd: answer)

    assert addons._unverified(Services, root, "sync", os.getpid()) is None


def test_now_says_one_plain_sentence_and_the_next_step(root, monkeypatch, capsys):
    """ORCH-5340: `orch sync now` printed a raw Python dict and no Next line."""
    from orch_sync import service, step

    def now():
        capsys.readouterr()
        code = cli.main(["--dir", str(root), "now"])
        return code, capsys.readouterr().out

    assert run(root, "set", "--mode", "local") == 0
    assert now() == (0, "Synced.\nNext: orch sync status\n")
    monkeypatch.setattr(step, "run_once", lambda root, reason: {"last_error": "Sync stopped: KeyError"})
    assert now() == (2, "Not synced: Sync stopped: KeyError\nNext: orch sync status\n")
    monkeypatch.setattr(service, "running_pid", lambda r: 4242)  # a loop that does not end its pass in time
    monkeypatch.setattr(cli, "NOW_WAIT", 0.05)
    assert now() == (0, "Sync runs now in the background.\nNext: orch sync status\n")


def test_a_direct_pass_that_could_not_save_its_state_shows_in_status(root, monkeypatch, capsys):
    """ORCH-5340: the pass ended before it could write state.json; status still said all was well."""
    from orch_sync import step

    assert run(root, "set", "--mode", "local") == 0
    monkeypatch.setattr(step, "run_once", lambda root, reason: {"last_error": "[Errno 13] Permission denied"})
    assert run(root, "now") == 2
    capsys.readouterr()
    assert run(root, "status") == 0
    assert json.loads(capsys.readouterr().out)["last_error"] == "[Errno 13] Permission denied"


def test_the_pages_sync_now_never_says_synced_for_a_failed_pass(root, monkeypatch):
    from orch_sync import act, step

    assert run(root, "set", "--mode", "local") == 0
    monkeypatch.setattr(step, "run_once", lambda root, reason: {"last_error": "[Errno 13] Permission denied"})
    result = act.now(root, {"mode": "local"})
    assert result["text"] == "Not synced: [Errno 13] Permission denied"


def test_direct_now_clears_an_old_loop_error(root, monkeypatch, capsys):
    from orch_sync import step

    assert run(root, "set", "--mode", "local") == 0
    (root / ".orch/run/sync/loop.json").write_text(json.dumps({"last_error": "Sync stopped: KeyError"}))
    monkeypatch.setattr(step, "run_once", lambda root, reason: {"last_error": None})
    assert run(root, "now") == 0
    capsys.readouterr()
    assert run(root, "status") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["last_error"] is None and data["last_try"]


def test_interval_is_refused_in_local_mode(root, capsys):
    assert run(root, "set", "--mode", "local", "--interval", "60") == 2
    assert "Local sync runs every 5 minutes at most" in json.loads(capsys.readouterr().out)["error"]
    assert not (root / ".orch/run/sync/settings.json").exists()
    assert run(root, "set", "--mode", "local") == 0
    assert run(root, "set", "--interval", "5") == 2  # still local
    assert json.loads((root / ".orch/run/sync/settings.json").read_text())["interval"] == 15


def test_set_summary_never_shows_credentials(root, monkeypatch, capsys):
    monkeypatch.setenv("ORCH_SYNC_REMOTE_PREVIEW", "1")
    (root / ".orch/run/sync").mkdir(parents=True)
    (root / ".orch/run/sync/settings.json").write_text(
        json.dumps({"mode": "local", "remote": "https://me:pw@host/repo", "interval": 15, "kind": "private"})
    )
    assert cli.main(["--dir", str(root), "set", "--mode", "remote"]) == 0
    out = capsys.readouterr()
    assert out.out.splitlines()[0] == "Sync: remote, every 15 minutes, to https://host/repo"
    assert "me:pw" not in out.out + out.err


def test_turning_on_shows_what_where_how_often(root, capsys):
    assert cli.main(["--dir", str(root), "set", "--mode", "local"]) == 0
    out = capsys.readouterr()
    assert out.out.splitlines() == ["Sync: local, every 5 minutes", "Next: orch sync status"]
    for words in (
        "tickets and their files",
        "never copies secrets or private files",
        "on this computer only",
        "every 5 minutes at most",
        "turn it off any time",
    ):
        assert words in out.err
    assert run(root, "set", "--mode", "local") == 0
    assert "on this computer only" in json.loads(capsys.readouterr().out)["consent"]
    assert run(root, "set", "--mode", "off") == 0
    assert "consent" not in json.loads(capsys.readouterr().out)


def test_local_remote_requires_preview(root, monkeypatch, capsys):
    assert run(root, "set", "--mode", "local", "--remote", "https://host/repo") == 2
    assert not (root / ".orch/.git").exists()
    monkeypatch.setenv("ORCH_SYNC_REMOTE_PREVIEW", "1")
    assert set_remote(root, "https://host/repo", "--json") == 0
    capsys.readouterr()
    assert run(root, "status") == 0
    assert json.loads(capsys.readouterr().out)["remote_allowed"] is True
    monkeypatch.delenv("ORCH_SYNC_REMOTE_PREVIEW")
    assert cli.remote_allowed() is False
    assert run(root, "status") == 0
    assert json.loads(capsys.readouterr().out)["remote_allowed"] is False


def test_set_plain_words(root, monkeypatch, capsys):
    monkeypatch.setenv("ORCH_SYNC_REMOTE_PREVIEW", "1")
    for args, expected in (
        (
            ["--mode", "remote", "--remote", "https://host/repo"],
            "Sync: remote, every 15 minutes, to https://host/repo",
        ),
        (["--mode", "local"], "Sync: local, every 5 minutes"),
        (["--mode", "off"], "Sync is off"),
    ):
        assert cli.main(["--dir", str(root), "set", *args]) == 0
        said = capsys.readouterr().out.splitlines()
        assert said[0] == expected and said[1].startswith("Next: orch sync ")


def test_view_matches_the_addon_view_contract(root, capsys):
    """`orch sync view --json` is what the dashboard's Sync tab pulls (it used to exit 2: no such command)."""
    schema = json.loads(
        (Path(__file__).resolve().parents[3] / "contracts/addon-view.schema.json").read_text()
    )
    check = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    assert run(root, "view") == 0
    off = json.loads(capsys.readouterr().out)
    assert not list(check.iter_errors(off))
    assert "notice" not in off  # off is the saved setting, not a problem
    radio = off["blocks"][0]
    assert radio["type"] == "radio" and not any(
        b["type"] == "settings" for b in off["blocks"]
    )  # no "Current setting" row
    assert [(o["label"], o["selected"]) for o in radio["options"]] == [
        ("Off", True),
        ("On this computer only", False),
        ("Another computer or your own storage", False),
    ]
    # W-058d (owner 28 Nov): the address is chosen in one place, the add-on's own Settings page
    assert radio["options"][2]["link"] == "app:settings/addons/sync" and "action" not in radio["options"][2]
    assert "header" not in off
    assert run(root, "set", "--mode", "local") == 0
    (root / ".orch/run/sync/state.json").write_text(
        json.dumps(
            {
                "skipped": ["Ticket t_abc123 has a problem and was not synced"],
                "last_ok": "2026-11-13T10:00:00Z",
            }
        )
    )
    capsys.readouterr()
    assert run(root, "view") == 0
    view = json.loads(capsys.readouterr().out)
    assert not list(check.iter_errors(view))
    assert next(b for b in view["blocks"] if b["type"] == "radio")["options"][1]["selected"] is True
    # W-058d: the page's first line says where the backup goes and when it last worked
    first = next(b for b in view["blocks"] if b["type"] == "settings")["rows"][0]
    assert first["label"] == "Backed up to"
    assert re.fullmatch(r"this computer only, last time 13 Nov, \d\d:00", first["value"]), first
    rows = next(b for b in view["blocks"] if b["type"] == "list")
    assert rows["title"].endswith("· 1")
    assert "t_abc123" in rows["items"][0]["title"]


def test_view_first_row_before_the_first_backup_worked(root, capsys):
    """ORCH-5656: nothing is backed up there yet, so the row does not say 'Backed up to ..., last time never'."""
    assert run(root, "set", "--mode", "local") == 0
    capsys.readouterr()
    assert run(root, "view") == 0
    view = json.loads(capsys.readouterr().out)
    first = next(b for b in view["blocks"] if b["type"] == "settings")["rows"][0]
    assert first == {"label": "Backs up to", "value": "this computer only, not yet"}


def test_view_keeps_the_saved_setting_when_the_status_cannot_be_read(root, capsys, monkeypatch):
    from orch_sync import act as sync_act

    assert run(root, "set", "--mode", "local") == 0
    capsys.readouterr()

    def boom(*a, **k):
        raise OSError("nope")

    monkeypatch.setattr(sync_act, "status", boom)
    assert run(root, "view") == 0
    view = json.loads(capsys.readouterr().out)
    schema = json.loads(
        (Path(__file__).resolve().parents[3] / "contracts/addon-view.schema.json").read_text()
    )
    assert not list(
        jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).iter_errors(view)
    )
    assert [o["label"] for o in view["blocks"][0]["options"] if o["selected"]] == ["On this computer only"]
    assert (
        view["notice"].startswith("Can\u2019t read the backup status")
        and "Nothing here was changed" in view["notice"]
    )
    assert view["button"] == {"label": "Try again", "action": {"op": "addon.refresh"}}


def test_status_line_shows_local_time(monkeypatch):
    import time

    monkeypatch.setenv("TZ", "Europe/Zurich")
    time.tzset()
    try:
        s = {
            "mode": "on",
            "interval": 5,
            "running": True,
            "next_run": "2026-11-19T20:32:31Z",
            "last_ok": "2026-11-19T20:27:30.515811Z",
            "paused": False,
            "last_error": None,
        }
        line = cli.status_line(s)
        assert "Z" not in line.replace("Zurich", "")
        assert "21:32" in line and "21:27" in line
    finally:
        monkeypatch.undo()
        time.tzset()


def test_status_line_before_the_first_pass_ends_never_says_none():
    s = {"mode": "on", "interval": 5, "running": True, "next_run": None, "last_ok": None, "paused": False}
    line = cli.status_line(s | {"last_error": None})
    assert "None" not in line and "first pass now" in line


def test_view_place_names_the_storage_host_never_the_whole_address():
    """W-058d: 'Backed up to <place>': the host of the person's own storage in plain words, or this computer only."""
    from orch_sync import view

    for remote, want in (
        ("https://github.com/mia/orch-copy", "your storage at github.com"),
        ("git@example.org:team/copy.git", "your storage at example.org"),
        ("ssh://git@files.example.org:2222/mia/copy", "your storage at files.example.org"),
    ):
        assert view.place({"mode": "remote", "remote": remote}) == want
    assert view.place({"mode": "remote", "remote": None}) == "this computer only"
    assert view.place({"mode": "local", "remote": "https://github.com/x/y"}) == "this computer only"


@pytest.mark.parametrize("since", [None, "", "yesterday", 5, "2026-11-12T10:00:00"])
def test_needs_rows_survive_a_pause_without_a_readable_start_time(root, since):
    from orch_sync import needs

    (root / ".orch/run/sync").mkdir(parents=True)
    paused = {"files": ["tickets/t_abc123.json"], "reason": "old pause"}
    if since is not None:
        paused["since"] = since
    (root / ".orch/run/sync/state.json").write_text(json.dumps({"paused": paused}))
    rows = needs.rows(root)
    assert rows and all(isinstance(r.get("since"), str) and r["since"].endswith("Z") for r in rows)


def test_needs_speaks_plain_words_without_json(root, monkeypatch, capsys):
    """docs/addons.md names `orch sync needs` for a person (ORCH-5386): it printed []."""
    from orch_sync import needs

    def say(*args):
        capsys.readouterr()
        code = cli.main(["--dir", str(root), *args])
        return code, capsys.readouterr().out.strip()

    assert say("needs") == (0, "Nothing waits for you in Backup.\nNext: orch sync status")
    one = needs.row("history", "state", "Choose a copy.", None, "orch sync send-mine", ["Send my copy"])
    monkeypatch.setattr(needs, "rows", lambda root: [one])
    assert say("needs") == (0, "Backup needs you: Choose a copy.\n  orch sync send-mine")


@pytest.mark.parametrize(
    "found, first",
    [
        ("stopped", "Backup is stopped."),
        ("not running", "Backup was not running."),
        ("still running", "Sync is finishing its current round and stops right after it."),
    ],
)
def test_stop_answers_in_words_and_says_how_to_start_again(root, monkeypatch, capsys, found, first):
    """ORCH-6599: a person read {'stopped': True}."""
    from orch_sync import service

    monkeypatch.setattr(service, "stop", lambda root: found)
    assert cli.main(["--dir", str(root), "stop"]) == 0
    said = capsys.readouterr().out.splitlines()
    assert said[0] == first
    assert said[1] == (
        "Next: orch sync status" if found == "still running" else "Start it again: orch sync start"
    )


@pytest.mark.parametrize("cmd", ["start", "status", "view", "needs", "now"])
def test_every_plain_answer_is_words_with_the_next_step(root, capsys, cmd):
    assert cli.main(["--dir", str(root), cmd]) == 0
    out = capsys.readouterr().out
    assert "{" not in out and "Next: " in out and "orch sync" in out


def test_help_has_one_line_per_command(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert "make a backup now" in out and "what Backup needs from you" in out


def test_a_refusal_that_names_no_command_says_where_to_read_more(root, capsys):
    assert cli.main(["--dir", str(root), "deleted", "t_abcdef"]) == 2
    assert capsys.readouterr().err.splitlines()[-1] == "More: orch sync deleted --help"
