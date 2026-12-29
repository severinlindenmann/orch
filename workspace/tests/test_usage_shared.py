"""ORCH-4717: a conversation of several tickets is split by ticket, and a run counts working minutes."""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from test_usage import SID, SID2, env, make, projects, write  # noqa: F401 - env is a fixture

from orch import tickets, usage

M = 1_000_000  # one million plain input tokens of this model cost $4
T0 = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)


def at(minute):
    return (T0 + timedelta(minutes=minute)).isoformat().replace("+00:00", "Z")


def typed(minute, text):
    return json.dumps({"type": "user", "timestamp": at(minute), "message": {"role": "user", "content": text}})


def step(minute, mid, tokens=0, command=None):
    use = {"type": "tool_use", "id": "x", "name": "Bash", "input": {"command": command}}
    content = [use] if command else []
    m = {"id": mid, "model": "claude-opus-5-5", "usage": {"input_tokens": tokens}, "content": content}
    return json.dumps({"type": "assistant", "timestamp": at(minute), "message": m})


def shared(proj, *titles):
    """Tickets one conversation worked on, recorded as a run does."""
    made = [make(proj, title, []) for title in titles]
    return [tickets.record_session(proj, t["id"], "claude", SID, "h") for t in made]


def notice(t):
    return f"Your task for orch ticket {t['id']} is ready. Read it with: orch run input {t['id']}"


def test_two_tickets_of_one_conversation_each_show_their_own_cost_and_time(proj, env):  # noqa: F811
    a, b = shared(proj, "A", "B")
    f = projects(env) / "-p" / f"{SID}.jsonl"
    write(
        f,
        typed(0, notice(a)),
        step(2, "m1", M),
        step(4, "m2", 0, f"orch check start {b['key']}"),  # the helper goes on to B by itself, by its key
        step(5, "m3", 2 * M),
        step(90, "m4", 0),  # a long wait: nobody's working time
        step(93, "m5", M),
    )
    write(  # a helper B's part started works for B; one from A's part for A
        f.parent / SID / "subagents" / "b.jsonl",
        step(91, "h1", M),
    )
    write(f.parent / SID / "subagents" / "a.jsonl", step(1, "h2", M))
    got = usage.spend(proj, [a, b], env)
    assert got[a["id"]] == {"cost": pytest.approx(8.0), "seconds": 4 * 60}
    assert got[b["id"]] == {"cost": pytest.approx(16.0), "seconds": (1 + 3) * 60}
    # one ticket asked for alone (its page) says the same, though B is not in the list
    assert usage.spend(proj, [a], env) == {a["id"]: got[a["id"]]}
    assert usage.ticket_usage(proj, b, env)["opus"]["in"] == 4 * M
    ws = usage.workspace_usage(proj, 100_000, env)
    assert ws["cost"] == pytest.approx(24.0) and ws["seconds"] == 8 * 60  # once in all, not once per ticket
    assert ws["totals"]["opus"]["in"] == 6 * M


def test_steps_on_a_ticket_that_does_not_share_the_conversation_stay_with_the_one_at_work(proj, env):  # noqa: F811
    a, b, other = make(proj, "A", [SID]), make(proj, "B", [SID]), make(proj, "Other", [])
    write(
        projects(env) / "-p" / f"{SID}.jsonl",
        typed(0, "hello"),
        step(1, "m0", M),  # reading in, before any ticket is named: the first one's
        typed(2, notice(a)),
        step(3, "m1", M, f"orch ask {other['id']} 'Which one?'"),
        step(4, "m2", M, f"orch ticket show {b['id']}"),  # only looked at
        step(5, "m3", M, "orch check done ZZ-999 c1"),  # not a ticket here
        step(6, "m4", M),
    )
    got = usage.spend(proj, [a, b, other], env)
    assert got == {a["id"]: {"cost": pytest.approx(20.0), "seconds": 6 * 60}}


def test_a_conversation_of_one_ticket_reads_no_other_ticket(proj, env, monkeypatch):  # noqa: F811
    """The dashboard asks for every listed ticket on each refresh: only a shared one may cost a look-up."""
    (a,) = shared(proj, "A")
    other = make(proj, "Other", [])
    write(projects(env) / "-p" / f"{SID}.jsonl", step(0, "m1", M, f"orch check start {other['id']}"))
    monkeypatch.setattr(tickets, "load", lambda *_: pytest.fail("read a ticket file"))
    assert usage.spend(proj, [a], env)[a["id"]]["cost"] == pytest.approx(4.0)


def test_a_shared_conversation_that_names_no_ticket_is_split_evenly(proj, env):  # noqa: F811
    ts = shared(proj, "A", "B", "C")
    write(projects(env) / "-p" / f"{SID}.jsonl", step(0, "m1", 10), step(3, "m2", 0))
    assert sorted(usage.ticket_usage(proj, t, env)["opus"]["in"] for t in ts) == [3, 3, 4]
    assert sum(r["seconds"] for r in usage.spend(proj, ts, env).values()) == 180


