"""Helper shells refuse lifecycle changes before side effects, except in isolated tests."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from orch import (
    addons,
    cli,
    home,
    inbox_forward,
    inbox_keeper,
    inbox_points,
    inbox_space,
    inbox_suggest,
    pagelaunch,
    procs,
    runs,
    service_guard,
    services,
    worktrees,
)

COMMANDS = [
    ["start", "--no-open"],
    ["stop"],
    ["restart", "--no-open"],
    ["update", "--project-only"],
    ["addon", "add", "relay", "--project-only"],
    ["addon", "remove", "relay"],
    ["dashboard", "stop"],
    ["uninstall"],  # ORCH-5171: it stops every helper and takes orch out of the folder
]


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    (root / ".orch").mkdir(parents=True)
    monkeypatch.chdir(root)
    monkeypatch.setenv("ORCH_AGENT", "codex")
    return root


def busy(root, kind):
    if kind == "remote":
        (root / ".orch" / "config.toml").write_text(
            '[dashboard]\nlisten = "0.0.0.0"\nlisten_name = "host.example"\nlisten_port = 8791\n'
        )
    else:
        p = runs.record_path(root, "t_abcdef")
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps({"ticket": "t_abcdef", "run": "r_test", "pid": os.getpid()}))


@pytest.fixture
def effects(monkeypatch):
    called = []

    def effect(name, result):
        def run(*args, **kw):
            called.append(name)
            return result

        return run

    monkeypatch.setattr(services, "start", effect("start", []))
    monkeypatch.setattr(services, "stop", effect("stop", []))
    monkeypatch.setattr(worktrees, "schedule_sweep", effect("sweep", None))
    monkeypatch.setattr(addons, "update", effect("update", []))
    monkeypatch.setattr(addons, "add", effect("add", None))
    monkeypatch.setattr(addons, "remove", effect("remove", None))
    monkeypatch.setattr(addons, "active", lambda root: ["dashboard"])
    monkeypatch.setattr(addons, "discover", lambda: {"dashboard": {"run": "orch_dashboard"}})
    procs.own_token()  # its one `ps` call per process happens now, not counted below as the dashboard's
    monkeypatch.setattr(addons.subprocess, "run", effect("dashboard", SimpleNamespace(returncode=0)))
    from orch import cli_leave, runs_live

    monkeypatch.setattr(cli_leave, "uninstall", effect("uninstall", {"removed": [], "kept": []}))
    monkeypatch.setattr(runs_live, "stop_hidden", effect("hidden", []))
    return called


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("kind", ["remote", "helper"])
def test_real_workspace_refuses_before_side_effects(workspace, effects, command, kind, capsys):
    busy(workspace, kind)
    assert cli.main(command) == 2
    assert effects == []
    err = capsys.readouterr().err
    assert "helper shell cannot change services" in err
    assert "orch ask" in err
    assert len(err.strip().splitlines()) == 1


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("kind", ["remote", "helper"])
def test_temporary_home_allows_commands(workspace, effects, command, kind, monkeypatch):
    base = workspace.parent
    monkeypatch.setenv("HOME", str(base))
    monkeypatch.setenv("USERPROFILE", str(base))
    monkeypatch.setenv("ORCH_HOME", str(base / "orch"))
    monkeypatch.setattr(addons, "real_home", lambda: base.parent)  # the temp HOME lies under the trusted home
    busy(workspace, kind)
    assert service_guard.isolated(workspace)
    assert cli.main(command) == 0
    assert effects


@pytest.mark.parametrize("command", COMMANDS)
def test_person_can_change_live_workspace(workspace, effects, command, monkeypatch):
    monkeypatch.delenv("ORCH_AGENT")
    busy(workspace, "remote")
    assert cli.main(command) == 0
    assert effects


@pytest.mark.parametrize("command", COMMANDS)
def test_helper_can_change_inactive_workspace(workspace, effects, command):
    assert cli.main(command) == 0
    assert effects


def test_temporary_home_does_not_exempt_workspace_elsewhere(workspace, monkeypatch):
    base = workspace.parent / "temporary-home"
    base.mkdir()
    monkeypatch.setenv("HOME", str(base))
    monkeypatch.setenv("USERPROFILE", str(base))
    monkeypatch.setenv("ORCH_HOME", str(base / "orch"))
    assert not service_guard.isolated(workspace)


def test_account_test_folder_allowed(workspace, monkeypatch):
    monkeypatch.setattr(home, "account_home", lambda: workspace.parent)
    root = workspace.parent / ".orch-test" / "case"
    root.mkdir(parents=True)
    assert pagelaunch.is_test_workspace(root)
    assert service_guard.isolated(root)


def test_human_flag_cannot_disguise_helper(workspace, effects, capsys):
    busy(workspace, "remote")
    assert cli.main(["start", "--by", "human:tester"]) == 2
    assert effects == []
    assert "orch ask" in capsys.readouterr().err


@pytest.mark.parametrize("all_targets", [True, False])
def test_stop_checks_targets_before_stopping_any(workspace, effects, monkeypatch, all_targets):
    live = workspace.parent / "live"
    (live / ".orch").mkdir(parents=True)
    busy(live, "remote")
    monkeypatch.setattr(services, "status", lambda: [{"workspace": str(workspace)}, {"workspace": str(live)}])
    monkeypatch.setattr(services, "find", lambda name: live)
    args = ["stop", "--all"] if all_targets else ["stop", str(live)]
    assert cli.main(args) == 2
    assert effects == []


def test_restart_stops_then_starts(workspace, effects):
    assert cli.main(["restart", "--no-open"]) == 0
    assert effects == ["stop", "hidden", "sweep", "start"]  # orch restart (#1619) also ends hidden sessions


def test_dashboard_checks_explicit_target(workspace, monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "workspace-addons/dashboard/src"))
    from orch_dashboard import cli as dashboard_cli

    live = workspace.parent / "live"
    (live / ".orch").mkdir(parents=True)
    busy(live, "remote")
    monkeypatch.setattr(addons, "active", lambda root: ["dashboard"])  # remote sign-in needs the page on
    stopped = []
    monkeypatch.setattr(dashboard_cli.service, "stop", lambda root: stopped.append(root))
    assert dashboard_cli.main(["--dir", str(live), "stop"]) == 2
    assert stopped == []
    assert "orch ask" in capsys.readouterr().err


def test_addon_that_checks_own_stop_is_left_to_it(workspace, monkeypatch):
    busy(workspace, "helper")
    monkeypatch.setattr(addons, "active", lambda root: ["review"])
    monkeypatch.setattr(addons, "discover", lambda: {"review": {"checks_own_stop": True}})
    service_guard.command(workspace, "review", "stop")  # the add-on decides after parsing


def test_addon_stop_without_the_key_stays_guarded(workspace, monkeypatch):
    busy(workspace, "helper")
    monkeypatch.setattr(addons, "active", lambda root: ["review"])
    monkeypatch.setattr(addons, "discover", lambda: {"review": {"checks_own_stop": False}})
    with pytest.raises(service_guard.Refused):
        service_guard.command(workspace, "review", "stop")


@pytest.mark.parametrize("kind", ["remote", "helper"])
def test_publish_stop_of_a_remote_app_is_not_a_service_change(workspace, monkeypatch, kind):
    """ORCH-3356: `orch publish stop <app>` stops an app on the publish server, so a helper may run it while
    helpers or remote sign-in are active here; an add-on's local stop stays guarded."""
    busy(workspace, kind)
    monkeypatch.setattr(addons, "active", lambda root: ["dashboard", "publish"])
    monkeypatch.setattr(addons, "discover", lambda: {"dashboard": {"run": "orch_dashboard"}})
    service_guard.command(workspace, "publish", "stop")  # no Refused
    with pytest.raises(cli.Refused):
        service_guard.command(workspace, "dashboard", "stop")


