"""GET /api/tickets (ORCH-523): pages, filters and searches every ticket on the server."""

import json
import os
import urllib.request

from orch_dashboard import ticketpages

from .conftest import _ticket


def _write(root, t):
    p = root / ".orch" / "tickets" / f"{t['id']}.json"
    p.write_text(json.dumps(t))
    return p


def _many(root, n, status="done", **kw):
    for i in range(n):
        t = _ticket(
            f"t_bulk{i:05d}",
            f"Bulk ticket {i}",
            status,
            key=f"PIL-{1000 + i}",
            updated_at=f"2026-10-{1 + i % 28:02d}T10:00:{i % 60:02d}Z",
            waiting_on=None,
            checklist=[],
            questions=[],
            ext={},
            **kw,
        )
        _write(root, t)


def _page(root, **q):
    ticketpages._POOL.clear()
    return _full(root, {k: [str(v)] for k, v in q.items()})


def _full(root, query, me="", login=""):
    """The page as a search gives it: from the texts of every ticket file, not from the index."""
    return ticketpages.filled(root, ticketpages.page(ticketpages.rows_for(root).rows(), query, me, login))


def test_pages_through_finished_tickets(ws):
    _many(ws, 120)
    first = _page(ws, status="done", limit=50)
    assert first["total"] >= 120 and len(first["items"]) == 50 and first["next"] == 50
    rest = _full(ws, {"status": ["done"], "offset": ["100"]})
    ids = {t["id"] for t in first["items"]} | {t["id"] for t in rest["items"]}
    assert len(ids) == len(first["items"]) + len(rest["items"])  # no row twice
    assert rest["next"] is None
    assert all(t["status"] == "done" and t["slim"] for t in first["items"])


def test_limit_is_capped_and_bad_numbers_fall_back(ws):
    _many(ws, 260)
    assert len(_page(ws, status="done", limit=5000)["items"]) == ticketpages.MAX_PAGE
    assert len(_page(ws, status="done", limit="x", offset="-3")["items"]) == ticketpages.PAGE


def test_search_finds_words_in_note_and_tasks_and_ticket_numbers(ws):
    _many(ws, 30)
    _write(
        ws,
        _ticket(
            "t_needle0001",
            "Plain title",
            "done",
            key="PIL-77",
            note="x" * 900 + " the invoice for Pilatus",
            checklist=[{"id": "c1", "text": "Send the quarterly letter"}],
            questions=[],
            waiting_on=None,
            ext={},
        ),
    )
    hit = _page(ws, q="invoice")
    assert [t["id"] for t in hit["items"]] == ["t_needle0001"]
    assert len(hit["items"][0]["note"]) <= ticketpages.TEXT_CAP  # the row is slim, the search read it all
    assert [t["id"] for t in _page(ws, q="QUARTERLY")["items"]] == ["t_needle0001"]
    assert [t["id"] for t in _page(ws, q="77")["items"]] == ["t_needle0001"]  # exact number, not PIL-1077
    assert [t["id"] for t in _page(ws, q="pil77")["items"]] == ["t_needle0001"]
    assert _page(ws, q="nothing-like-this")["total"] == 0


def test_search_finds_what_came_out(ws):
    """ORCH-5782: people remember the result, not the title: the result text, the outcome and the proof of a task."""
    _many(ws, 30)
    _write(
        ws,
        _ticket(
            "t_result0001",
            "October sales",
            "done",
            key="PIL-78",
            summary="The October report is ready: sales up 8%, two new customers.",
            outcome={"changed": "The chart shows margins", "why": "Asked by the board"},
            checklist=[
                {
                    "id": "c1",
                    "text": "Call them",
                    "done": True,
                    "evidence": [
                        {"type": "note", "ref": "Linde agreed to the offer"},
                        {
                            "type": "command",
                            "ref": "pytest -q",
                            "text": "4207 passed",
                            "title": "Export check",
                        },
                        {"type": "file", "ref": "a/b.txt", "summary": "Delivery moved to Friday"},
                    ],
                }
            ],
            questions=[],
            waiting_on=None,
            ext={},
        ),
    )
    for words in (
        "two new customers",
        "MARGINS",
        "the board",
        "linde",
        "4207 passed",
        "export check",
        "friday",
    ):
        assert [t["id"] for t in _page(ws, q=words)["items"]] == ["t_result0001"], words
    assert _page(ws, q="4207")["total"] == 1
    assert _page(ws, q="207")["total"] == 0  # in the evidence only a whole number counts
    assert _page(ws, q="pytest -q")["total"] == 0  # a command line or a path is no word of the result


