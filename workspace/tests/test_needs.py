"""orch needs: core rows from tickets and services, add-on pulls with cache."""

import json
import os
import time
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator
from test_addons import install, make_addon, uv_calls  # noqa: F401  (fixture)

from orch import addons, tickets
from orch import needs as needs_mod
from orch.needs import _option_labels
from orch.needs import needs as compute

SCHEMA = json.loads(
    (__import__("pathlib").Path(__file__).resolve().parents[2] / "contracts/needs.schema.json").read_text(
        encoding="utf-8"
    )
)

NEEDS_MAIN = """\
import json, os, sys, time
from pathlib import Path
root = Path(os.environ["ORCH_ROOT"])
if sys.argv[1:2] == ["needs"]:
    mode = (root / "mode.txt").read_text().strip() if (root / "mode.txt").exists() else "ok"
    if mode == "during-core":
        (root / "addon-started").touch()
    if mode == "slow":
        time.sleep(5)
    if mode == "late":  # later than FAST_BUDGET, within PULL_TIMEOUT
        time.sleep(1.2)
    if mode == "spawns":  # starts a child of its own (as Factory runs orch ticket list), then hangs
        import subprocess
        kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        (root / "kid.pid").write_text(str(kid.pid))
        time.sleep(30)
    if mode == "umlaut":
        row = dict(json.loads((root / "rows.json").read_text())[0], text="Grüße")
        print(json.dumps([row], ensure_ascii=False))
        sys.exit(0)
    if mode == "broken":
        print("not json")
        sys.exit(1)
    rows = json.loads((root / "rows.json").read_text())
    print(json.dumps(rows))
"""


def _ticket(run, title="Invoice export"):
    return json.loads(run("ticket", "new", title, "--json")[1])["id"]


def _rows(run):
    code, out, err = run("needs", "--json")
    assert code == 0, err
    rows = json.loads(out)
    assert list(Draft202012Validator(SCHEMA).iter_errors(rows)) == []
    return rows


def test_nothing_needs_you(proj, run):
    assert run("init")[0] == 0
    assert _rows(run) == []
    assert run("needs")[1].startswith("Nothing needs you.")


def test_open_question_row_and_answered_one_gone(proj, run):
    run("init")
    tid = _ticket(run)
    run("ask", tid, "Send it now?", "--option", "Yes", "--option", "No", "--recommended", "Yes")
    (row,) = _rows(run)
    assert row["id"] == f"core:q:{tid}:q1" and row["kind"] == "question" and row["tone"] == "needs-you"
    assert row["answer"].pop("digest") == tickets.question_digest(tickets.load(proj, tid)["questions"][0])
    assert row["answer"] == {
        "question": "q1",
        "options": ["Yes", "No"],
        "labels": ["Yes", "No"],
        "recommended": "Yes",
    }
    assert "Needs you (1)" in run("needs")[1]
    run("answer", tid, "q1", "Yes")
    assert _rows(run) == []


def _overdue(proj, tid):
    """A time wait whose time has passed (`orch wait` takes only a coming one)."""
    p = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t["status"], t["waiting_on"] = "waiting", {"kind": "time", "until": "2020-01-01T00:00:00Z"}
    p.write_text(json.dumps(t), encoding="utf-8")


def test_overdue_time_wait_and_future_wait(proj, run):
    run("init")
    late, later = _ticket(run, "Late"), _ticket(run, "Later")
    _overdue(proj, late)
    assert run("wait", later, "--until", "2999-01-01T00:00:00Z")[0] == 0
    (row,) = _rows(run)
    assert row["id"] == f"core:wait:{late}" and row["kind"] == "overdue-wait" and row["tone"] == "warn"
    assert row["text"] == "Wake time passed and no helper started. Continue starts it."


def test_overdue_wait_of_other_kind(proj, run):
    run("init")
    tid = _ticket(run)
    p = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t["status"], t["waiting_on"] = (
        "waiting",
        {"kind": "external", "ref": "Acme IT", "until": "2020-01-01T00:00:00Z"},
    )
    p.write_text(json.dumps(t), encoding="utf-8")
    (row,) = _rows(run)
    assert row["id"] == f"core:wait:{tid}" and "external Acme IT" in row["text"]


def test_order_needs_you_then_bad_then_warn_and_no_silent_row(proj, run):
    run("init")
    a, b = _ticket(run, "A"), _ticket(run, "B")
    _overdue(proj, a)
    run("ask", b, "Which?")
    assert [r["tone"] for r in _rows(run)] == ["needs-you", "warn"]
    assert all(r["kind"] != "silent" for r in _rows(run))