# ---- ORCH-5169: two workspaces on one computer


COMPUTER_WIDE = [c for c in COMMANDS if c[0] == "update" or c[:2] in (["addon", "add"], ["addon", "remove"])]


def other_workspace(workspace):
    live = workspace.parent / "live"
    (live / ".orch").mkdir(parents=True)
    busy(live, "helper")
    return live


@pytest.mark.parametrize("command", COMPUTER_WIDE)
def test_computer_wide_change_refused_while_helpers_work_in_another_workspace(
    workspace, effects, command, monkeypatch, capsys
):
    live = other_workspace(workspace)
    monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {live.resolve()})
    assert cli.main(command) == 2
    assert effects == []
    err = capsys.readouterr().err
    assert "while helpers work in another workspace" in err
    assert "orch ask" in err


@pytest.mark.parametrize("command", COMPUTER_WIDE)
def test_pointing_orch_root_at_an_idle_workspace_does_not_lift_the_refusal(
    workspace, effects, command, monkeypatch
):
    """The proof of the finding: a helper of the busy workspace sends the command to an idle one."""
    live = other_workspace(workspace)
    monkeypatch.chdir(live)
    monkeypatch.setenv("ORCH_ROOT", str(workspace))
    assert cli.main(command) == 2
    assert effects == []


@pytest.mark.parametrize("command", [c for c in COMMANDS if c not in COMPUTER_WIDE])
def test_change_of_one_workspace_ignores_helpers_elsewhere(workspace, effects, command, monkeypatch):
    live = other_workspace(workspace)
    monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {live.resolve()})
    assert cli.main(command) == 0
    assert effects


def test_person_changes_the_computer_while_helpers_work_elsewhere(workspace, effects, monkeypatch):
    live = other_workspace(workspace)
    monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {live.resolve()})
    monkeypatch.delenv("ORCH_AGENT")
    assert cli.main(["update", "--project-only"]) == 0
    assert effects


@pytest.fixture
def two(tmp_path, monkeypatch, capsys):
    """Workspaces A and B, a ticket in each, and this process inside a live helper run of A."""
    ids = {}
    for name in "AB":
        root = tmp_path / name
        (root / ".orch").mkdir(parents=True)
        monkeypatch.chdir(root)
        assert cli.main(["ticket", "new", f"ticket of {name}", "--json"]) == 0
        ids[name] = json.loads(capsys.readouterr().out)["id"]
    a, b = tmp_path / "A", tmp_path / "B"
    # a space of B with B's ticket in it, made by the person there (ORCH-5296)
    assert cli.main(["space", "new", "S"]) == 0
    assert cli.main(["space", "add", "S", ids["B"]]) == 0
    capsys.readouterr()
    monkeypatch.chdir(a)
    assert cli.main(["run", "claim", ids["A"], "--by", "agent:claude", "--json"]) == 0
    run = json.loads(capsys.readouterr().out)["run"]
    monkeypatch.setenv("ORCH_AGENT", "claude")
    monkeypatch.setenv("ORCH_RUN", run)
    monkeypatch.setenv("ORCH_TICKET", ids["A"])
    return SimpleNamespace(a=a, b=b, ticket_a=ids["A"], ticket_b=ids["B"], run=run)


