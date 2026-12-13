"""ORCH-3671: the dashboard asks `run status` for 30 tickets on every state build. Each answer read
the whole helper line (every pending file of the workspace) again: 94% of the run part of a build at
2,800 pending files, and a dashboard nobody used sat near one full processor for hours. The line is read
only for a ticket whose queued start waits for a slot: no other ticket can be in it."""

import json
import os

from orch import reads, runs, runs_live


def _new(run, title):
    return json.loads(run("ticket", "new", title, "--json", "--by", "human:t")[1])["id"]


def _counted(monkeypatch):
    calls = []
    real = runs_live.waiting_line

    def counted(root, closed=None):
        calls.append(root)
        return real(root, closed)

    monkeypatch.setattr(runs_live, "waiting_line", counted)
    return calls


def test_run_status_for_many_tickets_never_reads_the_line_without_a_queued_start(proj, run, monkeypatch):
    ids = [_new(run, f"Report {i}") for i in range(5)]
    runs.pending_add(proj, ids[0], "human:owner", "message", "one more thing")  # input, but no queued start
    calls = _counted(monkeypatch)
    out = reads.run_status(proj, ids)["runs"]
    assert calls == [], "no ticket waits for a slot: the line is never read"
    assert [out[t]["running"] for t in ids] == [False] * 5
    assert out[ids[0]]["pending"] == 1 and "line" not in out[ids[0]]


def test_a_ticket_waiting_for_a_slot_still_gets_its_place_in_line(proj, run, monkeypatch):
    a, b, c = (_new(run, t) for t in ("A", "B", "C"))
    runs.pending_add(proj, a, "human:owner", "message", "start A", via="slots")
    runs.pending_add(proj, c, "human:owner", "message", "start C", via="slots")
    calls = _counted(monkeypatch)
    out = reads.run_status(proj, [a, b, c])["runs"]
    assert len(calls) == 2, "the line is read only for the two tickets that wait in it"
    assert out[a]["line"]["at"] == 1 and out[c]["line"]["at"] == 2 and out[a]["line"]["of"] == 2
    assert "line" not in out[b]


def test_two_starts_queued_in_the_same_moment_keep_the_order_they_came_in(proj, run):
    """ORCH-4023: same second and same file time (a coarse clock on Linux) used to fall back to the random
    ticket ids: A was second about half the time."""
    a, c = _new(run, "A"), _new(run, "C")
    runs.pending_add(proj, a, "human:owner", "message", "start A", via="slots")
    runs.pending_add(proj, c, "human:owner", "message", "start C", via="slots")
    same = 1_700_000_000_000_000_000
    for tid in (a, c):
        f = runs.pending_path(proj, tid)
        items = [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
        for i in items:
            i["at"] = "2026-12-12T05:15:00Z"
        f.write_text("".join(json.dumps(i) + "\n" for i in items))
        os.utime(f, ns=(same, same))
    assert [t for t, _ in runs_live.waiting_line(proj)] == [a, c]