def test_a_ticket_number_comes_before_tickets_that_only_name_it(ws):
    """ORCH-5782: results name many numbers; the ticket with that number stays on the first page."""
    _many(ws, 60, summary="Merged as 77")
    _write(
        ws,
        _ticket(
            "t_number0001",
            "Old one",
            "done",
            key="PIL-77",
            updated_at="2026-01-01T10:00:00Z",
            questions=[],
            waiting_on=None,
            checklist=[],
            ext={},
        ),
    )
    for q in ({"q": "77"}, {"q": "77", "status": "done"}):
        got = _page(ws, **q)
        assert got["total"] == 61 and got["items"][0]["id"] == "t_number0001", q


def test_counts_per_status_and_default_leaves_dropped_out(ws):
    out = _page(ws)
    assert out["counts"].get("dropped") == 1
    assert all(t["status"] != "dropped" for t in out["items"])
    assert _page(ws, status="dropped")["total"] == 1


def test_owner_group_and_since_filters(ws):
    _write(
        ws,
        _ticket(
            "t_parent0001",
            "Parent",
            "active",
            owner="anna",
            waiting_on=None,
            checklist=[],
            questions=[],
            ext={},
        ),
    )
    _write(
        ws,
        _ticket(
            "t_child00001",
            "Child",
            "done",
            parent="t_parent0001",
            owner="ben",
            updated_at="2026-11-10T00:00:00Z",
            waiting_on=None,
            checklist=[],
            questions=[],
            ext={},
        ),
    )
    assert {t["id"] for t in _page(ws, group="t_parent0001")["items"]} == {"t_parent0001", "t_child00001"}
    assert [t["id"] for t in _page(ws, who="ben")["items"]] == ["t_child00001"]
    parent = next(t for t in _page(ws, who="anna")["items"])
    assert parent["children"] == ["t_child00001"] and parent["parts_done"] == 1
    assert "t_child00001" in {t["id"] for t in _page(ws, status="done", since="2026-11-01")["items"]}
    assert "t_child00001" not in {t["id"] for t in _page(ws, status="done", since="2026-11-11")["items"]}


def test_owner_filter_is_one_person_however_spelled(ws):
    """ORCH-1716: Severin, severin, the computer's login and "owner" are one person on the Person filter."""
    for i, owner in enumerate(["Severin", "severin", "lume", "owner", "Anna"]):
        _write(
            ws,
            _ticket(
                f"t_own{i:07d}",
                f"T{i}",
                "open",
                owner=owner,
                waiting_on=None,
                checklist=[],
                questions=[],
                ext={},
            ),
        )
    ticketpages._POOL.clear()
    rows = ticketpages.rows_for(ws).rows()
    mine = ticketpages.page(rows, {"who": ["severin"]}, "Severin", "lume")["items"]
    assert sorted(t["owner"] for t in mine) == ["Severin", "lume", "owner", "severin"]
    assert [t["owner"] for t in ticketpages.page(rows, {"who": ["anna"]}, "Severin", "lume")["items"]] == [
        "Anna"
    ]
    # nobody picked a name: only the spelling counts
    assert sorted(t["owner"] for t in ticketpages.page(rows, {"who": ["Severin"]})["items"]) == [
        "Severin",
        "severin",
    ]
    assert ticketpages.owner_key("human:lume", "Severin", "lume") == "severin"
    assert ticketpages.owner_key(" Human:Severin ", "Severin", "lume") == "severin"


def test_history_is_cut_and_done_time_kept(ws):
    hist = [{"at": "2026-11-01T10:00:00Z", "by": "agent:claude", "text": "Status: active -> done"}]
    hist += [
        {"at": f"2026-11-02T10:00:{i:02d}Z", "by": "agent:claude", "text": f"note {i}"} for i in range(20)
    ]
    _write(
        ws,
        _ticket(
            "t_longhist01",
            "Long history",
            "done",
            history=hist,
            waiting_on=None,
            checklist=[],
            questions=[],
            ext={},
        ),
    )
    row = next(t for t in _page(ws, q="long history")["items"])
    assert len(row["history"]) == ticketpages.HISTORY_KEEP and row["history_more"] == 16
    assert row["done_at"] == "2026-11-01T10:00:00Z"