OTHER = [
    lambda w: ["run", "claim", w.ticket_b],
    lambda w: ["run", "claim", w.ticket_b, "--pid", str(os.getpid())],
    lambda w: ["run", "start", w.ticket_b],
    lambda w: ["secret", "env", "demo-key", "--", "true"],
    lambda w: ["config", "set", "workflow.reviewer", "on"],
    lambda w: ["resume"],
    lambda w: ["update", "--project-only"],
    lambda w: ["addon", "add", "relay", "--project-only"],
    lambda w: ["dashboard", "stop"],
    lambda w: ["session", "new", "empty"],
    # ORCH-5296: parsers that keep their subcommand under their own name, and starts no list named
    lambda w: ["space", "hold", "S", w.ticket_b],
    lambda w: ["space", "run", "S", w.ticket_b],
    lambda w: ["space", "send", "S", w.ticket_b],
    lambda w: ["space", "release", "S", w.ticket_b],
    lambda w: ["space", "unrun", "S", w.ticket_b],
    lambda w: ["space", "lead", "start", "S"],
    lambda w: ["space", "lead", "stop", "S"],
    lambda w: ["triage", "--start"],
    lambda w: ["checks", "init"],
    lambda w: ["checks", "run"],
    lambda w: ["people", "on", "--name", "Ada"],
    lambda w: ["logins", "remove", "demo"],
    lambda w: ["tools", "update", "claude"],
    lambda w: ["doctor", "setup", "--off"],
    lambda w: ["doctor", "pass"],
    lambda w: ["doctor", "clean", "--apply"],
    lambda w: ["logins"],
    lambda w: ["logins", "--due-only"],
    # ORCH-5338: the action is a plain word, not a subcommand: no list saw it
    lambda w: ["share", "on"],
    lambda w: ["share", "off"],
    lambda w: ["private", "move"],
    lambda w: ["private", "allow", "claude", "--key", "0" * 64],
    # ORCH-5361: relay and publish act with that workspace's own keys
    lambda w: ["relay", "send", "ws_bbbbbbbbbb", "from a run of A"],
    lambda w: ["relay", "delegate", "ws_bbbbbbbbbb", "a task"],
    lambda w: ["relay", "inbox"],
    lambda w: ["relay", "connect", "https://relay.example", "--workspace", "x", "--token", "y"],
    lambda w: ["relay", "contacts", "accept", "ws_bbbbbbbbbb", "--fingerprint", "0"],
    lambda w: ["relay", "contacts", "withdraw", "ws_bbbbbbbbbb"],
    lambda w: ["relay", "contacts", "unsigned", "allow"],
    lambda w: ["relay", "always", "add", "ws_bbbbbbbbbb", "start"],
    lambda w: ["relay", "always", "take-back", "g_1"],
    lambda w: ["relay", "outbox", "--resend"],
    lambda w: ["publish", "file", "report.txt"],
    lambda w: ["publish", "app", "folder"],
    lambda w: ["publish", "delete", "f_abc"],
    lambda w: ["publish", "stop", "demo"],
    # ORCH-6211: forward sends items and files with that workspace's own keys too
    lambda w: ["inbox", "forward", "m_abc", "--to", "Demo"],
    lambda w: ["inbox", "forward", "m_abc", "--to", "Demo", "--dry-run"],  # shows what the items hold
    # ORCH-6223: they sort with that workspace's AI, make tickets there and are a person's settings
    lambda w: ["inbox", "space", "m_abc", "S"],
    lambda w: ["inbox", "space", "m_abc", "S", "--always"],
    lambda w: ["inbox", "through", "m_abc"],
    lambda w: ["inbox", "gatekeeper", "off"],
    lambda w: ["inbox", "level", "S", "sort"],
    lambda w: ["inbox", "rules", "--always", "m_abc", "S"],
    lambda w: ["inbox", "rules", "--not-always", "m_abc"],
    lambda w: ["inbox", "rules", "--forget", "mail", "anna@example.com"],
    lambda w: ["chat", "sort"],
    lambda w: ["chat", "sort", "--spaces"],
    # ORCH-6294: its AI again, and what the person there finds in their Inbox
    lambda w: ["chat", "points", "call.json"],
    lambda w: ["chat", "put", "m_abc", w.ticket_b],
    lambda w: ["chat", "move", "m_abc", w.ticket_b],
    # ORCH-6317: it would speak as the helper there (also on that person's phones), keep keys there, write its card
    lambda w: ["chat", "reply", "from a run of A"],
    lambda w: ["chat", "reply", "from a run of A", "--ticket", w.ticket_b],
    lambda w: ["chat", "keep", "a login"],
    lambda w: ["chat", "kept", "ck_abc", "end"],
    lambda w: ["chat", "daily", "--post"],
    lambda w: ["inbox", "put", "m_abc", w.ticket_b],
    lambda w: ["inbox", "new", "m_abc"],
    lambda w: ["inbox", "delete", "m_abc"],
    lambda w: ["inbox", "restore", "m_abc"],
    lambda w: ["inbox", "back", "m_abc"],
    lambda w: ["inbox", "sort", "workspace", "on", "--sure", "80"],
]


