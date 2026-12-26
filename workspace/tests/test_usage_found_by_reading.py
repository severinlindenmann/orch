"""Found by reading (`orch tokens`, the numbers Insights shows).

1. "about $X and N min each" beside Tickets finished divided the cost and helper time of every ticket, the
   open ones too, by the number of finished tickets. The answer now carries the finished tickets' own part.
2. Just under a million tokens read "1000.0k".
"""

from __future__ import annotations

from test_usage import SID, SID2, dated, env, make, projects, write  # noqa: F401 - env is a fixture

from orch import tickets, usage


def test_the_finished_tickets_own_cost_and_time_are_in_the_answer(proj, env):  # noqa: F811
    done = make(proj, "Small and done", [SID])
    raw = tickets.load(proj, done["id"])
    raw["status"] = "done"
    tickets._write(proj, raw)
    make(proj, "Big and still open", [SID2])
    by_hand = tickets.create(proj, "Done by hand, no helper", "human:t")
    raw = tickets.load(proj, by_hand["id"])
    raw["status"] = "done"
    tickets._write(proj, raw)
    write(
        projects(env) / "-x" / f"{SID}.jsonl",
        dated("claude-opus-5-5", "m1", 1_000_000, 0, "2026-11-17T10:00:00Z"),
        dated("claude-opus-5-5", "m2", 0, 0, "2026-11-17T10:04:00Z"),
    )
    write(
        projects(env) / "-x" / f"{SID2}.jsonl",
        dated("claude-opus-5-5", "m3", 9_000_000, 0, "2026-11-17T11:00:00Z"),
        dated("claude-opus-5-5", "m4", 0, 0, "2026-11-17T11:03:00Z"),
        dated("claude-opus-5-5", "m5", 0, 0, "2026-11-17T11:06:00Z"),
    )
    ws = usage.workspace_usage(proj, 30, env)
    assert ws["finished"] == 2 and ws["cost"] == 40.0 and ws["seconds"] == 600
    # only the finished ticket a helper worked on: $4 and 4 minutes, not $40 and 10 minutes over 2 tickets
    assert ws["finished_use"] == {"tickets": 1, "cost": 4.0, "seconds": 240}


def test_just_under_a_million_tokens_is_not_1000k():
    assert usage._short(999_949) == "999.9k"
    assert usage._short(999_950) == "1.0M" and usage._short(999_999) == "1.0M"
    assert usage._short(1_000_000) == "1.0M" and usage._short(999) == "999" and usage._short(1000) == "1.0k"