# ---- add-on pulls ----------------------------------------------------------------------------------


def _row(name="hello", key="x", **kw):
    r = {
        "id": f"{name}:{key}",
        "source": name,
        "kind": f"{name}:thing",
        "ticket": None,
        "title": "Thing",
        "text": "Look at this",
        "tone": "warn",
        "since": "2026-11-05T08:00:00Z",
    }
    r.update(kw)
    return r


@pytest.fixture
def na(proj, run, tmp_path, monkeypatch, request):
    request.getfixturevalue("uv_calls")
    folder = make_addon(tmp_path / "n", extra="needs = true")
    (folder / "src/orch_hello/__main__.py").write_text(NEEDS_MAIN, encoding="utf-8")
    monkeypatch.syspath_prepend(str(folder / "src"))
    monkeypatch.setenv("PYTHONPATH", str(folder / "src"))
    monkeypatch.setattr(addons, "_entry_points", lambda: {"hello": "orch_hello"})
    assert run("init")[0] == 0
    install(run, folder)
    (proj / "rows.json").write_text(json.dumps([_row()]), encoding="utf-8")
    spawned = []
    monkeypatch.setattr(needs_mod, "_spawn_refresh", lambda root, name: spawned.append(name) or True)
    # the first answer (no saved one yet) is waited for up to PULL_TIMEOUT: on a busy Windows runner the
    # add-on's Python alone took over 2 s and its rows came as needs-unavailable (ORCH-3900). The tests of a
    # late add-on have a saved answer and are held to FAST_BUDGET, not to this.
    monkeypatch.setattr(needs_mod, "PULL_TIMEOUT", 30)
    monkeypatch.setattr(needs_mod, "FRESH_FOR", 0)  # asked every time; the tests of ORCH-5741 below set it
    return SimpleNamespace(folder=folder, spawned=spawned)


@pytest.fixture
def asked(na, monkeypatch):
    """The add-ons a needs starts a process for, with an answer that stands for a minute."""
    monkeypatch.setattr(needs_mod, "FRESH_FOR", 60)
    monkeypatch.setattr(needs_mod, "FAST_BUDGET", 30)  # heard however busy the machine is
    started = []
    real = needs_mod._Pull.start
    monkeypatch.setattr(needs_mod._Pull, "start", lambda self: started.append(self.name_) or real(self))
    return started


def test_asked_twice_in_a_row_starts_no_addon_process_the_second_time(na, asked, proj):
    """ORCH-5741: 12,578 `orch needs` a day started one process per add-on each time."""
    first = compute(proj)
    assert asked == ["hello"] and [r["id"] for r in first] == ["hello:x"]
    assert compute(proj) == first
    assert asked == ["hello"] and na.spawned == []


def test_an_answer_past_its_time_is_asked_again(na, asked, proj, monkeypatch):
    compute(proj)
    old = time.time() - 61
    os.utime(proj / ".orch/run/needs-cache/hello.asked", (old, old))
    (proj / "rows.json").write_text(json.dumps([_row(key="new")]), encoding="utf-8")
    assert [r["id"] for r in compute(proj)] == ["hello:new"]


@pytest.mark.parametrize(
    "what", ["own file", "own folder", "ticket with its data", "ticket it names", "command"]
)
def test_a_change_the_answer_is_about_asks_the_addon_at_once(na, asked, proj, run, what):
    tid, other = _ticket(run, "Named"), _ticket(run, "Other")
    own = proj / ".orch" / "addons" / "hello" / "data"
    own.mkdir(parents=True)
    (own / "state.json").write_text("{}")
    (proj / "rows.json").write_text(json.dumps([_row(ticket=tid)]), encoding="utf-8")
    time.sleep(0.05)  # what was written before is before
    compute(proj)
    run("log", other, "a note on a ticket it does not speak of")
    compute(proj)
    assert asked == ["hello"]
    if what == "own file":
        (own / "state.json").write_text('{"a": 1}')
    elif what == "own folder":
        (own / "state.json").unlink()
    elif what == "ticket with its data":
        p = proj / ".orch" / "tickets" / f"{other}.json"
        p.write_text(json.dumps({**json.loads(p.read_text(encoding="utf-8")), "ext": {"hello": {}}}))
    elif what == "ticket it names":
        run("log", tid, "a note")
    else:
        assert run("hello", "done-with-it")[0] is not None
    compute(proj)
    assert asked == ["hello", "hello"]


