import json
import re
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from conftest import CONTRACTS, orch_argv

from orch_factory import authority, flow
from orch_factory.store import Refused, Store


def core(ws, *args):
    result = subprocess.run(
        [*orch_argv(), *args, "--json"], cwd=ws, capture_output=True, text=True, check=True
    )
    return json.loads(result.stdout)


def edit(ws, tid, fn):
    path = ws / "fake-tickets" / f"{tid}.json"
    t = json.loads(path.read_text())
    fn(t)
    path.write_text(json.dumps(t))


def run_proposal(**changes):
    p = json.loads((CONTRACTS / "examples/factory-proposal/valid-run.json").read_text())
    p["line"] = [
        {"stage": "build", "stop": True, "why": "You judge the look."},
        {"stage": "ship", "stop": True, "why": "You decide whether it goes live."},
    ]
    p["tasks"] = [
        {"slug": "booking-form", "title": "Booking form", "role": "builder", "stage": "build", "proves": [0]},
        {"slug": "release", "title": "Prepare the release", "role": "builder", "stage": "ship"},
    ]
    p.update(changes)
    return json.dumps(p).encode()


def connect_design(ws, *files):
    """The relay's workspace list (Design, delegate allowed) and these files, for proposals with a hand-over (#816 B)."""
    folder = ws / ".agents" / "skills" / "orch-relay"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "workspaces.json").write_text(
        json.dumps(
            {"workspaces": [{"id": "ws_design0001", "name": "Design", "can_send": {"delegate": True}}]}
        )
    )
    for f in files:
        (ws / f).parent.mkdir(parents=True, exist_ok=True)
        (ws / f).write_text("x")


def stop_file(stage, *items):
    items = items or ({"title": "Button colour", "tag": "taste"},)
    return json.dumps(
        {"schema": "orch.factory.proposal/1", "kind": "stop", "stage": stage, "items": list(items)}
    ).encode()


def autopilot_file(**limits):
    return json.dumps(
        {
            "schema": "orch.factory.proposal/1",
            "kind": "autopilot",
            "title": "Keep improving",
            "goal": "Small routine fixes while I am away.",
            "may_decide": limits.pop("may", ["routine", "taste"]),
            "limits": {"days": 3, "max_orders": 2, "active_min_per_day": 60, **limits},
            "done_means": ["Nothing big changes."],
        }
    ).encode()


def started(ws, run, data=None, by="human:anna"):
    order = run("idea", "Booking page")["order"]
    q = run("propose", order, "--file", "-", data=data or run_proposal())["question"]
    core(ws, "answer", order, q, "Start", "--by", by)
    return order, q


def finish_crew(ws, run, order, task):
    tid = run("crew", "add", order, task)["ticket"]
    edit(ws, tid, lambda t: t.update(status="done"))
    return tid


def ask_stop(ws, run, order, stage, *items):
    return run("stop", order, "--file", "-", data=stop_file(stage, *items))["question"]


def autopilot_order(ws, run, by="human:anna", **limits):
    a = run("idea", "Autopilot")["order"]
    q = run("autopilot", a, "--file", "-", data=autopilot_file(**limits))["question"]
    core(ws, "answer", a, q, "Start", "--by", by)
    return a, q


def waiting_stop(ws, run, *items, stage="build"):
    order, _ = started(ws, run)
    assert run("next", order)["step"] == "start-crew"
    finish_crew(ws, run, order, "booking-form")
    return order, ask_stop(ws, run, order, stage, *items)


def test_happy_path(ws, run):
    order, _ = started(ws, run)
    first = run("next", order)
    assert first["step"] == "start-crew" and first["stage"] == "build"
    assert [t["slug"] for t in first["tasks"]] == ["booking-form"]
    tid = run("crew", "add", order, "booking-form")["ticket"]
    run("crew", "start", order, "booking-form")
    assert json.loads((ws / "runs.jsonl").read_text()) == {
        "ticket": tid,
        "agent": "codex",
        "by": "agent:factory",
    }
    ext = core(ws, "ticket", "show", tid)["ext"]["factory"]
    assert ext == {
        "role": "crew",
        "order": order,
        "task": "booking-form",
        "crew_role": "builder",
        "agent": "codex",
    }
    assert core(ws, "ticket", "show", tid)["parent"] == order
    edit(ws, tid, lambda t: t.update(status="done"))
    assert run("next", order)["step"] == "stop"
    q = ask_stop(ws, run, order, "build")
    assert core(ws, "ticket", "show", order)["ext"]["factory"]["stage"] == "waiting"
    assert run("next", order)["step"] == "wait"
    core(ws, "answer", order, q, "Continue", "--by", "human:anna")
    nxt = run("next", order)
    assert nxt["step"] == "start-crew" and nxt["stage"] == "ship"
    finish_crew(ws, run, order, "release")
    assert run("next", order)["step"] == "stop"
    q = ask_stop(ws, run, order, "ship")
    assert core(ws, "ticket", "show", order)["questions"][-1]["options"] == ["Ship it", "Send back"]
    core(ws, "answer", order, q, "Ship it", "--by", "human:anna")
    shipping = run("next", order)
    assert shipping["step"] == "ship" and "Merges" in shipping["does"]
    # shipped, but core takes no Done without a summary: said at once, and the same command finishes it (ORCH-5115)
    refused = run("ship", order, code=2)["error"]
    assert "recorded as shipped" in refused and "no summary" in refused
    nxt = run("next", order)
    assert nxt["step"] == "done" and f"orch factory ship {order}" in nxt["finish"]
    core(ws, "ticket", "summary", order, "The booking page is live.")
    assert run("ship", order) == {"order": order, "step": "done", "status": "done"}
    assert "finish" not in run("next", order) and run("next", order)["step"] == "done"
    assert core(ws, "ticket", "show", order)["ext"]["factory"]["stage"] == "shipped"
    assert run("show", order)["stage"] == "shipped"
    types = [r["type"] for r in Store(ws).journal_read()]
    assert types.count("shipped") == 1 and types.count("started") == 1


def test_not_started_states(ws, run, proposal):
    order = run("idea", "Booking")["order"]
    assert run("next", order)["step"] == "wait"
    q = run("propose", order, "--file", "-", data=proposal)["question"]
    assert run("next", order)["step"] == "wait"
    core(ws, "answer", order, q, "Edit", "--by", "human:anna")
    assert run("next", order)["step"] == "edit"
    new = run("propose", order, "--file", "-", data=proposal + b"\n")["question"]
    assert run("next", order)["step"] == "wait"
    core(ws, "answer", order, new, "Not now", "--by", "human:anna")
    assert run("next", order)["step"] == "parked"


def test_answers_are_consumed_once(ws, run):
    order, q = started(ws, run)
    a = run("next", order)
    b = run("next", order)
    assert a == b
    rows = [r for r in Store(ws).journal_read() if r["type"] in ("consumed", "started")]
    assert [r["type"] for r in rows] == ["consumed", "started"] and rows[0]["q"] == q


def test_agent_start_is_ignored(ws, run, proposal):
    order, _ = started(ws, run, by="agent:worker")
    assert run("next", order)["step"] == "wait"
    assert run("next", order)["step"] == "wait"
    assert not [r for r in Store(ws).journal_read() if r["type"] in ("consumed", "started")]
    log = [
        h["text"]
        for h in core(ws, "ticket", "show", order)["history"]
        if "ignored the helper's answer" in h["text"]
    ]
    assert len(log) == 1
    run("crew", "add", order, "booking-form", code=2)