@pytest.mark.parametrize("command", OTHER)
@pytest.mark.parametrize("how", ["ORCH_ROOT", "cd"])
def test_run_of_another_workspace_cannot_claim_use_keys_or_change_settings(
    two, effects, command, how, monkeypatch, capsys
):
    if how == "cd":  # no trace of A in the command: orch finds the run in the workspaces it knows
        monkeypatch.chdir(two.b)
        monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {two.a.resolve(), two.b.resolve()})
    else:
        monkeypatch.setenv("ORCH_ROOT", str(two.b))
    monkeypatch.setattr(addons, "active", lambda root: ["dashboard", "relay", "publish"])  # on in B
    settings = (two.b / ".orch" / "config.toml").read_bytes()
    assert cli.main(command(two)) == 2
    assert "belongs to another workspace" in capsys.readouterr().err
    assert effects == []
    assert runs.read(two.b, two.ticket_b) is None  # no claim was made in B
    assert not list(runs.run_dir(two.b).glob("tickets/*.json"))  # and no helper started on any ticket there
    assert (two.b / ".orch" / "config.toml").read_bytes() == settings
    assert not (two.b / "AGENTS.md").exists() and not (two.b / ".gitattributes").exists()  # orch share


def test_run_of_another_workspace_may_still_read(two, monkeypatch, capsys):
    monkeypatch.setenv("ORCH_ROOT", str(two.b))
    for command in (["ticket", "list"], ["ticket", "show", two.ticket_b], ["run", "status", two.ticket_b]):
        assert cli.main(command) == 0, command
    assert "ticket of B" in capsys.readouterr().out


def test_run_of_another_workspace_may_still_drop_into_the_inbox(two, monkeypatch, capsys):
    """ORCH-6294: open on purpose, as making a ticket is: it waits there for the person and starts nothing."""
    from orch import config, inbox_drop, inbox_place

    config.set_dispatcher(two.b, True, "human:t")  # on, so only the way it was put holds a start back
    why, put = [], inbox_place.may_start

    def may_start(*args, **kw):
        why.append(put(*args, **kw))
        return why[-1]

    monkeypatch.setattr(inbox_place, "may_start", may_start)
    monkeypatch.setenv("ORCH_ROOT", str(two.b))
    onto = ["--ticket", two.ticket_b]
    for more in (["--from", "A"], ["--from", "A", *onto], onto):  # as a tool, and as this computer's own
        words = f"from a run of A {len(more)}"
        assert cli.main(["inbox", "drop", "--text", words, *more]) == 0, capsys.readouterr()
    assert inbox_drop.listing(two.b)["counts"]["waiting"] >= 1
    assert why == [(False, "a guess or a helper only adds the note")]  # only the last one asks
    assert not list(runs.run_dir(two.b).glob("tickets/*.json"))


def test_run_of_another_workspace_may_still_read_what_the_other_parsers_show(two, monkeypatch, capsys):
    """ORCH-5296: the lists refuse by subcommand; the read ones of the same commands stay open."""
    monkeypatch.setenv("ORCH_ROOT", str(two.b))
    for command in (
        ["space", "list"],
        ["space", "show", "S"],
        ["space", "lead", "show", "S"],
        ["triage"],
        ["triage", "--start", "--no-run"],  # a ticket only: tickets stay open to it
        ["checks", "list"],
        ["tools", "list"],
        ["people", "list"],
        ["share"],  # ORCH-5338: the plain command and `status` only show
        ["share", "status"],
        ["private"],
        ["private", "status"],
        ["inbox", "list"],
        ["inbox", "rules"],  # ORCH-6223: without a switch it only shows
        ["chat", "status"],
        ["chat", "daily"],  # ORCH-6317: without --post it only shows
    ):
        assert cli.main(command) == 0, command
    assert not list(runs.run_dir(two.b).glob("tickets/*.json"))
    service_guard.own_workspace(two.b, "doctor", None)  # plain `orch doctor` is read-only: no Refused


@pytest.mark.parametrize("how", ["ORCH_ROOT", "cd"])
def test_run_of_another_workspace_may_still_look_at_relay_and_publish(two, how, monkeypatch, capsys):
    """ORCH-5361: the look stays open, and it sends nothing and makes no key with that workspace's sign-in."""
    from orch import cli_clients

    if how == "cd":
        monkeypatch.chdir(two.b)
        monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {two.a.resolve(), two.b.resolve()})
    else:
        monkeypatch.setenv("ORCH_ROOT", str(two.b))
    monkeypatch.setattr(addons, "active", lambda root: ["relay", "publish"])
    used = []
    monkeypatch.setattr(cli_clients, "_resend_waiting", lambda root: used.append("resend"))
    monkeypatch.setattr(cli_clients, "_key_once", lambda root: used.append("key"))
    for command in (
        ["relay", "status"],
        ["relay", "always"],
        ["relay", "always", "list"],
        ["relay", "outbox"],
        ["publish", "view"],
        ["publish", "pins"],
    ):
        assert cli.main(command) == 0, (command, capsys.readouterr().err)
    assert used == []
    for argv in (["contacts"], ["contacts", "list"], ["contacts", "unsigned"], ["whoami"]):
        parsed = cli.build_parser(command="relay").parse_args(["relay", *argv])
        service_guard.own_workspace(two.b, "relay", service_guard.subcommand(parsed))  # no Refused
    assert cli.main(["relay", "contacts"]) in (0, 2)  # B is not connected here: only the guard matters
    assert used == []
    monkeypatch.delenv("ORCH_RUN")  # the person there: a look still sends what waits
    assert cli.main(["relay", "always"]) == 0
    assert used == ["resend", "key"]