def test_only_changed_files_are_read_again(ws, monkeypatch):
    _many(ws, 20)
    rows = ticketpages.TicketRows(ws)
    rows.rows()
    reads = []
    real = rows._read
    monkeypatch.setattr(rows, "_read", lambda p, s: reads.append(s) or real(p, s))
    p = _write(ws, {**json.loads((ws / ".orch/tickets/t_bulk00003.json").read_text()), "owner": "renamed"})
    os.utime(p, ns=(1, 1_000_000_000_000))
    rows.at = 0
    out = rows.rows()
    assert reads == ["t_bulk00003"]
    assert any(r["owner"] == "renamed" for r, _ in out)


def test_hidden_and_broken_files_are_left_out(ws):
    _write(
        ws,
        _ticket(
            "t_general001",
            "General",
            "active",
            general=True,
            waiting_on=None,
            checklist=[],
            questions=[],
            ext={},
        ),
    )
    ids = {t["id"] for t in _page(ws, limit=200)["items"]}
    assert "t_general001" not in ids and "t_broken0001" not in ids


def test_endpoint_answers_same_origin_only(server):
    req = urllib.request.Request(
        server + "/api/tickets?q=open&status=open,done", headers={"Sec-Fetch-Site": "same-origin"}
    )
    with urllib.request.urlopen(req) as r:
        out = json.loads(r.read())
    assert [t["title"] for t in out["items"]] == ["Open one"]
    bad = urllib.request.Request(server + "/api/tickets", headers={"Sec-Fetch-Site": "cross-site"})
    try:
        urllib.request.urlopen(bad)
        raise AssertionError("cross-site read answered")
    except urllib.error.HTTPError as e:
        assert e.code == 403


def _mixed(root):
    """Tickets of every status with owners, parents and done lines, distinct change times (a stable order)."""
    statuses = ["open", "ready", "active", "waiting", "review", "done", "dropped"]
    for i in range(140):
        st = statuses[i % len(statuses)]
        hist = [
            {
                "at": f"2026-11-{1 + i % 27:02d}T09:00:00Z",
                "by": "agent:claude",
                "text": f"Status: active -> {st}",
            }
        ]
        _write(
            root,
            _ticket(
                f"t_mix{i:06d}",
                f"Mixed {i}",
                st,
                key=f"PIL-{2000 + i}",
                owner=["Severin", "anna", "agent:claude", "lume"][i % 4],
                parent="t_mix000000" if i % 9 == 1 else None,
                updated_at=f"2026-11-{1 + i % 28:02d}T10:{i // 60:02d}:{i % 60:02d}Z",
                history=hist,
                waiting_on=None,
                checklist=[],
                questions=[],
                ext={},
            ),
        )


QUERIES = [
    {},
    {"status": "done"},
    {"status": "done", "offset": 20, "limit": 10},
    {"status": "open,waiting"},
    {"status": "dropped"},
    {"who": "anna"},
    {"mine": "1"},
    {"group": "t_mix000000"},
    {"status": "done", "since": "2026-11-10"},
    {"limit": 5, "offset": 3},
]


def test_page_from_the_index_is_the_page_of_the_full_read(ws):
    """ORCH-3569: a page without search words is listed from the index rows; it is the same answer as the full
    read of every ticket file gives (items, order, totals, counts, parts)."""
    _mixed(ws)
    for q in QUERIES:
        query = {k: [str(v)] for k, v in q.items()}
        ticketpages._POOL.clear()
        quick = ticketpages.from_index(ws, query, "Severin", "lume")
        ticketpages._POOL.clear()
        full = _full(ws, query, "Severin", "lume")
        assert quick is not None, q
        full = json.loads(json.dumps(full))
        for a, b in zip(quick["items"], full["items"], strict=False):
            assert a == b, (q, {k: (a.get(k), b.get(k)) for k in set(a) | set(b) if a.get(k) != b.get(k)})
        assert quick == full, q


