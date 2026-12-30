"""ORCH-82: tokens per model from the saved Claude conversations, cached per file, and `orch tokens`."""

import json

import pytest

from orch import cli, tickets, usage

SID = "11111111-1111-4111-8111-111111111111"
SID2 = "22222222-2222-4222-8222-222222222222"


def line(model, mid, i, o, cc=0, cr=0, kind="assistant"):
    u = {
        "input_tokens": i,
        "output_tokens": o,
        "cache_creation_input_tokens": cc,
        "cache_read_input_tokens": cr,
    }
    return json.dumps({"type": kind, "message": {"id": mid, "model": model, "usage": u}})


def write(path, *lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def make(proj, title, sids, up=False, model=None):
    t = tickets.create(proj, title, "human:t")
    raw = tickets.load(proj, t["id"])
    raw["sessions"] = [{"agent": "claude", "id": s} for s in sids]
    if model:
        raw["model"] = {"name": model, "by": "orch"}
    if up:  # as tickets.move_up stores it
        raw["model"]["up"] = {"from": "sonnet", "at": tickets.now(), "by": "agent:claude"}
    tickets.write(proj, raw)
    return tickets.load(proj, t["id"])


@pytest.fixture
def env(proj):
    return {
        "HOME": str(proj.parent / f"{proj.name}_nohome"),
        "CLAUDE_CONFIG_DIR": str(proj.parent / f"{proj.name}_cfg"),
    }


def projects(env):
    return __import__("pathlib").Path(env["CLAUDE_CONFIG_DIR"]) / "projects"


def test_families_and_duplicates_and_subagents(proj, env):
    t = make(proj, "A", [SID])
    p = projects(env)
    write(
        p / "-x-copy" / f"{SID}.jsonl",
        line("claude-opus-5-5", "m1", 10, 1, cc=5, cr=5),
        line("claude-opus-5-5", "m1", 10, 7, cc=5, cr=5),  # same reply again: last usage, once
        line("claude-sonnet-5-5", "m2", 3, 2),
        "not json {{",
        line("claude-opus-5-5", "m3", 1, 1, kind="user"),
        line("weird-model", "m4", 1, 1),
    )
    write(p / "-x-copy" / SID / "subagents" / "a.jsonl", line("claude-haiku-5-5", "h1", 4, 4))
    got = usage.ticket_usage(proj, t, env)
    assert got == {
        "opus": {"in": 20, "out": 7},
        "sonnet": {"in": 3, "out": 2},
        "other": {"in": 1, "out": 1},
        "haiku": {"in": 4, "out": 4},
    }


def test_nothing_and_bad_session_id(proj, env):
    t = make(proj, "A", ["../evil"])
    write(projects(env) / "-p" / "evil.jsonl", line("claude-opus-5-5", "m", 1, 1))
    assert usage.ticket_usage(proj, t, env) == {}
    assert usage.workspace_usage(proj, 30, env)["tickets"] == []


def test_cache_used_until_file_changes(proj, env, monkeypatch):
    t = make(proj, "A", [SID])
    f = write(projects(env) / "-p" / f"{SID}.jsonl", line("claude-opus-5-5", "m1", 1, 1))
    assert usage.ticket_usage(proj, t, env)["opus"] == {"in": 1, "out": 1}
    assert (proj / ".orch" / "run" / usage.CACHE_NAME).is_file()
    calls = []
    real = usage._read_file
    monkeypatch.setattr(usage, "_read_file", lambda p: calls.append(p) or real(p))
    usage.ticket_usage(proj, t, env)
    assert calls == []  # same size and mtime: not read again
    write(f, line("claude-opus-5-5", "m1", 1, 1), line("claude-opus-5-5", "m2", 2, 2))
    assert usage.ticket_usage(proj, t, env)["opus"] == {"in": 3, "out": 3}
    assert len(calls) == 1


def test_workspace_usage(proj, env):
    a = make(proj, "Big", [SID], up=True, model="opus")
    b = make(proj, "Small", [SID2], model="sonnet")
    make(proj, "Quiet", [], model="sonnet")
    write(
        projects(env) / "-p" / f"{SID}.jsonl",
        line("claude-sonnet-5-5", "a", 100, 10),
        line("claude-opus-5-5", "b", 50, 5),
    )
    write(projects(env) / "-p" / f"{SID2}.jsonl", line("claude-sonnet-5-5", "c", 5, 5))
    w = usage.workspace_usage(proj, 30, env)
    assert w["schema"] == "orch.usage/1"
    assert [r["id"] for r in w["tickets"]] == [a["id"], b["id"]]
    assert w["tickets"][0]["moved_up"] is True and w["tickets"][1]["moved_up"] is False
    assert w["tickets"][0]["total"] == 165 and w["tickets"][0]["model"] == "opus"
    assert w["totals"]["sonnet"] == {"in": 105, "out": 15}
    assert w["moved_up"] == 1 and w["with_model"] == 3


def test_cli_json_and_text(proj, env, monkeypatch, capsys):
    make(proj, "Big", [SID], model="opus")
    write(projects(env) / "-p" / f"{SID}.jsonl", line("claude-opus-5-5", "a", 2000, 10))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", env["CLAUDE_CONFIG_DIR"])
    assert cli.main(["tokens", "--json"]) == 0
    data = json.loads(capsys.readouterr().out.split("\nNext:")[0])
    assert data["totals"]["opus"] == {"in": 2000, "out": 10}
    assert cli.main(["tokens"]) == 0
    out = capsys.readouterr().out
    assert "opus: 2.0k in, 10 out" in out and "Big" in out


def test_empty_text(proj, env, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", env["CLAUDE_CONFIG_DIR"])
    assert cli.main(["tokens"]) == 0
    assert "No model use in the last 30 days." in capsys.readouterr().out


def dated(model, mid, i, o, at, cc=0, cr=0):
    d = json.loads(line(model, mid, i, o, cc=cc, cr=cr))
    d["timestamp"] = at
    return json.dumps(d)


def test_cost_at_list_price_and_working_time(proj, env):
    """ORCH-189: money at list price per model (cache reads and writes priced apart) and helper time from the
    gaps between dated lines; a gap over five minutes is a pause, helpers beside the main one add no time."""
    t = make(proj, "Costs", [SID])
    p = projects(env)
    write(
        p / "-x" / f"{SID}.jsonl",
        dated("claude-opus-5-5", "m1", 1_000_000, 100_000, "2026-11-17T10:00:00Z"),
        dated("claude-opus-5-5", "m2", 0, 0, "2026-11-17T10:04:00Z", cc=1_000_000),
        dated("claude-sonnet-5-5", "m3", 0, 0, "2026-11-17T10:05:00Z", cr=1_000_000),
        dated("weird-model", "m4", 1_000_000, 0, "2026-11-17T11:00:00Z"),  # an hour later: a pause, no price
        dated("claude-opus-5-5", "m5", 0, 0, "2026-11-17T11:02:00Z"),
    )
    write(
        p / "-x" / SID / "subagents" / "a.jsonl",
        dated("claude-haiku-5-5", "h1", 1_000_000, 0, "2026-11-17T10:01:00Z"),
        dated("claude-haiku-5-5", "h2", 0, 0, "2026-11-17T10:04:00Z"),
    )
    got = usage.spend(proj, [t], env)[t["id"]]
    # opus: 1M in $4 + 0.1M out $2 + 1M cache write $5; sonnet 1M cache read $0.10; haiku 1M in $0.10
    assert got["cost"] == pytest.approx(11.2)
    assert got["seconds"] == 4 * 60 + 60 + 120  # 10:00-10:05 and 11:00-11:02; the subagent's 3 min not added
    ws = usage.workspace_usage(proj, 30, env)
    assert ws["cost"] == pytest.approx(11.2) and ws["seconds"] == got["seconds"]
    assert ws["tickets"][0]["cost"] == pytest.approx(11.2)
    assert "Helper time: 7 min · $11.20 at list price" in usage.text(ws)


def test_price_rows_and_words():
    assert usage.price("claude-opus-5-5") == (4.0, 20.0, 0.20)
    assert usage.price("claude-opus-4-8") == (5.0, 25.0, 0.50)
    assert usage.price("claude-sonnet-4-6[1m]") == (3.0, 15.0, 0.30)
    assert usage.price("claude-opus-6") == usage.PRICES["opus-5-5"]  # unknown, known family: newest row
    assert usage.price("gpt-x") is None
    assert usage.duration(0) == "–" and usage.duration(20) == "under 1 min"
    assert usage.duration(45 * 60) == "45 min" and usage.duration(125 * 60) == "2 h 5 min"
    assert usage.duration(3600) == "1 h"
    assert usage.money(3.1) == "$3.10"


def test_old_cache_entries_are_read_again(proj, env):
    t = make(proj, "Old cache", [SID])
    f = write(
        projects(env) / "-p" / f"{SID}.jsonl",
        dated("claude-opus-5-5", "m1", 1_000_000, 0, "2026-11-17T10:00:00Z"),
    )
    st = f.stat()
    cache = {
        str(f): {"sig": [st.st_size, st.st_mtime_ns], "use": {"opus": {"in": 1, "out": 0}}}
    }  # before ORCH-189
    (proj / ".orch" / "run").mkdir(parents=True, exist_ok=True)
    (proj / ".orch" / "run" / usage.CACHE_NAME).write_text(json.dumps(cache))
    assert usage.spend(proj, [t], env)[t["id"]]["cost"] == pytest.approx(4.0)


def test_session_folders_are_remembered_and_misses_retried_later(proj, env, monkeypatch):
    t = make(proj, "Index", [SID])
    p = projects(env)
    (p / "-other").mkdir(parents=True)
    assert usage.spend(proj, [t], env) == {}  # not there yet: a miss, remembered
    write(p / "-later" / f"{SID}.jsonl", dated("claude-opus-5-5", "m1", 1_000_000, 0, "2026-11-17T10:00:00Z"))
    assert usage.spend(proj, [t], env) == {}, "a miss is not looked for again at once"
    monkeypatch.setattr(usage, "MISS_RETRY", 0)
    assert usage.spend(proj, [t], env)[t["id"]]["cost"] == pytest.approx(4.0)
    listed = []
    real = type(p).iterdir
    monkeypatch.setattr(type(p), "iterdir", lambda self: listed.append(self) or real(self))
    assert usage.spend(proj, [t], env)[t["id"]]["cost"] == pytest.approx(4.0)
    assert p not in listed, "a found session does not list every folder again"
    write(
        p / "-later" / SID / "subagents" / "a.jsonl",
        dated("claude-haiku-5-5", "h", 1_000_000, 0, "2026-11-17T10:01:00Z"),
    )
    assert usage.spend(proj, [t], env)[t["id"]]["cost"] == pytest.approx(4.1), "new helper files still count"


def test_spend_finds_cold_sessions_in_one_pass(proj, env, monkeypatch):
    a, b = make(proj, "A", [SID]), make(proj, "B", [SID2])
    p = projects(env)
    for folder, sid in [("one", SID), ("two", SID), ("two", SID2)]:
        write(p / folder / f"{sid}.jsonl", line("claude-opus-5-5", "m", 1_000_000, 0))
    listed = []
    real = type(p).iterdir
    monkeypatch.setattr(type(p), "iterdir", lambda folder: listed.append(folder) or real(folder))
    spend = usage.spend(proj, [a, b], env)
    assert spend[a["id"]]["cost"] == 8 and spend[b["id"]]["cost"] == 4
    assert listed.count(p) == 1


@pytest.mark.parametrize(
    "ask",
    [
        lambda root, items, env: usage.spend(root, items, env),
        lambda root, items, env: usage.estimate_range(root, env),
        lambda root, items, env: usage.workspace_usage(root, 30, env),
    ],
    ids=["spend", "estimate_range", "workspace_usage"],
)
def test_conversations_not_on_this_computer_share_one_look_at_the_folders(proj, env, monkeypatch, ask):
    """ORCH-6713: each finished ticket whose conversation is not here looked through every project folder.
    3,000 of them times 3,257 folders kept a dashboard at a whole processor for minutes, every ten minutes."""
    p, items = projects(env), []
    folders = [p / f"-copy-{n}" for n in range(40)]
    for folder in folders:
        folder.mkdir(parents=True)
    for n in range(12):
        raw = make(proj, f"Finished {n}", [f"{n:08d}-1111-4111-8111-111111111111"])
        raw["status"] = "done"
        tickets.write(proj, raw)
        items.append(raw)
    looks, real_is_file, real_listdir = [], type(p).is_file, usage.os.listdir

    def is_file(self, **kw):
        if self.parent in folders:
            looks.append(self)
        return real_is_file(self, **kw)

    def listdir(path="."):
        if path in folders:
            looks.append(path)
        return real_listdir(path)

    monkeypatch.setattr(type(p), "is_file", is_file)
    monkeypatch.setattr(usage.os, "listdir", listdir)
    ask(proj, items, env)
    assert folders[0] in {x if x in folders else x.parent for x in looks}, "it did look for them"
    assert len(looks) <= 3 * len(folders), f"{len(looks)} looks for {len(items)} conversations"


def test_team_finished_open_and_stuck(proj, env):
    """ORCH-189: per owner finished (in the window), open, helper time and money; stuck counts open ones."""
    a = make(proj, "Anna works", [SID])
    raw = tickets.load(proj, a["id"])
    raw["owner"], raw["due"] = "anna", "2020-01-01"  # past due: stuck
    tickets.write(proj, raw)
    b = tickets.create(proj, "Ben done", "human:t")
    raw = tickets.load(proj, b["id"])
    raw["owner"], raw["status"] = "ben", "done"
    tickets.write(proj, raw)
    tickets.create(proj, "Nobody's", "human:t")
    write(
        projects(env) / "-x" / f"{SID}.jsonl",
        dated("claude-opus-5-5", "m1", 1_000_000, 0, "2026-11-17T10:00:00Z"),
    )
    ws = usage.workspace_usage(proj, 30, env)
    assert ws["finished"] == 1 and ws["stuck"] == 1
    team = {row["owner"]: row for row in ws["team"]}
    assert team["anna"] == {"owner": "anna", "finished": 0, "open": 1, "seconds": 0, "cost": 4.0}
    assert team["ben"]["finished"] == 1 and team["ben"]["open"] == 0
    assert team[""]["open"] == 1


def _finished(proj, title, status="done"):
    t = make(proj, title, [SID])
    raw = tickets.load(proj, t["id"])
    raw["status"] = status
    tickets.write(proj, raw)
    return raw["id"]


def test_estimate_range_from_finished_tickets(proj, env, monkeypatch):
    """ORCH-297: the range before Start is the middle half of the finished tickets' helper time and cost."""
    secs = {}
    for minutes, cost in ((10, 1.0), (20, 2.0), (30, 3.0), (40, 4.0), (90, 9.0)):
        secs[_finished(proj, f"T{minutes}")] = {"use": {"x": {}}, "seconds": minutes * 60, "cost": cost}
    open_id = _finished(proj, "Still open", status="working")
    secs[open_id] = {"use": {"x": {}}, "seconds": 9999 * 60, "cost": 99.0}  # not finished: never counted
    monkeypatch.setattr(usage, "_scan", lambda root, t, environ, cache, live, bases=None, **k: secs[t["id"]])
    rng = usage.estimate_range(proj, env)
    assert rng == {"minutes": [20, 40], "cost": [2.0, 4.0], "n": 5}
    assert usage.range_words(rng) == "about 20-40 min · $2.00-$4.00"


def test_estimate_range_needs_enough_history(proj, env, monkeypatch):
    for i in range(2):
        _finished(proj, f"Few {i}")
    monkeypatch.setattr(
        usage,
        "_scan",
        lambda root, t, environ, cache, live, bases=None, **k: {
            "use": {"x": {}},
            "seconds": 1800,
            "cost": 1.0,
        },
    )
    assert usage.estimate_range(proj, env) is None
    assert usage.range_words(None) == "" and usage.range_words({"minutes": "x"}) == ""


def test_range_words_in_hours_and_without_cost():
    assert usage.range_words({"minutes": [45, 120], "cost": None, "n": 4}) == "about 45 min to 2 h"


def test_workspace_usage_with_the_index_reads_only_what_counts(proj, env, monkeypatch):
    """ORCH-522: with the ticket index only unfinished tickets and those changed in the window are read; the
    answer is the same as from every ticket."""
    import sys
    import types

    a = make(proj, "Big", [SID], model="opus")
    old = make(proj, "Finished long ago", [SID2], model="sonnet")
    raw = tickets.load(proj, old["id"])
    raw.update(status="done", updated_at="2020-01-01T00:00:00Z", done_at="2020-01-01T00:00:00Z")
    tickets.write(proj, raw)
    write(projects(env) / "-p" / f"{SID}.jsonl", line("claude-opus-5-5", "a", 100, 10))
    every = usage.workspace_usage(proj, 30, env)
    mod = types.ModuleType("orch.ticketindex")
    mod.rows = lambda root, include_hidden=False: [
        {k: t.get(k) for k in ("id", "status", "updated_at", "created_at")} for t in tickets.list_all(root)
    ]
    monkeypatch.setitem(sys.modules, "orch.ticketindex", mod)
    seen, real = [], tickets.load

    def load(root, tid, *x, **k):
        seen.append(tid)
        return real(root, tid, *x, **k)

    monkeypatch.setattr(tickets, "load", load)
    got = usage.workspace_usage(proj, 30, env)
    assert {k: v for k, v in got.items() if k != "at"} == {k: v for k, v in every.items() if k != "at"}
    assert a["id"] in seen and old["id"] not in seen
