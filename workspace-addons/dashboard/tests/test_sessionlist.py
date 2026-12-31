"""ORCH-363: the earlier sessions of a ticket for Focus's History tab (GET /api/sessions/<ticket>)."""

from orch_dashboard import sessionlist

GOOD = {
    "id": "0364ced3-ceac-463a-a68d-53a565d7e9df",
    "agent": "claude",
    "label": "Helper One",
    "host": "mac",
    "last_used": "2026-11-17T14:05:00Z",
    "title": "Fix   the\nlogin",
    "turns": 4,
    "readable": True,
    "current": False,
    "reopenable": True,
}


def test_keeps_only_the_shown_fields_and_drops_bad_rows(monkeypatch, tmp_path):
    rows = [
        GOOD,
        {**GOOD, "id": "../etc"},
        {**GOOD, "id": 5},
        "x",
        {**GOOD, "id": "s-2", "turns": True, "reopenable": "yes", "current": 1, "title": None},
    ]
    seen = {}

    def fake(orch_bin, args, root, timeout=5.0):
        seen["args"] = args
        return {"sessions": rows}

    monkeypatch.setattr(sessionlist, "run_orch", fake)
    d = sessionlist.listing(tmp_path, "orch", "t_abcdef")
    assert seen["args"] == ["run", "history", "t_abcdef", "--json"]
    assert d["available"] is True
    assert [r["id"] for r in d["sessions"]] == [GOOD["id"], "s-2"]
    first, second = d["sessions"]
    assert set(first) == {"id", "label", "last_used", "title", "turns", "current", "reopenable"}
    assert first["reopenable"] is True and first["turns"] == 4 and first["title"] == "Fix the login"
    assert second == {**second, "turns": 0, "reopenable": False, "current": False, "title": ""}


def test_unavailable_when_orch_cannot_list(monkeypatch, tmp_path):
    monkeypatch.setattr(sessionlist, "run_orch", lambda *a, **k: None)
    assert sessionlist.listing(tmp_path, "orch", "t_abcdef") == {"available": False, "sessions": []}


def _ticket(tmp_path, tid="t_abcdef", body="{}"):
    p = tmp_path / ".orch" / "tickets" / f"{tid}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)
    return p


def _counting(monkeypatch, answer):
    calls = []

    def fake(orch_bin, args, root, timeout=5.0):
        calls.append(args)
        return answer

    monkeypatch.setattr(sessionlist, "run_orch", fake)
    sessionlist.forget()
    return calls


def test_ORCH_3673_a_second_ask_within_15_s_is_answered_from_the_kept_list(monkeypatch, tmp_path):
    _ticket(tmp_path)
    calls = _counting(monkeypatch, {"sessions": [GOOD]})
    first = sessionlist.listing(tmp_path, "orch", "t_abcdef")
    again = sessionlist.listing(tmp_path, "orch", "t_abcdef")
    assert again == first and len(calls) == 1
    sessionlist.listing(tmp_path, "orch", "t_other1")  # another ticket is its own read
    assert len(calls) == 2


def test_ORCH_3673_a_changed_ticket_file_old_answer_or_a_click_reads_again(monkeypatch, tmp_path):
    p = _ticket(tmp_path)
    calls = _counting(monkeypatch, {"sessions": [GOOD]})
    sessionlist.listing(tmp_path, "orch", "t_abcdef")
    p.write_text('{"sessions": [1]}')  # a start recorded a session: other size
    sessionlist.listing(tmp_path, "orch", "t_abcdef")
    assert len(calls) == 2
    sessionlist.forget()  # a click
    sessionlist.listing(tmp_path, "orch", "t_abcdef")
    assert len(calls) == 3
    t = [1000.0]
    monkeypatch.setattr(sessionlist, "_now", lambda: t[0])
    sessionlist.forget()
    sessionlist.listing(tmp_path, "orch", "t_abcdef")
    t[0] += sessionlist.KEEP_SECONDS + 1
    sessionlist.listing(tmp_path, "orch", "t_abcdef")
    assert len(calls) == 5