def test_a_look_from_elsewhere_sends_nothing_and_refreshes_nothing(two, monkeypatch):
    """ORCH-5873: the Relay page's view sends what waits and picks up new settings; not for a visitor."""
    from orch import net, relay

    monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {two.a.resolve(), two.b.resolve()})
    done = []
    monkeypatch.setattr(net, "load_service", lambda root, name: {})
    monkeypatch.setattr(relay, "outbox_list", lambda root: [{"id": "m_1"}])
    monkeypatch.setattr(relay, "resend_outbox", lambda root, t=None: done.append("send") or {"waiting": 0})
    monkeypatch.setattr(relay, "refresh", lambda root: done.append("refresh"))
    monkeypatch.setattr(relay, "_hint_applied", lambda root, m: False)
    inbox = two.b / ".orch" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "m_hint.json").write_text(json.dumps({"id": "m_hint", "type": "refresh-hint"}))
    relay.send_waiting(two.b)
    assert relay.auto_refresh(two.b) is False
    assert done == []
    monkeypatch.delenv("ORCH_RUN")  # the person there
    relay.send_waiting(two.b)
    assert relay.auto_refresh(two.b) is True
    assert done == ["send", "refresh"]


def test_a_list_from_elsewhere_carries_no_file_key_and_no_view_token(two, monkeypatch):
    """ORCH-5873: the list of what is shared stays open, the private links of it do not."""
    from orch import publish

    monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {two.a.resolve(), two.b.resolve()})
    for path, data in (
        (publish._keys_path(two.b), {"f_abc": "KEY"}),
        (publish._tokens_path(two.b), {"demo": "TOK"}),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
    app = lambda: [{"name": "demo", "url": "https://demo.example", "auth": True}]  # noqa: E731
    seen = json.dumps([publish.local_files(two.b), publish._app_links(two.b, app())])
    assert "f_abc" in seen and "KEY" not in seen and "TOK" not in seen
    monkeypatch.delenv("ORCH_RUN")
    seen = json.dumps([publish.local_files(two.b), publish._app_links(two.b, app())])
    assert "KEY" in seen and "TOK" in seen


def test_a_list_from_elsewhere_carries_no_address_of_a_plain_file(two, monkeypatch):
    """ORCH-6296: a plain link needs no key, so its address alone opens the file: not for a visitor, neither
    the one built here nor the one the server's list sends, online and offline."""
    from orch import net, publish
    from orch.errors import Refused

    monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {two.a.resolve(), two.b.resolve()})
    cfg = net.secrets_dir(two.b) / "publish.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"url": "https://pub.example", "workspace": "b", "token": "t"}))
    publish._remember(two.b, "f_abc", name="book.pdf", size=3, raw=True)
    pins = publish._pins_path(two.b)
    pins.parent.mkdir(parents=True, exist_ok=True)
    pins.write_text(json.dumps({"pins": [{"kind": "file", "id": "f_abc"}]}))
    there = True

    def api(root, method, path, body=None, **kw):
        if not there:
            raise Refused("No answer.")
        if path.startswith("/v1/files"):
            row = {"id": "f_abc", "name": "book.pdf", "size": 3, "expires_at": None, "raw": True}
            return {"items": [{**row, "url": "https://pub.example/d/f_abc/book.pdf"}]}
        return {"items": []}

    monkeypatch.setattr(publish, "_api", api)
    monkeypatch.setattr(publish, "unreachable", lambda e: True)
    for there in (True, False):
        listed = publish.list_all(two.b, quick=True)
        assert ("unreachable" in listed) is not there
        assert [f["name"] for f in listed["files"]] == ["book.pdf"]  # it still sees what is shared
        # the address is made of the server, the id and the name: without the id it can't be put together
        view = publish.view(two.b)
        seen = json.dumps([listed, view, publish.pins(two.b)])
        assert "pub.example" not in seen and "f_abc" not in seen
        assert "book.pdf" in json.dumps(view)
    monkeypatch.delenv("ORCH_RUN")  # the person there gets the address, both ways
    for there in (True, False):  # noqa: B007 - api() reads it
        files = publish.list_all(two.b, quick=True)["files"]
        assert [f["link"] for f in files] == ["https://pub.example/d/f_abc/book.pdf"]
        assert [p["id"] for p in publish.pins(two.b)] == ["f_abc"]