def test_a_late_addon_is_refreshed_once_not_on_every_look(na, asked, proj, monkeypatch):
    """An add-on that answers late was asked by a new background process on every look."""
    monkeypatch.setattr(needs_mod, "FAST_BUDGET", 0.6)
    compute(proj)
    (proj / ".orch/run/needs-cache/hello.asked").unlink()
    (proj / "mode.txt").write_text("late")
    compute(proj)
    assert na.spawned == ["hello"]
    assert needs_mod.refresh(proj, "hello") is True
    compute(proj)
    assert na.spawned == ["hello"]


def test_a_failed_answer_is_never_kept(na, asked, proj):
    (proj / "mode.txt").write_text("broken")
    compute(proj)
    compute(proj)
    assert asked == ["hello", "hello"]


def test_addon_rows_are_added_and_cached(na, proj, run):
    rows = _rows(run)
    assert [r["id"] for r in rows] == ["hello:x"] and rows[0]["stale"] is False
    assert (proj / ".orch/run/needs-cache/hello.json").is_file()


def test_an_addon_row_on_a_parked_ticket_waits_with_it(na, proj, run):
    """ORCH-2431: a parked ticket gives no row, an add-on's neither; brought back, the row is there again."""
    tid = _ticket(run, "Parked")
    (proj / "rows.json").write_text(json.dumps([_row(), _row(key="y", ticket=tid)]), encoding="utf-8")
    assert run("ticket", "status", tid, "ready")[0] == 0
    assert [r["id"] for r in _rows(run)] == ["hello:x", "hello:y"]
    assert run("ticket", "wait", tid, "--on", "external:later")[0] == 0
    assert [r["id"] for r in _rows(run)] == ["hello:x"]
    assert run("ticket", "wait", tid, "--clear")[0] == 0
    assert [r["id"] for r in _rows(run)] == ["hello:x", "hello:y"]


def test_slow_addon_with_an_old_saved_answer_gives_it_stale_fast(na, proj, run):
    _rows(run)
    cache = proj / ".orch/run/needs-cache/hello.json"
    old = time.time() - needs_mod.STALE_AFTER - 60
    os.utime(cache, (old, old))
    (proj / "mode.txt").write_text("slow")
    t0 = time.monotonic()
    rows = compute(proj)
    assert time.monotonic() - t0 < needs_mod.FAST_BUDGET + 0.8
    assert [(r["id"], r["stale"]) for r in rows] == [("hello:x", True)]
    assert na.spawned == ["hello"]  # a fresh answer is fetched in the background


