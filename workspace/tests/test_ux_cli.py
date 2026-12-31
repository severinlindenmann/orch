"""UX round 1: profile, idempotent blocks, working links, plain errors."""

import json
import re

import pytest
from conftest import turn_on
from fakes import WS

from orch import skills


def connect(run, srv, svc):
    return run(svc, "connect", srv.url, "--workspace", WS, "--token", srv.token)


def test_relay_profile_show_and_change(proj, run, rel):
    connect(run, rel, "relay")
    code, out, _ = run("relay", "profile")
    assert code == 0 and "Description: d" in out
    code, out, err = run("relay", "profile", "--description", "Builds sites", "--tags", "web, design")
    assert code == 0, err
    assert "Sent to the owner for approval." in out
    assert "Nothing changes until they approve" in out and out.count("Builds sites") == 1
    assert "Waiting for the owner to approve" in out
    patch = [c for c in rel.calls if c[0] == "PATCH" and "description" in json.loads(c[3])][0]
    assert json.loads(patch[3]) == {"description": "Builds sites", "tags": ["web", "design"]}
    # no arguments: current values stay, the proposal is shown as waiting
    shown = run("relay", "profile")[1]
    assert "Description: d" in shown and "Waiting for the owner to approve: Builds sites" in shown


def test_publish_profile_and_limits(proj, run, pub):
    connect(run, pub, "publish")
    assert run("publish", "profile", "--tags", "a,b")[0] == 0
    assert pub.me["tags"] == [] and pub.me["pending"]["tags"] == ["a", "b"]
    code, _, err = run("publish", "profile", "--description", "x" * 281)
    assert code == 2 and "280" in err
    code, _, err = run("publish", "profile", "--tags", ",".join(f"t{i}" for i in range(9)))
    assert code == 2 and "8 tags" in err


def test_second_init_and_addon_blocks_do_not_nest(proj):
    body = "<!-- orch:begin orch-x -->\n## orch-x\nHello\n<!-- orch:end orch-x -->\n"
    for _ in range(3):
        skills.set_block(proj, "orch-x", body)
    text = (proj / ".orch/harness/AGENTS.orch.md").read_text()
    assert text == "## orch-x\nHello\n"


def test_block_file_either_case(tmp_path):
    (tmp_path / "agents-block.md").write_text("## s\nhi")
    assert skills.read_block(tmp_path, "s") == "## s\nhi"


def test_share_link_has_the_real_key(proj, run, pub, tmp_path):
    connect(run, pub, "publish")
    f = tmp_path / "r.txt"
    f.write_text("hello")
    out = run("publish", "file", str(f))[1]
    link = [ln for ln in out.splitlines() if "#k=" in ln][0]
    assert re.fullmatch(r"\S+/f/f_[a-z0-9]+#k=[A-Za-z0-9_-]{43}", link)


def test_check_done_unknown_ticket_says_so_first(proj, run):
    code, _, err = run("check", "done", "t_nope", "c1")
    assert code == 2 and "doesn't exist" in err and "proof" not in err


def test_repeat_private_deploy_still_prints_the_link(proj, run, pub, tmp_path):
    connect(run, pub, "publish")
    app = tmp_path / "myapp"
    assert run("publish", "new", "static", str(app))[0] == 0
    first = run("publish", "app", str(app))[1]
    assert "?token=" in first
    orig = pub.routes
    # the server only shows the token the first time
    pub.routes = [
        (m, r, (lambda mm, q, b, fn=fn: _no_token(fn(mm, q, b)))) if m == "PUT" else (m, r, fn)
        for m, r, fn in orig
    ]
    again = run("publish", "app", str(app))[1]
    assert "?token=" in again
    assert "?token=" in run("publish", "list")[1]


def _no_token(res):
    status, obj = res[0], dict(res[1])
    obj.pop("view_token", None)
    return status, obj


def test_ticket_list_hides_finished(proj, run, new_ticket):
    t = new_ticket("Open one")
    run("ticket", "status", t, "done")
    out = run("ticket", "list")[1]
    assert "Open one" not in out and "1 finished" in out
    assert "Open one" in run("ticket", "list", "--all")[1]


def test_check_done_shorthand_and_duplicate_question(proj, run, new_ticket):
    t = new_ticket()
    run("check", "add", t, "Ship")
    assert run("check", "done", t, "c1", "--command", "pytest -q")[0] == 0
    run("ask", t, "Which?", "--option", "A")
    run("ask", t, "Which?", "--option", "A")
    shown = json.loads(run("ticket", "show", t, "--json")[1])
    assert len(shown["questions"]) == 1


