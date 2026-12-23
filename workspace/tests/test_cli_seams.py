"""W0 seams: moved commands behave exactly like before; hidden placeholders say not available.

The help goldens double as the proof that the placeholder groups are hidden.
"""
# ruff: noqa: E501

import pytest

from orch import cli, tickets

# Captured in an empty folder (help examples and next step since the CLI help text pass) (plus orch tokens, ORCH-82, and run, agents, config, ORCH-1877, in --help-all only); the only fields that vary by program name are normalised.
GOLDEN = {
    "--help": 'usage: orch [-h] [--version] <command> ...\n\norch keeps your work in tickets: each\nwith a checklist and the evidence of\nwhat was done, for any AI tool.\n\nExamples, inside a workspace:\n  See your tickets: orch ticket list\n  See what needs your answer: orch needs\n\npositional arguments:\n  <command>\n    init        set up this folder (safe to repeat)\n    work-check  say so when files changed without a ticket\n    update      install the latest orch and the add-ons you use\n    start       start the add-ons that run in the background here\n    stop        stop them (asks which workspace when you are outside one)\n    restart     stop and start the add-ons that run in the background here\n    status      what runs in the background, and where\n    login       open the dashboard in your browser, signed in\n    pause       stop all automation in this workspace\n    resume      turn automation back on after orch pause\n    addon       add-ons: add, remove, list\n    diag        look into what orch did; save or delete local reports\n    report      report a problem or a feature wish\n    doctor      show what is wrong with orch here (read-only)\n    uninstall   take orch out of this folder (your tickets stay)\n    ticket      tickets\n    check       checklist\n    ask         ask a question and wait for the answer\n    needs       what waits for a person\n    counts      the numbers every page shows (needs you, working, blocked)\n    review      the page where you answer what waits for you (list, answer,\n                link)\n    shot        screenshots of a page or file, with no keychain window\n    look        the workspace icon and colour\n\noptions:\n  -h, --help    show this help message and exit\n  --version     show program\'s version number and exit\n\nMore commands: orch --help-all\n\nNext step: orch init  (in a new folder), then orch ticket new "<title>"\n',
    "--help-all": 'usage: orch [-h] [--version] <command> ...\n\norch keeps your work in tickets: each\nwith a checklist and the evidence of\nwhat was done, for any AI tool.\n\nExamples, inside a workspace:\n  See your tickets: orch ticket list\n  See what needs your answer: orch needs\n\npositional arguments:\n  <command>\n    init        set up this folder (safe to repeat)\n    work-check  say so when files changed without a ticket\n    tokens      tokens per model and per ticket (read-only)\n    changes     release notes: done tickets by kind, with their links (read-\n                only)\n    triage      list the tickets that need a look (read-only)\n    update      install the latest orch and the add-ons you use\n    start       start the add-ons that run in the background here\n    stop        stop them (asks which workspace when you are outside one)\n    restart     stop and start the add-ons that run in the background here\n    status      what runs in the background, and where\n    login       open the dashboard in your browser, signed in\n    pause       stop all automation in this workspace\n    resume      turn automation back on after orch pause\n    addon       add-ons: add, remove, list\n    diag        look into what orch did; save or delete local reports\n    report      report a problem or a feature wish\n    doctor      show what is wrong with orch here (read-only)\n    uninstall   take orch out of this folder (your tickets stay)\n    checks      the logins and tools this workspace depends on\n    skill       the skills of this workspace and their headers\n    tools       the tools this workspace uses and their updates\n    ticket      tickets\n    wait        same as: ticket wait\n    check       checklist\n    log         add a history entry\n    ask         ask a question and wait for the answer\n    answer      answer a question\n    ref         references to useful work\n    ext         add-on data on a ticket\n    run         start your helper on a ticket, watch it, stop it\n    needs       what waits for a person\n    counts      the numbers every page shows (needs you, working, blocked)\n    review      the page where you answer what waits for you (list, answer,\n                link)\n    shot        screenshots of a page or file, with no keychain window\n    agents      the helpers found here and the one this folder uses\n    config      settings of this workspace and its helpers\n    look        the workspace icon and colour\n    manager     the always-on Manager session\n    session     sessions without a ticket\n    inbox       drops that wait until they are on a ticket\n    space       spaces: one place per bigger topic\n    activity    what happened in this workspace, also as it happens (read-\n                only)\n    mcp         the MCP servers of this workspace, for every helper tool\n    lock        take turns on a shared browser, mailbox or deploy\n\noptions:\n  -h, --help    show this help message and exit\n  --version     show program\'s version number and exit\n\nNext step: orch init  (in a new folder), then orch ticket new "<title>"\n',
    "status": "Nothing runs in the background. Start it in a workspace: orch start\norch 0.1.0 (development build)\nNext: orch ticket list\n",
    "status --json": "[]\n",
    # ORCH-2120: inactive core clients stay out of ordinary workspace output.
    "addon list": "No add-ons are installed. Turn one on with: orch addon add <name>\nNext: turn one on with: orch addon add <name>\n",
    "addon list --json": "[]\n",
    "start --help": "usage: orch start [-h] [--json] [--by BY] [--no-open]\n\noptions:\n  -h, --help  show this help message and exit\n  --json      machine-readable output\n  --by BY     actor, agent:<tool> or human:<name> (default: detected)\n  --no-open   do not open the dashboard in the browser\n\nExamples:\n  orch start\n  orch start --no-open\n\nNext step: orch ticket list\n",
    "stop --help": "usage: orch stop [-h] [--json] [--by BY] [--all] [--pick] [PATH|NAME]\n\npositional arguments:\n  PATH|NAME   the workspace to stop\n\noptions:\n  -h, --help  show this help message and exit\n  --json      machine-readable output\n  --by BY     actor, agent:<tool> or human:<name> (default: detected)\n  --all       stop every running workspace\n  --pick      choose from the running workspaces\n\nExamples:\n  orch stop\n  orch stop --all\n\nNext step: orch ticket list\n",
    "addon --help": "usage: orch addon [-h] <command> ...\n\npositional arguments:\n  <command>\n    add        install add-ons and turn them on here\n    remove     turn an add-on off in this workspace\n    uninstall  uninstall an add-on\n    list       the add-ons and whether each is on here\n    outdated   add-ons from a link that have a newer version\n    update     update an add-on from a link (shows what changes)\n    back       go back to the version before the last update\n    new        make an add-on in this workspace from the template\n    try        run a command of an add-on made here once, before it is turned\n               on\n    check      check an add-on against the add-on contract\n\noptions:\n  -h, --help   show this help message and exit\n\nExamples:\n  orch addon list\n  orch addon add <name>\n\nNext step: orch addon <command> --help  (its examples)\n",
}


@pytest.mark.parametrize("cmd", list(GOLDEN))
def test_output_is_unchanged(proj, capsys, cmd):
    try:
        code = cli.main(cmd.split())
    except SystemExit as e:  # --help exits from argparse
        code = e.code
    cap = capsys.readouterr()
    assert code == 0 and cap.out == GOLDEN[cmd] and cap.err == ""


def test_provenance_unchanged(proj, monkeypatch):
    monkeypatch.delenv("ORCH_AGENT", raising=False)
    assert tickets.agent_tool() is None
    monkeypatch.setenv("CLAUDECODE", "1")
    assert tickets.current_actor() == "agent:claude"
    monkeypatch.setenv("ORCH_AGENT", "x")
    assert tickets.current_actor() == "agent:x"
