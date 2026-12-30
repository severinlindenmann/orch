"""cli_needs.py: `orch needs` and `orch counts` in an isolated workspace."""

import json

from orch import cli_needs


def _ticket(run, title="Do it"):
    return json.loads(run("ticket", "new", title, "--json")[1])["id"]


def test_needs_and_counts_when_nothing_waits(proj, run):
    run("init")
    assert run("needs")[1].startswith("Nothing needs you.\n")
    assert json.loads(run("needs", "--json")[1]) == []
    code, out, _ = run("counts")
    assert code == 0 and "Needs you: 0 (0 questions, 0 results to review)" in out
    assert "In progress: 0 (no helper running right now)" in out and "Blocked: 0" in out
    c = json.loads(run("counts", "--json")[1])
    assert c["needs_you"]["count"] == 0 and c["stuck"] == 0


def test_needs_text_lists_question_with_options_and_ticket(proj, run):
    run("init")
    tid = _ticket(run)
    assert run("ask", tid, "Ship it?", "--option", "Yes", "--option", "No", "--recommended", "Yes")[0] == 0
    code, out, _ = run("needs")
    assert code == 0 and "Needs you (1)" in out and "Ship it?" in out and "[Yes | No]" in out
    c = run("counts")[1]
    assert "Needs you: 1 (1 question, 0 results to review)" in c


def test_hidden_background_flags_print_nothing(proj, run, monkeypatch):
    run("init")
    seen = []
    monkeypatch.setattr(cli_needs.needs_mod, "refresh", lambda root, name: seen.append(name))
    code, out, _ = run("needs", "--refresh-addon", "x")
    assert code == 0 and "Needs you" not in out and seen == ["x"]


def test_dispatch_ignores_other_commands():
    assert cli_needs.dispatch(type("A", (), {"cmd": "status"})(), None) is False


def test_counts_text_pluralises_and_names_failed_helpers():
    c = {"needs_you": {"count": 3, "questions": 1, "results": 1, "failed": 2}, "working": 4, "stuck": 1}
    text = cli_needs._counts_text(c)
    assert "Needs you: 3 (1 question, 1 result to review, 2 helpers that could not start)" in text
    assert "In progress: 0" in text and "Not started: 0" in text and "Blocked: 1" in text


def test_needs_reads_each_listed_ticket_file_once(proj, run, new_ticket, monkeypatch):
    """ORCH-2398: the printed list read every listed ticket's file a second time, only for its key (600 extra
    file reads at 10,000 tickets). The number of file reads is held here, not the seconds."""
    from orch import tickets

    asked = [new_ticket(f"Offer {i}") for i in range(3)]
    quiet = new_ticket("Nothing to ask")
    for tid in asked:
        assert run("ask", tid, "Send it?", "--option", "Yes", "--option", "No")[0] == 0
    read = []
    real = tickets._read_ticket
    monkeypatch.setattr(tickets, "_read_ticket", lambda p, tid: read.append(tid) or real(p, tid))
    code, out, _ = run("needs")
    assert code == 0 and out.startswith("Needs you (3)")
    assert sorted(read) == sorted(asked) and quiet not in read
    keys = {tid: tickets.load(proj, tid)["key"] for tid in asked}
    assert all(f"  {key} " in out for key in keys.values())  # still named by the key a person reads


def test_counts_says_ready_tickets_wait_while_the_dispatcher_is_off(proj, run):
    """ORCH-2967: `orch counts` said "no helper running right now" next to ~30 Ready tickets and never said
    why none started: the dispatcher, the only automatic starter for Ready tickets, was off."""
    from orch import config

    run("init")
    tid = _ticket(run)
    _ticket(run, "Kept for later")  # Backlog: never started by itself, so not named
    assert run("ticket", "status", tid, "ready")[0] == 0
    out = run("counts")[1]
    assert (
        "Not started: 2 (1 in To do; the dispatcher is off: tickets start only when someone starts them, "
        "or turn it on: orch config set workflow.dispatcher on)" in out
    )
    config.set_dispatcher(proj, True, "human:test")
    assert "Not started: 2\n" in run("counts")[1]


def test_a_line_whose_text_begins_with_its_title_says_it_once():
    row = {"ticket": None, "source": "monitor", "title": "web does not answer", "text": "web does not answer"}
    assert cli_needs._line({**row, "cli": "orch monitor computers"}, {}).split(None, 1) == [
        "monitor",
        "web does not answer  (orch monitor computers)",
    ]
    row |= {"title": "New contact: Studio", "text": "New contact: Studio, connected by your admin."}
    assert cli_needs._line(row, {}).count("New contact") == 1
    row |= {"title": "Backup", "text": "One file waits"}
    assert "Backup: One file waits" in cli_needs._line(row, {})
