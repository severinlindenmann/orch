"""ORCH-5152: eight command line bugs found by reading (second round after ORCH-5048), one test each.
Every test here failed on develop before the fix."""

import shutil

import pytest

from orch import adapters, init, term, tickets


@pytest.fixture
def ws(proj, run):
    assert run("init", "--yes", "--no-starter", "--code", "TP")[0] == 0
    assert run("ticket", "new", "First")[0] == 0
    return proj


# ---- 1: a ticket key works wherever the id does


@pytest.mark.parametrize("sub", ["update", "ask-update", "review", "approve", "retry"])
def test_copy_commands_take_a_ticket_key(ws, run, sub):
    by_key = run("copy", sub, "TP-1")
    by_id = run("copy", sub, tickets.list_all(ws)[0]["id"])
    assert "doesn't exist" not in by_key[2] and "not a ticket id" not in by_key[2]
    assert by_key == by_id  # the key says what the id says


def test_copy_make_takes_a_ticket_key(ws, run):
    by_key = run("copy", "make", "tp-1", "web")
    assert "doesn't exist" not in by_key[2]
    assert by_key == run("copy", "make", tickets.list_all(ws)[0]["id"], "web")


def test_people_may_start_takes_a_ticket_key(ws, run):
    code, out, err = run("people", "may-start", "TP-1")
    assert (code, out.strip(), err) == (0, "yes", "")


def test_an_unknown_key_is_still_refused(ws, run):
    code, _, err = run("copy", "update", "TP-99")
    assert code == 2 and "TP-99 doesn't exist" in err


# ---- 2: orch's own template file is not a mistake of the person's


def test_checks_list_does_not_call_the_template_ignored(ws, run):
    assert (ws / ".orch" / "checks" / "_template.json").is_file()  # orch init put it there
    code, out, _ = run("checks", "list")
    assert code == 0 and "Ignored" not in out and "_template.json" not in out


def test_checks_list_still_names_a_file_with_a_wrong_name(ws, run):
    (ws / ".orch" / "checks" / "Bad Name.json").write_text("{}", encoding="utf-8")
    out = run("checks", "list")[1]
    assert "Ignored" in out and "Bad Name.json" in out and "_template.json" not in out


# ---- 3: a person is never held up by their own lock


def test_a_person_takes_their_own_lock_again(ws, run):
    assert run("lock", "take", "browser:gmail")[0] == 0
    code, out, err = run("lock", "take", "Browser: Gmail")
    assert code == 0 and "browser:gmail is yours until" in out, err
    assert run("lock", "free", "browser:gmail")[1].startswith("browser:gmail is free.")


def test_another_persons_lock_and_a_tickets_lock_still_hold(ws, run):
    assert run("lock", "take", "mailbox:info", "--by", "human:anna")[0] == 0
    code, _, err = run("lock", "take", "mailbox:info", "--by", "human:ben")
    assert code == 2 and "human:anna has mailbox:info" in err
    assert run("lock", "take", "deploy:shop", "--ticket", "TP-1")[0] == 0
    code, _, err = run("lock", "take", "deploy:shop")  # held for a ticket: not the person's own
    assert code == 2 and "TP-1 has deploy:shop" in err


# ---- 4 and 5: a number no calendar holds is no traceback


def test_tokens_days_far_too_many(ws, run):
    code, out, _ = run("tokens", "--days", "99999999999")
    assert code == 0 and "No model use" in out


@pytest.mark.parametrize(
    ("argv", "said"),
    [
        (["--limit", "x"], "--limit must be between 1 and"),
        (["--since", "999999999d"], "--since is at most 365d."),
        (["--around", "09:58", "--window", "999999999d"], "--window is at most 365d."),
    ],
)
def test_diag_query_refuses_a_wrong_number_in_one_line(ws, run, argv, said):
    code, _, err = run("diag", "query", *argv)
    assert code == 2 and said in err and "Traceback" not in err


def test_diag_query_still_reads_a_year_back(ws, run):
    assert run("diag", "query", "--since", "365d", "--limit", "5")[0] == 0


# ---- 6: "Run orch init again to finish" finishes the first run, starter task included


@pytest.fixture
def at_a_terminal(monkeypatch):
    monkeypatch.setattr(adapters, "detect", lambda **_: [])
    monkeypatch.setattr(term, "is_terminal", lambda f: True)


def _stop(*_):
    raise KeyboardInterrupt


def test_init_again_after_a_stop_adds_the_starter_task(proj, run, monkeypatch, at_a_terminal):
    monkeypatch.setattr("builtins.input", _stop)  # Ctrl-C at the first question
    code, _, err = run("init")
    assert code == 2 and "Run orch init again to finish" in err
    assert tickets.list_all(proj) == []
    monkeypatch.setattr("builtins.input", lambda *_: "")
    code, out, _ = run("init")
    assert code == 0 and "Starter task" in out
    assert [t["title"] for t in tickets.list_all(proj)] == [init.STARTER_TITLE]
    assert run("init")[0] == 0  # and only once
    assert len(tickets.list_all(proj)) == 1


def test_no_starter_on_the_second_run_is_kept(proj, run, monkeypatch, at_a_terminal):
    monkeypatch.setattr("builtins.input", _stop)
    assert run("init")[0] == 2
    monkeypatch.setattr("builtins.input", lambda *_: "")
    assert run("init", "--no-starter")[0] == 0
    assert run("init")[0] == 0  # the first run is over: a later init adds none
    assert tickets.list_all(proj) == []


def test_a_first_init_in_a_script_leaves_no_starter_for_later(proj, run, monkeypatch):
    assert run("init", "--json")[0] == 0  # stdin is no terminal: no starter task, and the first run is over
    monkeypatch.setattr(adapters, "detect", lambda **_: [])
    monkeypatch.setattr(term, "is_terminal", lambda f: True)
    monkeypatch.setattr("builtins.input", lambda *_: "")
    assert run("init")[0] == 0
    assert tickets.list_all(proj) == []


# ---- 7: orch skill check --path . inside the skill folder


@pytest.mark.parametrize("path", [".", "./", "SKILL.md", "./SKILL.md"])
def test_skill_check_path_dot_inside_the_skill_folder(ws, run, monkeypatch, path):
    folder = ws / "orch-diagnose"
    shutil.copytree(ws / ".orch" / "harness" / "skills" / "orch-diagnose", folder)
    assert run("skill", "check", "--path", str(folder))[0] == 0  # a good skill
    monkeypatch.chdir(folder)
    code, out, err = run("skill", "check", "--path", path)
    assert code == 0 and "All 1 skills pass." in out, out + err


# ---- 8: words


def test_look_set_says_a_colour(ws, run):
    code, _, err = run("look", "set", "--color", "nope")
    assert code == 2 and "is not a colour orch knows" in err
    code, _, err = run("look", "set", "--icon", "nope")
    assert code == 2 and "is not an icon orch knows" in err
