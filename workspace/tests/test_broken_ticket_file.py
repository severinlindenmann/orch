"""ORCH-2019: a ticket file with no valid JSON (a hand typo, an empty file) is never left out silently. `orch
ticket list`, `orch ticket show` and `orch doctor` name the file and say how to fix it, and nothing rewrites
it (R8.2)."""

import json
import re
import shutil

import pytest

from orch import adapters, addons, ticketindex, tickets
from orch.errors import Refused

FIX = "fix the JSON by hand, or delete the file to drop the ticket"


@pytest.fixture
def broken(proj, run):
    """(id, key, path) of a ticket whose file gets the given text, beside one good ticket."""
    run("init")

    def _b(text):
        code, out, err = run("ticket", "new", "Broken one", "--json", "--by", "human:t")
        assert code == 0, err
        t = json.loads(out)
        assert run("ticket", "new", "Good one", "--by", "human:t")[0] == 0
        p = tickets.ticket_path(proj, t["id"])
        p.write_text(text(p.read_text(encoding="utf-8")), encoding="utf-8")
        return t["id"], t["key"], p

    return _b


TYPO = pytest.param(lambda good: good.replace('"title"', "title", 1), id="typo")
EMPTY = pytest.param(lambda good: "", id="empty")


def _no_ids(text):
    """Without ticket ids: a random id may hold "git" (t_ozgitg), the good ticket's too."""
    return re.sub(r"t_[a-z0-9]{6}", "", text)


@pytest.mark.parametrize("text", [TYPO, EMPTY])
def test_list_names_the_broken_file(broken, run, text):
    tid, _, p = broken(text)
    before = p.read_bytes()
    code, out, _ = run("ticket", "list")
    assert code == 0
    assert "Good one" in out and "Broken one" not in out
    assert f".orch/tickets/{tid}.json is broken" in out and FIX in out
    assert "git" not in _no_ids(out)  # ORCH-2111: .orch/ is never committed
    assert p.read_bytes() == before  # never repaired or rewritten


def test_list_with_only_a_broken_file_points_at_it(proj, run):
    run("init")
    code, out, _ = run("ticket", "new", "Only one", "--json", "--by", "human:t")
    tid = json.loads(out)["id"]
    tickets.ticket_path(proj, tid).write_text("", encoding="utf-8")
    code, out, _ = run("ticket", "list")
    assert code == 0 and "No open tickets." in out and f"{tid}.json is broken" in out
    assert "create one" not in out and f"Next: {FIX}: .orch/tickets/{tid}.json" in out


@pytest.mark.parametrize("text", [TYPO, EMPTY])
def test_show_by_id_says_the_file_is_broken(broken, run, text):
    tid, _, _ = broken(text)
    code, _, err = run("ticket", "show", tid)
    assert code != 0
    assert f".orch/tickets/{tid}.json is broken" in err and FIX in err
    assert "doesn't exist" not in err and "being updated" not in err


def test_show_by_key_finds_the_broken_file_that_names_it(broken, run):
    tid, key, _ = broken(lambda good: good.replace('"title"', "title", 1))
    code, _, err = run("ticket", "show", key.lower())
    assert code != 0
    assert f"Ticket {key} can't be read" in err and f"{tid}.json is broken" in err and FIX in err
    assert "git" not in _no_ids(err)


def test_show_by_key_of_an_empty_file_names_the_broken_files(broken, run):
    tid, key, _ = broken(lambda good: "")
    code, _, err = run("ticket", "show", key)
    assert code != 0
    assert f"{tid}.json" in err and FIX in err


def test_show_of_an_unknown_key_without_broken_files_is_unchanged(proj, run):
    run("init")
    code, _, err = run("ticket", "show", "ZZ-99")
    assert code != 0 and "doesn't exist" in err and FIX not in err


@pytest.mark.parametrize("text", [TYPO, EMPTY])
def test_doctor_reports_the_broken_file(broken, run, monkeypatch, text):
    monkeypatch.setattr(
        adapters,
        "detect",
        lambda **_: [{"name": "claude", "label": "Claude", "found": True, "version": None}],
    )
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: f"/usr/bin/{n}")
    monkeypatch.setattr(addons, "_which_uv", lambda: "/usr/bin/uv")
    tid, _, p = broken(text)
    before = p.read_bytes()
    code, out, _ = run("doctor")
    assert code == 0
    assert f".orch/tickets/{tid}.json is broken" in out and FIX[:1].upper() + FIX[1:] + "." in out
    assert "Nothing wrong." not in out
    assert "restore it from git" not in out
    assert p.read_bytes() == before


def test_an_index_from_before_learns_which_files_are_broken(broken, proj):
    tid, _, _ = broken(lambda good: "")
    ticketindex._KEPT.clear()  # a new process: it writes what it read (ORCH-5741)
    ticketindex.rows(proj)
    ip = ticketindex.index_path(proj)
    data = json.loads(ip.read_text(encoding="utf-8"))
    del data["files"][tid]["broken"]  # an entry written by an orch before ORCH-2019
    ip.write_text(json.dumps(data), encoding="utf-8")
    ticketindex._KEPT.clear()
    assert ticketindex.broken(proj) == [f"{tid}.json"]


@pytest.mark.parametrize("value", [None, 5], ids=["null", "number"])
def test_a_hand_edited_created_at_never_breaks_the_list(proj, run, value):
    """ORCH-3721: one ticket whose created_at is null or a number (R1.3: files are fixed by hand) used to take
    down orch ticket list, the dashboard and the next key with a TypeError."""
    run("init")
    tid = json.loads(run("ticket", "new", "Hand edited", "--json", "--by", "human:t")[1])["id"]
    assert run("ticket", "new", "Plain one", "--by", "human:t")[0] == 0
    p = tickets.ticket_path(proj, tid)
    p.write_text(json.dumps({**json.loads(p.read_text(encoding="utf-8")), "created_at": value}), "utf-8")
    assert {t["title"] for t in tickets.list_all(proj)} == {"Hand edited", "Plain one"}
    code, out, err = run("ticket", "list")
    assert code == 0, err
    assert "Hand edited" in out and "Plain one" in out
    assert run("ticket", "new", "After it", "--by", "human:t")[0] == 0


