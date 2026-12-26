"""Sessions without a ticket in the dashboard's state (ORCH-364): read from the hidden ticket files, open by their run."""

import json
from types import SimpleNamespace

from orch_dashboard.data import load_sessions, shape_sessions


def _ticket(ws, tid, **flags):
    d = ws / ".orch" / "tickets"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{tid}.json").write_text(json.dumps({"id": tid, "title": "x", "status": "open", **flags}))


def test_sessions_are_read_from_the_hidden_tickets_in_menu_order(ws):
    _ticket(ws, "t_manager1", manager=True)
    _ticket(ws, "t_general1", general=True)
    _ticket(ws, "t_term0001", session="terminal", closed_at="2026-11-17T10:00:00Z")
    _ticket(ws, "t_empty001", session="empty")
    _ticket(ws, "t_plain001")
    _ticket(ws, "t_oddkind1", session="ticket")
    rows = load_sessions(ws)
    assert [(r["kind"], r["id"], r["title"]) for r in rows] == [
        ("empty", "t_empty001", "Empty helper"),
        ("chat", "t_general1", "Chat helper"),
        ("terminal", "t_term0001", "Plain terminal"),
        ("manager", "t_manager1", "Manager"),
    ]
    shaped = shape_sessions(rows, {"t_empty001": {"running": True}, "t_general1": {"running": False}})
    assert {r["kind"]: r["open"] for r in shaped} == {
        "empty": True,
        "chat": False,
        "terminal": False,
        "manager": False,
    }
    assert set(shaped[0]) == {
        "id",
        "kind",
        "number",
        "title",
        "open",
        "model",
    }  # ORCH-710: the model it starts on
    assert shaped[0]["model"] in ("sonnet", "opus") and all("model" not in r for r in shaped[1:])


def test_the_empty_helper_names_the_persons_model(ws):
    _ticket(ws, "t_empty001", session="empty", model={"name": "haiku", "by": "human:t"})
    assert load_sessions(ws)[0]["model"] == "haiku"


def test_no_sessions_without_tickets(ws):
    assert load_sessions(ws) == []


def test_the_page_guesses_the_same_model_as_orch_for_a_new_empty_helper():
    """ORCH-710: before the first Empty helper exists the New menu shows livebar.js LIVEBAR_EMPTY_MODEL."""
    import re
    from pathlib import Path

    from orch import modelpick

    js = Path(__file__).parents[1] / "src" / "orch_dashboard" / "web" / "pages" / "livebar.js"
    m = re.search(r"const LIVEBAR_EMPTY_MODEL = '(\w+)';", js.read_text(encoding="utf-8"))
    assert m and m.group(1) == modelpick.EMPTY_HELPER == modelpick.pick({"session": "empty"})[0]


def test_several_terminals_and_empty_helpers_are_listed_by_number(ws):
    """ORCH-3976: one row per number, in menu order and by number; the first keeps its old name."""
    _ticket(ws, "t_term0003", session="terminal", number=3)
    _ticket(ws, "t_term0001", session="terminal")
    _ticket(ws, "t_empty002", session="empty", number=2)
    _ticket(ws, "t_empty001", session="empty")
    rows = load_sessions(ws)
    assert [(r["id"], r["number"], r["title"]) for r in rows] == [
        ("t_empty001", 1, "Empty helper"),
        ("t_empty002", 2, "Empty helper 2"),
        ("t_term0001", 1, "Plain terminal"),
        ("t_term0003", 3, "Plain terminal 3"),
    ]
    shaped = shape_sessions(rows, {})
    assert [(r["number"], r["open"]) for r in shaped][2:] == [(1, True), (3, True)]


def test_a_bound_terminal_names_its_ticket(ws):
    _ticket(ws, "t_work0001", key="ACME-7")
    _ticket(ws, "t_term0002", session="terminal", number=2, bound_to="t_work0001")
    row = load_sessions(ws)[0]
    assert row["bound"] == {"id": "t_work0001", "key": "ACME-7", "title": "x"}
    assert shape_sessions([row], {})[0]["bound"]["key"] == "ACME-7"


def test_the_managers_open_questions_come_with_its_row(ws):
    """ORCH-4704: the Manager said Needs you, but its questions sit on a hidden ticket the page never got."""
    asked = [
        {"id": "q1", "text": "Old?", "options": ["Yes", "No"], "answer": "Yes"},
        {"id": "q2", "text": "Start it now?", "options": ["Yes", "Later"], "answer": None},
    ]
    _ticket(ws, "t_manager1", manager=True, questions=asked)
    _ticket(ws, "t_term0001", session="terminal", questions=asked)
    rows = load_sessions(ws)
    on = {r["kind"]: r for r in shape_sessions(rows, {"t_manager1": {"running": True}})}
    assert [(q["id"], q["text"], q["options"]) for q in on["manager"]["questions"]] == [
        ("q2", "Start it now?", ["Yes", "Later"])
    ]
    assert on["manager"]["questions"][0]["digest"]  # without it the page cannot answer
    assert "questions" not in on["terminal"]
    assert all("questions" not in r for r in shape_sessions(rows, {}))  # closed: it asks nothing


def test_a_session_without_an_open_question_carries_none(ws):
    _ticket(ws, "t_manager1", manager=True, questions=[{"id": "q1", "text": "Old?", "answer": "Yes"}])
    assert "questions" not in load_sessions(ws)[0]


def test_each_empty_helper_has_its_own_running_mode(ws, monkeypatch):
    """ORCH-5536: with two empty helpers on, the kind's row is not the last number's mode: each id has its
    own, and running (a start without a session) is number 1's."""
    from orch import adapters, runs

    from orch_dashboard.data import load_session_modes

    _ticket(ws, "t_empty001", session="empty")
    _ticket(ws, "t_empty002", session="empty", number=2)
    _ticket(ws, "t_empty003", session="empty", number=3)
    modes = {"t_empty001": "full", "t_empty002": "ask"}  # number 3 is not on
    monkeypatch.setattr(adapters, "chosen", lambda root: "claude")
    monkeypatch.setattr(runs, "snapshot", lambda root, tid: SimpleNamespace(held=tid in modes))
    monkeypatch.setattr(runs, "read", lambda root, tid: {"permissions": modes[tid]})
    row = load_session_modes(ws, load_sessions(ws))["empty"]
    assert {k: v["running"] for k, v in row["sessions"].items()} == modes
    assert row["sessions"]["t_empty002"]["running_label"] != row["sessions"]["t_empty001"]["running_label"]
    assert row["running"] == "full" and row["running_label"] == row["sessions"]["t_empty001"]["running_label"]
    modes.pop("t_empty001")  # number 1 ended: the kind's own row runs nothing, number 2 keeps its mode
    row = load_session_modes(ws, load_sessions(ws))["empty"]
    assert row["running"] is None and row["sessions"] == {
        "t_empty002": {"running": "ask", "running_label": row["sessions"]["t_empty002"]["running_label"]}
    }