@pytest.mark.parametrize("how", ["ORCH_ROOT", "cd"])
def test_no_claim_and_no_start_reaches_another_workspace_below_the_commands(two, how, monkeypatch):
    """ORCH-5296: the claim and the start themselves refuse, so a command no list names (the next
    `space lead start`) still starts nothing in a workspace the run does not belong to."""
    from orch.errors import Refused

    if how == "cd":
        monkeypatch.chdir(two.b)
        monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {two.a.resolve(), two.b.resolve()})
    else:
        monkeypatch.setenv("ORCH_ROOT", str(two.b))
    for act in (
        lambda: runs.claim(two.b, two.ticket_b, "agent:claude", "claude", hand=True),
        lambda: runs.start(two.b, two.ticket_b, "agent:claude"),
        lambda: runs.start(two.b, two.ticket_b, "agent:claude", prepare=True),
    ):
        with pytest.raises(Refused, match="belongs to another workspace"):
            act()
    # and neither does a forward of the other workspace's Inbox: refused before an item is looked up
    read = []
    monkeypatch.setattr(inbox_forward, "_items", lambda *a: read.append(a))
    with pytest.raises(Refused, match="belongs to another workspace"):
        inbox_forward.forward(two.b, ["m_abc"], ["Demo"], by="agent:claude")
    assert read == []
    # ORCH-6223: nor a space or the Gatekeeper there, whatever name the caller gives itself
    me = "human:tester"
    for act in (
        lambda: inbox_space.run(two.b),
        lambda: inbox_keeper.run(two.b),
        lambda: inbox_suggest.run(two.b),
        lambda: inbox_points.take(two.b, {}),
        lambda: inbox_space.assign(two.b, ["m_abc"], "S", by=me),
        lambda: inbox_space.set_gatekeeper(two.b, False, by=me),
        lambda: inbox_space.set_level(two.b, "S", "sort", by=me),
        lambda: inbox_space.set_rule(two.b, "mail", "anna@example.com", None, by=me),
        lambda: inbox_keeper.let_through(two.b, ["m_abc"], by=me),
    ):
        with pytest.raises(Refused, match="belongs to another workspace"):
            act()
    assert not (two.b / ".orch" / "inbox" / "spaces.json").exists()
    assert not list(runs.run_dir(two.b).glob("tickets/*.json"))


def test_same_commands_from_a_run_of_the_workspace_itself_still_work(two, monkeypatch, capsys):
    """ORCH-5296: the run of A does in A what it may not do in B."""
    monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {two.a.resolve(), two.b.resolve()})
    assert cli.main(["ticket", "new", "second of A", "--json"]) == 0
    second = json.loads(capsys.readouterr().out)["id"]
    assert cli.main(["space", "new", "SA"]) == 0
    assert cli.main(["space", "add", "SA", second]) == 0
    # the guard lets it through: what answers is the rule of its own workspace (one ticket per session)
    assert cli.main(["space", "hold", "SA", second, "--by", "agent:claude"]) == 2
    assert "another workspace" not in capsys.readouterr().err
    assert cli.main(["space", "lead", "show", "SA"]) == 0
    assert cli.main(["triage", "--start", "--no-run"]) == 0
    assert runs.claim(two.a, second, "agent:claude", "claude", hand=True)["ticket"] == second
    for cmd, sub in (("space", "run"), ("space", "send"), ("space", "lead start"), ("triage", "--start")):
        service_guard.own_workspace(two.a, cmd, sub)  # no Refused
    service_guard.work(two.a)  # the floor under runs.claim and runs.start


def test_subcommand_is_read_from_whatever_name_its_parser_gave_it():
    """ORCH-5296, the cause: `orch space` keeps its subcommand in space_cmd, not in sub."""
    parse = lambda *argv: service_guard.subcommand(cli.build_parser(command=argv[0]).parse_args(argv))  # noqa: E731
    assert parse("space", "hold", "S") == "hold"
    assert parse("space", "lead", "start", "S") == "lead start"
    assert parse("space", "lead", "show", "S") == "lead show"
    assert parse("checks", "run") == "run"
    assert parse("logins", "remove", "x") == "remove"
    assert parse("secret", "profile", "set", "p") == "profile"  # the first level, not the deepest
    assert parse("run", "claim", "t_abcdef") == "claim"
    assert parse("triage", "--start") == "--start"
    assert parse("triage", "--start", "--no-run") is None
    assert parse("triage") is None
    assert parse("resume") is None


def test_run_of_another_workspace_may_still_pause(two, monkeypatch):
    """R8.6: the brake works from anywhere; turning automation back on does not."""
    from orch import brake

    monkeypatch.setenv("ORCH_ROOT", str(two.b))
    assert cli.main(["pause"]) == 0
    assert brake.paused(two.b)
    assert cli.main(["resume"]) == 2
    assert brake.paused(two.b)


def test_run_in_its_own_workspace_is_not_refused(two, monkeypatch):
    monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {two.a.resolve(), two.b.resolve()})
    assert not service_guard.run_from_elsewhere(two.a)
    assert service_guard.run_from_elsewhere(two.b)
    for cmd, sub in (("run", "claim"), ("secret", "env"), ("config", "set"), ("resume", None)):
        service_guard.own_workspace(two.a, cmd, sub)  # no Refused


def test_run_that_ended_still_counts_as_its_workspace(two, monkeypatch):
    """A helper orch started keeps its run on the ticket after the claim is gone."""
    from orch import tickets

    monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {two.a.resolve(), two.b.resolve()})
    tickets.run_started(two.a, two.ticket_a, two.run, "claude")
    runs.release(two.a, two.ticket_a)
    assert runs.read(two.a, two.ticket_a) is None
    assert not service_guard.run_from_elsewhere(two.a)
    assert service_guard.run_from_elsewhere(two.b)


def test_run_found_in_no_workspace_is_left_to_the_other_checks(two, monkeypatch):
    """An unknown run id is not called another workspace's: the checks that need a live run refuse it."""
    monkeypatch.setenv("ORCH_RUN", "r_unknown1")
    assert not service_guard.run_from_elsewhere(two.b)


