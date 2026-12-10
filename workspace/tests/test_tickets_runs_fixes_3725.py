"""ORCH-3725: small fixes in tickets and runs from the 10 Dec bug hunt (busy message, revisions, ids, locks,
caps). One test per item."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

import pytest

from orch import brake, refs, runcontinue, runs, tickets
from orch.errors import Refused


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="chmod does not stop this writer")
def test_a_read_only_tickets_folder_says_so_at_once(proj, new_ticket):
    """1: a read-only .orch/tickets waited 5 s and said 'Ticket is busy'."""
    tid = new_ticket("Here")
    d = tickets.tickets_dir(proj)
    d.chmod(0o555)
    try:
        t0 = time.monotonic()
        with pytest.raises(Refused, match="read-only") as e:
            tickets.log(proj, tid, "a line", "human:t")
        assert time.monotonic() - t0 < 2 and "busy" not in str(e.value)
    finally:
        d.chmod(0o755)


def test_asking_the_same_open_question_again_writes_nothing(proj, new_ticket):
    """2: the repeat returned the old question but still rewrote the ticket (new revision: a Conflict for a
    person's open editor)."""
    tid = new_ticket("Ask twice")
    _, q = tickets.ask(proj, tid, "Which one?", ["A", "B"], None, "agent:t")
    rev = tickets.revision(tickets.load(proj, tid))
    t, again = tickets.ask(proj, tid, "Which one?", ["A", "B"], None, "agent:t")
    assert again["id"] == q["id"] and tickets.revision(t) == rev == tickets.revision(tickets.load(proj, tid))


def test_a_removed_step_id_is_never_given_again(proj, new_ticket):
    """3: max+1 reused c2 after c2 was removed; its old history lines then read as the new step."""
    tid = new_ticket("Steps")
    tickets.check_add(proj, tid, "one", "human:t")
    _, two = tickets.check_add(proj, tid, "two", "human:t")
    tickets.check_remove(proj, tid, two["id"], "human:t")
    _, three = tickets.check_add(proj, tid, "three", "human:t")
    assert two["id"] == "c2" and three["id"] == "c3"


def test_two_first_general_tickets_at_once_make_one(proj):
    """4: ensure_general checked, then created, with no lock: two hidden General tickets were possible."""
    got: list[str] = []

    def make():
        got.append(tickets.ensure_general(proj, "human:t"))

    ts = [threading.Thread(target=make) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(set(got)) == 1
    assert sum(1 for t in tickets.list_all(proj, include_general=True) if t.get("general")) == 1


def test_two_parent_moves_at_once_never_make_a_loop(proj, new_ticket):
    """4: the loop check ran outside the write: A under B and B under A at once both passed."""
    a, b = new_ticket("A"), new_ticket("B")
    errors: list[Exception] = []

    def move(child, parent):
        try:
            tickets.set_parent(proj, child, parent, "human:t")
        except Refused as e:
            errors.append(e)

    ts = [threading.Thread(target=move, args=x) for x in ((a, b), (b, a))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    pa, pb = tickets.load(proj, a).get("parent"), tickets.load(proj, b).get("parent")
    assert not (pa == b and pb == a) and len(errors) == 1


def test_a_windows_read_during_a_swap_is_tried_again(proj, new_ticket, monkeypatch):
    """5: on Windows a read that overlaps os.replace fails for a moment; it was retried only during a sync."""
    tid = new_ticket("Swap")
    real = tickets.read_text
    fails = [1]

    def flaky(p):
        if fails:
            fails.pop()
            raise PermissionError(13, "sharing violation")
        return real(p)

    monkeypatch.setattr(tickets, "_WINDOWS", True)
    monkeypatch.setattr(tickets, "read_text", flaky)
    assert tickets.load(proj, tid)["title"] == "Swap"


def test_local_refs_are_read_as_utf8(proj, new_ticket, monkeypatch):
    """6: read_text() without an encoding (cp1252 on Windows) turned umlaut paths into mojibake or dropped
    the list. Read with a non-UTF-8 default encoding to stand in for Windows."""
    import locale

    tid = new_ticket("Refs")
    p = refs.local_path(proj, tid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps([{"kind": "file", "target": "Büro/Übersicht.md"}], ensure_ascii=False), "utf-8")
    monkeypatch.setattr(locale, "getpreferredencoding", lambda do_setlocale=True: "cp1252")
    monkeypatch.setattr(locale, "getencoding", lambda: "cp1252", raising=False)
    calls = []
    real = type(p).read_text

    def spy(self, encoding=None, errors=None, newline=None):
        calls.append(encoding)
        return real(self, encoding=encoding or "cp1252", errors=errors)

    monkeypatch.setattr(type(p), "read_text", spy)
    refs.local_refs(proj, tid)
    assert calls and calls[0] and calls[0].lower().startswith("utf-8")


_HOLD = """
import sys, time
from pathlib import Path
from orch import runcontinue
with runcontinue._lock(Path(sys.argv[1]), sys.argv[2]):
    print("held", flush=True)
    time.sleep(60)
"""


@pytest.mark.skipif(os.name == "nt", reason="kill -9 of a child")
def test_a_cut_off_continue_never_blocks_the_next(proj, new_ticket, monkeypatch):
    """7: the Continue lock was a bare file broken only after 300 s: a cut-off Continue refused every
    Continue for 5 minutes. Now it is an OS lock that ends with its process."""
    tid = new_ticket("Continue")
    p = subprocess.Popen([sys.executable, "-c", _HOLD, str(proj), tid], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "held"
        monkeypatch.setattr(runcontinue, "LOCK_WAIT", 0.2)
        with pytest.raises(Refused, match="Already continuing"), runcontinue._lock(proj, tid):
            pass
        p.kill()
        p.wait()
        with runcontinue._lock(proj, tid):
            pass
    finally:
        p.kill()
        p.wait()


_COUNT = """
import sys
from pathlib import Path
from orch import brake
for _ in range(10):
    brake.count_start(Path(sys.argv[1]), sys.argv[2], "agent:automation")
"""


def test_two_automatic_starts_at_once_lose_no_count(proj, new_ticket):
    """8: count_start / check_start read, changed and wrote starts.json with no lock."""
    tid = new_ticket("Counted")
    ps = [subprocess.Popen([sys.executable, "-c", _COUNT, str(proj), tid]) for _ in range(3)]
    assert all(p.wait(timeout=120) == 0 for p in ps)
    starts, _ = brake._load(time.time(), proj)
    assert len(starts[tid]) == 30


def test_a_claim_whose_ticket_write_fails_leaves_no_claim(proj, new_ticket, monkeypatch):
    """9: mark_working raising after the record was written left a hand claim alive until its lease ended."""
    tid = new_ticket("Claim")

    def boom(*a, **k):
        raise Refused("Ticket is busy")

    monkeypatch.setattr(tickets, "mark_working", boom)
    with pytest.raises(Refused, match="busy"):
        runs.claim(proj, tid, "agent:t", "generic", hand=True)
    assert runs.read(proj, tid) is None


def test_replacing_a_dead_run_removes_its_files(proj, new_ticket):
    """9: replacing a dead record left its env file (which may hold key values), hooks and prompt."""
    tid = new_ticket("Dead")
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    old = runs.claim(proj, tid, "agent:t", "generic", pid=gone.pid)
    files = [runs.run_dir(proj) / f"{n}-{old['run']}.{x}" for n, x in (("env", "json"), ("prompt", "txt"))]
    for f in files:
        f.write_text("{}", encoding="utf-8")
    new = runs.claim(proj, tid, "agent:t", "generic")
    assert new["run"] != old["run"] and not any(f.exists() for f in files)
