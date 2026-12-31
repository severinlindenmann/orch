"""The ticket index (ORCH-521): rows equal what the ticket files say after new, edit, status, hand edits and a
crash, and `orch ticket list` / `orch needs` answer the same as reading every file."""

import json
import os
import time

import pytest

from orch import history, needs, reads, ticketindex, tickets

# File times move in kernel ticks: 4 ms on a Linux kernel with HZ=250 and no fine-grained times
# (before 6.13), as on the CI edge runners. A test that changes a file and expects a new time
# waits one tick first; a person's hand edit never comes within milliseconds of orch's own write.
_TICK = 0.05


def _new(run, title, *extra):
    code, out, err = run("ticket", "new", title, *extra, "--json")
    assert code == 0, err
    return json.loads(out)["id"]


def _same_as_files(root):
    """The index rows agree with tickets.list_all on ids, order and the listed fields."""
    want = tickets.list_all(root)
    got = ticketindex.rows(root)
    assert [r["id"] for r in got] == [t["id"] for t in want]
    for r, t in zip(got, want, strict=True):
        assert (r["key"], r["title"], r["status"], r["parent"], r["revision"]) == (
            t.get("key"),
            t.get("title"),
            t.get("status"),
            t.get("parent"),
            t.get("revision"),
        )
    return got


def test_rows_follow_new_edit_status(proj, run):
    assert run("init")[0] == 0
    a = _new(run, "Invoice export")
    b = _new(run, "Monthly report", "--parent", a)
    assert len(_same_as_files(proj)) == 2
    assert run("ticket", "edit", b, "--title", "Monthly sales report", "--owner", "Anna")[0] == 0
    assert run("ticket", "status", a, "active")[0] == 0
    assert run("check", "add", a, "Write the export")[0] == 0
    assert run("ask", a, "Send it now?", "--option", "Yes", "--option", "No")[0] == 0
    rows = {r["id"]: r for r in _same_as_files(proj)}
    assert rows[b]["title"] == "Monthly sales report" and rows[b]["owner"] == "Anna"
    assert rows[a]["status"] == "waiting" and rows[a]["questions_open"] == 1  # a question waits on a person
    assert rows[a]["steps"] == {"done": 0, "wont": 0, "total": 1}
    assert ticketindex.children_counts(list(rows.values()))[a] == {"total": 1, "closed": 0, "open": 1}
    assert rows[a]["answers"] == 0 and rows[a]["answered_at"] is None
    t = tickets.load(proj, a)
    q = t["questions"][0]
    q.update(answer="Yes", decision={"choice": "Yes"}, at="2026-11-18T10:00:00Z")
    tickets.save(proj, t)
    row = next(r for r in ticketindex.rows(proj) if r["id"] == a)
    assert (row["answers"], row["answered_at"], row["questions_open"]) == (1, "2026-11-18T10:00:00Z", 0)
    assert ticketindex.counts(proj) == {"total": 2, "by_status": {"waiting": 1, "open": 1}}


def test_hidden_tickets_left_out(proj, run):
    run("init")
    _new(run, "Invoice export")
    gid = tickets.ensure_general(proj, "human:test")
    assert gid not in {r["id"] for r in ticketindex.rows(proj)}
    assert gid in {r["id"] for r in ticketindex.rows(proj, include_hidden=True)}


def test_broken_or_missing_index_is_rebuilt(proj, run):
    run("init")
    tid = _new(run, "Invoice export")
    ticketindex.rows(proj)
    p = ticketindex.index_path(proj)
    p.write_text('{"version": 1, "files": {"t_', encoding="utf-8")  # a crash mid-write of an older orch
    ticketindex._KEPT.clear()  # as a new process, three times
    assert [r["id"] for r in ticketindex.rows(proj)] == [tid]
    assert json.loads(p.read_text(encoding="utf-8"))["version"] == ticketindex.VERSION
    p.write_text(json.dumps({"version": 999, "files": {}}), encoding="utf-8")
    ticketindex._KEPT.clear()
    assert [r["id"] for r in ticketindex.rows(proj)] == [tid]
    p.unlink()
    ticketindex._KEPT.clear()
    assert [r["id"] for r in ticketindex.rows(proj)] == [tid]