def test_ORCH_3673_a_list_that_could_not_be_read_is_not_kept(monkeypatch, tmp_path):
    _ticket(tmp_path)
    calls = _counting(monkeypatch, None)
    assert sessionlist.listing(tmp_path, "orch", "t_abcdef")["available"] is False
    sessionlist.listing(tmp_path, "orch", "t_abcdef")
    assert len(calls) == 2


def test_ORCH_3673_a_read_that_began_before_a_click_is_not_kept(monkeypatch, tmp_path):
    _ticket(tmp_path)
    calls = []

    def fake(orch_bin, args, root, timeout=5.0):
        calls.append(args)
        if len(calls) == 1:
            sessionlist.forget()  # a click lands while the first read runs
        return {"sessions": [GOOD]}

    monkeypatch.setattr(sessionlist, "run_orch", fake)
    sessionlist.forget()
    sessionlist.listing(tmp_path, "orch", "t_abcdef")
    sessionlist.listing(tmp_path, "orch", "t_abcdef")
    assert len(calls) == 2


def test_ORCH_4273_several_tickets_in_one_read_each_its_own_list(monkeypatch, tmp_path):
    """The Tickets list's Start buttons ask once for all their tickets (GET /api/sessions/many): each id gets the
    answer its own read gives, a malformed or repeated id is left out, and at most MANY_MAX are read."""
    _ticket(tmp_path)
    calls = _counting(monkeypatch, {"sessions": [GOOD]})
    got = sessionlist.listings(tmp_path, "orch", ["t_abcdef", "t_other1", "t_abcdef", "../x", "t_X", "", 7])
    assert list(got) == ["t_abcdef", "t_other1"] and len(calls) == 2
    assert got["t_abcdef"] == sessionlist.listing(tmp_path, "orch", "t_abcdef") and len(calls) == 2  # kept
    many = [f"t_row{i:04d}" for i in range(sessionlist.MANY_MAX + 5)]
    assert len(sessionlist.listings(tmp_path, "orch", many)) == sessionlist.MANY_MAX
    assert sessionlist.listings(tmp_path, "orch", []) == {}


def test_ORCH_4273_one_ticket_that_cannot_be_listed_does_not_fail_the_others(monkeypatch, tmp_path):
    real = sessionlist.listing

    def flaky(root, orch_bin, tid, untouched):
        if tid == "t_broken1":
            raise OSError("gone")
        return real(root, orch_bin, tid, untouched)

    _counting(monkeypatch, {"sessions": [GOOD]})
    monkeypatch.setattr(sessionlist, "listing", flaky)
    got = sessionlist.listings(tmp_path, "orch", ["t_broken1", "t_abcdef"])
    assert got["t_broken1"] == {"available": False, "sessions": []} and got["t_abcdef"]["available"] is True


def test_an_untouched_page_gets_the_kept_lists_although_helpers_change_the_tickets(monkeypatch, tmp_path):
    """ORCH-6800: eight working tickets were read again every 30 s for a page nobody used, 4% of a core."""
    clock = [1000.0]
    monkeypatch.setattr(sessionlist, "_now", lambda: clock[0])
    sessionlist.forget()
    calls = _counting(monkeypatch, {"sessions": [GOOD]})
    ids = ["t_abcdef", "t_abcdeg"]
    for tid in ids:
        _ticket(tmp_path, tid)
    sessionlist.listings(tmp_path, "orch", ids, untouched=True)
    assert len(calls) == 2
    for tid in ids:
        _ticket(tmp_path, tid, '{"a": 1}')
    clock[0] += 200
    sessionlist.listings(tmp_path, "orch", ids, untouched=True)
    assert len(calls) == 2, "nobody uses the page: the kept lists"
    sessionlist.listings(tmp_path, "orch", ids)
    assert len(calls) == 4, "somebody is back: read again"
    clock[0] += sessionlist.KEEP_UNTOUCHED
    sessionlist.listings(tmp_path, "orch", ids, untouched=True)
    assert len(calls) == 6, "and not kept for ever"