def test_help_hides_advanced_until_help_all(run, capsys):
    import pytest

    with pytest.raises(SystemExit):
        run("--help")
    assert not re.search(r"^\s+answer\s", capsys.readouterr().out, re.M)
    with pytest.raises(SystemExit):
        run("--help-all")
    assert re.search(r"^\s+answer\s", capsys.readouterr().out, re.M)


def _exit(run, capsys, *argv):
    with pytest.raises(SystemExit) as e:
        run(*argv)
    cap = capsys.readouterr()
    return e.value.code, cap.err + cap.out


def test_plain_usage_errors(proj, run, capsys):
    code, err = _exit(run, capsys, "nonsense")
    assert code == 2 and '"nonsense" is not an orch command' in err and "invalid choice" not in err
    code, err = _exit(run, capsys, "ticket", "status", "t_x", "nonsense")
    assert code == 2 and '"nonsense" is not a ticket status' in err and "command" not in err
    code, err = _exit(run, capsys, "ticket", "new")
    assert code == 2 and 'orch ticket new "Fix the login"' in err and "positional" not in err
    code, err = _exit(run, capsys, "ticket", "nonsense")
    assert code == 2 and '"nonsense" is not an orch ticket command' in err
    code, err = _exit(run, capsys, "check")  # a missing command names the commands, not argparse's "sub"
    assert code == 2 and "Say what to do: orch check <command>, one of: add, " in err and "sub" not in err
    assert ", done." in err
    code, err = _exit(run, capsys)  # orch alone: four commands to start with, not all fifty (ORCH-4900)
    assert code == 2 and err.startswith("orch keeps your work in tickets.") and len(err.splitlines()) == 6
    assert "orch login" in err and err.endswith("All commands: orch --help\n") and "triage" not in err


def test_wrong_status_filter_is_a_value_not_a_command(proj, run, capsys, new_ticket):
    from orch import tickets

    t = new_ticket()
    before = {p.name: p.read_bytes() for p in (proj / ".orch" / "tickets").iterdir() if p.is_file()}
    names = ", ".join(tickets.STATUSES)
    for argv in (["--status", "working"], ["--status", "Working", "--json"]):  # ORCH-2772: shown name works
        code, _, err = run("ticket", "list", *argv)
        assert code == 0, err
    code, err = _exit(run, capsys, "ticket", "list", "--status", "nonsense")
    assert code == 2 and err == f'"nonsense" is not a status to filter by. Choose one of: {names}.\n'
    code, _, err = run("ticket", "list", "--status", "won't do")  # ORCH-2772: Won't do is dropped
    assert code == 0, err
    assert {p.name: p.read_bytes() for p in (proj / ".orch" / "tickets").iterdir() if p.is_file()} == before

    code, out, _ = run("ticket", "list", "--status", "active", "--json")
    assert code == 0 and json.loads(out) == []
    run("ticket", "status", t, "active")
    code, out, _ = run("ticket", "list", "--status", "active", "--json")
    assert code == 0 and [x["id"] for x in json.loads(out)] == [t]
    code, err = _exit(run, capsys, "ticket", "status", t, "nonsense")
    assert code == 2 and err == f'"nonsense" is not a ticket status. Choose one of: {names}.\n'
    code, _, err = run("ticket", "status", t, "Working")  # ORCH-2772: the name ticket show prints
    assert code == 0, err


def test_a_shipped_addon_that_is_off_says_how_to_turn_it_on(proj, run, capsys, monkeypatch):
    from orch import addons

    monkeypatch.setattr(addons, "discover", lambda: {})  # not installed here (the clean e2e home)
    assert "usage" in addons.SHIPPED_ADDONS
    code, out, err = run("usage")
    assert code == 2 and "Turn it on: orch addon add usage" in err and "not an orch command" not in err


def test_not_connected_and_unknown_recipient_are_plain(proj, run):
    turn_on(proj, "relay")
    code, _, err = run("relay", "inbox")
    assert code == 2 and "relay admin page" in err and "<token>" not in err and "(" not in err
    code, _, err = run("relay", "send", "Nobody", "hi")
    assert code == 2 and "orch relay refresh" in err and ".json" not in err


def test_ticket_new_next_step(proj, run):
    code, out, _ = run("ticket", "new", "Do it")
    assert code == 0 and "orch check add" in out


def test_help_lists_everyday_commands(proj, run, capsys):
    turn_on(proj, "relay")
    out = _exit(run, capsys, "relay", "--help")[1]
    assert all(c in out for c in ("send", "whoami", "connect", "inbox"))