def test_stale_index_after_a_crash_is_repaired(proj, run):
    """The index was written, then the tickets changed without it being written again (orch killed after a
    ticket write, a sync step, a hand edit, a deleted file): the next call sees every change."""
    run("init")
    a = _new(run, "Invoice export")
    b = _new(run, "Monthly report")
    ticketindex.rows(proj)
    saved = ticketindex.index_path(proj).read_bytes()
    c = _new(run, "Price list")
    assert run("ticket", "status", a, "waiting")[0] == 0
    path_b = tickets.ticket_path(proj, b)
    t = json.loads(path_b.read_text(encoding="utf-8"))
    t["title"] = "Monthly report"[::-1]  # same length: a hand edit in place that keeps the size
    st = path_b.stat()
    path_b.write_text(json.dumps(t, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.utime(path_b, ns=(st.st_atime_ns, st.st_mtime_ns + 1))
    ticketindex.index_path(proj).write_bytes(saved)  # as if every write above crashed before the index
    rows = {r["id"]: r for r in _same_as_files(proj)}
    assert set(rows) == {a, b, c} and rows[a]["status"] == "waiting" and rows[b]["title"] == t["title"]
    tickets.ticket_path(proj, c).unlink()
    assert {r["id"] for r in _same_as_files(proj)} == {a, b}


def test_half_written_ticket_and_temp_files(proj, run):
    run("init")
    a = _new(run, "Invoice export")
    d = tickets.tickets_dir(proj)
    (d / ".tmp-abc.json").write_text("{", encoding="utf-8")  # a writer killed before its os.replace
    (d / "t_zzzzzz.json").write_text('{"id": "t_zz', encoding="utf-8")  # broken: list_all skips it too
    assert [r["id"] for r in _same_as_files(proj)] == [a]
    (d / "t_zzzzzz.json").unlink()
    assert [r["id"] for r in _same_as_files(proj)] == [a]


def test_a_ticket_file_held_for_a_moment_is_read_again(proj, run, monkeypatch):
    """ORCH-3362: on Windows a new ticket file can be held for a moment (a virus scan, another orch). The look
    that could not open it must not pin it out of every list until the file changes."""
    run("init")
    a = _new(run, "First ticket")
    ticketindex.index_path(proj).unlink(missing_ok=True)
    ticketindex._KEPT.clear()  # as a new process
    real = tickets.read_text

    def held(p):
        raise PermissionError("being used by another process")

    monkeypatch.setattr(tickets, "read_text", held)
    assert ticketindex.rows(proj) == []
    assert ticketindex.unread(proj) == [a] and ticketindex.broken(proj) == []
    monkeypatch.setattr(tickets, "read_text", real)  # free again; the file itself did not change
    assert [r["id"] for r in _same_as_files(proj)] == [a]
    assert ticketindex.unread(proj) == []


def test_unwritable_index_still_answers(proj, run, monkeypatch):
    run("init")
    a = _new(run, "Invoice export")

    tries = []

    def refuse(*_a, **_k):
        tries.append(1)
        raise PermissionError("held open by a reader (Windows)")

    ticketindex.index_path(proj).unlink(missing_ok=True)  # so the next call has to write it
    ticketindex._KEPT.clear()  # as a new process
    monkeypatch.setattr(ticketindex.os, "replace", refuse)
    assert [r["id"] for r in ticketindex.rows(proj)] == [a]
    assert tries == [1]  # one try, no waiting for the file to come free: the index is only a cache
    assert not list(ticketindex.index_path(proj).parent.glob("ticket-index.json.*.tmp"))


def test_text_list_same_as_full_rows(proj, run):
    from orch.cli import _line

    run("init")
    a = _new(run, "Invoice export")
    b = _new(run, "Monthly report", "--parent", a)
    c = _new(run, "Price list")
    run("check", "add", a, "Write the export")
    run("check", "add", a, "Send it")
    run("ticket", "status", c, "done")
    run("ticket", "status", b, "waiting")
    for status, all_ in ((None, False), (None, True), ("waiting", False)):
        full = reads.ticket_rows(proj, status, all_)
        rows, _ = reads.index_list(proj, status, all_)
        assert [_line(t) for t in rows] == [_line(t) for t in full]
        assert [t["children"] for t in rows] == [t["children"] for t in full]
    code, out, _ = run("ticket", "list")
    assert code == 0 and "1 finished" in out and "0 of 2 done" in out


def test_needs_reads_only_tickets_that_may_need_you(proj, run, monkeypatch):
    run("init")
    asked = _new(run, "Invoice export")
    _new(run, "Monthly report")
    done = _new(run, "Price list")
    run("ask", asked, "Send it now?", "--option", "Yes", "--option", "No")
    run("ticket", "status", done, "done")
    read = []
    real = tickets.load
    monkeypatch.setattr(tickets, "load", lambda root, tid: read.append(tid) or real(root, tid))
    rows = needs.core_rows(proj)
    assert read == [asked]
    assert [r["id"] for r in rows if r.get("ticket")] == [f"core:q:{asked}:q1"]


def test_sync_traces_seen_through_the_index(proj, run):
    run("init")
    tid = _new(run, "Invoice export")
    assert ticketindex.any_shows_sync(proj) is False
    p = tickets.ticket_path(proj, tid)
    t = json.loads(p.read_text(encoding="utf-8"))
    t.setdefault("ext", {})["sync"] = {"old_keys": []}
    p.write_text(json.dumps(t), encoding="utf-8")
    assert ticketindex.any_shows_sync(proj) is True
    assert ticketindex.any_shows_sync(proj) == history.tickets_show_sync(proj)


def test_in_place_edit_with_time_set_back_is_seen(proj, run):
    """A hand edit in place that keeps the size and sets the modified time back is still read again."""
    import sys

    if sys.platform == "win32":
        return  # no change time to compare there; orch's own writes replace the file (new identity)
    run("init")
    tid = _new(run, "Invoice export")
    ticketindex.rows(proj)
    p = tickets.ticket_path(proj, tid)
    st = p.stat()
    t = json.loads(p.read_text(encoding="utf-8"))
    t["title"] = "Invoice export"[::-1]
    time.sleep(_TICK)  # so the change time can move
    with open(p, "r+", encoding="utf-8") as f:  # same file, same size
        f.write(json.dumps(t, indent=2, ensure_ascii=False) + "\n")
        f.truncate()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert p.stat().st_size == st.st_size and p.stat().st_mtime_ns == st.st_mtime_ns
    assert ticketindex.rows(proj)[0]["title"] == t["title"]


def test_no_write_keeps_the_index_file_as_it_was(proj, run):
    """`orch diag` reads without writing: inside no_write the rows are fresh but the index file stays."""
    assert run("init")[0] == 0
    a = _new(run, "Invoice export")
    ticketindex.rows(proj)
    before = ticketindex.index_path(proj).read_bytes()
    f = proj / ".orch" / "tickets" / f"{a}.json"
    t = json.loads(f.read_text(encoding="utf-8"))
    t["title"] = "Invoice export, by hand"
    f.write_text(json.dumps(t), encoding="utf-8")
    with ticketindex.no_write():
        assert [r["title"] for r in ticketindex.rows(proj)] == ["Invoice export, by hand"]
    assert ticketindex.index_path(proj).read_bytes() == before
    ticketindex.index_path(proj).unlink()
    with ticketindex.no_write():
        assert len(ticketindex.rows(proj)) == 1
    assert not ticketindex.index_path(proj).exists()


def test_a_step_that_keeps_failing_is_flagged_in_the_row(proj, run):
    """`orch needs` reads only flagged tickets in full: a step whose checks keep failing must be flagged."""
    assert run("init")[0] == 0
    a = _new(run, "Fix the export")
    assert run("check", "add", a, "Make the export work")[0] == 0
    for code in (1, 2):
        assert run("check", "record", a, "c1", "--cmd", "uv run pytest -q", "--exit", str(code))[0] == 0
    (r,) = ticketindex.rows(proj)
    assert r["failing"] is True
    assert run("check", "record", a, "c1", "--cmd", "uv run pytest -q", "--exit", "0")[0] == 0
    (r,) = ticketindex.rows(proj)
    assert r["failing"] is False


# ---- ORCH-1621: reads that need a few tickets read only those, and one state build looks at the files once


def _no_full_list(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("read every ticket")

    monkeypatch.setattr(tickets, "list_all", refuse)


def test_load_where_reads_only_the_matching_files(proj, run, monkeypatch):
    run("init")
    a = _new(run, "Invoice export")
    _new(run, "Monthly report")
    c = _new(run, "Price list")
    assert run("ticket", "status", c, "active")[0] == 0
    want = [t["id"] for t in tickets.list_all(proj) if t["id"] in (a, c)]
    read = []
    real = tickets.load
    monkeypatch.setattr(tickets, "load", lambda root, tid: read.append(tid) or real(root, tid))
    _no_full_list(monkeypatch)
    got = ticketindex.load_where(proj, lambda r: r["id"] == a or r["status"] == "active")
    assert [t["id"] for t in got] == want  # by creation time, as list_all
    assert sorted(read) == sorted(want)  # the other ticket's file was never opened
    first = next(t for t in got if t["id"] == a)
    assert first["title"] == "Invoice export" and "history" in first  # the whole stored ticket


def test_sessions_without_a_ticket_read_only_the_hidden_files(proj, run, monkeypatch):
    """ORCH-5299: `orch session list` read every ticket file once per kind and once per id (3 s at 5,000
    tickets), and the dashboard asks it before it opens a terminal's screen, so the screen came seconds
    late. Like the Chat and the Manager, the sessions are found among the hidden tickets alone."""
    from orch import sessions

    run("init")
    _new(run, "Invoice export")
    _new(run, "Monthly report")
    term = tickets.ensure_session(proj, "terminal", "human:test")
    second = tickets.ensure_session(proj, "terminal", "human:test", 2)
    empty = tickets.ensure_session(proj, "empty", "human:test")
    read = []
    real = tickets.load
    monkeypatch.setattr(tickets, "load", lambda root, tid: read.append(tid) or real(root, tid))
    _no_full_list(monkeypatch)
    assert [t["id"] for t in tickets.sessions_of(proj, "terminal")] == [term, second]
    assert tickets.session_id(proj, "terminal", 2) == second
    assert tickets.session_id(proj, "empty") == empty
    assert set(read) == {term, second, empty}  # no other ticket's file was opened
    rows = {r["id"]: r for r in sessions.listing(proj)}
    assert {term, second, empty} <= set(rows) and rows[second]["number"] == 2


def test_session_listing_looks_at_the_ticket_files_once(proj, run, monkeypatch):
    """ORCH-5299: one listing is one look at the ticket folder, however many sessions there are."""
    from orch import sessions

    run("init")
    _new(run, "Invoice export")
    for n in (1, 2, 3):
        tickets.ensure_session(proj, "terminal", "human:test", n)
    looks = []
    real = ticketindex._look
    monkeypatch.setattr(ticketindex, "_look", lambda *a, **k: looks.append(1) or real(*a, **k))
    assert len(sessions.listing(proj)) >= 3
    assert len(looks) == 1


def test_load_where_without_an_index_gives_the_same_answer(proj, run, monkeypatch):
    run("init")
    a = _new(run, "Invoice export")
    _new(run, "Monthly report")
    gid = tickets.ensure_general(proj, "human:test")

    def broken(*a, **k):
        raise OSError("no index")

    monkeypatch.setattr(ticketindex, "rows", broken)
    assert [t["id"] for t in ticketindex.load_where(proj, lambda r: r["title"] == "Invoice export")] == [a]
    assert [t["id"] for t in ticketindex.load_where(proj, lambda r: bool(r["hidden"]), True)] == [gid]
    assert ticketindex.load_where(proj, lambda r: bool(r["hidden"])) == []  # hidden only when asked


def test_rows_count_chat_lines(proj, run):
    run("init")
    a = _new(run, "Invoice export")
    t = tickets.load(proj, a)
    t["history"].append(
        {"at": "2026-11-20T10:00:00Z", "by": "human:test", "text": "Can you add VAT?", "chat_message": True}
    )
    t["history"].append(
        {"at": "2026-11-20T10:01:00Z", "by": "human:test", "text": "not a chat line", "chat_message": False}
    )
    tickets.save(proj, t)
    rows = {r["id"]: r for r in ticketindex.rows(proj)}
    assert rows[a]["chat_lines"] == 1


def test_reuse_looks_at_the_files_once(proj, run, monkeypatch):
    import contextvars
    import threading

    run("init")
    _new(run, "Invoice export")
    looks = []
    real = ticketindex._look
    monkeypatch.setattr(ticketindex, "_look", lambda root: looks.append(1) or real(root))
    ticketindex.rows(proj)
    ticketindex.rows(proj)
    assert len(looks) == 2  # outside reuse() every call looks again: a change is seen at once
    looks.clear()
    with ticketindex.reuse():
        ticketindex.rows(proj)
        ticketindex.any_shows_sync(proj)
        ctx = contextvars.copy_context()
        th = threading.Thread(target=ctx.run, args=(ticketindex.rows, proj))
        th.start()
        th.join()
    assert len(looks) == 1  # one look for the whole pass, threads with a copy of the context too
    ticketindex.rows(proj)
    assert len(looks) == 2
    looks.clear()
    with ticketindex.reuse():
        ticketindex.rows(proj)
        with ticketindex.reuse():  # a pass inside a pass joins it (ORCH-2289)
            ticketindex.rows(proj)
        ticketindex.rows(proj)
    assert len(looks) == 1


def test_needs_and_the_lists_look_at_the_ticket_files_once(proj, run, monkeypatch):
    """ORCH-2289: `orch needs` stat'ed every ticket file four times (rows, shown fields, results to review),
    and an add-on's `ticket list --ext` read twice: at 10,000 tickets that was most of the time."""
    from orch import reads

    run("init")
    tid = _new(run, "Invoice export")
    run("ticket", "status", tid, "review", "--by", "agent:test")
    looks = []
    real = ticketindex._look
    monkeypatch.setattr(ticketindex, "_look", lambda root: looks.append(1) or real(root))
    assert run("needs")[0] == 0
    assert len(looks) == 1
    for argv in (["ticket", "list", "--all"], ["ticket", "list", "--all", "--ext", "x"], ["needs"]):
        looks.clear()
        reads.answer(proj, [*argv, "--json"])
        assert len(looks) == 1, argv


def test_live_helpers_share_one_look_at_the_ticket_files(proj, run, monkeypatch):
    """Every live helper asks for its sub-tickets, and each question looked at every ticket file again:
    `orch counts` took 3 s with 15 helpers and 5,400 tickets."""
    from orch import counts, runs, runs_live, runwatch, stuck

    run("init")
    ids = [_new(run, f"Invoice export {n}") for n in range(3)]
    for tid in ids:
        run("ticket", "status", tid, "active", "--by", "agent:test")
    recs = {
        tid: {"ticket": tid, "run": f"r_{tid}", "agent": "claude", "mode": "live", "live": {"state": "idle"}}
        for tid in ids
    }
    monkeypatch.setattr(runs_live, "records", lambda root: list(recs.values()))
    monkeypatch.setattr(runs, "read", lambda root, tid: recs.get(tid))
    monkeypatch.setattr(runs, "state", lambda rec: "alive")
    monkeypatch.setattr(runwatch, "tool_commands", lambda pid, table=None: [])
    asked, looks = [], []
    kids, look = ticketindex.children, ticketindex._look
    monkeypatch.setattr(ticketindex, "children", lambda root, tid: asked.append(tid) or kids(root, tid))
    monkeypatch.setattr(ticketindex, "_look", lambda root: looks.append(1) or look(root))
    all_ = tickets.list_all(proj)
    for name, read in (
        ("run list", lambda: runwatch.list_runs(proj)),
        ("stuck", lambda: stuck.rows(proj, all_)),
        ("counts", lambda: counts.now(proj)),
        ("run list again", lambda: runwatch.list_runs(proj)),  # the next read looks again: a change is seen
    ):
        asked.clear()
        looks.clear()
        read()
        assert set(asked) == set(ids), name  # every helper did ask
        assert len(looks) == 1, name


def test_hidden_ids_chats_picks_and_accepted_never_read_every_ticket(proj, run, monkeypatch):
    from orch import ownerpick, reviewer, ticketchats

    run("init")
    a = _new(run, "Invoice export")
    _new(run, "Monthly report")
    gid = tickets.ensure_general(proj, "human:test")
    mid = tickets.ensure_manager(proj, "human:test")
    t = tickets.load(proj, a)
    t["history"].append(
        {"at": "2026-11-20T10:00:00Z", "by": "human:test", "text": "Can you add VAT?", "chat_message": True}
    )
    t["history"].append(
        {"at": "2026-11-20T11:00:00Z", "by": reviewer.BY, "text": tickets.ACCEPTED_LINE + "small fix"}
    )
    tickets.save(proj, t)
    _no_full_list(monkeypatch)
    assert tickets.general_id(proj) == gid and tickets.manager_id(proj) == mid
    assert [r["id"] for r in ticketchats.chats(proj)] == [a]
    assert ownerpick.waiting_rows(proj) == []
    got = reviewer.accepted(proj, "2026-11-20T00:00:00+00:00")
    assert [r["ticket"] for r in got] == [a]
    assert reviewer.accepted(proj, "2026-11-21T12:00:00+00:00") == []  # newest line older: nothing to read


def test_plan_card_steps_come_from_the_index(proj, run, monkeypatch):
    from orch import review, runs

    run("init")
    epic = _new(run, "Website relaunch")
    _new(run, "Write the texts", "--parent", epic)
    _new(run, "Pick the photos", "--parent", epic)
    _new(run, "Unrelated")
    assert run("ask", epic, runs.PLAN_READY + ": start?", "--option", "Start", "--option", "Change")[0] == 0
    _no_full_list(monkeypatch)
    card = next(c for c in review.stack(proj) if c["ticket"] == epic)
    assert "Steps: 1. Write the texts; 2. Pick the photos" in card["card"]["why"]


def test_list_by_add_on_reads_only_its_tickets(proj, run, monkeypatch):
    run("init")
    a = _new(run, "Invoice export")
    b = _new(run, "Monthly report")
    for tid, name in ((a, "factory"), (b, "focus")):
        t = tickets.load(proj, tid)
        t["ext"] = {name: {"role": "order"}}
        tickets.save(proj, t)
    read = []
    real = tickets.load
    monkeypatch.setattr(tickets, "load", lambda root, tid: read.append(tid) or real(root, tid))
    got = tickets.list_all(proj, ext="factory")
    assert [t["id"] for t in got] == [a] and read == [a]
    assert next(r for r in ticketindex.rows(proj) if r["id"] == a)["ext"] == ["factory"]
    monkeypatch.setattr(ticketindex, "rows", lambda *a, **k: (_ for _ in ()).throw(OSError("no index")))
    assert [t["id"] for t in tickets.list_all(proj, ext="factory")] == [a]  # without the index: the same


def _no_full_read(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("read every ticket file")

    monkeypatch.setattr(tickets, "list_all", boom)


def test_show_counts_parts_from_the_index(proj, run, monkeypatch):
    """ORCH-1622: `orch ticket show` counts a ticket's parts from the index rows, not from every file."""
    run("init")
    a = _new(run, "Invoice export")
    b = _new(run, "Part one", "--parent", a)
    _new(run, "Part two", "--parent", a)
    t = tickets.load(proj, b)
    t["status"] = "done"
    tickets.save(proj, t)
    _no_full_read(monkeypatch)
    code, out, err = run("ticket", "show", a)
    assert code == 0, err
    assert "Sub-tickets: 1 of 2 closed" in out


def test_phone_sync_reads_only_the_tickets_it_needs(proj, run, monkeypatch):
    """ORCH-1622: the phone part of an inbox pull picks tickets from the index (minutes at 10,000 before)."""
    from orch import phone_view, relay

    run("init")
    ids = [_new(run, f"Ticket {i}") for i in range(4)]
    t = tickets.load(proj, ids[0])
    t["status"] = "review"
    tickets.save(proj, t)
    monkeypatch.setattr(relay, "_post_message", lambda root, raw: None)
    monkeypatch.setattr(relay, "_read_dir", lambda root: {"phones": [{"id": "ph_test1", "name": "Phone"}]})
    _no_full_read(monkeypatch)
    relay.sync_phone_views(proj)  # the first pull
    relay.sync_phone_views(proj)  # a quiet one
    st = phone_view.load_state(proj)
    assert st["reviews"][ids[0]]["round"] >= 1  # the ticket in Review got its round from the index row
    assert set(st.get("status", {})) == set(ids)  # every ticket's status seen, from the rows


def test_hidden_chat_ticket_stays_out_of_git_through_the_index(proj, run):
    """ORCH-1622: the private-write guard finds the hidden Chat ticket from the index, and a new one is seen
    at once (the tickets folder changed)."""
    from orch import harness

    run("init")
    _new(run, "Invoice export")
    assert harness._general_lines(proj) == []
    time.sleep(_TICK)  # so the folder's time can move
    gid = tickets.ensure_general(proj, "human:test")
    assert harness._general_lines(proj) == [f"tickets/{gid}.json"]
    assert f"tickets/{gid}.json" in (proj / ".orch" / ".gitignore").read_text(encoding="utf-8")


def test_hidden_flag_set_by_hand_in_place_is_seen_soon(proj, run, monkeypatch):
    """A ticket made hidden by an in-place edit (the folder time stays) is ignored by git once the short
    keep time is over."""
    from orch import harness

    run("init")
    tid = _new(run, "Invoice export")
    assert harness._general_lines(proj) == []
    p = tickets.ticket_path(proj, tid)
    data = json.loads(p.read_text(encoding="utf-8"))
    data["general"] = True
    st = p.stat()
    p.write_text(json.dumps(data), encoding="utf-8")  # in place: the folder's time does not change
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    later = harness.time.monotonic() + harness.GENERAL_KEEP + 1
    monkeypatch.setattr(harness.time, "monotonic", lambda: later)
    assert harness._general_lines(proj) == [f"tickets/{tid}.json"]


def test_a_malformed_ticket_does_not_break_show_of_another(proj, run):
    run("init")
    a = _new(run, "Invoice export")
    b = _new(run, "Odd one")
    p = tickets.ticket_path(proj, b)
    data = json.loads(p.read_text(encoding="utf-8"))
    data["checklist"] = 1
    p.write_text(json.dumps(data), encoding="utf-8")
    code, out, err = run("ticket", "show", a)
    assert code == 0, err
    assert b not in {r["id"] for r in ticketindex.rows(proj)}


def test_row_carries_when_the_ticket_was_done():
    """ORCH-3569: the Tickets page lists from the index rows; its Done order and "since" filter need the time
    a ticket was finished: its own done_at, else the last history line that moved it to done."""
    line = {"at": "2026-11-01T10:00:00Z", "by": "agent:claude", "text": "Status: active -> done"}
    later = {"at": "2026-11-03T10:00:00Z", "by": "agent:claude", "text": "a note"}
    assert ticketindex.done_at({"status": "done", "history": [line, later]}) == "2026-11-01T10:00:00Z"
    assert ticketindex.done_at({"status": "done", "done_at": "2026-12-01T00:00:00Z", "history": [line]}) == (
        "2026-12-01T00:00:00Z"
    )
    assert ticketindex.done_at({"status": "open", "history": [line]}) is None
    assert ticketindex.done_at({"status": "done", "history": [{"at": "x", "kind": "done"}]}) == "x"
    assert ticketindex.done_at({"status": "done", "history": "broken"}) is None


def test_index_of_the_older_version_is_rebuilt_with_done_times(proj, run):
    assert run("init")[0] == 0
    a = _new(run, "Look at me")
    p = ticketindex.index_path(proj)
    ticketindex.rows(proj)
    data = json.loads(p.read_text(encoding="utf-8"))
    data["version"] = 6
    for f in data["files"].values():
        if isinstance(f.get("row"), dict):
            f["row"].pop("done_at", None)
    p.write_text(json.dumps(data), encoding="utf-8")
    ticketindex._KEPT.clear()  # as a new process
    rows = {r["id"]: r for r in ticketindex.rows(proj)}
    assert "done_at" in rows[a] and "closed_at" in rows[a]
    assert json.loads(p.read_text(encoding="utf-8"))["version"] == ticketindex.VERSION == 16


def test_index_of_version_7_is_rebuilt_with_the_space(proj, run):
    """ORCH-4222: rows carry the ticket's space; an index made before it is rebuilt."""
    assert run("init")[0] == 0
    a = _new(run, "Look at me")
    tickets.write(proj, {**tickets.load(proj, a), "space": "s_abc123"})
    p = ticketindex.index_path(proj)
    ticketindex.rows(proj)
    data = json.loads(p.read_text(encoding="utf-8"))
    data["version"] = 7
    for f in data["files"].values():
        if isinstance(f.get("row"), dict):
            f["row"].pop("space", None)
    p.write_text(json.dumps(data), encoding="utf-8")
    ticketindex._KEPT.clear()  # as a new process
    assert {r["id"]: r for r in ticketindex.rows(proj)}[a]["space"] == "s_abc123"


def test_what_a_killed_writer_left_is_swept_and_a_live_one_is_not(tmp_path):
    """ORCH-4703: a process killed while it wrote the index left its temp file for good (39 files, 36 MB)."""
    p = ticketindex.index_path(tmp_path)
    p.parent.mkdir(parents=True)
    old, new = p.with_name(p.name + ".0a1b2c3d.tmp"), p.with_name(p.name + ".4e5f6a7b.tmp")
    other = p.with_name("other.json.0a1b2c3d.tmp")
    for f in (old, new, other):
        f.write_text("{}")
    for f in (old, other):
        os.utime(f, (1, 1))
    ticketindex._write_index(tmp_path, {})
    assert not old.exists() and new.exists() and other.exists()
    assert json.loads(p.read_text())["files"] == {}


def test_a_process_that_lives_on_opens_only_what_changed(proj, run, monkeypatch):
    """ORCH-5741: at 10,000 tickets every look of the dashboard, its workers and the automation loop parsed
    the whole index again, and each of them wrote all of it back for every changed ticket."""
    run("init")
    a, b = _new(run, "Invoice export"), _new(run, "Price list")
    ticketindex.rows(proj)
    before = ticketindex.index_path(proj).read_bytes()
    disk, opened, real = [], [], ticketindex._parse
    monkeypatch.setattr(ticketindex, "_read_index", lambda root: disk.append("read") or {})
    monkeypatch.setattr(ticketindex, "_write_index", lambda root, files: disk.append("write"))
    monkeypatch.setattr(ticketindex, "_parse", lambda p, tid, size: opened.append(tid) or real(p, tid, size))
    assert {r["id"] for r in ticketindex.rows(proj)} == {a, b}
    t = json.loads((proj / ".orch" / "tickets" / f"{a}.json").read_text(encoding="utf-8"))
    t["title"] = "Invoice export, second try"
    (proj / ".orch" / "tickets" / f"{a}.json").write_text(json.dumps(t), encoding="utf-8")
    assert {r["id"]: r["title"] for r in ticketindex.rows(proj)}[a] == "Invoice export, second try"
    (proj / ".orch" / "tickets" / f"{b}.json").unlink()
    assert [r["id"] for r in ticketindex.rows(proj)] == [a]
    assert opened == [a] and disk == []
    assert ticketindex.index_path(proj).read_bytes() == before
    ticketindex._KEPT.clear()  # a new process does not trust a copy it does not have: it reads the file
    ticketindex.rows(proj)
    assert disk == ["read", "write"]


def test_a_copy_far_ahead_of_the_file_writes_it_once(proj, run, monkeypatch):
    run("init")
    a = _new(run, "Invoice export")
    ticketindex.rows(proj)
    writes = []
    monkeypatch.setattr(ticketindex, "_write_index", lambda root, files: writes.append(len(files)))
    monkeypatch.setattr(ticketindex, "WRITE_BEHIND", 2)
    folder = proj / ".orch" / "tickets"
    t = json.loads((folder / f"{a}.json").read_text(encoding="utf-8"))
    for n in range(4):
        tid = f"t_behind{n}"
        (folder / f"{tid}.json").write_text(json.dumps({**t, "id": tid}), encoding="utf-8")
        ticketindex.rows(proj)
    assert writes == [4]  # with the third one, then not again for the fourth


def test_a_caller_that_changes_a_row_changes_only_its_copy(proj, run):
    run("init")
    a = _new(run, "Invoice export")
    row = ticketindex.rows(proj)[0]
    row["steps"]["total"], row["title"] = 99, "x"
    row["ext"].append("x")
    again = ticketindex.rows(proj)[0]
    assert (again["id"], again["title"]) == (a, "Invoice export")
    assert (again["steps"]["total"], again["ext"]) == (0, [])


def test_a_read_only_pass_asks_once_whether_sync_is_on(proj, run, monkeypatch):
    """ORCH-5741: asked for every ticket whose lines are read, 8% of what the dashboard used."""
    run("init")
    asked = []
    monkeypatch.setattr(history, "_sync_enabled", lambda root: asked.append(root) or False)
    with ticketindex.reuse():
        assert [history.sync_enabled(proj) for _ in range(3)] == [False] * 3
    assert len(asked) == 1
    history.sync_enabled(proj)
    history.sync_enabled(proj)
    assert len(asked) == 3  # outside a pass it is looked at each time, as before


def test_sub_tickets_of_many_cards_come_from_one_pass_over_the_rows(proj, run, monkeypatch):
    """ORCH-5741: 200 Review cards each went through all 10,000 rows for their sub-tickets."""
    run("init")
    epic = _new(run, "Autumn campaign")
    kid = _new(run, "Write the post", "--parent", epic)
    passes, real = [], ticketindex._by_parent
    monkeypatch.setattr(ticketindex, "_by_parent", lambda root: passes.append(1) or real(root))
    with ticketindex.reuse():
        for _ in range(5):
            assert [r["id"] for r in ticketindex.children(proj, epic)] == [kid]
        assert ticketindex.children(proj, kid) == []
    assert passes == [1]


def test_what_a_loop_keeps_of_a_ticket_is_read_again_only_when_its_file_changed(proj, run, monkeypatch):
    """ORCH-5790: the pull requests watcher parsed every open ticket with its history once a minute."""
    run("init")
    a, b, done = (_new(run, x) for x in ("Invoice export", "Monthly report", "Old one"))
    assert run("ticket", "status", done, "dropped")[0] == 0
    read, real = [], tickets.load
    monkeypatch.setattr(tickets, "load", lambda root, tid: read.append(tid) or real(root, tid))
    kept = ticketindex.Kept(lambda t: {"id": t["id"], "title": t["title"]})

    def look():
        read.clear()
        return sorted(t["title"] for t in kept.read(proj, lambda r: r["status"] != "dropped"))

    assert look() == ["Invoice export", "Monthly report"] and sorted(read) == sorted([a, b])
    assert look() == ["Invoice export", "Monthly report"] and read == []
    time.sleep(_TICK)
    p = proj / ".orch" / "tickets" / f"{b}.json"
    p.write_text(p.read_text().replace("Monthly report", "Weekly report"))  # by hand, in place
    assert look() == ["Invoice export", "Weekly report"] and read == [b]
    p.unlink()
    assert look() == ["Invoice export"] and read == [] and list(kept.have) == [a]


def _still(d):
    """As if the folder had last changed a minute ago (a folder that just changed is not trusted)."""
    old = time.time_ns() - 60_000_000_000
    os.utime(d, ns=(old, old))


@pytest.mark.skipif(os.name == "nt", reason="on Windows every look is a whole one")
def test_a_background_process_rests_while_the_folder_stands_still(proj, monkeypatch):
    tid = tickets.create(proj, "Monthly report", by="agent:a")["id"]
    d = proj / ".orch" / "tickets"
    p = d / f"{tid}.json"
    monkeypatch.setattr(ticketindex, "_STOOD", {})
    monkeypatch.setattr(ticketindex, "_rest", 0.0)
    clock = [1000.0]
    monkeypatch.setattr(ticketindex.time, "monotonic", lambda: clock[0])
    ticketindex.rest_between_full_looks()
    _still(d)
    assert [r["title"] for r in ticketindex.rows(proj)] == ["Monthly report"]

    p.write_text(p.read_text().replace("Monthly report", "Weekly report"))  # by hand, in place
    clock[0] += ticketindex.REST_MOST - 1
    assert ticketindex.rows(proj)[0]["title"] == "Monthly report"  # the last look still holds
    clock[0] += 2
    assert ticketindex.rows(proj)[0]["title"] == "Weekly report"  # seen by the next whole look


@pytest.mark.skipif(os.name == "nt", reason="on Windows every look is a whole one")
def test_a_write_by_orch_is_seen_at_once_while_resting(proj, monkeypatch):
    tickets.create(proj, "Monthly report", by="agent:a")
    d = proj / ".orch" / "tickets"
    monkeypatch.setattr(ticketindex, "_STOOD", {})
    monkeypatch.setattr(ticketindex, "_rest", ticketindex.REST_MOST)
    _still(d)
    assert len(ticketindex.rows(proj)) == 1
    tickets.create(proj, "Yearly report", by="agent:a")
    assert len(ticketindex.rows(proj)) == 2


def test_a_command_looks_at_every_file(proj):
    tid = tickets.create(proj, "Monthly report", by="agent:a")["id"]
    d = proj / ".orch" / "tickets"
    p = d / f"{tid}.json"
    _still(d)
    ticketindex.rows(proj)
    p.write_text(p.read_text().replace("Monthly report", "Weekly report"))  # by hand, in place
    assert ticketindex.rows(proj)[0]["title"] == "Weekly report"


def test_one_pass_works_the_orch_folder_out_once(proj, monkeypatch):
    """A page build asks "is an answer's note needed" for every ticket it shows; each ask looked the orch
    folder up again (ORCH-6800)."""
    from orch import addons, sandbox_allow, startnote

    asked, real = [], addons.home
    monkeypatch.setattr(addons, "home", lambda *a: asked.append(1) or real(*a))
    with ticketindex.reuse():
        for _ in range(50):
            assert startnote.shown_counts(proj) is False
            assert sandbox_allow.allowed(proj, "t_abc123") == []
    assert len(asked) == 1
    startnote.shown_counts(proj)  # outside a pass: asked again, nothing is kept
    assert len(asked) == 2
