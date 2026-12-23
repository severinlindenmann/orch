"""`orch start` in a real terminal opens the page with a launch token (it crashed: a local import
shadowed the module-level `orch_home`, UnboundLocalError), and no function re-imports a name its module
already imports."""

import argparse
import ast
from pathlib import Path

import pytest

from orch import cli_status, pagelaunch, services, term, worktrees


def test_start_in_a_terminal_opens_the_launch_url(tmp_path, monkeypatch):
    (tmp_path / ".orch").mkdir()
    rows = [{"addon": "dashboard", "url": "http://127.0.0.1:8421"}]
    monkeypatch.setattr(services, "start", lambda root: rows)
    monkeypatch.setattr(worktrees, "schedule_sweep", lambda root: None)
    monkeypatch.setattr(term, "is_terminal", lambda stream: True)
    monkeypatch.setattr(pagelaunch, "write_launch_token", lambda root, server: "tok123")
    opened = []
    monkeypatch.setattr(pagelaunch, "open_browser", lambda url: opened.append(url))
    args = argparse.Namespace(cmd="start", print_launch_url=False, json=False, no_open=False)
    cli_status._services_cmd(args, tmp_path)
    assert opened == ["http://127.0.0.1:8421#launch=tok123"]


KNOWN: set[str] = set()


def test_no_function_reimports_a_module_level_orch_name():
    """A function-local `from orch import X` makes X local to the WHOLE function: any use before that line
    (or on another branch) raises UnboundLocalError; ruff F823 misses it when the use is later in the source.
    KNOWN: grandfathered sites (none left; new ones fail)."""
    src = Path(__file__).resolve().parents[1] / "src" / "orch"
    bad = []
    for f in sorted(src.rglob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        top = set()
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module == "orch":
                top |= {a.asname or a.name for a in node.names}
            elif isinstance(node, ast.Import):
                top |= {(a.asname or a.name).split(".")[0] for a in node.names}
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.ImportFrom) and node.module == "orch":
                    for a in node.names:
                        key = f"{f.relative_to(src)}:{fn.name}:{a.asname or a.name}"
                        if (a.asname or a.name) in top and key not in KNOWN:
                            bad.append(f"{f.relative_to(src)}:{node.lineno} {fn.name}: {a.asname or a.name}")
    assert not bad, "local import shadows a module-level import:\n" + "\n".join(bad)


def test_print_launch_url_names_this_computer_as_other_computers_reach_it(tmp_path, monkeypatch, capsys):
    """Remote listening on (ORCH-106): the printed sign-in link uses the [dashboard] listen name and port,
    read from the settings file (never a link the add-on hands back); other pages keep their local link."""
    (tmp_path / ".orch").mkdir()
    (tmp_path / ".orch" / "config.toml").write_text(
        '[dashboard]\nlisten = "0.0.0.0"\nlisten_port = 8791\nlisten_name = "Dev.Example"\n'
    )
    rows = [
        {"addon": "dashboard", "url": "http://127.0.0.1:8421"},
        {"addon": "insights", "url": "http://127.0.0.1:8422"},
    ]
    monkeypatch.setattr(services, "start", lambda root: rows)
    monkeypatch.setattr(worktrees, "schedule_sweep", lambda root: None)
    monkeypatch.setattr(pagelaunch, "is_test_workspace", lambda root: True)
    monkeypatch.setattr(pagelaunch, "write_launch_token", lambda root, server, life=0, why=None: "tok123")
    args = argparse.Namespace(cmd="start", print_launch_url=True, json=False, no_open=False)
    cli_status._services_cmd(args, tmp_path)
    out = capsys.readouterr().out
    assert "launch dashboard: http://dev.example:8791/#launch=tok123" in out
    assert "launch insights: http://127.0.0.1:8422/#launch=tok123" in out


def test_behind_a_gateway_every_link_names_the_gateway(tmp_path):
    """ORCH-4310 (MGMT-118): loopback behind a gateway on this computer; the link is the gateway's address."""
    (tmp_path / ".orch").mkdir()
    cfg = tmp_path / ".orch" / "config.toml"
    cfg.write_text(
        '[dashboard]\nlisten = "127.0.0.1"\nlisten_port = 8791\nlisten_name = "dev.example"\n'
        'listen_url = "https://Dash.Example:443"\n'
    )
    assert pagelaunch.remote_base(tmp_path, "dashboard") == "https://dash.example"
    for bad in (
        "http://dash.example",
        "https://dash.example/x",
        "https://a@dash.example",
        "dash.example",
        "https://dash.example:0",
        "https://dash.example:00443",
        "https://dash.example:70000",
    ):
        cfg.write_text(f'[dashboard]\nlisten = "127.0.0.1"\nlisten_port = 8791\nlisten_url = "{bad}"\n')
        assert pagelaunch.remote_base(tmp_path, "dashboard") is None, bad
    assert pagelaunch.gateway_url("https://dash.example:8443/") == "https://dash.example:8443"
    assert pagelaunch.gateway_url("HTTPS://DASH.Example.") == "https://dash.example"
    cfg.write_text(  # a gateway goes with loopback only: no link to it while listening elsewhere
        '[dashboard]\nlisten = "100.64.0.5"\nlisten_port = 8791\nlisten_url = "https://dash.example"\n'
    )
    assert pagelaunch.remote_base(tmp_path, "dashboard") is None