def test_a_hand_written_question_without_answer_fields_can_be_asked_and_answered(proj, run):
    """ORCH-3721: a question written by hand as {"id", "text", "options"} reads as not answered yet; ask and
    answer used to raise a bare KeyError 'answer'. A step without evidence reads as having none."""
    run("init")
    tid = json.loads(run("ticket", "new", "By hand", "--json", "--by", "human:t")[1])["id"]
    p = tickets.ticket_path(proj, tid)
    t = json.loads(p.read_text(encoding="utf-8"))
    t["questions"] = [{"id": "q1", "text": "hi", "options": []}]
    t["checklist"] = [{"id": "c1", "text": "A step", "done": False}]
    p.write_text(json.dumps(t), encoding="utf-8")
    code, _, err = run("ask", tid, "Which colour?", "--option", "Red", "--option", "Blue", "--by", "agent:t")
    assert code == 0, err
    code, _, err = run("answer", tid, "q1", "hello", "--by", "human:t")
    assert code == 0, err
    assert tickets.load(proj, tid)["questions"][0]["answer"] == "hello"
    code, _, err = run("check", "done", tid, "c1", "--note", "done", "--by", "human:t")
    assert code == 0, err
    t = json.loads(p.read_text(encoding="utf-8"))
    t["questions"].append({"id": "q9", "text": "Done by hand?", "answer": "yes"})  # no answered_by
    p.write_text(json.dumps(t), encoding="utf-8")
    code, out, err = run("ticket", "show", tid)
    assert code == 0 and "Done by hand?" in out, err


def test_a_hand_written_question_or_step_without_an_id_gets_one(proj, run):
    """ORCH-3855: a step or question written by hand with no id read, but show, answer and check stopped with
    KeyError 'id'. It now reads with the next free id (the same on every read), and a save keeps it."""
    run("init")
    tid = json.loads(run("ticket", "new", "No ids", "--json", "--by", "human:t")[1])["id"]
    p = tickets.ticket_path(proj, tid)
    t = json.loads(p.read_text(encoding="utf-8"))
    t["questions"] = [{"id": "q1", "text": "first?", "options": []}, {"text": "Which day?", "options": []}]
    t["checklist"] = [
        {"text": "Step one", "done": False},
        {"id": "c2", "text": "Two"},
        {"id": "", "text": "Three"},
    ]
    p.write_text(json.dumps(t), encoding="utf-8")
    loaded = tickets.load(proj, tid)
    assert [c["id"] for c in loaded["checklist"]] == ["c3", "c2", "c4"]
    assert [q["id"] for q in loaded["questions"]] == ["q1", "q2"]
    code, out, err = run("ticket", "show", tid)
    assert code == 0 and "Which day?" in out and "Step one" in out, err
    code, _, err = run("answer", tid, "q2", "Monday", "--by", "human:t")
    assert code == 0, err
    code, _, err = run("check", "done", tid, "c3", "--note", "done", "--by", "human:t")
    assert code == 0, err
    saved = json.loads(p.read_text(encoding="utf-8"))
    assert [c["id"] for c in saved["checklist"]] == ["c3", "c2", "c4"] and saved["checklist"][0]["done"]
    assert saved["questions"][1]["answer"] == "Monday"


@pytest.mark.parametrize("text", [TYPO, EMPTY])
def test_save_refuses_over_a_broken_file_and_keeps_it(broken, proj, text):
    """ORCH-3978: tickets.save never counts an unreadable file as unchanged: refused, the bytes stay."""
    tid, _, p = broken(text)
    before = p.read_bytes()
    ticket = {"schema": "orch.ticket/1", "id": tid, "title": "x", "status": "open", "revision": 1}
    with pytest.raises(Refused) as e:
        tickets.save(proj, ticket)
    assert FIX in str(e.value) and p.name in str(e.value)
    assert p.read_bytes() == before


def test_counts_and_needs_name_the_broken_file(broken, run):
    """ORCH-5108: the numbers leave the ticket out, so they say which file is missing from them."""
    tid, _, p = broken(lambda good: good[:200])
    line = f"The ticket file .orch/tickets/{tid}.json is broken (not valid JSON): {FIX}."
    assert run("counts")[1].count(line) == 1
    assert run("needs")[1].count(line) == 1
    assert json.loads(run("counts", "--json")[1])["broken_files"] == [{"file": f"{tid}.json", "text": line}]
    p.unlink()
    assert "is broken" not in run("counts")[1] + run("needs")[1]
    assert json.loads(run("counts", "--json")[1])["broken_files"] == []


def test_broken_ticket_tells_why_a_page_finds_nothing(broken, proj):
    """ORCH-5108: the dashboard's ticket page, asked by key (any case) or id."""
    tid, key, p = broken(lambda good: good.replace('"title"', "title", 1))
    for ref in (key, key.lower(), tid):
        why = tickets.broken_ticket(proj, ref)
        assert why["sure"] is True and tickets.broken_file(f"{tid}.json") in why["text"]
    other = tickets.broken_ticket(proj, key.split("-")[0] + "-999")
    assert other["sure"] is False and f"{tid}.json" in other["text"]
    assert tickets.broken_ticket(proj, "t_nosuch1") is None
    p.unlink()
    assert tickets.broken_ticket(proj, key) is None