def test_late_addon_answers_from_its_fresh_saved_answer_and_refreshes(na, proj, run):
    """ORCH-603: an add-on later than FAST_BUDGET does not hold needs up; its saved answer (fresh) is shown as
    up to date, and one background refresh saves the new answer for the next call."""
    _rows(run)
    (proj / "rows.json").write_text(json.dumps([_row(key="new")]), encoding="utf-8")
    (proj / "mode.txt").write_text("late")
    rows = compute(proj)
    # "hello:x" is the saved answer: a call that had waited for the add-on would show "hello:new". No
    # stopwatch here: on loaded Windows runners the call took 1.8 and 2.0 s against a limit of 1.1 s
    # (ORCH-4837, merge queue groups of 22 and 23 Dec), as in the next test (ORCH-2395)
    assert [(r["id"], r["stale"]) for r in rows] == [("hello:x", False)]
    assert na.spawned == ["hello"]
    assert needs_mod.refresh(proj, "hello") is True  # what the detached `orch needs --refresh-addon` does
    saved = json.loads((proj / ".orch/run/needs-cache/hello.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in saved] == ["hello:new"]
    assert not (proj / ".orch/run/needs-cache/hello.refreshing").exists()


def test_an_addon_that_was_late_is_not_waited_for_the_next_time(na, proj, run, monkeypatch):
    """ORCH-2289: at 10,000 tickets one add-on answered late on every call, so every `orch needs` waited the
    whole FAST_BUDGET for it, stopped it and started a refresh anyway. Now the call after a late one shows the
    saved answer at once; the refresh asks it, and a quick answer there puts it back in line."""
    _rows(run)
    (proj / "mode.txt").write_text("late")
    compute(proj)  # late: remembered
    started = []
    real = needs_mod._Pull.start
    monkeypatch.setattr(needs_mod._Pull, "start", lambda self: started.append(self.name_) or real(self))
    rows = compute(proj)
    assert [(r["id"], r["stale"]) for r in rows] == [("hello:x", False)]
    # never started in line, so there is nothing it could wait for; refreshed behind. No stopwatch here: on a
    # loaded runner the call alone took 0.54 s against a limit of 0.5 s (ORCH-2395, run 46063443606)
    assert started == [] and na.spawned == ["hello", "hello"]
    assert needs_mod.refresh(proj, "hello") is True  # still slow (1.2 s): stays out of line
    started.clear()  # the refresh's own asking
    assert compute(proj) and started == []
    (proj / "rows.json").write_text(json.dumps([_row(key="new")]), encoding="utf-8")
    (proj / "mode.txt").write_text("ok")
    monkeypatch.setattr(needs_mod, "FAST_BUDGET", 30)  # "quick" on any machine, however busy
    assert needs_mod.refresh(proj, "hello") is True  # quick again: asked in line from now on
    started.clear()
    assert [r["id"] for r in compute(proj)] == ["hello:new"] and started == ["hello"]


def test_a_late_addon_whose_refresh_fails_is_asked_in_line_again(na, proj, run, monkeypatch):
    _rows(run)
    (proj / "mode.txt").write_text("late")
    compute(proj)
    (proj / "mode.txt").write_text("broken")
    assert needs_mod.refresh(proj, "hello") is False
    # asked in line again, and its bad answer is heard however busy the machine is: on a loaded runner the
    # add-on's start alone took longer than FAST_BUDGET and it counted as late once more (ORCH-2395)
    monkeypatch.setattr(needs_mod, "FAST_BUDGET", 30)
    assert [(r["id"], r["stale"]) for r in compute(proj)] == [("hello:x", True)]  # asked: answer not good


def test_first_answer_is_waited_for_without_a_saved_one(na, proj, run, monkeypatch):
    (proj / "mode.txt").write_text("late")  # 1.2 s: later than FAST_BUDGET
    # the long wait holds on a loaded runner too: there the start plus the 1.2 s passed 3 s (ORCH-2395)
    monkeypatch.setattr(needs_mod, "PULL_TIMEOUT", 30)
    rows = compute(proj)
    assert [(r["id"], r["stale"]) for r in rows] == [("hello:x", False)] and na.spawned == []


def test_addons_are_asked_while_the_core_rows_are_made(na, proj, run, monkeypatch):
    # Check real child progress while core_rows is running, independent of Python startup
    # and filesystem latency on Windows. The deadline only bounds a broken/serial implementation.
    (proj / "mode.txt").write_text("during-core")
    real = needs_mod.core_rows

    def core_while_addon_runs(root):
        deadline = time.monotonic() + 10
        while not (root / "addon-started").exists():
            assert time.monotonic() < deadline, "add-on did not run alongside core_rows"
            time.sleep(0.01)
        return real(root)

    monkeypatch.setattr(needs_mod, "core_rows", core_while_addon_runs)
    rows = compute(proj)
    assert [(r["id"], r["stale"]) for r in rows] == [("hello:x", False)] and na.spawned == []


def test_refresh_command_saves_the_answer_and_prints_nothing(na, proj, run):
    code, out, _ = run("needs", "--refresh-addon", "hello")
    assert code == 0 and "Needs you" not in out and "Nothing needs you" not in out
    saved = json.loads((proj / ".orch/run/needs-cache/hello.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in saved] == ["hello:x"]
    assert run("needs", "--refresh-addon", "nope")[0] == 0  # not an add-on with needs: nothing


@pytest.mark.skipif(os.name == "nt", reason="process groups: POSIX; Windows stops the tree with taskkill /T")
def test_a_late_addon_is_stopped_with_what_it_started(na, proj, run):
    _rows(run)
    (proj / "mode.txt").write_text("spawns")
    assert [r["id"] for r in compute(proj)] == ["hello:x"]
    pid = int((proj / "kid.pid").read_text()) if (proj / "kid.pid").exists() else None
    if pid is None:  # the add-on was stopped before it started its child: nothing left behind either
        return
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    pytest.fail("the add-on's own child kept running")


def test_non_ascii_rows_come_through(na, proj, run):
    (proj / "mode.txt").write_text("umlaut")
    assert [r["text"] for r in compute(proj)] == ["Grüße"]


def test_two_callers_at_once_start_one_refresh(proj, monkeypatch):
    import threading

    started = []
    monkeypatch.delenv("ORCH_NO_NEEDS_REFRESH", raising=False)
    monkeypatch.setattr(needs_mod.subprocess, "Popen", lambda *a, **k: started.append(a[0]))
    go = threading.Barrier(8)
    results = []

    def call():
        go.wait()
        results.append(needs_mod._spawn_refresh(proj, "hello"))

    threads = [threading.Thread(target=call) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(started) == 1 and results.count(True) == 1


def test_refresh_is_started_once_while_one_runs(proj, monkeypatch):
    started = []
    monkeypatch.delenv("ORCH_NO_NEEDS_REFRESH", raising=False)
    monkeypatch.setattr(needs_mod.subprocess, "Popen", lambda *a, **k: started.append(a[0]))
    assert needs_mod._spawn_refresh(proj, "hello") is True
    assert needs_mod._spawn_refresh(proj, "hello") is False  # the mark says one is under way
    assert len(started) == 1 and started[0][-2:] == ["--refresh-addon", "hello"]


def test_a_built_in_addon_is_asked_by_its_own_name(proj, run, monkeypatch, subprocess_home, child_trust):
    """ORCH-2372: an add-on built into orch (run = "orch") was asked with plain `orch needs --json`: that
    asked it again, and so on without end, each child in its own process group, so nothing stopped the
    chain. On CI it left dozens of `orch needs` running and slowed every later click-through. It is asked
    as `orch <name> needs --json`, and an `orch needs` under an add-on's needs command asks no add-on."""
    from conftest import turn_on

    assert needs_mod._argv({"name": "relay", "run": "orch"})[-4:] == ["orch", "relay", "needs", "--json"]
    assert needs_mod._argv({"name": "hello", "run": "orch_hello"})[-3:] == ["orch_hello", "needs", "--json"]
    assert run("init")[0] == 0
    turn_on(proj, "relay")
    m = addons.active_manifests(proj)["relay"]
    assert m["needs"] and m["run"] == "orch"
    monkeypatch.setattr(needs_mod, "PULL_TIMEOUT", 60)  # a busy machine: the answer counts, not its speed
    # turned on, not connected yet: its own command answers "nothing", so no "did not answer" row either
    assert needs_mod.addon_rows(proj, "relay", m) == []
    started = []
    monkeypatch.setattr(needs_mod._Pull, "start", lambda self: started.append(self.name_))
    monkeypatch.setenv(needs_mod.INSIDE, "1")
    assert needs_mod.needs(proj) == [] and started == []


def test_broken_addon_without_cache_is_one_warn_row(na, proj, run):
    (proj / "mode.txt").write_text("broken")
    rows = _rows(run)
    assert len(rows) == 1 and rows[0]["tone"] == "warn" and rows[0]["stale"] is True
    assert rows[0]["id"] == "hello:needs-unavailable"


def test_invalid_rows_and_impersonation_are_dropped(na, proj, run):
    bad = [
        _row(key="ok"),
        _row(key="b1", source="core"),
        {**_row(key="b2"), "id": "core:q:t_aaaaaa:q1"},
        _row(key="b3", tone="loud"),
        _row(key="b4", text=""),
    ]
    (proj / "rows.json").write_text(json.dumps(bad), encoding="utf-8")
    assert [r["id"] for r in _rows(run)] == ["hello:ok"]


def test_addon_row_for_a_core_question_is_dropped(na, proj, run):
    tid = _ticket(run)
    run("ask", tid, "Try again?", "--option", "Yes")
    dup = _row(
        key="dup", ticket=tid, tone="bad", answer={"question": "q1", "options": ["Yes"], "recommended": None}
    )
    (proj / "rows.json").write_text(json.dumps([dup, _row(key="other")]), encoding="utf-8")
    assert sorted(r["id"] for r in _rows(run)) == sorted([f"core:q:{tid}:q1", "hello:other"])


def test_addon_without_needs_key_is_not_asked(proj, run, tmp_path, monkeypatch, uv_calls):  # noqa: F811
    folder = make_addon(tmp_path / "q")
    (folder / "src/orch_hello/__main__.py").write_text(
        "import os\nopen(os.path.join(os.environ['ORCH_ROOT'], 'asked'), 'w').write('x')\n", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(folder / "src"))
    monkeypatch.setenv("PYTHONPATH", str(folder / "src"))
    monkeypatch.setattr(addons, "_entry_points", lambda: {"hello": "orch_hello"})
    run("init")
    install(run, folder)
    assert _rows(run) == [] and not (proj / "asked").exists()


def test_stopped_background_addon_is_a_row(proj, run, tmp_path, monkeypatch, uv_calls):  # noqa: F811
    folder = make_addon(tmp_path / "b", bg=True)
    monkeypatch.syspath_prepend(str(folder / "src"))
    monkeypatch.setenv("PYTHONPATH", str(folder / "src"))
    monkeypatch.setattr(addons, "_entry_points", lambda: {"hello": "orch_hello"})
    run("init")
    install(run, folder)
    (row,) = _rows(run)
    assert row["id"] == "core:down:hello" and row["tone"] == "bad" and row["cli"] == "orch start"
    assert compute(proj)[0]["id"] == "core:down:hello"
    # ORCH-2149: named as a person reads it, and said once ("core  hello: hello is not running" before)
    assert row["title"] == "Hello" and row["text"].startswith("Hello is not running (last seen ")
    code, out, _ = run("needs")
    line = next(ln for ln in out.splitlines() if "is not running" in ln)
    assert line.split()[:5] == ["add-on", "Hello", "is", "not", "running"]
    assert "core" not in line and "hello" not in line
    assert line.rstrip().endswith("(orch start)")


def test_option_labels_name_card_options_by_title():
    q = {
        "options": ["A", "B"],
        "card": {
            "preview": {
                "type": "options",
                "options": [{"id": "A", "title": "Big button"}, {"id": "B", "title": "B"}],
            }
        },
    }
    assert _option_labels(q) == ["A Big button", "B"]


# ---- an add-on's own tickets (ORCH-603) -------------------------------------------------------------


def test_ticket_list_ext_gives_only_tickets_with_that_addon_data(proj, run):
    run("init")
    a, b, c = _ticket(run, "Order"), _ticket(run, "Plain"), _ticket(run, "Says relay in words")
    assert run("ext", "set", a, "relay", json.dumps({"role": "order"}))[0] == 0
    run("ticket", "status", a, "done")
    code, out, err = run("ticket", "list", "--all", "--ext", "relay", "--json")
    assert code == 0, err
    rows = json.loads(out)
    assert [r["id"] for r in rows] == [a] and rows[0]["ext"]["relay"] == {"role": "order"}
    assert "children" not in rows[0]  # those need every ticket
    assert json.loads(run("ticket", "list", "--ext", "relay", "--json")[1]) == []  # done: only with --all
    assert {b, c} <= {r["id"] for r in json.loads(run("ticket", "list", "--json")[1])}
    assert tickets.list_all(proj, ext="relay")[0]["id"] == a


def test_a_loop_without_a_registry_entry_is_alive_while_its_heartbeat_is_fresh(proj, monkeypatch):
    """ORCH-3906: `python -m orch_monitor run` started by hand: not in running.json, .orch/run/<add-on>/alive
    fresh (the Monitor touches it with every now.json)."""
    import os
    import time

    from orch import services

    monkeypatch.setattr(services, "_services", lambda root: {"monitor": {}})
    monkeypatch.setattr(services, "running", lambda **_: [])
    now = proj / ".orch" / "run" / "monitor" / "alive"
    now.parent.mkdir(parents=True, exist_ok=True)
    now.write_text("", encoding="utf-8")
    (row,) = services.workspace_rows(proj)
    assert row["running"] is True and not any(r["id"] == "core:down:monitor" for r in compute(proj))
    old = time.time() - 600  # the loop stopped writing: really not running
    os.utime(now, (old, old))
    (row,) = services.workspace_rows(proj)
    assert row["running"] is False
    now.unlink()
    (row,) = services.workspace_rows(proj)
    assert row["running"] is False


def test_a_start_hold_over_30_minutes_is_named_until_it_is_lifted(proj, run):
    """ORCH-4047: 38 tickets waited 36 h on "Monitor: Processor overloaded" after the load was fine again."""
    from orch import startask

    run("init")
    old, fresh = _ticket(run, "Old"), _ticket(run, "Fresh")
    for tid in (old, fresh):
        startask.hold(proj, tid, startask.Wait("hello", "Monitor: Processor overloaded.", None))

    def op(t):
        t["waiting_on"]["at"] = "2026-12-10T17:33:00Z"

    tickets.apply_op(proj, old, op, by="human:t")
    (row,) = _rows(run)
    key = tickets.load(proj, old).get("key") or old
    assert row["id"] == f"core:wait:{old}" and row["kind"] == "overdue-wait"
    assert '"Monitor: Processor overloaded."' in row["text"] and "longer than a hold lasts" in row["text"]
    assert row["cli"] == f"orch run start {key}" and row["since"] == "2026-12-10T17:33:00Z"
    assert startask.lift(proj, old, "hello", "fine again")
    assert _rows(run) == []


# ---- ORCH-4076: a release deploy that waits (its card not saved, or a day unanswered) is a row
def _keeper(proj, deploy, role=None):
    from orch import runs

    d = runs.run_dir(proj)
    d.mkdir(parents=True, exist_ok=True)
    (d / "release-keeper.json").write_text(json.dumps({"deploy": deploy}), encoding="utf-8")


def _ago(hours):
    from datetime import UTC, datetime, timedelta

    return (datetime.now(UTC) - timedelta(hours=hours)).isoformat()


def test_a_deploy_card_not_saved_is_a_row_with_its_reason_and_next_try(proj, run):
    assert run("init")[0] == 0
    tid = _ticket(run, "Release keeper")
    assert run("config", "set", "github.release_keeper", tid)[0] == 0
    _keeper(
        proj,
        {
            "n": 80,
            "what": "publish and relay",
            "at": _ago(2),
            "ask_attempts": 2,
            "ask_error": "The deploy question was not saved: A question is one short sentence",
            "ask_next": "2026-12-14T15:00:00+00:00",
        },
    )
    rows = [r for r in _rows(run) if r["kind"] == "release:deploy"]
    assert len(rows) == 1
    r = rows[0]
    assert r["id"] == "core:deploy:80" and r["tone"] == "warn" and r["ticket"] == tid
    assert r["title"] == "Release 80 is not deployed"
    assert "one short sentence" in r["text"] and "15:00 UTC" in r["text"]


def test_a_deploy_waiting_a_day_is_red_also_with_its_card_saved(proj, run):
    assert run("init")[0] == 0
    _keeper(proj, {"n": 80, "what": "relay", "at": _ago(3), "qid": "q4"})
    assert [r for r in _rows(run) if r["kind"] == "release:deploy"] == []  # the card itself is the row
    _keeper(proj, {"n": 80, "what": "relay", "at": _ago(25), "qid": "q4"})
    (r,) = [r for r in _rows(run) if r["kind"] == "release:deploy"]
    assert r["tone"] == "bad" and "answer its deploy card" in r["text"] and r["ticket"] is None
    _keeper(proj, {"n": 80, "what": "relay", "at": _ago(73), "ask_error": "x"})
    (r,) = [r for r in _rows(run) if r["kind"] == "release:deploy"]
    assert r["tone"] == "bad" and "not saved (x)" in r["text"]


def test_no_deploy_row_without_a_waiting_deploy(proj, run):
    assert run("init")[0] == 0
    _keeper(proj, None)
    assert _rows(run) == []
    from orch import runs

    (runs.run_dir(proj) / "release-keeper.json").write_text("not json", encoding="utf-8")
    assert _rows(run) == []


def test_a_merge_card_not_saved_is_a_row_with_its_reason(proj, run):
    from orch import runs
    from orch.releasekeeper import PHASE_CHECKS

    assert run("init")[0] == 0
    tid = _ticket(run, "Release keeper")
    assert run("config", "set", "github.release_keeper", tid)[0] == 0
    rel = {"n": 31, "phase": PHASE_CHECKS, "url": "https://github.com/x/y/pull/9031"}
    rel |= {"card_error": "This ticket is closed.", "card_at": _ago(2)}
    d = runs.run_dir(proj)
    d.mkdir(parents=True, exist_ok=True)

    def rows(release):
        (d / "release-keeper.json").write_text(json.dumps({"release": release}), encoding="utf-8")
        return [r for r in _rows(run) if r["kind"] == "release:merge"]

    (r,) = rows(rel)
    assert r["id"] == "core:merge:31" and r["ticket"] == tid and r["tone"] == "warn"
    assert "This ticket is closed" in r["text"] and rel["url"] in r["text"]
    (r,) = rows({**rel, "n": "30.1", "card_at": _ago(25)})
    assert r["id"] == "core:merge:30.1" and r["tone"] == "bad"
    assert rows({**rel, "phase": "card"}) == []
    assert rows({"n": 31, "phase": PHASE_CHECKS}) == []


def test_a_finished_ticket_wait_nobody_started_is_named(proj, run):
    """ORCH-4802 (core-1): with nothing that starts waiting tickets, the ticket stayed Waiting and no list
    named it."""
    run("init")
    waiting, other = _ticket(run, "Waiting one"), _ticket(run, "Other one")
    code, out, _ = run("wait", waiting, "--on", f"ticket:{other}")
    assert code == 0 and "orch needs" in out and "orch run start" in out
    assert _rows(run) == []  # not over yet
    # something here starts waiting tickets; with nothing that does it is listed at once (ORCH-5105,
    # test_tickets_wait.py)
    assert run("run", "tend", "--wakes")[0] == 0
    assert run("ticket", "status", other, "done", "--summary", "did it")[0] == 0
    assert not [r for r in _rows(run) if r["ticket"] == waiting]  # just over: a watcher may be about to
    p = proj / ".orch" / "tickets" / f"{other}.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t["updated_at"] = "2020-01-01T00:00:00Z"
    p.write_text(json.dumps(t), encoding="utf-8")
    (row,) = [r for r in _rows(run) if r["ticket"] == waiting]
    assert (
        row["kind"] == "overdue-wait"
        and "is Done now" in row["text"]
        and row["cli"].startswith("orch run start")
    )
    Draft202012Validator(SCHEMA).validate([row])


def test_no_stranded_row_while_a_helper_is_coming_and_no_hint_where_waits_are_watched(proj, run, monkeypatch):
    from orch import runs

    run("init")
    waiting, other = _ticket(run, "Waiting one"), _ticket(run, "Other one")
    assert run("run", "tend", "--wakes")[0] == 0
    code, out, _ = run("wait", waiting, "--on", f"ticket:{other}")
    assert code == 0 and "orch run start" not in out
    assert run("ticket", "status", other, "done", "--summary", "did it")[0] == 0
    path = proj / ".orch" / "tickets" / f"{other}.json"
    t = json.loads(path.read_text(encoding="utf-8"))
    t["updated_at"] = "2020-01-01T00:00:00Z"
    path.write_text(json.dumps(t), encoding="utf-8")
    assert [r for r in _rows(run) if r["ticket"] == waiting]
    monkeypatch.setattr(runs, "read", lambda root, tid: {"run": "r1", "renewed_at": "x"})
    monkeypatch.setattr(runs, "state", lambda rec, at=None: "alive")
    assert not [r for r in _rows(run) if r["ticket"] == waiting]


def test_an_ask_running_since_before_a_command_does_not_keep_its_old_rows(na, asked, proj):
    """ORCH-6475 (#6120): a background ask that began before `Got it` answered after it and was saved as
    fresh, so Home showed the warning again until the next rebuild."""
    compute(proj)
    m = addons.active_manifests(proj)["hello"]
    old = needs_mod._Pull(proj, "hello", m)  # asked before the command
    old.start()
    old.join(30)
    (proj / "rows.json").write_text(json.dumps([]), encoding="utf-8")  # the command settled it
    needs_mod.ask_again(proj, "hello")
    needs_mod._settle(proj, "hello", old, None)  # the old answer comes in last
    assert compute(proj) == []


def test_after_a_command_a_late_addon_is_not_answered_from_its_old_rows(na, asked, proj, monkeypatch):
    """ORCH-6475 (#6120): the other way in: an add-on that was late last time was answered from its saved
    rows, also right after its own command had changed them."""
    compute(proj)
    needs_mod._set_late(proj, "hello", True)
    (proj / "rows.json").write_text(json.dumps([]), encoding="utf-8")
    needs_mod.ask_again(proj, "hello")
    monkeypatch.setattr(needs_mod, "FAST_BUDGET", 0)  # as slow as before
    assert compute(proj) == []


def test_a_deploy_handed_to_another_workspace_turns_red_when_it_does_not_arrive(proj):
    """ORCH-6977: asked but not running yet is quiet for a day; a request not sent shows at once."""
    state = proj / ".orch" / "run" / "release-keeper.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    dep = {"n": 31, "what": "relay", "qid": "q7", "by": "Operations", "at": "2026-11-01T00:00:00Z"}

    def rows(extra):
        state.write_text(json.dumps({"deploy": {**dep, **extra}}), encoding="utf-8")
        return needs_mod.deploy_rows(proj, "2026-11-10T12:00:00Z")

    assert rows({"asked": "2026-11-10T00:00:00Z"}) == []
    (late,) = rows({"asked": "2026-11-08T00:00:00Z"})
    assert late["tone"] == "bad" and "Operations was asked" in late["text"]
    (unsent,) = rows({"at": "2026-11-10T11:00:00Z", "send_error": "no answer"})
    assert unsent["tone"] == "warn" and "was not sent (no answer)" in unsent["text"]