def test_no_remote_link_for_a_bad_or_missing_setting(tmp_path):
    (tmp_path / ".orch").mkdir()
    cfg = tmp_path / ".orch" / "config.toml"
    assert pagelaunch.remote_base(tmp_path, "dashboard") is None
    for bad in (
        'listen = "0.0.0.0"\nlisten_port = 8791\nlisten_name = "evil.example/x"\n',
        'listen = "0.0.0.0"\nlisten_port = 80\nlisten_name = "ok.example"\n',
        'listen_port = 8791\nlisten_name = "ok.example"\n',  # off: no listen
        'listen = "0.0.0.0"\nlisten_port = 8791\n',  # no name
    ):
        cfg.write_text("[dashboard]\n" + bad)
        assert pagelaunch.remote_base(tmp_path, "dashboard") is None, bad


def test_start_and_status_name_orch_login_beside_the_dashboard_address(tmp_path, monkeypatch, capsys):
    """ORCH-4897: the bare address only shows the Sign in page. Only this workspace's dashboard gets the
    words: orch login opens the workspace of the folder it runs in. Never other add-ons or a stopped one."""
    root, other = tmp_path / "mine", tmp_path / "other"
    for ws in (root, other):
        (ws / ".orch").mkdir(parents=True)
    rows = [
        {"addon": "dashboard", "running": True, "url": "http://127.0.0.1:8421"},
        {"addon": "insights", "running": True, "url": "http://127.0.0.1:8422"},
    ]
    theirs = [{"addon": "dashboard", "running": True, "url": "http://127.0.0.1:9421"}]
    monkeypatch.setattr(services, "start", lambda root: rows)
    monkeypatch.setattr(services, "workspace_rows", lambda root: rows)
    monkeypatch.setattr(
        services, "status", lambda: [{"workspace": str(other.resolve()), "name": "other", "addons": theirs}]
    )
    monkeypatch.setattr(worktrees, "schedule_sweep", lambda root: None)
    want = {  # start prints the address; status only says running (ORCH-4900)
        "start": "  dashboard   http://127.0.0.1:8421 - open it: orch login",
        "status": "  dashboard   running   open it: orch login",
    }
    for cmd in ("start", "status"):
        args = argparse.Namespace(cmd=cmd, print_launch_url=False, json=False, no_open=True)
        cli_status._services_cmd(args, root)
        lines = capsys.readouterr().out.splitlines()
        assert want[cmd] in lines, (cmd, lines)
        assert sum("orch login" in x for x in lines) == 1, (cmd, lines)
    assert "  dashboard   running" in lines  # the other workspace's page: no words
    off = cli_status._service_line({"addon": "dashboard", "running": False}, here=True)
    assert "orch login" not in off


@pytest.mark.parametrize("cmd", ["start", "restart"])
@pytest.mark.parametrize(
    ("rows", "link"),
    [
        ([], False),
        ([{"addon": "scheduler", "running": True, "pid": 7}], False),
        ([{"addon": "insights", "running": True, "url": "http://127.0.0.1:8422"}], False),
        ([{"addon": "dashboard", "running": False, "idle": True}], False),
        ([{"addon": "dashboard", "running": True, "url": "http://127.0.0.1:8421"}], True),
    ],
)
def test_the_next_line_names_the_dashboard_link_only_when_one_is_shown(
    proj, run, monkeypatch, cmd, rows, link
):
    """ORCH-5130: with no dashboard running there is no link above, so Next names neither."""
    run("init", "--yes")
    monkeypatch.setattr(services, "start", lambda root: rows)
    monkeypatch.setattr(services, "stop", lambda root: [])
    monkeypatch.setattr(worktrees, "schedule_sweep", lambda root: None)
    code, out, err = run(cmd, "--no-open")
    assert code == 0, (out, err)
    want = "keep working; the dashboard link is above. orch ticket list" if link else "orch ticket list"
    assert out.strip().splitlines()[-1] == f"Next: {want}"
    assert ("http://127.0.0.1:8421" in out) is link