def test_crew_add_is_idempotent_and_limited(ws, run):
    order, _ = started(ws, run)
    run("next", order)
    one = run("crew", "add", order, "booking-form")
    two = run("crew", "add", order, "booking-form")
    assert one["ticket"] == two["ticket"] and one["created"] and not two["created"]
    subs = [t for t in core(ws, "ticket", "list", "--all") if t.get("parent") == order]
    assert len(subs) == 1
    assert core(ws, "ticket", "show", order)["ext"]["factory"]["crew"] == [one["ticket"]]
    assert run("crew", "add", order, "not-approved", code=2)["code"] == "not_allowed"


def record(ws, tid, minutes, gap=4, run_id="r_000001"):
    """Core's activity record for a ticket: one event every `gap` minutes for about `minutes` minutes of work."""
    from datetime import UTC, datetime, timedelta

    path = ws / "record.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    start = datetime(2026, 11, 15, 8, 0, tzinfo=UTC)
    data[tid] = [
        {
            "at": (start + timedelta(minutes=i * gap)).isoformat().replace("+00:00", "Z"),
            "run": run_id,
            "ticket": tid,
        }
        for i in range(minutes // gap + 1)
    ]
    path.write_text(json.dumps(data))


def test_crew_start_refusals(ws, run):
    order, _ = started(ws, run)
    run("next", order)
    run("crew", "add", order, "booking-form")
    run("crew", "add", order, "release")
    assert run("crew", "start", order, "release", code=2)["code"] == "not_allowed"  # not the current stage
    edit(
        ws, order, lambda t: t["ext"]["factory"]["budget"].update(active_min_used=0)
    )  # the cache never decides
    cap = core(ws, "ticket", "show", order)["ext"]["factory"]["budget"]["active_min_cap"]
    record(ws, order, minutes=cap + 4)  # measured agent work on the order: over the cap
    refused = run("crew", "start", order, "booking-form", code=2)
    assert refused["code"] == "refused" and "more time" in refused["error"]
    assert not (ws / "runs.jsonl").exists()


def test_a_failed_run_start_is_not_recorded_and_the_retry_starts_once(ws, run):
    order, _ = started(ws, run)
    run("next", order)
    run("crew", "add", order, "booking-form")
    (ws / "fail-run").write_text("No agent.")
    assert run("crew", "start", order, "booking-form", code=2)["code"] == "not_available"
    assert "crew-started" not in [r["type"] for r in Store(ws).journal_read()]
    (ws / "fail-run").unlink()
    assert run("crew", "start", order, "booking-form")["agent"] == "codex"
    assert "crew-started" in [r["type"] for r in Store(ws).journal_read()]
    assert len((ws / "runs.jsonl").read_text().splitlines()) == 1


def test_crew_start_needs_the_crew_ticket_an_approved_task_and_waits_for_an_open_stop(ws, run):
    order, _ = started(ws, run)
    run("next", order)
    assert run("crew", "start", order, "booking-form", code=2)["code"] == "invalid"  # no crew ticket yet
    assert run("crew", "start", order, "not-approved", code=2)["code"] == "not_allowed"
    run("crew", "add", order, "booking-form")
    ask_stop(ws, run, order, "build")
    refused = run("crew", "start", order, "booking-form", code=2)
    assert refused["code"] == "not_allowed" and "answer" in refused["error"]
    assert not (ws / "runs.jsonl").exists()


def test_a_shipped_order_takes_no_more_crew_and_a_draft_needs_an_order(ws, run):
    order, _ = started(ws, run)
    run("next", order)
    finish_crew(ws, run, order, "booking-form")
    core(ws, "answer", order, ask_stop(ws, run, order, "build"), "Continue", "--by", "human:anna")
    finish_crew(ws, run, order, "release")
    core(ws, "answer", order, ask_stop(ws, run, order, "ship"), "Ship it", "--by", "human:anna")
    core(ws, "ticket", "summary", order, "The booking page is live.")
    run("ship", order)
    assert run("crew", "add", order, "release", code=2)["code"] == "not_allowed"
    assert run("ship", order, code=2)["code"] == "not_allowed"
    plain = core(ws, "ticket", "new", "Plain")
    assert run("draft", plain["id"], "--file", "-", data=b"x", code=2)["code"] == "invalid"


def test_crew_start_before_start_refused(ws, run, proposal):
    order = run("idea", "Booking")["order"]
    run("propose", order, "--file", "-", data=proposal)
    assert run("crew", "start", order, "booking-form", code=2)["code"] == "not_allowed"


def change_file(**changes):
    c = {
        "schema": "orch.factory.proposal/1",
        "kind": "change",
        "title": "Add a waiting list",
        "what": "Customers can join a waiting list.",
        "adds_min": 25,
        "adds_usd": 2,
        "lands_in": "build",
        "adds_tasks": [{"slug": "waitlist", "title": "Waiting list", "role": "builder", "stage": "build"}],
    }
    c.update(changes)
    return json.dumps(c).encode()


def test_change_refused_before_start(ws, run, proposal):
    order = run("idea", "Booking")["order"]
    run("propose", order, "--file", "-", data=proposal)
    assert run("change", order, "--file", "-", data=change_file(), code=2)["code"] == "not_allowed"
    assert run("tiny", order, "--minutes", "3", "--what", "x", code=2)["code"] == "not_allowed"


def test_change_accepted_adds_tasks(ws, run):
    order, _ = started(ws, run)
    run("next", order)
    c = run("change", order, "--file", "-", data=change_file())
    assert run("change", order, "--file", "-", data=change_file())["question"] == c["question"]
    q = core(ws, "ticket", "show", order)["questions"][-1]
    assert q["kind"] == "factory:change" and q["options"] == ["Accept", "Edit", "Save for later"]
    assert q["text"].startswith("Add 'Add a waiting list'? +25 min · +$2 · lands in build")
    assert run("next", order)["step"] == "wait"
    run("crew", "add", order, "waitlist", code=2)
    core(ws, "answer", order, c["question"], "Accept", "--by", "human:anna")
    step = run("next", order)
    assert step["step"] == "start-crew" and {t["slug"] for t in step["tasks"]} == {"booking-form", "waitlist"}
    assert run("crew", "add", order, "waitlist")["created"]
    assert [r["type"] for r in Store(ws).journal_read()].count("change-accepted") == 1
    assert core(ws, "ticket", "show", order)["ext"]["factory"]["budget"]["active_min_cap"] == 175


def test_change_cannot_use_new_role(ws, run):
    order, _ = started(ws, run)
    bad = change_file(adds_tasks=[{"slug": "x", "title": "X", "role": "designer", "stage": "build"}])
    assert run("change", order, "--file", "-", data=bad, code=2)["code"] == "not_allowed"


def test_tiny_caps(ws, run):
    order, _ = started(ws, run)
    for i in range(3):
        assert run("tiny", order, "--minutes", "5", "--what", f"Tweak {i}")["count"] == i + 1
    refused = run("tiny", order, "--minutes", "5", "--what", "Fourth", code=2)
    assert refused["code"] == "refused" and "change proposal" in refused["error"]
    assert core(ws, "ticket", "show", order)["ext"]["factory"]["tiny"] == {"count": 3, "minutes": 15}
    other, _ = started(ws, run)
    refused = run("tiny", other, "--minutes", "31", "--what", "Big", code=2)
    assert refused["code"] == "refused" and "change proposal" in refused["error"]
    assert run("tiny", other, "--minutes", "30", "--what", "Edge")["minutes"] == 30


def test_stop_rules(ws, run):
    order, _ = started(ws, run)
    run("next", order)
    taste = {"title": "Colour", "tag": "taste", "recommend": "Continue"}
    assert run("stop", order, "--file", "-", data=stop_file("build", taste), code=2)["code"] == "not_allowed"
    assert run("stop", order, "--file", "-", data=stop_file("ship"), code=2)["code"] == "not_allowed"
    routine = {"title": "Typo", "tag": "routine", "recommend": "Continue"}
    q = run("stop", order, "--file", "-", data=stop_file("build", routine))
    other = stop_file("build", {"title": "Other", "tag": "routine"})
    assert run("stop", order, "--file", "-", data=other, code=2)["code"] == "conflict"
    assert run("stop", order, "--file", "-", data=stop_file("build", routine))["question"] == q["question"]


def test_send_back(ws, run):
    order, q = waiting_stop(ws, run)
    core(ws, "answer", order, q, "Send back", "--by", "human:anna")
    step = run("next", order)
    assert step["step"] == "work" and step["comments"] == ["Button colour"]
    assert run("next", order) == step
    q2 = ask_stop(ws, run, order, "build", {"title": "New colour", "tag": "taste"})
    assert q2 != q and run("next", order)["step"] == "wait"


def test_agent_answer_to_stop_is_ignored(ws, run):
    order, q = waiting_stop(ws, run)
    core(ws, "answer", order, q, "Continue", "--by", "agent:worker")
    assert run("next", order)["step"] == "stop"  # the burned question is not open any more
    assert run("ship", order, code=2)["code"] == "not_allowed"


def test_burned_stop_is_replaced_and_person_counts(ws, run):
    order, q = waiting_stop(ws, run)
    core(ws, "answer", order, q, "Continue", "--by", "agent:worker")
    q2 = ask_stop(ws, run, order, "build", {"title": "Other", "tag": "taste"})
    assert q2 != q
    rows = Store(ws).journal_read()
    assert any(r["type"] == "superseded" and r["q"] == q for r in rows)
    assert run("next", order)["step"] == "wait"
    core(ws, "answer", order, q2, "Continue", "--by", "human:anna")
    assert run("next", order)["stage"] == "ship"


def test_burned_stop_same_bytes_gets_new_version(ws, run):
    order, q = waiting_stop(ws, run)
    core(ws, "answer", order, q, "Send back", "--by", "human:anna")
    q2 = ask_stop(ws, run, order, "build")
    assert q2 != q


def test_person_answer_cannot_be_superseded(ws, run):
    order, q = waiting_stop(ws, run)
    core(ws, "answer", order, q, "Continue", "--by", "human:anna")
    Store(ws)  # forge a superseded row hiding the person's answer
    store = Store(ws)
    with store.locked():
        store.journal_append({"type": "superseded", "order": order, "q": q, "kind": "factory:stop"})
    assert run("next", order, code=2)["code"] == "tampered"


def _freeze(ws, order, folder, name, data):
    path = ws / ".orch/addons/factory" / folder / order
    path.mkdir(parents=True, exist_ok=True)
    (path / name).write_bytes(data)


def test_forged_frozen_stop_without_stage_or_object_is_tampered(ws, run):
    order, _q = waiting_stop(ws, run)
    f = ws / ".orch/addons/factory"
    stop = next((f / "stops" / order).glob("s*.json"))
    stop.write_bytes(b"[1]")
    assert run("next", order, code=2)["code"] == "tampered"


def test_frozen_file_is_revalidated(ws, run):
    order, _ = started(ws, run)
    f = ws / ".orch/addons/factory"
    p = next((f / "proposals" / order).glob("p*.json"))
    value = json.loads(p.read_bytes())
    value["line"][-1]["stop"] = False  # no ship stop: schema-valid but invalid
    new = json.dumps(value).encode()
    from orch_factory.store import digest

    p.write_bytes(new)
    store = Store(ws)
    with store.locked():
        rows = store.journal_read()
        j = (f / "journal.jsonl").read_text().splitlines()
        out = []
        for line in j:
            r = json.loads(line)
            if r.get("file", "").startswith("proposals/") and "hash" in r:
                r["hash"] = digest(new)
            out.append(json.dumps(r))
        (f / "journal.jsonl").write_text("\n".join(out) + "\n")
    assert rows
    edit(ws, order, lambda t: t["questions"][0]["action"].update(hash=digest(new)))
    assert run("next", order, code=2)["code"] == "tampered"


def test_duplicate_stage_and_long_field_refused_at_freeze(ws, run):
    order = run("idea", "x")["order"]
    p = json.loads(run_proposal())
    p["line"].insert(0, {"stage": "build", "stop": False, "why": "a"})
    p["line"].insert(0, {"stage": "build", "stop": False, "why": "a"})
    assert run("propose", order, "--file", "-", data=json.dumps(p).encode(), code=2)["code"] == "invalid"
    q = json.loads(run_proposal())
    q["goal"] = "g" * 200
    assert run("propose", order, "--file", "-", data=json.dumps(q).encode(), code=2)["code"] == "invalid"


def test_start_text_lists_tasks(ws, run):
    order = run("idea", "x")["order"]
    run("propose", order, "--file", "-", data=run_proposal())
    text = core(ws, "ticket", "show", order)["questions"][0]["text"]
    assert "Tasks: Booking form (builder); Prepare the release (builder)" in text


def test_ship_step_needs_human_ship_it(ws, run):
    order, _ = started(ws, run)
    run("next", order)
    finish_crew(ws, run, order, "booking-form")
    q = ask_stop(ws, run, order, "build")
    core(ws, "answer", order, q, "Continue", "--by", "human:anna")
    run("next", order)
    finish_crew(ws, run, order, "release")
    q = ask_stop(ws, run, order, "ship")
    core(ws, "answer", order, q, "Continue", "--by", "human:anna")  # not Ship it
    assert run("next", order)["step"] != "ship"
    assert run("ship", order, code=2)["code"] == "not_allowed"


def test_mixed_kinds_tampered(ws, run):
    order, _ = started(ws, run)
    a = run("autopilot", order, "--file", "-", data=autopilot_file(), code=2)
    assert a["code"] == "conflict"


def test_started_row_only_for_start(ws, run):
    order = run("idea", "x")["order"]
    q = run("propose", order, "--file", "-", data=run_proposal())["question"]
    core(ws, "answer", order, q, "Not now", "--by", "human:anna")
    run("next", order)
    assert [r["type"] for r in Store(ws).journal_read() if r["type"] == "started"] == []


def test_edit_on_change_stays_pending_and_done_stage_refused(ws, run):
    order, _ = started(ws, run)
    run("next", order)
    c = json.dumps(
        {
            "schema": "orch.factory.proposal/1",
            "kind": "change",
            "title": "More",
            "what": "Add a thing",
            "adds_min": 10,
            "lands_in": "build",
        }
    ).encode()
    q = run("change", order, "--file", "-", data=c)["question"]
    core(ws, "answer", order, q, "Edit", "--by", "human:anna")
    assert run("next", order)["step"] == "edit"
    assert run("next", order)["step"] == "edit"


def test_empty_stop_not_decidable(ws, run):
    from orch_factory import autopilot

    entry = {"data": {"stage": "build", "items": []}, "n": 1}
    with pytest.raises(Refused) as error:
        autopilot.check(entry, "Continue", [], None)
    assert error.value.code == "not_allowed"


def test_reconcile_lists_orphans(ws, run):
    order = run("idea", "x")["order"]
    edit(
        ws,
        order,
        lambda t: t["questions"].append(
            {
                "id": "q9",
                "text": "x",
                "kind": "factory:start",
                "action": {},
                "options": [],
                "answer": None,
                "answered_by": None,
            }
        ),
    )
    out = run("reconcile")
    assert out["orders"][0]["orphans"] == ["q9"]


# ---- autopilot ----------------------------------------------------------------------------------------


def test_decide_needs_a_grant(ws, run):
    order, q = waiting_stop(ws, run)
    refused = run("decide", order, q, "--answer", "Continue", "--why", "Fine", code=2)
    assert refused["code"] == "not_allowed"
    autopilot_order(ws, run, by="agent:worker")  # an agent cannot press Start on an autopilot
    assert run("decide", order, q, "--answer", "Continue", "--why", "Fine", code=2)["code"] == "not_allowed"
    assert run("next", order)["step"] == "wait"


def test_decide_retry_writes_the_history_line_a_failed_log_left_out(ws, run, monkeypatch):
    """ORCH-3790: the journal row was written, the history line was refused (ticket busy). The retry writes the
    line, so the stop counts as decided instead of standing still."""
    noon = (datetime.now().astimezone() + timedelta(days=1)).replace(
        hour=12, minute=0, second=0, microsecond=0
    )
    monkeypatch.setenv("FACTORY_NOW", noon.astimezone(UTC).isoformat())
    autopilot_order(ws, run)
    order, q = waiting_stop(
        ws, run, {"title": "Wording", "tag": "routine"}, {"title": "Colour", "tag": "taste"}
    )
    (ws / "fail-log").write_text("1")
    run("decide", order, q, "--answer", "Continue", "--why", "Same as the house rule", code=2)
    assert [r["type"] for r in Store(ws).journal_read()].count("decided") == 1
    assert run("next", order)["step"] != "start-crew"  # no line: the stop is still open
    (ws / "fail-log").unlink()
    assert (
        run("decide", order, q, "--answer", "Continue", "--why", "Same as the house rule")["answer"]
        == "Continue"
    )
    t = core(ws, "ticket", "show", order)
    lines = [h for h in t["history"] if h["text"] == "Decided by agent:factory · Same as the house rule"]
    assert len(lines) == 1
    assert run("next", order)["step"] == "start-crew"
    run(
        "decide", order, q, "--answer", "Continue", "--why", "Same as the house rule"
    )  # a third call: no second line
    t = core(ws, "ticket", "show", order)
    assert [h["text"] for h in t["history"]].count("Decided by agent:factory · Same as the house rule") == 1


def test_decide_under_a_human_grant(ws, run, monkeypatch):
    # A fixed noon tomorrow: run at 23:59 the decision and the view fell on two days and "decided today" read 0
    # (ORCH-390). FACTORY_NOW only moves forward, so tomorrow is the earliest fixed day it takes.
    noon = (datetime.now().astimezone() + timedelta(days=1)).replace(
        hour=12, minute=0, second=0, microsecond=0
    )
    monkeypatch.setenv("FACTORY_NOW", noon.astimezone(UTC).isoformat())
    a, _ = autopilot_order(ws, run)
    assert run("next", a)["step"] == "resume"
    assert core(ws, "ticket", "show", a)["ext"]["factory"]["kind"] == "autopilot"
    order, q = waiting_stop(
        ws, run, {"title": "Wording", "tag": "routine"}, {"title": "Colour", "tag": "taste"}
    )
    done = run("decide", order, q, "--answer", "Continue", "--why", "Same as the house rule", code=0)
    assert done["by"] == "agent:factory"
    t = core(ws, "ticket", "show", order)
    assert next(x for x in t["questions"] if x["id"] == q)["answer"] is None  # a person never answered
    assert any(h["text"] == "Decided by agent:factory · Same as the house rule" for h in t["history"])
    assert (
        run("decide", order, q, "--answer", "Continue", "--why", "Same as the house rule")["answer"]
        == "Continue"
    )
    step = run("next", order)
    assert step["step"] == "start-crew" and step["stage"] == "ship"
    rows = Store(ws).journal_read()
    assert [r["by"] for r in rows if r["type"] == "decided"] == ["agent:factory"]
    assert [r["by"] for r in rows if r["type"] == "stop-answered"] == ["agent:factory"]
    assert core(ws, "ticket", "show", order)["ext"]["factory"]["line"][0]["by"] == "agent:factory"
    notice = run("view")["notice"]
    assert "Autopilot is on" in notice and "decided today: 1" in notice


def test_decide_refusals(ws, run):
    autopilot_order(ws, run, may=["routine"])
    order, q = waiting_stop(ws, run, {"title": "Colour", "tag": "taste"})
    assert run("decide", order, q, "--answer", "Continue", "--why", "x", code=2)["code"] == "not_allowed"
    cant, q2 = waiting_stop(ws, run, {"title": "Delete data", "tag": "cant-undo"})
    assert run("decide", cant, q2, "--answer", "Continue", "--why", "x", code=2)["code"] == "not_allowed"
    ok, q3 = waiting_stop(ws, run, {"title": "Typo", "tag": "routine"})
    assert run("decide", ok, q3, "--answer", "Maybe", "--why", "x", code=2)["code"] == "not_allowed"
    run("decide", ok, q3, "--answer", "Continue", "--why", "x")


def test_decide_never_on_ship_stop(ws, run):
    autopilot_order(ws, run)
    order, q = waiting_stop(ws, run, {"title": "Typo", "tag": "routine"})
    core(ws, "answer", order, q, "Continue", "--by", "human:anna")
    run("next", order)
    finish_crew(ws, run, order, "release")
    ship_q = ask_stop(ws, run, order, "ship", {"title": "Typo", "tag": "routine"})
    refused = run("decide", order, ship_q, "--answer", "Ship it", "--why", "x", code=2)
    assert refused["code"] == "not_allowed"


def test_decide_unstarted_or_other_question_refused(ws, run, proposal):
    a, _ = autopilot_order(ws, run)
    order = run("idea", "Other")["order"]
    start = run("propose", order, "--file", "-", data=proposal)["question"]
    assert run("decide", order, start, "--answer", "Start", "--why", "x", code=2)["code"] == "not_allowed"
    assert run("decide", a, "q1", "--answer", "Start", "--why", "x", code=2)["code"] == "not_allowed"


def test_grant_expires(ws, run):
    a, _ = autopilot_order(ws, run)
    order, q = waiting_stop(ws, run, {"title": "Typo", "tag": "routine"})
    run("decide", order, q, "--answer", "Continue", "--why", "ok")
    assert run("next", order)["step"] == "start-crew"
    old = "2000-01-01T00:00:00Z"
    edit(ws, a, lambda t: [h.update(at=old) for h in t["history"] if h["text"].startswith("Answered")])
    # The decision is checked again at read time: with the grant over, the stop is open again.
    assert run("next", order)["step"] == "wait"
    order2, q2 = waiting_stop(ws, run, {"title": "Typo", "tag": "routine"})
    assert run("decide", order2, q2, "--answer", "Continue", "--why", "x", code=2)["code"] == "not_allowed"
    assert run("next", a)["step"] == "done"


def test_grant_without_timestamp_gives_nothing(ws, run):
    a, _ = autopilot_order(ws, run)
    edit(ws, a, lambda t: t.update(history=[]))
    order, q = waiting_stop(ws, run, {"title": "Typo", "tag": "routine"})
    assert run("decide", order, q, "--answer", "Continue", "--why", "x", code=2)["code"] == "not_allowed"


def test_grant_max_orders(ws, run):
    autopilot_order(ws, run, max_orders=1)
    one, q1 = waiting_stop(ws, run, {"title": "Typo", "tag": "routine"})
    two, q2 = waiting_stop(ws, run, {"title": "Typo", "tag": "routine"})
    run("decide", one, q1, "--answer", "Continue", "--why", "x")
    assert run("decide", two, q2, "--answer", "Continue", "--why", "x", code=2)["code"] == "not_allowed"


def test_forged_decided_line_has_no_effect(ws, run):
    order, q = waiting_stop(ws, run, {"title": "Typo", "tag": "routine"})
    store = Store(ws)
    with store.locked():
        store.journal_append(
            {
                "type": "decided",
                "order": order,
                "q": q,
                "answer": "Continue",
                "by": "agent:factory",
                "why": "forged",
            }
        )
    assert run("next", order)["step"] == "wait"


def test_reconcile_reports(ws, run):
    order, _ = started(ws, run)
    out = run("reconcile")["orders"][0]
    assert out["order"] == order and len(out["unconsumed"]) == 1
    assert "cached stage" in out["problems"][0]
    run("next", order)
    out = run("reconcile")["orders"][0]
    assert out["unconsumed"] == [] and len(out["consumed"]) == 1 and out["problems"] == []


# ---- question text ------------------------------------------------------------------------------------


def test_start_text_shows_what_matters(ws, run):
    p = json.loads(run_proposal())
    connect_design(ws)
    p["tasks"].append({"slug": "photos", "title": "Photos", "role": "builder", "stage": "build"})
    p["handovers"] = [{"task": "photos", "workspace": "ws_design0001", "why": "They own the brand."}]
    p["budget"]["active_min_cap"] = 150
    order, _ = started(ws, run, data=json.dumps(p).encode())
    text = core(ws, "ticket", "show", order)["questions"][0]["text"]
    for part in (
        "Pauses: build, ship",
        "Team: manager claude, builder codex, reviewer claude",
        "Time limit: 2 h 30 min active",
        "Goes live: Merges the reviewed page into develop. (undo: A revert task.)",
        "Handover: photos → ws_design0001",
        "Unsure: Bookings go to Anna's calendar",
    ):
        assert part in text, part
    assert text.endswith("(Proposal 1)") and ".." not in text


def test_start_text_shows_what_leaves_with_a_handover(ws, run):
    """R7.3: Start counts as the click for the hand-over files (owner Q6), so the Start text names the receiving
    workspace and every file, uncut."""
    p = json.loads(run_proposal())
    files = ["brief/header.md", "brief/a long folder name/old header picture final.png"]
    connect_design(ws, *files)
    p["handovers"] = [
        {
            "task": "booking-form",
            "workspace": "ws_design0001",
            "why": "Design makes our pictures.",
            "minutes": 40,
            "sends": {"files": files},
        }
    ]
    order, _ = started(ws, run, data=json.dumps(p).encode())
    text = core(ws, "ticket", "show", order)["questions"][0]["text"]
    assert "Handover: booking-form → ws_design0001 (they get: " + ", ".join(files) + ")" in text


def test_files_added_after_start_are_refused(ws, run):
    """The Start answer is bound to the frozen proposal: a file added to it later breaks the hash."""
    p = json.loads(run_proposal())
    p["handovers"] = [
        {
            "task": "booking-form",
            "workspace": "ws_design0001",
            "why": "Design makes our pictures.",
            "sends": {"files": ["brief/header.md"]},
        }
    ]
    connect_design(ws, "brief/header.md")
    order, _ = started(ws, run, data=json.dumps(p).encode())
    assert authority.started(order, ws)
    frozen = ws / ".orch/addons/factory/proposals" / order / "p1.json"
    data = json.loads(frozen.read_bytes())
    data["handovers"][0]["sends"]["files"].append("brief/extra.png")
    frozen.write_text(json.dumps(data))
    assert run("show", order, code=2)["code"] == "tampered"


@pytest.mark.parametrize(
    "bad", ["../x.png", "/etc/passwd", "~/x", "brief/.env", ".git/config", "a\\b", "C:/x"]
)
def test_handover_file_paths_must_stay_relative(ws, run, bad):
    p = json.loads(run_proposal())
    p["handovers"] = [
        {"task": "booking-form", "workspace": "ws_design0001", "why": "Pictures.", "sends": {"files": [bad]}}
    ]
    order = run("idea", "Booking page")["order"]
    assert run("propose", order, "--file", "-", data=json.dumps(p).encode(), code=2)["code"] == "invalid"


@pytest.mark.parametrize(
    "bad",
    [
        "brief/x.png\n",
        "brief/x.png ",
        " brief/x.png",
        "brief/a  b.png",
        "brief /x.png",
        "brief/a,b.png",
        "brief/a;b.png",
        "brief/a\u202eb.png",
        "brief/a\u200bb.png",
        "a/./b.png",
    ],
)
def test_handover_file_strict_check_beyond_the_schema(ws, run, bad):
    """A JSON-schema `$` can match before a trailing newline; the Python allowlist check refuses at freeze."""
    p = json.loads(run_proposal())
    p["handovers"] = [
        {"task": "booking-form", "workspace": "ws_design0001", "why": "Pictures.", "sends": {"files": [bad]}}
    ]
    order = run("idea", "Booking page")["order"]
    assert run("propose", order, "--file", "-", data=json.dumps(p).encode(), code=2)["code"] == "invalid"


def test_handover_file_ok_allows_plain_names():
    from orch_factory.store import handover_file_ok

    for good in ("brief/header.md", "Bilder/Übersicht (alt)-v2_final.png", "a b/c.d"):
        assert handover_file_ok(good), good


def test_start_text_never_shows_a_changed_path():
    """What Start shows must equal what is shared: a path the render would clean is refused, never shown altered."""
    from orch_factory import render
    from orch_factory.store import Refused

    h = {"task": "t", "workspace": "ws_design0001", "why": "x", "sends": {"files": ["brief/x.png\n"]}}
    with pytest.raises(Refused):
        render.handover_line(h)
    h["sends"]["files"] = ["brief/x.png"]
    assert render.handover_line(h).endswith("(they get: brief/x.png)")


def test_agent_strings_are_cleaned(ws, run):
    p = json.loads(run_proposal())
    p["title"] = "Booking\n“page”\x00" + chr(0x202E) + "  now"
    p["goal"] = "x" * 120
    order, _ = started(ws, run, data=json.dumps(p).encode())
    text = core(ws, "ticket", "show", order)["questions"][0]["text"]
    assert "Start 'Booking 'page' now'?" in text
    assert "\n" not in text and "\x00" not in text and chr(0x202E) not in text and "“" not in text
    assert "Goal: " + "x" * 120 + ". " in text


def test_authority_accepts_own_text_and_refuses_edits(ws, run):
    order, _ = started(ws, run)
    assert authority.started(order, ws)
    edit(ws, order, lambda t: t["questions"][0].update(text=t["questions"][0]["text"] + " (free)"))
    assert run("show", order, code=2)["code"] == "tampered"


def test_stop_change_autopilot_texts(ws, run):
    a, _ = autopilot_order(ws, run, api_usd_per_day=5)
    text = core(ws, "ticket", "show", a)["questions"][0]["text"]
    assert (
        "May decide: routine, taste · 3 days · up to 2 orders · target 60 min active per day, $5 per day (not enforced yet)"
        in text
    )
    assert "Always asks you: ship, scope, budget, new connections, can't-undo, other workspaces." in text
    order, q = waiting_stop(
        ws,
        run,
        {"title": "Hero\nimage “v2”", "tag": "taste", "before": "s1/before.png", "after": "s1/after.png"},
    )
    stop_text = next(x for x in core(ws, "ticket", "show", order)["questions"] if x["id"] == q)["text"]
    assert "Hero image 'v2' (your call)" in stop_text and stop_text.endswith("(Stop 1)")
    assert ".png" not in stop_text and "before" not in stop_text  # no image names in the owner's question
    assert not any(t in stop_text for t in ("(taste", "routine", "cant-undo"))  # no internal tags
    edit(ws, order, lambda t: t["questions"][-1].update(options=["Continue", "Send back", "Ship it"]))
    assert run("next", order, code=2)["code"] == "tampered"


def test_clock_moves_only_forward(monkeypatch):
    """An agent setting FACTORY_NOW to the past cannot revive an expired grant."""
    from datetime import UTC, datetime, timedelta

    from orch_factory.store import clock

    monkeypatch.setenv("FACTORY_NOW", "2020-01-01T00:00:00+00:00")
    assert clock() > datetime(2025, 1, 1, tzinfo=UTC)
    later = datetime.now(UTC) + timedelta(days=30)
    monkeypatch.setenv("FACTORY_NOW", later.isoformat())
    assert clock() == later
    monkeypatch.setenv("FACTORY_NOW", "not a time")
    assert clock() <= datetime.now(UTC)


def test_first_orders_counts_in_journal_order_inside_the_grant():
    from datetime import UTC, datetime, timedelta

    from orch_factory.autopilot import first_orders

    start = datetime(2026, 11, 13, 12, tzinfo=UTC)
    grant = {"from": start, "until": start + timedelta(days=1), "limits": {"max_orders": 2}}
    at = lambda h: (start + timedelta(hours=h)).isoformat()
    rows = [
        {"order": "t_before", "at": (start - timedelta(hours=1)).isoformat()},
        {"order": "t_a", "at": at(1)},
        {"order": "t_a", "at": at(2)},
        {"order": "t_b", "at": at(3)},
        {"order": "t_c", "at": at(4)},
    ]
    assert first_orders(grant, rows) == ["t_a", "t_b"]


def test_decided_row_without_core_log_line_is_void(ws, run):
    autopilot_order(ws, run)
    order, q = waiting_stop(ws, run, {"title": "Typo", "tag": "routine"})
    store = Store(ws)
    with store.locked():
        store.journal_append(
            {
                "type": "decided",
                "order": order,
                "q": q,
                "answer": "Continue",
                "by": "agent:factory",
                "why": "x",
            }
        )
    assert run("next", order)["step"] == "wait"
    core(ws, "log", order, "Decided by agent:factory · x", "--by", "agent:factory")
    assert run("next", order)["step"] == "start-crew"


def test_decision_stays_valid_after_the_grant_expires(ws, run, monkeypatch):
    from datetime import UTC, datetime, timedelta

    autopilot_order(ws, run)
    order, q = waiting_stop(ws, run, {"title": "Typo", "tag": "routine"})
    run("decide", order, q, "--answer", "Continue", "--why", "ok")
    monkeypatch.setenv("FACTORY_NOW", (datetime.now(UTC) + timedelta(days=30)).isoformat())
    assert run("next", order)["step"] == "start-crew"


def test_decided_row_before_the_grant_never_counts(ws, run):
    order, q = waiting_stop(ws, run, {"title": "Typo", "tag": "routine"})
    store = Store(ws)
    with store.locked():
        store.journal_append(
            {
                "type": "decided",
                "order": order,
                "q": q,
                "answer": "Continue",
                "by": "agent:factory",
                "why": "x",
            }
        )
    core(ws, "log", order, "Decided by agent:factory · x", "--by", "agent:factory")
    autopilot_order(ws, run)
    assert run("next", order)["step"] == "wait"


def test_cant_undo_is_derived_from_a_fixed_action_list_not_only_the_agents_tag(ws, run):
    """#681: an item whose words name a final action (send, publish, delete, pay, deploy …) is cant-undo whatever the
    agent tagged: the stop is refused until it says so, and autopilot never decides it (an old frozen file too)."""
    from orch_factory import autopilot, irreversible

    assert (
        irreversible.derived_tag({"title": "Send the newsletter to 400 customers", "tag": "taste"}, "build")
        == "cant-undo"
    )
    assert (
        irreversible.derived_tag({"title": "Remove the extra margin", "tag": "routine"}, "build") == "routine"
    )
    assert irreversible.derived_tag({"title": "Typo", "tag": "routine"}, "ship") == "cant-undo"
    order, _ = started(ws, run)
    run("next", order)
    finish_crew(ws, run, order, "booking-form")
    refused = run(
        "stop",
        order,
        "--file",
        "-",
        data=stop_file("build", {"title": "Publish the page", "tag": "taste"}),
        code=2,
    )
    assert refused["code"] == "not_allowed" and "Publish the page" in refused["error"]
    q = ask_stop(ws, run, order, "build", {"title": "Publish the page", "tag": "cant-undo"})
    assert q
    entry = {
        "data": {"stage": "build", "items": [{"title": "Delete the old export", "tag": "taste"}]},
        "n": 1,
    }
    with pytest.raises(Refused, match="cannot be undone"):
        autopilot.check(entry, "Continue", [], None)


def test_crew_tickets_are_plain_sub_tickets_factory_still_finds(ws, run):
    """ORCH-29: the person's Start only tells the manager agent to go; core holds no start check on crew tickets.
    `crew add` makes a plain sub-ticket, and Factory finds it again by order, parent and task (a second add reuses it)."""
    order, _q = started(ws, run)
    first = run("crew", "add", order, "booking-form")
    calls = [json.loads(x) for x in (ws / "calls.jsonl").read_text().splitlines()]
    new = [c["args"] for c in calls if c["args"][:2] == ["ticket", "new"] and "--parent" in c["args"]]
    assert new and not any(a.startswith("--start-requires") for a in new[-1])
    again = run("crew", "add", order, "booking-form")
    assert first["created"] is True and again == {**first, "created": False}


def test_used_time_is_measured_from_cores_record_and_waiting_never_counts(ws, run):
    """#681: `next` measures the order's agent time from core's record (gaps between events, each at most 5 min, so a
    session idle for hours counts 5 min) and caches it for the page; an unreadable record keeps the cache."""
    from datetime import UTC, datetime, timedelta

    from orch_factory import measure

    order, _ = started(ws, run)
    t0 = datetime(2026, 11, 15, 8, 0, tzinfo=UTC)
    at = lambda m: (t0 + timedelta(minutes=m)).isoformat().replace("+00:00", "Z")
    (ws / "record.json").write_text(
        json.dumps(
            {
                order: [
                    {"at": at(0), "run": "r_a"},
                    {"at": at(3), "run": "r_a"},
                    {"at": at(183), "run": "r_a"},  # 3 + 5 (idle 3 h)
                    {"at": at(10), "run": "r_b"},
                    {"at": at(12), "run": "r_b"},  # another run: 2
                ]
            }
        )
    )
    assert measure.active_minutes(ws, [order]) == 10
    run("next", order)
    assert core(ws, "ticket", "show", order)["ext"]["factory"]["budget"]["active_min_used"] == 10
    (ws / "fail-record").write_text("")
    assert measure.active_minutes(ws, [order]) is None
    run("next", order)
    assert core(ws, "ticket", "show", order)["ext"]["factory"]["budget"]["active_min_used"] == 10  # kept


def test_unmeasured_budget_refuses_crew_start(ws, run):
    """#681 review: crew start refuses when the record can't be measured (the synced cache never decides)."""
    order, _ = started(ws, run)
    run("next", order)
    run("crew", "add", order, "booking-form")
    (ws / "fail-record").write_text("")
    refused = run("crew", "start", order, "booking-form", code=2)
    assert refused["code"] == "not_available" and "record" in refused["error"]
    assert not (ws / "runs.jsonl").exists()


def test_a_partial_record_is_never_counted_as_the_whole(ws, run, monkeypatch):
    """Security review: a page with `unavailable` runs, or more pages than measure reads, gives None (unknown)."""
    from orch_factory import measure

    pages = iter([{"items": [], "next": None, "unavailable": [{"run": "r_x", "status": "tampered"}]}])
    monkeypatch.setattr(measure.orchcli, "call", lambda *a, **k: next(pages))
    assert measure.active_minutes(ws, ["t_000001"]) is None
    monkeypatch.setattr(measure.orchcli, "call", lambda *a, **k: {"items": [], "next": "c_more"})
    assert measure.active_minutes(ws, ["t_000001"]) is None


def test_per_day_limit_only_warns_and_never_blocks(ws, run):
    """Owner 15 Nov: a reached per-day limit shows a plain warning on the page data and the needs view; autopilot keeps
    deciding (nothing is refused). Only work done today counts."""
    from datetime import UTC, datetime, timedelta

    from orch_factory import autopilot, orchcli, pageapi, view

    now = datetime.now(UTC)
    if (now - timedelta(minutes=15)).astimezone().date() != now.astimezone().date():
        pytest.skip("the 15-minute window crosses local midnight; 'today' would cut it")
    a, _ = autopilot_order(ws, run, active_min_per_day=10)
    store = Store(ws)
    at = lambda m: (now - timedelta(minutes=m)).isoformat().replace("+00:00", "Z")
    (ws / "record.json").write_text(
        json.dumps({a: [{"at": at(8), "run": "r_a"}, {"at": at(4), "run": "r_a"}]})
    )
    status = autopilot.day_status(ws, store, orchcli.tickets(ws))
    assert (
        status == {"limit": 10, "used": 4, "reached": False} and "keeps going" not in view.view(ws)["notice"]
    )
    (ws / "record.json").write_text(
        json.dumps({a: [{"at": at(m), "run": "r_a"} for m in (14, 10, 6, 2)]})  # 4 + 4 + 4 = 12 min
    )
    status = autopilot.day_status(ws, store, orchcli.tickets(ws))
    assert status["used"] == 12 and status["reached"]
    home = pageapi.home(ws)
    assert "keeps going" in home["day_limit"]["warning"] and "10 min a day" in home["day_limit"]["warning"]
    v = view.view(ws)
    assert "keeps going" in v["notice"] and v["notice_tone"] == "warn"
    assert any(b.get("title") == "Heads-up" for b in v["blocks"])
    old = {
        a: [
            {"at": (now - timedelta(days=2, minutes=m)).isoformat().replace("+00:00", "Z"), "run": "r_a"}
            for m in (14, 10, 6, 2)
        ]
    }
    (ws / "record.json").write_text(json.dumps(old))
    assert (
        autopilot.day_status(ws, store, orchcli.tickets(ws))["used"] == 0
    )  # yesterday's work does not count


def _plain_question(ws, order, text):
    q = core(ws, "ask", order, text)
    assert q["kind"] is None
    return q["id"]


def test_old_plain_questions_close_when_the_step_they_ask_about_is_done(ws, run):
    order = run("idea", "Booking page")["order"]
    draft_q = _plain_question(ws, order, "Who uses it?")
    p = run("propose", order, "--file", "-", data=run_proposal())["question"]
    core(ws, "answer", order, p, "Start", "--by", "human:anna")
    later_q = _plain_question(ws, order, "Mark the build steps Done?")
    run("next", order)  # consumes Start: the draft's question is closed, the newer one is not
    qs = {q["id"]: q for q in core(ws, "ticket", "show", order)["questions"]}
    assert qs[draft_q]["answer"].startswith("Taken back: ") and qs[draft_q]["answered_by"] == "agent:factory"
    assert qs[later_q]["answer"] is None
    finish_crew(ws, run, order, "booking-form")
    stop_q = ask_stop(ws, run, order, "build")
    core(ws, "answer", order, stop_q, "Send back", "--by", "human:anna")
    run("next", order)
    assert {q["id"]: q for q in core(ws, "ticket", "show", order)["questions"]}[later_q]["answer"] is None
    q2 = ask_stop(ws, run, order, "build")
    core(ws, "answer", order, q2, "Continue", "--by", "human:anna")
    run("next", order)
    qs = {q["id"]: q for q in core(ws, "ticket", "show", order)["questions"]}
    assert qs[later_q]["answer"].startswith("Taken back: ")
    assert (
        qs[p]["answer"] == "Start" and qs[stop_q]["answer"] == "Send back"
    )  # Factory's own questions are untouched


def test_stop_item_preview_address(ws, run):
    order, _ = started(ws, run)
    run("next", order)
    base = {"title": "Typo", "tag": "routine", "recommend": "Continue"}
    for bad in (
        "javascript:alert(1)",
        "file:///etc/passwd",
        "http://a b/",
        "http://x/" + "a" * 300,
        "http://a\n",
    ):
        refused = run("stop", order, "--file", "-", data=stop_file("build", {**base, "preview": bad}), code=2)
        assert refused["code"] == "invalid", bad
    ok = {**base, "preview": "http://127.0.0.1:5173/"}
    assert run("stop", order, "--file", "-", data=stop_file("build", ok))["question"]


def test_start_text_keeps_the_shape_the_home_card_reads():
    """Dashboard Home shows a Factory start question as title, goal, time and cap (ORCH-60) by reading this text
    (DashHelpers.factoryStart in dashboard/web/helpers.js uses these same patterns): keep both in step."""
    from orch_factory import render

    p = json.loads((CONTRACTS / "examples/factory-proposal/valid-run.json").read_text())
    text = render.start_text(p, 1)
    m = re.match(r"^Start '(.+?)'\? ~([^.]+?)\. Goal: (.+?)\. Done means: ", text, re.DOTALL)
    assert m, text[:200]
    assert m.group(1) == render.clean(p["title"])
    assert m.group(3) == render.clean(p["goal"]).rstrip(". ")
    assert re.search(r"\. Time limit: (.+?) active\. ", text)


# ORCH-277: stages that do not wait for each other run at the same time


def parallel_proposal():
    return run_proposal(
        line=[
            {"stage": "build", "stop": True, "why": "You judge the look."},
            {"stage": "docs", "stop": True, "why": "You read the help text.", "after": []},
            {"stage": "ship", "stop": True, "why": "You decide whether it goes live."},
        ],
        tasks=[
            {
                "slug": "booking-form",
                "title": "Booking form",
                "role": "builder",
                "stage": "build",
                "proves": [0],
            },
            {"slug": "help-text", "title": "Help text", "role": "builder", "stage": "docs"},
            {"slug": "release", "title": "Prepare the release", "role": "builder", "stage": "ship"},
        ],
    )


def test_independent_stages_start_together_and_ship_waits_for_both(ws, run):
    order, _ = started(ws, run, data=parallel_proposal())
    step = run("next", order)
    assert step["step"] == "start-crew" and step["stage"] == "build"
    run("crew", "add", order, "booking-form")
    run("crew", "start", order, "booking-form")
    step = run("next", order)  # build's crew works: docs does not wait for it
    assert step["step"] == "start-crew" and step["stage"] == "docs"
    run("crew", "add", order, "help-text")
    run("crew", "start", order, "help-text")
    d = flow.derive(ws, Store(ws), core(ws, "ticket", "show", order))
    assert d["stages"] == ["build", "docs"]
    assert [x["state"] for x in d["line"]] == ["doing", "doing", "todo"]
    # a stop of build waits for you; docs still goes on
    edit(ws, run("crew", "add", order, "booking-form")["ticket"], lambda t: t.update(status="done"))
    q = ask_stop(ws, run, order, "build")
    edit(ws, run("crew", "add", order, "help-text")["ticket"], lambda t: t.update(status="done"))
    refused = run("stop", order, "--file", "-", data=stop_file("docs"), code=2)
    assert "One question at a time" in refused["error"]
    core(ws, "answer", order, q, "Continue", "--by", "human:anna")
    assert run("next", order)["stage"] == "docs"  # ship still waits for docs
    q = ask_stop(ws, run, order, "docs")
    core(ws, "answer", order, q, "Continue", "--by", "human:anna")
    step = run("next", order)
    assert step["step"] == "start-crew" and step["stage"] == "ship"


def test_a_crew_of_another_stage_starts_while_a_stop_waits(ws, run):
    order, _ = started(ws, run, data=parallel_proposal())
    run("next", order)
    finish_crew(ws, run, order, "booking-form")
    ask_stop(ws, run, order, "build")
    step = run("next", order)
    assert step["step"] == "start-crew" and step["stage"] == "docs"
    run("crew", "add", order, "help-text")
    run("crew", "start", order, "help-text")
    assert run("next", order)["step"] == "wait"


def test_without_after_the_line_stays_one_stage_at_a_time(ws, run):
    order, _ = started(ws, run)
    d = flow.derive(ws, Store(ws), core(ws, "ticket", "show", order))
    assert d["stages"] == ["build"] and [x["state"] for x in d["line"]] == ["doing", "todo"]


def test_a_stage_can_only_wait_for_earlier_stages(ws, run):
    order = run("idea", "Booking page")["order"]
    bad = json.loads(parallel_proposal())
    bad["line"][0]["after"] = ["docs"]
    refused = run("propose", order, "--file", "-", data=json.dumps(bad).encode(), code=2)
    assert "only wait for stages before it" in refused["error"]


def test_a_sent_back_stage_is_not_hidden_by_another_running_stage(ws, run):
    order, _ = started(ws, run, data=parallel_proposal())
    run("next", order)
    form = finish_crew(ws, run, order, "booking-form")
    q = ask_stop(ws, run, order, "build")
    run("crew", "add", order, "help-text")
    run("crew", "start", order, "help-text")  # docs runs
    core(ws, "answer", order, q, "Send back", "--by", "human:anna")
    edit(ws, form, lambda t: t.update(status="open"))  # the manager reopened the form for the rework
    step = run("next", order)
    assert step["step"] == "start-crew" and step["stage"] == "build" and step["comments"]


def test_stop_text_plain_words_and_suggestion_is_a_button():
    from orch_factory import render

    items = [
        {"title": "Typo", "tag": "routine", "recommend": "Continue"},
        {"title": "Colour", "tag": "routine", "recommend": "Looks good"},
        {"title": "Send it", "tag": "cant-undo"},
    ]
    text = render.stop_text({"stage": "build", "items": items}, 1)
    assert "Typo (suggested: Continue)" in text and "Colour;" in text  # a made-up button name is dropped
    assert "Send it (can't be undone)" in text
    assert not any(t in text for t in ("routine", "cant-undo", "Looks good"))


def test_stop_question_asked_under_the_old_words_still_matches():
    from orch_factory import authority, render

    data = {"stage": "build", "items": [{"title": "Typo", "tag": "routine", "recommend": "Looks good"}]}
    old = (render.earlier_stop_text(data, 1), list(render.STOP_OPTIONS))
    new = render.render("factory:stop", data, 1)
    assert "(routine, suggested: Looks good)" in old[0] and old != new
    assert authority.asked_as_frozen({"text": old[0], "options": old[1]}, "factory:stop", data, 1, *new)


@pytest.mark.parametrize("how", ["review", "waiting", "question"])
def test_next_waits_for_a_started_crew_that_only_waits(ws, run, how):
    """#1607: the stage's crew was started and its ticket now waits for a person (Review, waiting, a question):
    `next` says wait with the crew ticket instead of start-crew again, so the manager is not woken in a loop."""
    order, _ = started(ws, run)
    run("next", order)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    run("crew", "start", order, "booking-form")
    if how == "question":
        edit(
            ws,
            tid,
            lambda t: t.update(status="active", questions=[{"id": "q1", "text": "Which?", "answer": None}]),
        )
    else:
        edit(ws, tid, lambda t: t.update(status=how))
    step = run("next", order)
    assert step["step"] == "wait" and step["waiting_for"] == "crew" and step["tickets"] == [tid]
    edit(
        ws, tid, lambda t: t.update(status="open", questions=[])
    )  # nothing waits: its helper is started again
    assert run("next", order)["step"] == "start-crew"


def test_a_newer_change_takes_back_the_older_one(ws, run):
    """#1007: a second change leaves one open change question; the first is taken back and never counts."""
    order, _ = started(ws, run)
    run("next", order)
    first = run("change", order, "--file", "-", data=change_file())["question"]
    second = run("change", order, "--file", "-", data=change_file(adds_min=40))["question"]
    qs = {q["id"]: q for q in core(ws, "ticket", "show", order)["questions"]}
    assert qs[first]["answer"].startswith("Taken back:") and qs[first]["answered_by"] == "agent:factory"
    assert qs[second]["answer"] is None
    assert [q["id"] for q in run("show", order)["questions"] if q["kind"] == "factory:change"] == [second]
    run("change", order, "--file", "-", data=change_file(adds_min=40))  # the same change again: nothing more
    assert sum(q["answer"] is None for q in core(ws, "ticket", "show", order)["questions"]) == 1


def test_a_crew_ticket_tells_its_agent_to_use_the_workspace_look_by_default(ws, run):
    """#952: built apps use the workspace's own branding unless the order says otherwise; the agent reads the look
    itself with plain orch commands, so a later change of the look counts."""
    order, _ = started(ws, run)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    note = core(ws, "ticket", "show", tid)["note"]
    assert note == flow.CREW_NOTE
    assert "orch look show" in note and "orch look list" in note and "What the order says wins" in note


def test_a_ticket_with_a_null_ext_never_breaks_grants_or_the_page(ws):
    """ORCH-3796: t.get('ext', {}).get('factory', {}) failed on ext: null and ext.factory: null; in grants it failed
    the whole watcher pass for every order."""
    from orch_factory import autopilot, pageapi
    from orch_factory.store import factory_ext

    odd = [
        {"id": "t_null01", "ext": None},
        {"id": "t_null02", "ext": {"factory": None}},
        {"id": "t_null03", "ext": {"factory": "x"}},
    ]
    assert [factory_ext(t) for t in odd] == [{}, {}, {}]
    assert autopilot.grants(Store(ws), odd, []) == []
    assert autopilot.day_status(ws, Store(ws), odd, []) is None
    assert pageapi._order_tickets(odd) == []
