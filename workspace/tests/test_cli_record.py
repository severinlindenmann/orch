"""`orch record tail | query | counts`: the real CLI against the contract and the fake orch."""

import ast
import json
import os
import subprocess
import sys
import zlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_fakeorch import FAKES, check, validator

from orch import cli, cli_record, hider
from orch.record import RecordWriter, record_dir

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
RUN_A, RUN_B = "r_8k2m01", "r_9z8y77"
TICKET_A, TICKET_B = "t_inv7c2", "t_other1"


def example(name="valid-step-started", **changes):
    value = json.loads((CONTRACTS / f"examples/activity/{name}.json").read_text())
    value.update(changes)
    return value


def at(n, minute=0):
    return f"2026-11-16T09:{minute:02d}:{n:02d}Z"


@pytest.fixture
def ws(proj):
    """Two runs: A (ticket A, 3 steps + a started-only one) and B (ticket B, 2 steps), interleaved in time."""
    w = RecordWriter(proj, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"}))
    w.append(
        example(
            "valid-run-state-say",
            run=RUN_A,
            at=at(1),
            id=f"{RUN_A}:1",
            data={"state": "starting", "sees": ["tool", "skill"]},
        )
    )
    for n in range(1, 4):
        w.append(
            example(run=RUN_A, id=f"toolu_a{n}", at=at(10 + 2 * n)), detail={"input": {}, "output": "ok"}
        )
    for n in range(1, 3):
        w.append(
            example(
                run=RUN_B,
                ticket=TICKET_B,
                id=f"toolu_b{n}",
                at=at(11 + 2 * n),
                outcome={"ok": n == 1, "error": None if n == 1 else "boom", "ms": 5},
            )
        )
    return proj


def cli_lines(capsys, *argv):
    code = cli.main(["record", *argv, "--json"])
    cap = capsys.readouterr()
    return code, [json.loads(x) for x in cap.out.splitlines()]


def test_tail_events_in_order_with_cursors(ws, capsys):
    code, lines = cli_lines(capsys, "tail")
    assert code == 0 and len(lines) == 6
    act = validator("activity")
    for ln in lines:
        assert ln["type"] == "event" and ln["cursor"].startswith("rc1.")
        check(act, ln["event"], "event")
    assert [(e["event"]["run"], e["event"]["seq"]) for e in lines if e["event"]["run"] == RUN_A] == [
        (RUN_A, n) for n in range(1, 5)
    ]
    assert [ln["event"]["at"] for ln in lines] == sorted(ln["event"]["at"] for ln in lines)


def test_tail_resume_and_filters(ws, capsys):
    _, lines = cli_lines(capsys, "tail")
    _, rest = cli_lines(capsys, "tail", "--since", lines[2]["cursor"])
    assert rest == lines[3:]
    _, rest = cli_lines(capsys, "tail", "--after", lines[-1]["cursor"])
    assert rest == []
    _, only = cli_lines(capsys, "tail", "--ticket", TICKET_B)
    assert {ln["event"]["run"] for ln in only} == {RUN_B}
    _, none = cli_lines(capsys, "tail", "--ticket", "t_nothere")
    assert none == []
    _, one = cli_lines(capsys, "tail", "--run", RUN_A)
    assert {ln["event"]["run"] for ln in one} == {RUN_A}


@pytest.mark.parametrize("bad", ["../x", "zz", "rc1.", "rc1.bm90anNvbg", "rc1." + "A" * 5000])
def test_tail_bad_cursor(ws, capsys, bad):
    code, (line,) = cli_lines(capsys, "tail", "--since", bad)
    assert code == 2
    check(validator("cli-answer", "error"), line, "error")
    assert line["code"] == "invalid"


def test_cursor_path_escape_is_invalid(ws, capsys):
    for run in ("../x", "r_a/../../x", "R_ABCDEF"):
        raw = (
            "rc1."
            + __import__("base64").urlsafe_b64encode(json.dumps({run: 1}).encode()).rstrip(b"=").decode()
        )
        code, (line,) = cli_lines(capsys, "tail", "--since", raw)
        assert code == 2 and line["code"] == "invalid"


def test_tail_cursor_naming_a_pruned_run_is_one_marker_not_a_reset(ws, capsys):
    gone = cli_record.TailCursor({"r_gone0001": 3}).encode()
    code, lines = cli_lines(capsys, "tail", "--since", gone)
    assert code == 0 and lines[0]["type"] == "unavailable"
    assert (lines[0]["run"], lines[0]["status"], lines[0]["reason"]) == (
        "r_gone0001",
        "unavailable",
        "missing",
    )
    assert len([ln for ln in lines if ln["type"] == "event"]) == 6
    assert "r_gone0001" not in cli_record.TailCursor.decode(lines[-1]["cursor"]).seqs
    _, again = cli_lines(capsys, "tail", "--since", lines[-1]["cursor"])
    assert again == []


def test_tail_unknown_run_is_not_found(ws, capsys):
    code, (line,) = cli_lines(capsys, "tail", "--run", "r_nothere1")
    assert code == 2 and line["code"] == "not_found"


def test_tail_follow_picks_up_new_events_and_pings(ws):
    seen = []

    def sleep(_):
        seen.append(len(seen))
        if len(seen) == 1:
            w = RecordWriter(ws, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"}))
            w.append(example(run=RUN_B, ticket=TICKET_B, id="toolu_late", at=at(50)))
        if len(seen) > 20:
            raise KeyboardInterrupt

    ticks = iter(range(0, 10000, 5))
    out = []
    try:
        for ln in cli_record.tail_lines(
            ws, follow=True, sleep=sleep, clock=lambda: next(ticks), now=lambda: "2026-11-16T10:00:00Z"
        ):
            out.append(ln)
    except KeyboardInterrupt:
        pass
    types = [ln["type"] for ln in out]
    assert types[:6] == ["event"] * 6 and out[6]["event"]["id"] == "toolu_late"
    assert "ping" in types[7:]
    ping = next(ln for ln in out if ln["type"] == "ping")
    check(validator("cli-answer", "stream_line"), ping, "ping")
    assert ping["cursor"] == out[6]["cursor"]


@pytest.mark.parametrize("sub", ["tail", "query", "counts", "settings"])
def test_without_json_it_answers_in_words_with_the_next_step(ws, capsys, sub):
    """ORCH-6599: they said only 'Use --json.'"""
    assert cli.main(["record", sub]) == 0
    out = capsys.readouterr().out
    assert "{" not in out and "Next: orch " in out.replace("change it with ", "")
    assert len(out.splitlines()) > (6 if sub in ("tail", "query") else 1)


def test_query_newest_first_and_paging(ws, capsys):
    code, (page,) = cli_lines(capsys, "query")
    assert code == 0 and page["next"] is None and len(page["items"]) == 6
    check(validator("cli-answer", "page"), page, "page")
    keys = [(e["at"], e["run"], e["seq"]) for e in page["items"]]
    assert keys == sorted(keys, reverse=True)
    seen, after = [], None
    while True:
        extra = ["--after", after] if after else []
        _, (p,) = cli_lines(capsys, "query", "--limit", "4", *extra)
        seen += [(e["run"], e["seq"]) for e in p["items"]]
        after = p["next"]
        if not after:
            break
    assert seen == [(e["run"], e["seq"]) for e in page["items"]]


def test_query_filters(ws, capsys):
    _, (p,) = cli_lines(capsys, "query", "--ticket", TICKET_B)
    assert {e["run"] for e in p["items"]} == {RUN_B}
    _, (p,) = cli_lines(capsys, "query", "--kind", "run.state")
    assert [e["kind"] for e in p["items"]] == ["run.state"]
    _, (p,) = cli_lines(capsys, "query", "--kind", "run.state", "--kind", "step", "--run", RUN_A)
    assert len(p["items"]) == 4
    _, (p,) = cli_lines(capsys, "query", "--from", at(14), "--to", at(16))
    assert [e["at"] for e in p["items"]] == sorted((e["at"] for e in p["items"]), reverse=True)
    assert all(at(14) <= e["at"] <= at(16) for e in p["items"]) and p["items"]
    _, (p,) = cli_lines(capsys, "query", "--ticket", "t_nothere")
    assert p == {"items": [], "next": None, "unavailable": []}


@pytest.mark.parametrize(
    "bad",
    [
        ["--limit", "0"],
        ["--limit", "501"],
        ["--limit", "x"],
        ["--after", "zz"],
        ["--kind", "nope"],
        ["--from", "yesterday"],
        ["--run", "../x"],
        ["--detail", "a b", "--run", RUN_A],
        ["--detail", "toolu_a1"],
    ],
)
def test_query_bad_arguments(ws, capsys, bad):
    code, (line,) = cli_lines(capsys, "query", *bad)
    assert code == 2
    check(validator("cli-answer", "error"), line, "error")
    assert line["code"] == "invalid"


def test_query_unknown_run_and_gone_page(ws, capsys):
    code, (line,) = cli_lines(capsys, "query", "--run", "r_nothere1")
    assert code == 2 and line["code"] == "not_found"
    code, (line,) = cli_lines(capsys, "query", "--after", cli_record.encode_cursor({RUN_A: 999}))
    assert code == 2 and line["code"] == "gone"


def test_query_detail(ws, capsys):
    code, (d,) = cli_lines(capsys, "query", "--detail", "toolu_a1", "--run", RUN_A)
    assert code == 0 and d["output"] == "ok"
    code, (line,) = cli_lines(capsys, "query", "--detail", "toolu_b1", "--run", RUN_B)
    assert code == 2 and line["code"] == "not_found"


def test_unsafe_record_is_refused(ws, capsys, tmp_path):
    real = tmp_path / "elsewhere"
    real.mkdir()
    (record_dir(ws) / "runs").rename(real / "runs")
    (record_dir(ws) / "runs").symlink_to(real / "runs")
    code, (line,) = cli_lines(capsys, "query")
    assert code == 2 and line["code"] == "tampered"


def test_counts_valid_and_denominators(ws, capsys):
    code, (ans,) = cli_lines(capsys, "counts", "--from", "2026-11-16", "--to", "2026-11-16")
    assert code == 0
    check(validator("counts", "answer"), ans, "counts")
    assert (
        ans["runs"] == 2
        and ans["tickets"] == 2
        and ans["since"]
        and ans["coverage"] == {"full": 1, "partial": 1}
    )
    read = next(i for i in ans["items"] if i["name"] == "Read")
    # run A can report skills and tools; run B wrote no capability list, so it only counts for what it used
    # the fixture's lines are hook lines (the agent's word): the one that says ok is "unknown", never "ok"
    assert read["uses"] == 5 and read["ok"] == 0 and read["failed"] == 1 and read["unknown"] == 4
    assert read["runs"] == {"used": 2, "of": 2, "unseen": 0}


def test_counts_writes_the_waiting_lines_of_an_ended_run(ws, capsys):
    """ORCH-3657: run B ended with a line still waiting in pending/<run>/ (its lock was busy). The next
    counts read writes it, so the answer is complete and the line is counted."""
    w = RecordWriter(ws, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"}))
    w._spool(example(run=RUN_B, ticket=TICKET_B, id="toolu_b9", at=at(30)), None, False)
    assert list((record_dir(ws) / "pending" / RUN_B).iterdir())
    code, (ans,) = cli_lines(capsys, "counts", "--from", "2026-11-16", "--to", "2026-11-16")
    assert code == 0 and ans["complete"] is True and ans["unavailable"] == []
    assert not list((record_dir(ws) / "pending" / RUN_B).iterdir())
    read = next(i for i in ans["items"] if i["name"] == "Read")
    assert read["uses"] == 6  # the 5 of the fixture and the one that waited


def test_counts_window_nothing_and_errors(ws, capsys, monkeypatch):
    # the fixture's runs are on 2026-11-16: pin "today" far from them so the default window never reaches them
    monkeypatch.setattr(cli_record, "_today", lambda: datetime(2026, 6, 30, tzinfo=UTC))
    code, (ans,) = cli_lines(capsys, "counts", "--from", "2025-01-01", "--to", "2025-01-31")
    assert code == 0 and ans["runs"] == 0 and ans["items"] == []
    check(validator("counts", "answer"), ans, "counts")
    _, (ans,) = cli_lines(capsys, "counts")
    _, (d30,) = cli_lines(capsys, "counts", "--days", "30")
    assert ans["runs"] == d30["runs"]  # the default window is the last 30 days (the fixture date is real now)
    for bad in (
        ["--from", "2026-11-01"],
        ["--days", "0"],
        ["--days", "5", "--from", "2026-01-01", "--to", "2026-01-02"],
        ["--from", "2026-13-01", "--to", "2026-13-02"],
        ["--kind", "x"],
    ):
        code, (line,) = cli_lines(capsys, "counts", *bad)
        assert code == 2 and line["code"] == "invalid"


def test_counts_empty_workspace(proj, capsys):
    code, (ans,) = cli_lines(capsys, "counts")
    assert code == 0 and ans["runs"] == 0 and ans["since"] is None
    check(validator("counts", "answer"), ans, "counts")


def test_counts_started_counts_runs_orch_started(proj, capsys, monkeypatch):
    """ORCH-966: runs orch started count even when the helper wrote no record lines."""
    from orch import runs_live

    day = cli_record._today().strftime("%Y-%m-%d")
    recs = [{"started_at": day + "T10:00:00Z"}, {"started_at": "2001-01-01T00:00:00Z"}]
    monkeypatch.setattr(runs_live, "records", lambda root: recs)
    code, (ans,) = cli_lines(capsys, "counts")
    assert code == 0 and ans["runs"] == 0 and ans["started"] == 1
    check(validator("counts", "answer"), ans, "counts")


def test_counts_denominator_vectors():
    vec = json.loads((CONTRACTS / "vectors/counts-v1.json").read_text())
    for case in vec["denominators"]:
        runs = [
            cli_record.run_model(
                r["run"],
                [
                    {
                        "kind": "step",
                        "id": f"{r['run']}:{n}",
                        "at": "2026-11-16T09:00:00Z",
                        "ticket": r["ticket"],
                        "used": {
                            "kind": e["kind"],
                            "name": e["name"],
                            "source": e["source"],
                            "action": None,
                            "version": None,
                        },
                        "outcome": {"ok": e["ok"], "error": None, "ms": 1},
                        **({"kind": "key.use", "data": {"refused": True}} if e.get("refused") else {}),
                    }
                    for n, e in enumerate(r["events"], 1)
                ]
                or [
                    {
                        "kind": "run.state",
                        "id": "x",
                        "at": "2026-11-16T09:00:00Z",
                        "ticket": r["ticket"],
                        "data": {"state": "starting"},
                    }
                ],
            )
            for r in case["runs"]
        ]
        for r, src in zip(runs, case["runs"], strict=True):
            r["sees"] = src["sees"]
        got = cli_record.count_items(runs, case.get("inventory", []))
        keys = ("kind", "name", "source", "runs", "uses", "ok", "failed", "refused", "unknown", "seen")
        assert [{k: i[k] for k in keys} for i in got] == case["items"], case["name"]


# --- the real CLI against the fake orch the add-ons test with ---
def fake_lines(*args, scenario="default"):
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCH_")} | {
        "ORCH_FAKE_SCENARIO": scenario
    }
    p = subprocess.run(
        [sys.executable, str(FAKES / "orch_fake.py"), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    return p.returncode, [json.loads(x) for x in p.stdout.splitlines()]


def shape(value):
    if isinstance(value, dict):
        return {k: shape(v) for k, v in value.items() if k not in ("event", "items", "inventory")}
    return type(value).__name__ if not isinstance(value, list) else "list"


def test_same_shapes_as_the_fake(ws, capsys):
    _, real = cli_lines(capsys, "tail")
    _, fake = fake_lines("record", "tail", "--json")
    assert {json.dumps(shape(r), sort_keys=True) for r in real} == {
        json.dumps(shape(f), sort_keys=True) for f in fake
    }
    _, (real_page,) = cli_lines(capsys, "query")
    _, (fake_page,) = fake_lines("record", "query", "--json")
    assert shape(real_page) == shape(fake_page) and set(real_page) == set(fake_page)
    _, (real_counts,) = cli_lines(capsys, "counts", "--from", "2026-11-16", "--to", "2026-11-16")
    _, (fake_counts,) = fake_lines("record", "counts", "--json")
    assert set(real_counts) == set(fake_counts)
    assert "per_run" not in real_counts and "protected" not in json.dumps(real_counts)  # no fence, no marker
    assert set(real_counts["items"][0]) == set(fake_counts["items"][0]) - {"tickets"}
    for kind in ("invalid", "not_found"):
        args = ["--limit", "0"] if kind == "invalid" else ["--run", "r_nothere1"]
        _, (real_err,) = cli_lines(capsys, "query", *args)
        assert set(real_err) == {"error", "code"}
    _, (fake_err,) = fake_lines("record", "query", "--json", "--limit", "0")
    assert set(fake_err) == {"error", "code"}


# --- integrity: an unreadable run is told, never an empty answer (W2B-RECORD-IO-DESIGN 7, test 16) ---
def run_file(ws, run=RUN_B):
    return record_dir(ws) / "runs" / f"{run}.jsonl"


def hardlink(ws, run=RUN_B):
    path = run_file(ws, run)
    outside = ws.parent / f"outside-{ws.name}-{run}"
    outside.write_bytes(path.read_bytes())
    path.unlink()
    os.link(outside, path)
    return outside


def test_tail_single_run_tampered_is_an_error(ws, capsys):
    hardlink(ws)
    code, (err,) = cli_lines(capsys, "tail", "--run", RUN_B)
    assert code == 2 and err["code"] == "tampered"
    check(validator("cli-answer", "error"), err, "error")


def test_tampered_alert_reaches_stderr(ws, capsys):
    hardlink(ws)
    cli.main(["record", "query", "--json"])
    out = capsys.readouterr()
    alerts = [ln for ln in out.err.splitlines() if ln.startswith("{")]
    assert alerts and json.loads(alerts[0])["schema"] == "orch.record-alert/1"


def test_tail_multi_run_marker_then_other_events(ws, capsys):
    hardlink(ws)
    code, lines = cli_lines(capsys, "tail")
    assert code == 0
    markers = [ln for ln in lines if ln["type"] == "unavailable"]
    assert len(markers) == 1 and markers[0]["run"] == RUN_B
    assert markers[0]["status"] == "tampered" and markers[0]["reason"] == "hardlink" and markers[0]["message"]
    check(validator("cli-answer", "stream_line"), markers[0], "marker")
    events = [ln for ln in lines if ln["type"] == "event"]
    assert len(events) == 4 and {ln["event"]["run"] for ln in events} == {RUN_A}


def test_tail_marker_once_per_stream_while_following(ws):
    hardlink(ws)
    cycles = []

    def sleep(_):
        cycles.append(1)
        if len(cycles) > 3:
            raise KeyboardInterrupt

    ticks = iter(range(0, 10000))
    out = []
    try:
        for ln in cli_record.tail_lines(ws, follow=True, sleep=sleep, clock=lambda: next(ticks)):
            out.append(ln)
    except KeyboardInterrupt:
        pass
    assert [ln["type"] for ln in out].count("unavailable") == 1


def test_skipped_lines_are_marked_not_hidden(ws, capsys):
    with run_file(ws).open("a") as f:
        f.write("this is not an event\n")
    _, lines = cli_lines(capsys, "tail")
    (marker,) = [ln for ln in lines if ln["type"] == "unavailable"]
    assert (marker["status"], marker["reason"], marker["run"]) == ("ok", "content", RUN_B)
    assert marker["changed"] == 1 and "changed outside orch" in marker["message"]
    check(validator("cli-answer", "stream_line"), marker, "marker")
    assert len([ln for ln in lines if ln["type"] == "event"]) == 6


def test_pending_writes_are_marked(ws, capsys):
    pending = record_dir(ws) / "pending" / RUN_A
    pending.mkdir(parents=True)
    (pending / ("0" * 20 + "_" + "a" * 32 + ".json")).write_text("{}")
    _, lines = cli_lines(capsys, "tail")
    (marker,) = [ln for ln in lines if ln["type"] == "unavailable"]
    assert (marker["status"], marker["reason"], marker["run"]) == ("ok", "pending", RUN_A)
    check(validator("cli-answer", "stream_line"), marker, "marker")


def test_query_lists_unavailable_and_run_filter_errors(ws, capsys):
    hardlink(ws)
    code, (page,) = cli_lines(capsys, "query")
    assert code == 0 and len(page["items"]) == 4
    assert [(u["run"], u["status"], u["reason"]) for u in page["unavailable"]] == [
        (RUN_B, "tampered", "hardlink")
    ]
    check(validator("cli-answer", "page"), page, "page")
    code, (err,) = cli_lines(capsys, "query", "--run", RUN_B)
    assert code == 2 and err["code"] == "tampered"
    check(validator("cli-answer", "error"), err, "error")


@pytest.mark.skipif(os.name == "nt", reason="a file mode can not make a file unreadable on Windows")
def test_query_run_io_error_is_not_available(ws, capsys):
    path = run_file(ws)
    path.chmod(0)
    try:
        code, (err,) = cli_lines(capsys, "query", "--run", RUN_B)
    finally:
        path.chmod(0o600)
    assert code == 2 and err["code"] == "not_available"


def test_counts_incomplete_when_a_run_is_unreadable(ws, capsys):
    args = ("counts", "--from", "2026-11-16", "--to", "2026-11-16")
    _, (ok,) = cli_lines(capsys, *args)
    assert ok["unavailable"] == [] and ok["complete"] is True
    hardlink(ws)
    _, (ans,) = cli_lines(capsys, *args)
    check(validator("counts", "answer"), ans, "counts")
    assert ans["complete"] is False and ans["runs"] == 1
    assert [(u["run"], u["status"]) for u in ans["unavailable"]] == [(RUN_B, "tampered")]


def test_counts_meta_unavailable_falls_back_and_is_listed(ws, capsys):
    meta = record_dir(ws) / "meta.json"
    outside = ws.parent / f"outside-meta-{ws.name}"
    outside.write_bytes(meta.read_bytes())
    meta.unlink()
    meta.symlink_to(outside)
    _, (ans,) = cli_lines(capsys, "counts", "--from", "2026-11-16", "--to", "2026-11-16")
    assert ans["since"] == "2026-11-16T09:00:01Z" and ans["complete"] is False
    assert [u["run"] for u in ans["unavailable"]] == [None]
    check(validator("counts", "answer"), ans, "counts")


def test_detail_tampered_and_lost_codes(ws, capsys):
    for detail in (record_dir(ws) / "detail" / RUN_A).iterdir():
        outside = ws.parent / f"outside-{detail.name}"
        outside.write_bytes(detail.read_bytes())
        detail.unlink()
        os.link(outside, detail)
    code, (err,) = cli_lines(capsys, "query", "--detail", "toolu_a1", "--run", RUN_A)
    assert code == 2 and err["code"] == "tampered"
    code, (err,) = cli_lines(capsys, "query", "--detail", "toolu_b1", "--run", RUN_B)
    assert code == 2 and err["code"] == "not_found"  # the line has no detail file
    code, (err,) = cli_lines(capsys, "query", "--detail", "toolu_a1", "--run", RUN_B)
    assert code == 2 and err["code"] == "not_found"


def test_cli_record_has_no_direct_file_access():
    tree = ast.parse(Path(cli_record.__file__).read_text())
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not names & {"read_text", "read_bytes", "open", "read_events", "run_readable", "glob", "iterdir"}
    assert "open" not in {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}


# --- review fixes: small cursors, alerts once, markers follow state, detail identity ---
def make_runs(root, count):
    """`count` finished runs (a step, then run.state done), one second apart."""
    writer = RecordWriter(root, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"}))
    for n in range(count):
        run = f"r_many{n:04d}"
        when = f"2026-11-16T10:{n // 60:02d}:{n % 60:02d}Z"
        writer.append(example(run=run, ticket=TICKET_A, id=f"toolu_m{n}", at=when))
        writer.append(
            example(
                "valid-run-state-say",
                run=run,
                ticket=TICKET_A,
                id=f"{run}:done",
                at=when,
                data={"state": "done"},
            )
        )
    return writer


def test_tail_cursor_stays_small_with_300_runs_compressed(proj, capsys):
    writer = make_runs(proj, 300)
    code, lines = cli_lines(capsys, "tail")
    assert code == 0 and len(lines) == 600
    assert max(len(ln["cursor"]) for ln in lines) < 4096
    last = lines[-1]["cursor"]
    _, rest = cli_lines(capsys, "tail", "--since", last)
    assert rest == []
    _, rest = cli_lines(capsys, "tail", "--since", lines[149]["cursor"])
    assert [ln["event"]["id"] for ln in rest] == [ln["event"]["id"] for ln in lines[150:]]
    writer.append(example(run="r_many0007", ticket=TICKET_A, id="toolu_new", at="2026-11-16T11:00:00Z"))
    _, rest = cli_lines(capsys, "tail", "--since", last)
    assert [ln["event"]["id"] for ln in rest] == ["toolu_new"]
    assert len(cli_record.TailCursor.decode(last).seqs) == 300


def test_tail_cursor_with_unknown_shape_is_invalid(ws, capsys):
    code, (line,) = cli_lines(capsys, "tail", "--since", cli_record.encode_cursor({RUN_A: 1}))
    assert code == 2 and line["code"] == "invalid"


def follow(root, polls, between=None, **kw):
    count = []

    def sleep(_):
        count.append(1)
        if between:
            between(len(count))
        if len(count) >= polls:
            raise KeyboardInterrupt

    ticks = iter(range(0, 100000))
    out = []
    try:
        for ln in cli_record.tail_lines(root, follow=True, sleep=sleep, clock=lambda: next(ticks), **kw):
            out.append(ln)
    except KeyboardInterrupt:
        pass
    return out


def test_follow_prints_the_alert_once(ws, capsys):
    hardlink(ws)
    out = follow(ws, 6)
    err = capsys.readouterr().err
    assert [ln["type"] for ln in out].count("unavailable") == 1
    assert len([x for x in err.splitlines() if x.startswith("{")]) == 1


def test_marker_state_follows_the_run(ws):
    outside = hardlink(ws)
    path = run_file(ws)
    saved = outside.read_bytes()

    def between(n):
        path.unlink()
        if n == 1:
            path.write_bytes(saved)  # readable again
        else:
            os.link(outside, path)  # tampered again

    out = follow(ws, 3, between)
    marks = [(ln["status"], ln["reason"]) for ln in out if ln["type"] == "unavailable"]
    assert marks == [("tampered", "hardlink"), ("ok", "recovered"), ("tampered", "hardlink")]
    for ln in out:
        if ln["type"] == "unavailable":
            check(validator("cli-answer", "stream_line"), ln, "marker")


def prune(ws, run):
    """What retention does: the run file goes."""
    run_file(ws, run).unlink(missing_ok=True)


def test_follow_drops_cursor_entries_of_pruned_runs(ws):
    since = cli_record.TailCursor({RUN_A: 4, RUN_B: 2}).encode()

    def between(n):
        if n == 1:
            prune(ws, RUN_B)

    out = follow(ws, 25, between, since=since)
    ping = [ln for ln in out if ln["type"] == "ping"][-1]
    assert cli_record.TailCursor.decode(ping["cursor"]).seqs == {RUN_A: 4}
    assert [(m["run"], m["status"], m["reason"]) for m in out if m["type"] == "unavailable"] == [
        (RUN_B, "unavailable", "missing")
    ]


def test_detail_file_of_another_event_is_tampered(ws, capsys, monkeypatch):
    real = cli_record.record.read_detail

    def other(root, run, file_id, **kw):
        result = real(root, run, file_id, **kw)
        return type(result)("ok", dict(result.value, id="toolu_other"))

    monkeypatch.setattr(cli_record.record, "read_detail", other)
    code, (err,) = cli_lines(capsys, "query", "--detail", "toolu_a1", "--run", RUN_A)
    assert code == 2 and err["code"] == "tampered"


def test_late_event_of_a_live_run_is_still_delivered(ws, capsys):
    # run B is live (no end): its next line carries an older time than the watermark, which has moved on
    def late(n):
        if n == 1:
            RecordWriter(ws, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"})).append(
                example(run=RUN_B, ticket=TICKET_B, id="toolu_late", at=at(5))
            )

    out = follow(ws, 3, late)
    ids = [ln["event"]["id"] for ln in out if ln["type"] == "event"]
    assert ids.count("toolu_late") == 1
    _, lines = cli_lines(capsys, "tail")
    assert "toolu_late" in [ln["event"]["id"] for ln in lines]
    assert cli_lines(capsys, "tail", "--since", lines[-1]["cursor"])[1] == []


def test_unseen_live_run_with_old_events_is_delivered_not_skipped(ws):
    since = cli_record.TailCursor({RUN_A: 4}).encode()  # B was never sent, and is older
    out = follow(ws, 1, since=since)
    assert {ln["event"]["run"] for ln in out if ln["type"] == "event"} == {RUN_B}


def test_vanished_tampered_run_is_missing_not_recovered(ws):
    hardlink(ws)

    def between(n):
        prune(ws, RUN_B)

    out = follow(ws, 3, between)
    marks = [(m["status"], m["reason"]) for m in out if m["type"] == "unavailable"]
    assert marks == [("tampered", "hardlink"), ("unavailable", "missing")]
    check(
        validator("cli-answer", "stream_line"), [m for m in out if m["type"] == "unavailable"][-1], "marker"
    )


# --- Opus delta findings, one named test each ---
def raw_line(ws, run, n):
    return run_file(ws, run).read_text().splitlines()[n]


def test_high1_old_runs_never_cause_a_resend_loop(ws):
    old = "2026-11-01T09:00:00Z"  # more than a week before the others
    w = RecordWriter(ws, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"}))
    w.append(example(run="r_old00001", ticket=TICKET_A, id="toolu_old", at=old))
    out = follow(ws, 6)
    ids = [ln["event"]["id"] for ln in out if ln["type"] == "event"]
    assert len(ids) == len(set(ids)) == 7


def test_high2_late_line_in_an_ended_run_is_delivered(ws, capsys):
    w = RecordWriter(ws, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"}))
    w.append(
        example(
            "valid-run-state-say", run=RUN_B, ticket=TICKET_B, id="b:done", at=at(40), data={"state": "done"}
        )
    )
    _, lines = cli_lines(capsys, "tail")
    last = lines[-1]["cursor"]
    w.append(example(run=RUN_B, ticket=TICKET_B, id="toolu_drained", at=at(2)))  # old time, written late
    _, rest = cli_lines(capsys, "tail", "--since", last)
    assert [ln["event"]["id"] for ln in rest] == ["toolu_drained"]

    # and while following
    def late(n):
        if n == 1:
            w.append(example(run=RUN_B, ticket=TICKET_B, id="toolu_drained2", at=at(3)))

    out = follow(ws, 3, late, since=rest[-1]["cursor"])
    assert [ln["event"]["id"] for ln in out if ln["type"] == "event"] == ["toolu_drained2"]


def test_high3_a_rewritten_run_is_marked_and_resent(ws, capsys):
    _, lines = cli_lines(capsys, "tail")
    last = lines[-1]["cursor"]
    path = run_file(ws, RUN_B)
    path.write_text(raw_line(ws, RUN_B, 0) + "\n")  # shorter than the cursor
    _, rest = cli_lines(capsys, "tail", "--since", last)
    marks = [ln for ln in rest if ln["type"] == "unavailable"]
    # a shortened run file is a truncation: the steps are resent
    assert sorted((m["run"], m["status"], m["reason"]) for m in marks) == [(RUN_B, "ok", "rewound")]
    check(validator("cli-answer", "stream_line"), marks[0], "marker")
    assert [ln["event"]["seq"] for ln in rest if ln["type"] == "event"] == [1]


def test_med_vanish_and_return_is_missing_then_recovered(ws):
    path = run_file(ws, RUN_B)
    away = path.with_suffix(".away")

    def between(n):
        if n == 1:
            path.rename(away)
        elif n == 2:
            away.rename(path)

    out = follow(ws, 4, between)
    marks = [(m["status"], m["reason"]) for m in out if m["type"] == "unavailable"]
    assert marks == [("unavailable", "missing"), ("ok", "recovered")]


def test_med_too_large_trims_finished_runs_loudly(proj, capsys, monkeypatch):
    make_runs(proj, 40)
    monkeypatch.setattr(cli_record, "_MAX_CURSOR", 120)
    code, lines = cli_lines(capsys, "tail")
    assert code == 0 and len([ln for ln in lines if ln["type"] == "event"]) == 80
    trimmed = [ln for ln in lines if ln["type"] == "unavailable" and ln["reason"] == "trimmed"]
    assert trimmed and all(ln["status"] == "ok" for ln in trimmed)
    check(validator("cli-answer", "stream_line"), trimmed[0], "marker")
    assert max(len(ln["cursor"]) for ln in lines) <= 120
    out = follow(proj, 3)  # a followed stream does not send trimmed runs again
    ids = [ln["event"]["id"] for ln in out if ln["type"] == "event"]
    assert len(ids) == len(set(ids)) == 80


def test_high_600_unfinished_runs_are_trimmed_not_fatal(proj, capsys):
    import random

    rng = random.Random(7)
    w = RecordWriter(proj, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"}))
    for n in range(600):  # crashed runs: no terminal run.state
        run = "r_" + "".join(rng.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(12))
        w.append(
            example(
                run=run, ticket=TICKET_A, id=f"toolu_c{n}", at=f"2026-11-16T10:{n // 60:02d}:{n % 60:02d}Z"
            )
        )
    code, lines = cli_lines(capsys, "tail")
    assert code == 0 and len([ln for ln in lines if ln["type"] == "event"]) == 600
    assert any(ln["type"] == "unavailable" and ln["reason"] == "trimmed" for ln in lines)
    assert max(len(ln["cursor"]) for ln in lines) <= 4096


def test_nothing_to_trim_is_too_large(proj, capsys, monkeypatch):
    w = RecordWriter(proj, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"}))
    w.append(example(run="r_onlyone1", ticket=TICKET_A, id="toolu_1", at=at(1)))
    monkeypatch.setattr(cli_record, "_MAX_CURSOR", 20)
    code, (line,) = cli_lines(capsys, "tail")  # nothing was sent yet: a plain error
    assert code == 2 and line["code"] == "too_large"


def test_med_a_trimmed_run_rewritten_shorter_is_rewound(ws, monkeypatch):
    cursor = cli_record.TailCursor({RUN_A: 4})
    cursor.trimmed[RUN_B] = 2  # as if B had been trimmed from this stream

    def decode(text):
        return cursor

    monkeypatch.setattr(cli_record.TailCursor, "decode", staticmethod(decode))
    path = run_file(ws, RUN_B)
    path.write_text(raw_line(ws, RUN_B, 0) + "\n")
    out = follow(ws, 1, since="rc1.x")
    marks = sorted((m["run"], m["reason"]) for m in out if m["type"] == "unavailable")
    assert marks == [(RUN_B, "rewound")]
    assert [ln["event"]["seq"] for ln in out if ln["type"] == "event"] == [1]


def test_zlib_bomb_cursor_is_invalid(ws, capsys):
    import base64

    bomb = (
        "rc1."
        + base64.urlsafe_b64encode(zlib.compress(b"[" + b"0," * 5_000_000 + b"0]")).rstrip(b"=").decode()
    )
    code, (line,) = cli_lines(capsys, "tail", "--since", bomb)
    assert code == 2 and line["code"] == "invalid"


def test_deeply_nested_cursors_are_invalid(ws, capsys):
    import base64

    nested = "[" * 100000
    for body in (
        zlib.compress(nested.encode()),  # tail path (compressed)
        nested.encode(),  # query path
    ):
        cursor = "rc1." + base64.urlsafe_b64encode(body).rstrip(b"=").decode()
        for args in (("tail", "--since", cursor), ("query", "--after", cursor)):
            code, (line,) = cli_lines(capsys, *args)
            assert code == 2 and line["code"] == "invalid"


def _plant(ws, run, **changes):
    """Append a schema-valid line the agent could write itself (not through the writer)."""
    path = record_dir(ws) / "runs" / f"{run}.jsonl"
    line = json.dumps(example(run=run, id="toolu_planted", at=at(50), **changes))
    with open(path, "a") as f:
        f.write(line + "\n")


def test_duplicate_seq_does_not_break_query_paging(ws, capsys):
    for _ in range(2):
        _plant(ws, RUN_A, seq=2)  # repeats of an earlier line number
    seen, after = [], []
    for _ in range(20):
        code, (page,) = cli_lines(capsys, "query", "--run", RUN_A, "--limit", "2", *after)
        assert code == 0
        seen += [(e["run"], e["seq"]) for e in page["items"]]
        if not page["next"]:
            break
        after = ["--after", page["next"]]
    assert sorted(seen) == [(RUN_A, n) for n in range(1, 5)]


# --- the long-running reader's record query (ORCH-634) ---


def test_in_process_query_is_the_command_answer_and_parses_only_changed_runs(ws, capsys, monkeypatch):
    """orch.reads answers `record query --ticket` in the caller's process (the Factory watcher asked it about
    200 times a minute, each a new Python reading every run file): the same JSON as the command, and a second
    ask does not parse a run file that did not change; a new line in a run is seen at once."""
    from orch import reads, record

    record._RUN_SEEN.clear()
    argv = ["record", "query", "--ticket", TICKET_B, "--limit", "500", "--json"]
    code, lines = cli_lines(capsys, "query", "--ticket", TICKET_B, "--limit", "500")
    assert code == 0
    assert reads.answer(ws, argv) == lines[0]
    parsed = []
    real = record._verified
    monkeypatch.setattr(record, "_verified", lambda w, r, raw: parsed.append(r) or real(w, r, raw))
    assert reads.answer(ws, argv) == lines[0] and parsed == []  # nothing changed: nothing parsed again
    RecordWriter(ws, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"})).append(
        example(run=RUN_B, ticket=TICKET_B, id="toolu_b9", at=at(40))
    )
    parsed.clear()  # the writer checks the run it appends to; only the reader counts here
    got = reads.answer(ws, argv)
    assert parsed == [RUN_B]  # only the run that changed
    assert len(got["items"]) == len(lines[0]["items"]) + 1
    code, again = cli_lines(capsys, "query", "--ticket", TICKET_B, "--limit", "500")
    assert got == again[0]


def test_in_process_query_pages_and_refusals_match_the_command(ws, capsys):
    from orch import reads
    from orch.errors import Refused

    code, first = cli_lines(capsys, "query", "--ticket", TICKET_A, "--limit", "2")
    nxt = first[0]["next"]
    assert (
        nxt
        and reads.answer(ws, ["record", "query", "--ticket", TICKET_A, "--limit", "2", "--json"]) == first[0]
    )
    code, second = cli_lines(capsys, "query", "--ticket", TICKET_A, "--limit", "2", "--after", nxt)
    argv = ["record", "query", "--ticket", TICKET_A, "--limit", "2", "--after", nxt, "--json"]
    assert reads.answer(ws, argv) == second[0]
    with pytest.raises(Refused):
        reads.answer(ws, ["record", "query", "--ticket", TICKET_A, "--limit", "900", "--json"])
    for other in (
        ["record", "query", "--json"],
        ["record", "query", "--ticket", TICKET_A, "--detail", "x", "--json"],
    ):
        with pytest.raises(reads.NotHere):
            reads.answer(ws, other)


def test_a_changed_run_file_is_read_again_never_from_memory(ws):
    """A run file edited outside orch is never answered from memory: its identity changed, it is parsed
    again."""
    from orch import record

    record._RUN_SEEN.clear()
    before = record.read_run_for(ws, RUN_B, TICKET_B)
    assert before.status == "ok" and before.value and not before.changed
    path = record_dir(ws) / "runs" / f"{RUN_B}.jsonl"
    path.write_bytes(path.read_bytes() + b'{"planted": true}\n')
    after = record.read_run_for(ws, RUN_B, TICKET_B)
    assert after.changed == 1 and after.reason == "content"
    assert record.read_run_for(ws, RUN_B, "t_nobody1").value == []


@pytest.mark.skipif(sys.platform == "win32", reason="no answer without opening on Windows (record._quick)")
def test_the_quick_answer_still_sees_new_pending_writes(ws, monkeypatch):
    """A run answered from memory (nothing opened) still counts a pending write that arrived since: adding one
    changes the pending folder, so the run is looked at again."""
    from orch import record

    record._RUN_SEEN.clear()
    assert record.read_run_for(ws, RUN_B, TICKET_B).pending == 0
    opened = []
    real = record._open
    monkeypatch.setattr(record, "_open", lambda *a, **k: opened.append(a[1]) or real(*a, **k))
    assert record.read_run_for(ws, RUN_B, TICKET_B).pending == 0 and opened == []  # the quick answer
    spool = record_dir(ws) / "pending" / RUN_B
    spool.mkdir(parents=True, exist_ok=True)
    (spool / f"{'1' * 20}_{'a' * 32}.json").write_text("{}")
    got = record.read_run_for(ws, RUN_B, TICKET_B)
    assert got.pending == 1 and got.reason == "pending" and opened


def test_an_answer_shares_nothing_with_the_memory(ws):
    from orch import record

    record._RUN_SEEN.clear()
    first = record.read_run_for(ws, RUN_B, TICKET_B).value
    first[0]["outcome"]["ok"] = "changed"
    assert record.read_run_for(ws, RUN_B, TICKET_B).value[0]["outcome"]["ok"] != "changed"


@pytest.mark.skipif(sys.platform == "win32", reason="a folder link needs POSIX symlinks here")
def test_a_folder_swapped_for_a_link_is_never_answered_from_memory(ws, monkeypatch):
    """The quick answer checks the folders on the way too: `runs` moved aside and replaced by a link to it
    keeps the run file's identity, but the checked open refuses it as before (no answer from memory)."""
    from orch import record

    record._RUN_SEEN.clear()
    assert record.read_run_for(ws, RUN_B, TICKET_B).status == "ok"
    runs = record_dir(ws) / "runs"
    aside = record_dir(ws) / "runs-aside"
    runs.rename(aside)
    runs.symlink_to(aside, target_is_directory=True)
    assert record._quick_dirs(ws) is None
    assert record.read_run_for(ws, RUN_B, TICKET_B).status != "ok"


def _step(run, n, used_kind, name, harness="tool-a"):
    return {
        "kind": "step",
        "id": f"{run}:{n}",
        "at": "2026-11-16T09:00:00Z",
        "ticket": "t_aaaaaa",
        "harness": harness,
        "used": {"kind": used_kind, "name": name, "source": "builtin", "action": None, "version": None},
        "outcome": {"ok": True, "error": None, "ms": 1},
    }


def test_run_without_sees_line_counts_what_its_tool_reports():
    """ORCH-3487: no run writes `run.state starting` with `sees`; a run whose tool's collector reports skills,
    and that used only Bash, still could have seen a skill: in the skill's denominator, never 'Can't tell'."""
    reports = {"tool-a": ("skill", "tool", "mcp", "helper")}
    sees_of = lambda harness: reports.get(harness, ())  # noqa: E731
    a = cli_record.run_model("r_aaaaaaaa", [_step("r_aaaaaaaa", 1, "tool", "Bash")], sees_of=sees_of)
    assert a["sees"] == ["helper", "key", "mcp", "skill", "tool"]
    other = cli_record.run_model(
        "r_bbbbbbbb", [_step("r_bbbbbbbb", 1, "tool", "Bash", harness="other")], sees_of=sees_of
    )
    assert other["sees"] == ["key", "tool"]  # no collector: what it used, and the keys orch itself records
    items = {
        i["name"]: i
        for i in cli_record.count_items(
            [a, other], [{"kind": "skill", "name": "notes", "source": "workspace", "action": None}]
        )
    }
    assert (
        items["notes"]["runs"] == {"used": 0, "of": 1, "unseen": 1} and items["notes"]["seen"] == "not_seen"
    )


def test_tool_sees_asks_the_tools_collector(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from orch import adapters

    asked = []

    def collector(name, root):
        asked.append(name)
        return SimpleNamespace(SEES=("skill", "tool", "nonsense")) if name == "tool-a" else None

    monkeypatch.setattr(adapters, "collector", collector)
    cache: dict = {}
    assert cli_record.tool_sees(tmp_path, "tool-a", cache) == ("skill", "tool")
    assert cli_record.tool_sees(tmp_path, "tool-a", cache) == ("skill", "tool") and asked == ["tool-a"]
    assert cli_record.tool_sees(tmp_path, "tool-b", cache) == ()
    assert cli_record.tool_sees(None, "tool-a") == ()


def test_per_day_lists_every_day_of_the_window():
    runs = [{"day": "2026-11-02"}, {"day": "2026-11-02"}, {"day": "2026-11-04"}]
    assert cli_record._per_day(runs, "2026-11-01", "2026-11-04") == [
        {"day": "2026-11-01", "runs": 0},
        {"day": "2026-11-02", "runs": 2},
        {"day": "2026-11-03", "runs": 0},
        {"day": "2026-11-04", "runs": 1},
    ]


def test_skill_use_counts_for_the_skill_the_inventory_shows():
    """The agent tool names a linked workspace skill as its own: the use goes to the shown one."""
    run = {
        "uses": [
            {"kind": "skill", "name": "notes", "source": "harness"},
            {"kind": "skill", "name": "x", "source": "harness"},
        ]
    }
    inv = {
        "skills": [
            {"name": "notes", "source": "workspace", "shadowed": False},
            {"name": "notes", "source": "harness", "shadowed": True},
        ]
    }
    cli_record._skill_sources([run], inv)
    assert [u["source"] for u in run["uses"]] == ["workspace", "harness"]


def test_counts_answer_has_days(proj, capsys):
    code, (ans,) = cli_lines(capsys, "counts")
    assert code == 0 and len(ans["days"]) == 30 and all(d["runs"] == 0 for d in ans["days"])
    check(validator("counts", "answer"), ans, "counts")


def test_a_workspace_tagged_skill_use_keeps_its_source():
    run = {"uses": [{"kind": "skill", "name": "notes", "source": "workspace"}]}
    cli_record._skill_sources([run], {"skills": [{"name": "notes", "source": "harness", "shadowed": False}]})
    assert run["uses"][0]["source"] == "workspace"


def test_a_full_run_memory_forgets_the_oldest_run_not_all(ws, monkeypatch):
    """ORCH-3584: past _RUN_SEEN_MAX the run remembered first makes room. Starting over (the old rule) meant a
    workspace with more runs than the limit read every run file again on every pass of a long-lived reader."""
    from orch import record

    record._RUN_SEEN.clear()
    monkeypatch.setattr(record, "_RUN_SEEN_MAX", 2)
    for i in range(5):
        record._remember((str(ws), f"r_{i:08d}"), ("x",))
    assert list(record._RUN_SEEN) == [(str(ws), "r_00000003"), (str(ws), "r_00000004")]
    record._remember((str(ws), "r_00000003"), ("y",))  # one already kept is replaced, nothing forgotten
    assert len(record._RUN_SEEN) == 2 and record._RUN_SEEN[(str(ws), "r_00000003")] == ("y",)
    record._RUN_SEEN.clear()


def test_the_run_memory_holds_a_90_day_record():
    from orch import record

    assert record._RUN_SEEN_MAX >= 20000  # more runs than a busy workspace makes in the record's 90 days
