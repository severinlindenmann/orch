"""ORCH-5106: one ticket from new to reopen in the CLI: one word per state, next steps for whoever runs the
command, keys instead of internal ids."""

import json

import pytest

from orch import runwatch, ticketindex, tickets

ME = "human:Pat"


@pytest.fixture
def key(proj, run):
    run("init", "--yes")
    made = json.loads(run("ticket", "new", "Snow scene", "--json")[1])
    for step in ("one", "two"):
        run("check", "add", made["key"], step)
    return made["key"]


def _load(proj, key):
    return tickets.load(proj, next(r["id"] for r in ticketindex.rows(proj) if r["key"] == key))


def _next(out: str) -> list[str]:
    return [ln for ln in out.splitlines() if ln.startswith("Next:")]


def _sent_back(run, key):
    for c in ("c1", "c2"):
        run("check", "done", key, c, "--note", "ok")
    run("ticket", "summary", key, "Drawn.")
    assert run("ticket", "status", key, "review")[0] == 0
    code, out, err = run("ticket", "changes", key, "More snow, please", "--by", ME)
    assert code == 0, err
    return out


def test_list_tree_and_show_use_one_word_for_a_sent_back_ticket(proj, run, key):
    parent = json.loads(run("ticket", "new", "Winter", "--json")[1])["key"]
    assert run("ticket", "edit", key, "--parent", parent)[0] == 0
    _sent_back(run, key)
    assert "Status: Changes asked" in run("ticket", "show", key)[1]
    line = next(ln for ln in run("ticket", "list")[1].splitlines() if ln.startswith(key))
    assert "(Changes asked, 2 of 3 done)" in line
    assert "Snow scene   Changes asked" in run("ticket", "tree", parent)[1]
    row = next(r for r in ticketindex.rows(proj) if r["key"] == key)
    assert row["changes_asked"] is True and tickets.status_word(row) == "Changes asked"
    run("check", "done", key, "c3", "--note", "ok")  # worked: plain To do again, in both
    assert "Changes asked" not in run("ticket", "list")[1] + run("ticket", "show", key)[1]


def test_run_status_never_prints_an_empty_running_line():
    person = {"kind": "person", "what": "an answer from the person", "ref": "q1"}
    command = {"kind": "command", "what": "pytest"}
    assert runwatch.line({"signal": "working", "waiting_on": [person]}) == (
        "Waiting on: an answer from the person."
    )
    assert runwatch.line({"signal": "working", "waiting_on": [person, command]}) == "Running: pytest."
    assert runwatch.line({"signal": "working", "waiting_on": []}) == ""


def test_next_skips_a_task_that_waits_for_an_answer(proj, run, key):
    pick = ("--option", "a", "--option", "b", "--recommend", "a")
    assert run("ask", key, "Which one?", *pick, "--check", "c1")[0] == 0
    assert f"Next: do c2, then record its evidence: orch check done {key} c2" in run("ticket", "show", key)[1]
    assert run("ask", key, "And here?", *pick, "--check", "c2")[0] == 0
    (line,) = _next(run("ticket", "show", key)[1])
    assert "every open task waits for an answer" in line and f"orch answer {key} q1" in line
    run("answer", key, "q1", "a", "--by", ME)
    assert "do c1, then" in _next(run("ticket", "show", key)[1])[-1]


def test_a_persons_changes_and_reopen_end_with_their_own_next_step(proj, run, key):
    start = f"Next: start a helper on it: orch run start {key}"
    assert _next(_sent_back(run, key)) == [start]
    run("check", "done", key, "c3", "--note", "ok")
    assert run("ticket", "status", key, "done", "--by", ME)[0] == 0
    assert _next(run("ticket", "status", key, "ready", "--by", ME)[1]) == [start]
    # a helper's own move keeps the helper's step
    assert "hand it to the person" in _next(run("ticket", "status", key, "ready", "--by", "agent:x")[1])[0]


def test_a_persons_next_step_watches_a_helper_that_is_already_on_it(proj, run, key, monkeypatch):
    from orch import runs

    monkeypatch.setattr(runs, "held", lambda root, tid: True)
    out = run("ticket", "status", key, "ready", "--by", ME)[1]
    assert _next(out) == [f"Next: a helper is on it; watch it: orch run status {key}"]


def test_blocked_by_and_the_wait_answer_name_the_key(proj, run, key):
    other = json.loads(run("ticket", "new", "Chain B", "--json")[1])
    tid = _load(proj, key)["id"]
    _, out, _ = run("ticket", "wait", key, "--on", f"ticket:{other['key']}")
    assert f"{key} is waiting on ticket {other['key']}" in out
    assert tid not in out and other["id"] not in out
    out = run("ticket", "show", key)[1]
    assert f"Blocked by: Chain B ({other['key']}, Backlog)" in out and other["id"] not in out
    _, out, _ = run("ticket", "wait", key, "--on", "external:x")
    assert f"this replaced the wait on ticket {other['key']}" in out and other["id"] not in out
    assert f"{key} wait cleared" in run("ticket", "wait", key, "--clear")[1]


def test_ask_prints_one_next_line(proj, run, key):
    code, out, err = run("ask", key, "Which one?", "--option", "a", "--option", "b")
    assert code == 0, err
    assert len(_next(out)) == 1 and "Hint: a question with 2 to 4 --option and a --recommend" in out
    # the ideas question printed two as well
    code, out, err = run("ask", key, "Which ideas?", "--idea", "Sledge", "--idea", "Igloo", "--by", "agent:x")
    assert code == 0, err
    (line,) = _next(out)
    assert "the person sorts each idea (Keep, Later or No)" in line


def test_a_move_from_the_page_and_from_the_cli_read_the_same(proj, run, key):
    def last():
        t = _load(proj, key)
        return tickets.history_line(t["history"][-1]["text"], t["checklist"])

    for status, words in (("done", "Moved to Done"), ("ready", "Moved to To do")):
        run("ticket", "status", key, status, "--by", ME)
        assert last() == words
        run("ticket", "status", key, "open", "--by", ME)
        rev = str(_load(proj, key)["revision"])
        data = json.dumps({"status": status})  # as the page's Close it and Reopen
        code, _, err = run("ticket", "patch", key, data, "--if-revision", rev, "--by", ME)
        assert code == 0, err
        assert last() == words
        run("ticket", "status", key, "open", "--by", ME)
