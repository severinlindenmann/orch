"""Command line, third round (after ORCH-5048 and ORCH-5152): four next-step and empty-list lines that said
something untrue, one test each. Every test here failed on develop before the fix."""

import pytest

from orch import services


@pytest.fixture
def ws(proj, run):
    assert run("init", "--yes", "--no-starter", "--code", "TP")[0] == 0
    assert run("ticket", "new", "First thing")[0] == 0
    return proj


def _next(out: str) -> str:
    lines = [x for x in out.strip().splitlines() if x]
    return lines[-1] if lines else ""


# ---- 1: an empty `ticket list --status` or `--all` does not say "No open tickets."


@pytest.mark.parametrize(
    ("status", "word"), [("done", "Done"), ("waiting", "Waiting"), ("active", "Working")]
)
def test_an_empty_status_list_names_the_status_not_no_open_tickets(ws, run, status, word):
    code, out, _ = run("ticket", "list", "--status", status)
    assert code == 0
    assert "No open tickets" not in out  # TP-1 is open
    assert f"No tickets in {word}." in out
    assert _next(out) == "Next: see the open tickets: orch ticket list"  # not "create one"


def test_an_empty_list_of_all_tickets_says_no_tickets(proj, run):
    assert run("init", "--yes", "--no-starter", "--code", "TP")[0] == 0
    out = run("ticket", "list", "--all")[1]
    assert out.splitlines()[0] == "No tickets yet."
    assert _next(out) == 'Next: create one: orch ticket new "<title>"'


def test_the_plain_empty_list_stays_as_it_was(proj, run):
    assert run("init", "--yes", "--no-starter", "--code", "TP")[0] == 0
    out = run("ticket", "list")[1]
    assert out.splitlines()[0] == "No open tickets."
    assert _next(out) == 'Next: create one: orch ticket new "<title>"'


# ---- 2: the next step of a finished ticket is the same whichever command names it


@pytest.fixture
def finished(ws, run):
    """TP-1 with every step done and a summary, in a workspace where helpers may finish."""
    assert run("check", "add", "TP-1", "step")[0] == 0
    assert run("check", "done", "TP-1", "c1", "--note", "ok")[0] == 0
    assert run("ticket", "summary", "TP-1", "all good")[0] == 0
    assert run("config", "set", "workflow.agents_may_finish", "on")[0] == 0
    return ws


def test_a_searched_list_gives_the_same_next_step_as_the_plain_list(finished, run):
    plain = _next(run("ticket", "list")[1])
    assert plain == "Next: orch ticket status TP-1 done"
    assert _next(run("ticket", "list", "--search", "First")[1]) == plain


def test_the_next_step_after_a_new_answer_is_the_one_the_last_line_gives(finished, run):
    assert run("ask", "TP-1", "Which?", "--option", "a", "--option", "b", "--recommend", "a")[0] == 0
    assert run("answer", "TP-1", "q1", "a")[0] == 0
    out = run("ticket", "show", "TP-1")[1]
    assert "New answer:" in out
    step = next(x for x in out.splitlines() if x.startswith("Next step: "))
    assert step == "Next step: orch ticket status TP-1 done"
    assert _next(out) == "Next: orch ticket status TP-1 done"  # the two lines agree


# ---- 3: `orch start` names the dashboard link only when it printed one


@pytest.mark.parametrize("cmd", ["start", "restart"])
def test_start_with_nothing_to_start_names_no_link(ws, run, cmd):
    code, out, _ = run(cmd)
    assert code == 0 and "Nothing to start." in out
    assert "link is above" not in out
    assert _next(out) == "Next: orch ticket list"


def test_start_without_a_page_names_no_link(ws, run, monkeypatch):
    monkeypatch.setattr(services, "start", lambda root: [{"addon": "automation", "pid": 1, "url": None}])
    out = run("start")[1]
    assert "Started in" in out and "link is above" not in out
    assert _next(out) == "Next: orch ticket list"


def test_start_with_a_page_still_names_the_link(ws, run, monkeypatch):
    rows = [{"addon": "dashboard", "pid": 1, "url": "http://127.0.0.1:8787"}]
    monkeypatch.setattr(services, "start", lambda root: rows)
    out = run("start", "--no-open")[1]
    assert "http://127.0.0.1:8787" in out
    assert _next(out) == "Next: keep working; the dashboard link is above. orch ticket list"


# ---- 4: a command whose default is its list ends with the list's next step (R2.7)


@pytest.mark.parametrize("cmd", ["checks", "tools", "space"])
def test_the_bare_command_ends_with_the_next_step_of_its_list(ws, run, cmd):
    listed = _next(run(cmd, "list")[1])
    assert listed.startswith("Next: ")
    assert _next(run(cmd)[1]) == listed