def test_a_conversation_a_fresh_start_replaced_still_counts(proj, env):  # noqa: F811
    t = make(proj, "A", [])
    for sid in (SID, SID2):
        tickets.record_session(proj, t["id"], "claude", sid, "h")
        write(projects(env) / "-p" / f"{sid}.jsonl", step(0, "m1", M), step(2, "m2"))
    got = usage.spend(proj, [tickets.load(proj, t["id"])], env)[t["id"]]
    assert got == {"cost": pytest.approx(8.0), "seconds": 240}


@pytest.fixture
def clock(monkeypatch, env):  # noqa: F811
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", env["CLAUDE_CONFIG_DIR"])
    return lambda minute: monkeypatch.setattr(tickets, "now", lambda: at(minute))


def _run(proj, t, clock, start, end, run="r_abcd1234"):
    clock(start)
    tickets.run_started(proj, t["id"], run, "claude")
    clock(end)
    tickets.run_ended(proj, t["id"], run)
    return tickets.load(proj, t["id"])["runs"][-1]


def test_a_run_counts_working_minutes_not_the_night_it_stood_open(proj, env, clock):  # noqa: F811
    a, b = shared(proj, "A", "B")
    write(
        projects(env) / "-p" / f"{SID}.jsonl",
        typed(-60, notice(a)),  # an earlier run of the same conversation
        step(-56, "m0"),
        typed(0, notice(a)),
        step(4, "m1"),
        step(8, "m2"),
        typed(600, notice(b)),
        step(603, "m3"),
        typed(1200, notice(a)),
        step(1202, "m4"),
    )
    r = _run(proj, a, clock, 0, 1253)
    assert r["minutes"] == 10 and r["ended"] == at(1253)


def test_a_run_that_only_stood_open_counts_no_minutes(proj, env, clock):  # noqa: F811
    (t,) = shared(proj, "A")
    write(projects(env) / "-p" / f"{SID}.jsonl", typed(1, notice(t)), step(500, "m1"))
    assert _run(proj, t, clock, 0, 600)["minutes"] == 0


def test_a_shared_conversation_that_cannot_be_read_breaks_nothing(proj, env, monkeypatch):  # noqa: F811
    a, b = shared(proj, "A", "B")
    f = write(projects(env) / "-p" / f"{SID}.jsonl", step(0, "m1", M))
    gone = usage._read_file(f.with_name("gone.jsonl"))
    monkeypatch.setattr(usage, "_read_file", lambda *_: gone)
    assert usage.spend(proj, [a, b], env) == {}


def test_a_run_of_a_tool_that_keeps_no_conversation_counts_from_start_to_end(proj, env, clock):  # noqa: F811
    t = make(proj, "A", [SID])  # its file is not there
    assert _run(proj, t, clock, 0, 52)["minutes"] == 52


def test_one_ticket_alone_keeps_only_its_part_after_500_later_sessions(proj, env):  # noqa: F811
    """ORCH-5544: the computer's own list of sessions keeps 500 records; the other ticket drops out of it."""
    a, b = shared(proj, "A", "B")
    write(
        projects(env) / "-p" / f"{SID}.jsonl",
        typed(0, notice(a)),
        step(2, "m1", M),
        typed(3, notice(b)),
        step(5, "m2", 2 * M),
    )
    full = usage.spend(proj, [a, b], env)
    assert full[a["id"]]["cost"] == pytest.approx(4.0)
    other = make(proj, "Other", [])
    for _ in range(tickets.OWN_SESSIONS_MAX):
        tickets.record_session(proj, other["id"], "claude", str(uuid4()), "h")
    for t in (a, b):
        assert usage.spend(proj, [t], env) == {t["id"]: full[t["id"]]}
    assert usage.ticket_usage(proj, a, env)["opus"]["in"] == M


def test_a_ticket_another_computer_worked_on_shares_the_conversation_too(proj, env):  # noqa: F811
    """Its ticket file is here (synced), but this computer never recorded its session."""
    a, _ = make(proj, "A", [SID]), make(proj, "B", [SID])  # no record_session: not in own-sessions.json
    write(projects(env) / "-p" / f"{SID}.jsonl", step(0, "m1", 2 * M))
    assert usage.spend(proj, [a], env)[a["id"]]["cost"] == pytest.approx(4.0)


@pytest.mark.parametrize("line", ["Prepare orch ticket {}: A.", "Continue orch ticket {}: A."])
def test_a_prepare_or_continue_line_names_the_ticket(proj, env, line):  # noqa: F811
    a, b = shared(proj, "A", "B")
    write(
        projects(env) / "-p" / f"{SID}.jsonl",
        typed(0, notice(a)),
        step(1, "m1", M),
        typed(2, line.format(b["id"])),
        step(3, "m2", 2 * M),
    )
    got = usage.spend(proj, [a, b], env)
    assert got[a["id"]]["cost"] == pytest.approx(4.0) and got[b["id"]]["cost"] == pytest.approx(8.0)