def test_no_run_means_no_workspace_check(two, monkeypatch):
    monkeypatch.delenv("ORCH_RUN")
    service_guard.own_workspace(two.b, "run", "claim")  # a person's own session, or an agent with no run


# ---- ORCH-5414: an add-on's command, wherever the word stands, and its settings


@pytest.mark.parametrize(
    "argv, subs",
    [
        (["stop"], ["stop"]),
        (["--dir", ".", "stop"], ["stop"]),
        (["--dir=.", "stop", "--json"], ["stop"]),
        (["--dir", ".", "--dir=x", "script", "list"], ["script"]),
        (["--", "stop"], ["stop"]),
        (["--di", ".", "stop"], [".", "stop"]),  # an option orch does not know: its value, or the word itself
        (["--json", "stop"], ["stop"]),
        (["--ticket", "t", "--by=x", "--run", "r", "open"], ["t", "r", "open"]),
        (["--help"], []),
        ([], []),
        (["--dir"], []),
    ],
)
def test_addon_subcommand_is_found_behind_options(argv, subs):
    lines = service_guard.addon_lines(argv)
    assert [line[0] for line in lines] == subs
    assert all(argv[len(argv) - len(line) :] == line for line in lines)  # each is the line from that word on


@pytest.mark.parametrize("front", [[], ["--dir", "."], ["--dir=."], ["--di", "."]])
def test_helper_shell_cannot_stop_an_addon_with_an_option_in_front(workspace, monkeypatch, front):
    busy(workspace, "helper")
    monkeypatch.setattr(addons, "active", lambda root: ["review"])
    monkeypatch.setattr(addons, "discover", lambda: {"review": {"run": "orch_review"}})
    with pytest.raises(service_guard.Refused, match="orch ask"):
        service_guard.addon(workspace, "review", [*front, "stop"])
    service_guard.addon(workspace, "review", [*front, "list"])  # no Refused


@pytest.fixture
def repeats(two, monkeypatch):
    """An add-on that is on in both workspaces and names its read commands; what reached its program."""
    manifest = {
        "run": "orch_repeats",
        "description": "d",
        "acts": {},
        "read_commands": ["list", "status", "script list"],
    }
    monkeypatch.setattr(addons, "active", lambda root: ["repeats"])
    monkeypatch.setattr(addons, "discover", lambda: {"repeats": manifest})
    monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {two.a.resolve(), two.b.resolve()})
    ran, real = [], addons.subprocess.run

    def child(cmd, *a, **k):
        if "orch_repeats" not in cmd:
            return real(cmd, *a, **k)
        ran.append(cmd[cmd.index("orch_repeats") + 1 :])
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(addons.subprocess, "run", child)
    monkeypatch.setattr(addons, "_start_detached", lambda root, name, cmd, env: ran.append(["detached"]) or 0)
    return ran


ADDON_CHANGES = [
    lambda w: ["stop"],
    lambda w: ["--dir", str(w.b), "stop"],
    lambda w: [f"--dir={w.b}", "stop"],
    lambda w: ["--di", str(w.b), "stop"],
    lambda w: ["--dir", str(w.b), "start"],
    lambda w: ["repeat", w.ticket_b, "every day at 9"],
    lambda w: ["--dir", str(w.b), "repeat", w.ticket_b, "every day at 9"],
    lambda w: ["script", "allow", "x"],
    lambda w: ["script", "--json", "list"],  # not as the add-on names it: refused, never guessed
    lambda w: ["set", "--mode", "off"],
    lambda w: [],  # no word: the add-on's default command, which may serve
    lambda w: ["--json"],
    lambda w: ["--", "--help"],
]
ADDON_READS = [
    lambda w: ["list"],
    lambda w: ["list", "--json"],
    lambda w: ["--dir", str(w.b), "list"],
    lambda w: [f"--dir={w.b}", "status"],
    lambda w: ["script", "list"],
    lambda w: ["--help"],
]


def _in_b(two, how, monkeypatch):
    if how == "cd":
        monkeypatch.chdir(two.b)
    else:
        monkeypatch.setenv("ORCH_ROOT", str(two.b))


@pytest.mark.parametrize("argv", ADDON_CHANGES)
@pytest.mark.parametrize("how", ["ORCH_ROOT", "cd"])
def test_run_of_another_workspace_cannot_stop_or_set_an_addon_here(
    two, repeats, argv, how, monkeypatch, capsys
):
    _in_b(two, how, monkeypatch)
    assert cli.main(["repeats", *argv(two)]) == 2
    assert "belongs to another workspace" in capsys.readouterr().err
    assert repeats == []  # the add-on's program never ran


@pytest.mark.parametrize("argv", ADDON_READS)
@pytest.mark.parametrize("how", ["ORCH_ROOT", "cd"])
def test_run_of_another_workspace_may_still_read_an_addon_here(two, repeats, argv, how, monkeypatch):
    _in_b(two, how, monkeypatch)
    assert cli.main(["repeats", *argv(two)]) == 0
    line = argv(two)
    if line[0].startswith("--dir"):  # its program gets the full path that was checked (ORCH-5506)
        line = ["--dir", str(two.b.resolve()), *line[1 if "=" in line[0] else 2 :]]
    assert repeats == [line]