def test_first_tickets_page_reads_only_its_own_ticket_files(ws):
    """ORCH-3569: the first Tickets page read every ticket file (2.4 s at 3,574 tickets); now only the 50 shown."""
    _many(ws, 260)
    ticketpages._POOL.clear()
    got = json.loads(ticketpages.answer(ws, {"status": ["done"]}))
    assert len(got["items"]) == ticketpages.PAGE and got["total"] >= 260
    assert ticketpages.rows_for(ws).read == ticketpages.PAGE
    json.loads(ticketpages.answer(ws, {"status": ["done"]}))  # the same page again: kept rows, no new read
    assert ticketpages.rows_for(ws).read == ticketpages.PAGE


def test_only_the_rows_on_screen_stay_in_memory(ws, monkeypatch):
    """ORCH-5741: the slim row of every ticket was kept after the start's warm-up (about 150 MB at 10,000
    tickets). Now a ticket no page shows keeps its search text and the few fields a filter needs."""
    _many(ws, 120, note="the invoice run")
    ticketpages._POOL.clear()
    monkeypatch.setattr(ticketpages, "KEEP_SHOWN", 60)
    src = ticketpages.rows_for(ws)
    src.rows()  # the warm-up
    assert not src.shown
    allowed = {*ticketpages._LITE, "children", "parts_done", "parts_total"}
    assert all(set(row) <= allowed for _k, row, _t in src.files.values() if row is not None)
    for offset in ("0", "50"):
        got = json.loads(ticketpages.answer(ws, {"q": ["invoice"], "offset": [offset]}))
        assert len(got["items"]) == 50 and got["total"] == 120
        assert all(t["slim"] and t["title"].startswith("Bulk") for t in got["items"])
    assert len(src.shown) == 60


def test_a_search_still_reads_the_texts(ws):
    _many(ws, 30)
    _write(
        ws,
        _ticket(
            "t_needle0001",
            "Quiet title",
            "done",
            note="the invoice run",
            waiting_on=None,
            checklist=[],
            questions=[],
            ext={},
        ),
    )
    ticketpages._POOL.clear()
    assert ticketpages.from_index(ws, {"q": ["invoice"]}) is None
    got = json.loads(ticketpages.answer(ws, {"q": ["invoice"], "status": ["done"]}))
    assert [t["id"] for t in got["items"]] == ["t_needle0001"]


def test_a_ticket_changed_after_the_index_look_shows_its_new_row(ws):
    _many(ws, 5, status="open")
    ticketpages._POOL.clear()
    ticketpages.answer(ws, {})
    t = _ticket(
        "t_bulk00002",
        "Renamed",
        "open",
        key="PIL-1002",
        updated_at="2099-01-01T10:00:00Z",
        waiting_on=None,
        checklist=[],
        questions=[],
        ext={},
    )
    _write(ws, t)
    got = json.loads(ticketpages.answer(ws, {}))
    assert got["items"][0]["id"] == "t_bulk00002" and got["items"][0]["title"] == "Renamed"


def test_warm_up_waits_and_gives_way(ws, monkeypatch):
    """ORCH-3569: the read of every ticket file for search starts after the first view and pauses between
    batches, so it does not slow the first requests after a start."""
    import threading
    import time

    _many(ws, 120)
    ticketpages._POOL.clear()
    pauses = []
    real_sleep = time.sleep

    def fake_sleep(s):
        # time.sleep is patched for the whole process: count only the warm-up's own pauses, not those of a
        # thread an earlier test left running (the dashboard's update ticker sleeps 60)
        if threading.current_thread().name == "ticket-rows":
            pauses.append(s)
            return real_sleep(0)
        return real_sleep(min(s, 0.05))

    monkeypatch.setattr(ticketpages.time, "sleep", fake_sleep)
    ticketpages.warm(ws, delay=0.5)
    for th in threading.enumerate():
        if th.name == "ticket-rows":
            th.join(10)
    assert pauses[0] == 0.5
    assert pauses[1:] == [ticketpages.WARM_PAUSE] * (ticketpages.rows_for(ws).read // ticketpages.WARM_BATCH)
    assert ticketpages.rows_for(ws).read >= 120