@pytest.mark.parametrize("front", [["--dir", "ws/deep"], ["--dir=ws/deep"], ["--json", "--di", "ws/deep"]])
def test_addon_gets_the_folder_that_was_checked(two, repeats, front, tmp_path, monkeypatch):
    """A folder typed from where the person stands: the program runs in the workspace, where the same words
    are another folder or none (ORCH-5506)."""
    here = tmp_path / "here"
    (here / "ws" / ".orch").mkdir(parents=True)
    (here / "ws" / "deep").mkdir()
    monkeypatch.chdir(here)
    assert cli.main(["repeats", *front, "list"]) == 0
    before = ["--json"] if front[0] == "--json" else []
    assert repeats == [[*before, "--dir", str((here / "ws").resolve()), "list"]]


def test_addon_folder_that_is_no_workspace_stays_that_folder(two, repeats, tmp_path, monkeypatch):
    """The add-on says itself that no workspace is there; it never reads the words from another folder."""
    (tmp_path / "plain").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ORCH_ROOT", str(two.a))
    assert cli.main(["repeats", "--dir", "plain", "list"]) == 0
    assert repeats == [["--dir", str((tmp_path / "plain").resolve()), "list"]]


@pytest.mark.parametrize("more", [["--dir", "x", "list"], ["list", "--dir=x"], ["list", "--di", "x"]])
def test_addon_takes_one_folder_only(two, repeats, more, capsys):
    assert cli.main(["repeats", "--dir", str(two.a), *more]) == 2
    assert "Give --dir once" in capsys.readouterr().err
    assert repeats == []


def test_addon_command_keeps_its_own_folder_option_and_values(two, repeats, monkeypatch):
    """Behind the command `--dir` is the command's own (export --dir out), after `--` it is a value."""
    monkeypatch.chdir(two.a)
    for line in (["export", "--dir", "out"], ["--dir", str(two.a.resolve()), "export", "--", "--dir", "x"]):
        assert cli.main(["repeats", *line]) == 0
        assert repeats.pop() == line


@pytest.mark.parametrize(
    "argv", [a for a in ADDON_CHANGES if a(SimpleNamespace(b="", ticket_b=""))[-1:] != ["stop"]]
)
def test_addon_commands_from_a_run_of_the_workspace_itself_still_work(two, repeats, argv, monkeypatch):
    w = SimpleNamespace(b=two.a, ticket_b=two.ticket_a)  # the same lines, in A where the run belongs
    assert cli.main(["repeats", *argv(w)]) == 0
    assert repeats == [["detached"] if "start" in argv(w) else argv(w)]


@pytest.mark.parametrize("front", [["--di"], ["--di="], ["--dir"], ["--dir="]])
def test_run_cannot_reach_another_workspace_through_the_addons_own_folder_option(
    two, repeats, front, monkeypatch, capsys
):
    """From A, with nothing in the environment pointing at B: the add-on would use the folder it is given."""
    for where in (two.b, two.b / ".orch"):
        dir_ = [front[0] + str(where)] if front[0].endswith("=") else [front[0], str(where)]
        assert cli.main(["repeats", *dir_, "repeat", two.ticket_b, "every day at 9"]) == 2
        assert "belongs to another workspace" in capsys.readouterr().err
    assert repeats == []


def test_addon_without_read_commands_is_as_before(two, repeats, monkeypatch):
    """No key: only start, stop and restart are refused to a run of another workspace."""
    monkeypatch.setattr(
        addons, "discover", lambda: {"repeats": {"run": "orch_repeats", "description": "d", "acts": {}}}
    )
    monkeypatch.setenv("ORCH_ROOT", str(two.b))
    assert cli.main(["repeats", "repeat", two.ticket_b, "every day at 9"]) == 0
    assert cli.main(["repeats", "--dir", str(two.b), "stop"]) == 2
    assert repeats == [["repeat", two.ticket_b, "every day at 9"]]


def test_shipped_addons_that_name_read_commands_keep_changes_out_of_them(two, monkeypatch):
    """Every shipped add-on with `read_commands`: what it names is open to a run of another workspace, and
    the words that start, stop or set something are not among them."""
    shipped = json.loads((Path(addons.__file__).parent / "shipped_addons.json").read_text(encoding="utf-8"))
    catalog = {n: m for n, m in shipped.items() if n not in addons.CORE_ADDONS}
    assert catalog and [n for n, m in catalog.items() if not m.get("read_commands")] == []  # ORCH-5506: all
    monkeypatch.setattr(addons, "discover", lambda: catalog)
    monkeypatch.setattr(addons, "active", lambda root: list(catalog))
    monkeypatch.setattr(service_guard, "run_from_elsewhere", lambda root: True)
    for name, m in catalog.items():
        for read in m["read_commands"]:
            service_guard.addon(two.b, name, ["--dir", str(two.b), *read.split(), "--json"])
        for word in "start stop restart run serve set act repeat remote on off".split():
            with pytest.raises(service_guard.Refused, match="belongs to another workspace"):
                service_guard.addon(two.b, name, ["--dir", str(two.b), word])


def test_a_helper_still_answers_in_the_chat_of_its_own_workspace(two, monkeypatch, capsys):
    """ORCH-6317: only a run of another workspace is refused."""
    monkeypatch.setenv("ORCH_ROOT", str(two.a))
    monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {two.a.resolve(), two.b.resolve()})
    assert cli.main(["chat", "reply", "from its own run", "--ticket", two.ticket_a]) == 0, capsys.readouterr()
    assert cli.main(["chat", "daily", "--post"]) == 0
