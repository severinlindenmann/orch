"""Before a helper starts, the core asks add-ons with `before_start = true` (before-start.schema.json)."""

import json
import os
import time
from pathlib import Path

import pytest
import test_run_wrap
from jsonschema import Draft202012Validator
from test_addons import install, make_addon, uv_calls  # noqa: F401  (fixture)

from orch import adapters, addons, config, modelpick, runs, runs_live, startask, tickets
from orch.errors import Refused

gen = test_run_wrap.gen
_wait = test_run_wrap._wait

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "contracts/before-start.schema.json").read_text(encoding="utf-8")
)

ASK_MAIN = """\
import json, os, sys, time
from pathlib import Path
root = Path(os.environ["ORCH_ROOT"])
if sys.argv[1:2] == ["before-start"]:
    req = json.loads(sys.stdin.read())
    (root / "asked.json").write_text(json.dumps(req))
    p = root / "answer.txt"
    text = p.read_text(encoding="utf-8") if p.exists() else '{"go": true}'
    if text == "crash":
        sys.exit(1)
    if text == "hang":
        time.sleep(60)  # never answers in time; the core kills it at its timeout
    print(text)
if sys.argv[1:2] == ["start-began"]:
    with (root / "began.txt").open("a") as f:
        f.write(sys.stdin.read() + "\\n")
    print("{}")
"""


# ORCH-5454: the add-on names its own switch; while it is on, no answer means wait
MUST = 'before_start = true\nbefore_start_required = "only_mine"'


def _valid(kind: str, value) -> list:
    sub = {**SCHEMA["$defs"][kind], "$defs": SCHEMA["$defs"]}
    return list(Draft202012Validator(sub).iter_errors(value))


@pytest.fixture
def asker(proj, run, tmp_path, monkeypatch, request):
    request.getfixturevalue("uv_calls")
    folder = make_addon(tmp_path / "b", extra=getattr(request, "param", "before_start = true"))
    (folder / "src/orch_hello/__main__.py").write_text(ASK_MAIN, encoding="utf-8")
    monkeypatch.syspath_prepend(str(folder / "src"))
    monkeypatch.setenv("PYTHONPATH", str(folder / "src"))
    monkeypatch.setattr(addons, "_entry_points", lambda: {"hello": "orch_hello"})
    assert run("init")[0] == 0
    install(run, folder)

    def answer(obj):
        (proj / "answer.txt").write_text(obj if isinstance(obj, str) else json.dumps(obj), encoding="utf-8")

    return answer


def _new(proj, title="Make the report"):
    return tickets.create(proj, title, "human:t")["id"]


def test_manifest_key_is_a_boolean(tmp_path):
    folder = make_addon(tmp_path / "a", extra="before_start = true")
    assert addons.folder_manifest(folder)["before_start"] is True
    assert addons.folder_manifest(make_addon(tmp_path / "c"))["before_start"] is False
    with pytest.raises(Refused, match="before_start"):
        addons.folder_manifest(make_addon(tmp_path / "d", extra='before_start = "yes"'))


def test_manifest_names_the_switch_that_makes_an_answer_required(tmp_path):
    folder = make_addon(tmp_path / "a", extra=MUST)
    assert addons.folder_manifest(folder)["before_start_required"] == "only_mine"
    for i, extra in enumerate(
        (
            'before_start_required = "only_mine"',  # nothing is asked, so nothing can be required
            "before_start = true\nbefore_start_required = true",
            'before_start = true\nbefore_start_required = "Not A Key"',
        )
    ):
        with pytest.raises(Refused, match="before_start_required"):
            addons.folder_manifest(make_addon(tmp_path / f"d{i}", extra=extra))


def test_without_an_asking_addon_nothing_is_called(proj, monkeypatch):
    _new(proj)
    monkeypatch.setattr(startask, "_ask", lambda *a: pytest.fail("asked without an add-on"))
    assert startask.ask(proj, _new(proj), "agent:automation", None, "generic", False) == ({}, [])


def test_request_holds_the_ticket_facts_and_the_choices(proj, asker):
    tid = _new(proj)
    out, notes = startask.ask(proj, tid, "agent:automation", "oneshot", "generic", False)
    assert out == {} and notes == []
    req = json.loads((proj / "asked.json").read_text())
    assert _valid("request", req) == []
    assert req["ticket"] == tid and req["agent"] == "generic" and "generic" in req["agents"]
    assert req["chosen"] == {"agent": False, "model": False}
    assert "history" not in req and "note" not in req


def test_request_says_whose_sign_in_each_tool_runs_on_and_a_move_up(proj, asker, monkeypatch):
    """ORCH-342: an add-on can hold a start that would spend a full subscription, and may narrow the model
    only until orch or the helper moved the ticket up."""
    names = adapters.builtin_names()
    monkeypatch.setattr(adapters, "found_names", lambda root=None: list(names))
    tid = _new(proj)
    startask.ask(proj, tid, "agent:automation", None, "generic", False)
    req = json.loads((proj / "asked.json").read_text())
    assert _valid("request", req) == []
    want = {n: adapters.load(n)["provider"] for n in names if adapters.load(n).get("provider")}
    assert req["providers"] == want and len(want) >= 2 and "generic" not in want
    assert req["model_up"] is False

    def op(t):
        t["model"] = {"name": "opus", "by": modelpick.BY_ORCH, "why": "hard", "up": True}

    tickets.apply_op(proj, tid, op, by="human:t")
    startask.ask(proj, tid, "agent:automation", None, "generic", False)
    assert json.loads((proj / "asked.json").read_text())["model_up"] is True


def test_request_names_registered_tools_without_asking_each_tool_its_version(proj, asker, monkeypatch):
    """#2692: every start ran each tool's --version (5 s each) and left out the tools a user registered."""
    monkeypatch.setattr(adapters, "_version", lambda b: pytest.fail("a start asked a tool for its version"))
    cfg = proj / ".orch" / "config.toml"
    extra = '\n[agents.mine]\nadapter = "generic"\n'
    cfg.write_text(cfg.read_text(encoding="utf-8") + extra, encoding="utf-8")
    startask.ask(proj, _new(proj), "agent:automation", None, "generic", False)
    assert "mine" in json.loads((proj / "asked.json").read_text())["agents"]


def test_answer_tool_model_and_account_are_used(proj, asker, monkeypatch):
    monkeypatch.setattr(adapters, "found_names", lambda root=None: ["generic"])
    tid = _new(proj)
    ans = {
        "go": True,
        "agent": "generic",
        "model": "sonnet",
        "account": "Personal 1",
        "say": "On Personal 1.",
    }
    assert _valid("answer", ans) == []
    asker(ans)
    out, notes = startask.ask(proj, tid, "agent:automation", None, "other", False)
    assert out == {"agent": "generic", "model": "sonnet", "model_by": "hello", "account": "Personal 1"}
    assert notes == ["On Personal 1."]


def test_a_persons_choice_is_never_changed(proj, asker):
    tid = _new(proj)

    def op(t):
        t["model"] = {"name": "opus", "by": "human:t"}

    tickets.apply_op(proj, tid, op, by="human:t")
    assert modelpick.by_person(tickets.load(proj, tid))
    asker({"go": True, "agent": "generic", "model": "haiku"})
    out, _ = startask.ask(proj, tid, "human:t", None, "other", True)  # --agent other given for this start
    assert out == {}
    req = json.loads((proj / "asked.json").read_text())
    assert req["chosen"] == {"agent": True, "model": True}


def test_unknown_tool_is_ignored_with_a_note(proj, asker):
    asker({"go": True, "agent": "not-here"})
    out, notes = startask.ask(proj, _new(proj), "agent:automation", None, "generic", False)
    assert out == {} and "not set up here" in notes[0]


def test_an_answer_with_a_name_outside_the_code_page_is_taken(proj, asker, monkeypatch):
    """ORCH-5619: on Windows the add-on's piped output took the code page (cp1252); an answer naming an
    account outside it made the add-on's print fail, so the wait it asked for was lost and the helper ran."""
    why = "Account \u7530\u4e2d is full until Mon 08:00."
    asker(json.dumps({"go": False, "why": why}, ensure_ascii=False))
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    with pytest.raises(startask.Wait) as e:
        startask.ask(proj, _new(proj, "Report for \u7530\u4e2d"), "agent:automation", None, "generic", False)
    assert e.value.why == why
    assert json.loads((proj / "asked.json").read_text(encoding="utf-8"))["title"] == "Report for \u7530\u4e2d"


@pytest.mark.parametrize("bad", ["crash", "not json", '{"go": "yes"}', "[1]"])
def test_no_or_bad_answer_starts_as_usual_with_one_note(proj, asker, bad):
    asker(bad)
    out, notes = startask.ask(proj, _new(proj), "agent:automation", None, "generic", False)
    assert out == {} and len(notes) == 1 and "starts as usual" in notes[0]


def test_slow_addon_starts_as_usual(proj, asker, monkeypatch):
    # The add-on blocks instead of racing a tiny timeout: on a busy runner the clock starts after the add-on
    # was spawned, so a quick add-on could still answer inside 0.01 s and no note was written (ORCH-3887).
    asker("hang")
    monkeypatch.setattr(startask, "TIMEOUT", 0.5)
    out, notes = startask.ask(proj, _new(proj), "agent:automation", None, "generic", False)
    assert out == {} and len(notes) == 1 and "starts as usual" in notes[0]


def _switch(proj, on=True):
    config.set_key(proj, "hello", "only_mine", on)


@pytest.mark.parametrize("asker", [MUST], indirect=True)
@pytest.mark.parametrize("bad", ["crash", "not json", '{"go": "yes"}', "hang"])
def test_no_answer_waits_while_the_addons_own_switch_is_on(proj, asker, monkeypatch, bad):
    """ORCH-5454: an add-on that promises something with a switch (never on a subscription) is not passed
    over when it crashes or is slow; without the switch nothing changes."""
    if bad == "hang":
        monkeypatch.setattr(startask, "TIMEOUT", 0.5)
    asker(bad)
    tid = _new(proj)
    out, notes = startask.ask(proj, tid, "agent:automation", None, "generic", False)
    assert out == {} and "starts as usual" in notes[0]  # the switch is off
    _switch(proj)
    with pytest.raises(startask.Wait) as e:
        startask.ask(proj, tid, "agent:automation", None, "generic", False)
    assert e.value.name == "hello" and e.value.until is None
    assert "hello did not answer" in e.value.why and len(e.value.why) <= startask.WHY_MAX
    _switch(proj, False)
    assert startask.ask(proj, tid, "agent:automation", None, "generic", False)[0] == {}


@pytest.mark.parametrize("asker", [MUST], indirect=True)
def test_an_answer_counts_and_a_key_start_is_not_held_while_the_switch_is_on(proj, asker):
    _switch(proj)
    tid = _new(proj)
    asker({"go": True, "say": "On the key."})
    assert startask.ask(proj, tid, "agent:automation", None, "generic", False) == ({}, ["On the key."])
    asker("crash")  # a start on an API key already keeps the promise; a running one is asked about too
    out, notes = startask.ask(proj, tid, "agent:x", "oneshot", "generic", True, credit={"account": "K"})
    assert out == {} and "did not answer" in notes[0]


def test_an_addon_without_the_manifest_key_never_holds_by_its_silence(proj, asker):
    _switch(proj)
    asker("crash")
    assert "starts as usual" in startask.ask(proj, _new(proj), "agent:a", None, "generic", False)[1][0]


@pytest.mark.parametrize(
    "raw, waits",
    [
        (b"[hello]\nonly_mine = tru\n", True),  # broken, and names the switch: closed
        (b"[hello]\nonly_mine = true # \xfc\n", True),  # not UTF-8
        (b"[hello\nx = 1\n", False),
        (b"[hello]\nonly_mine = 1\n", False),
        (b"hello = 3\n", False),
        (b"\xef\xbb\xbf[hello]\nonly_mine = true\n", True),  # Windows Notepad's BOM
    ],
)
def test_must_answer_reads_the_switch_as_the_file_says_it(proj, raw, waits):
    (proj / ".orch").mkdir(exist_ok=True)
    (proj / ".orch" / "config.toml").write_bytes(raw)
    m = {"before_start_required": "only_mine"}
    assert startask.must_answer(proj, "hello", m) is waits
    assert startask.must_answer(proj, "hello", {}) is False


def test_a_config_that_is_there_but_cannot_be_read_counts_as_on(proj):
    f = proj / ".orch" / "config.toml"
    f.unlink(missing_ok=True)
    m = {"before_start_required": "only_mine"}
    assert startask.must_answer(proj, "hello", m) is False  # no file: off
    f.mkdir(parents=True)  # reading it fails with an OSError that is not "no such file"
    assert startask.must_answer(proj, "hello", m) is True


def test_wait_answer_raises_with_plain_words(proj, asker):
    ans = {"go": False, "why": "No room for Reviews until Mon 08:00.", "until": "2999-01-01T08:00:00Z"}
    assert _valid("answer", ans) == []
    asker(ans)
    with pytest.raises(startask.Wait) as e:
        startask.ask(proj, _new(proj), "agent:automation", None, "generic", False)
    assert e.value.why == "No room for Reviews until Mon 08:00." and e.value.until == "2999-01-01T08:00:00Z"


def test_hold_with_a_time_uses_the_time_wait_once(proj):
    tid = _new(proj)
    w = startask.Wait("hello", "No room for Reviews.", "2999-01-01T08:00:00Z")
    startask.hold(proj, tid, w)
    startask.hold(proj, tid, w)
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting"
    w = t["waiting_on"]
    assert (w["kind"], w["until"], w["ref"]) == ("time", "2999-01-01T08:00:00Z", "No room for Reviews.")
    assert w["hold"] == "hello"  # the add-on can lift it (ORCH-6729)
    assert sum("Waiting: No room for Reviews." in h.get("text", str(h)) for h in t["history"]) == 1


def test_hold_without_a_time_is_external(proj):
    tid = _new(proj)
    startask.hold(proj, tid, startask.Wait("hello", "No room for Code.", None))
    w = tickets.load(proj, tid)["waiting_on"]
    assert {k: w[k] for k in ("kind", "ref", "hold", "was")} == {
        "kind": "external",
        "ref": "No room for Code.",
        "hold": "hello",  # ORCH-4047: the add-on that held it, so the hold can be lifted
        "was": "open",  # where it goes back to
    }
    assert startask._ts(w["at"]) is not None


# ---------------------------------------------------------------- ORCH-4047: start holds end


def _held(proj, tid, ago=0.0, name="hello", why="Monitor: Processor overloaded (load 9 per core)."):
    startask.hold(proj, tid, startask.Wait(name, why, None))
    if ago:
        import time

        at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago))

        def op(t):
            t["waiting_on"]["at"] = at

        tickets.apply_op(proj, tid, op, by="human:t")
    return tickets.load(proj, tid)


def test_lift_puts_the_ticket_back_and_leaves_other_waits(proj):
    a, b = _new(proj), _new(proj, "Other")
    tickets.set_status(proj, a, "ready", "human:t")
    _held(proj, a)
    tickets.wait(proj, b, None, "external:the customer", "human:t")
    assert startask.lift(proj, a, "hello", "the computer is fine again") is True
    t = tickets.load(proj, a)
    assert t["status"] == "ready" and t["waiting_on"] is None
    assert t["history"][-1]["text"] == "No longer waiting: the computer is fine again"
    assert startask.lift(proj, a, "hello", "again") is False  # nothing to lift twice
    assert startask.lift(proj, b, "hello", "x") is False  # a person's own wait stays
    assert tickets.load(proj, b)["waiting_on"]["ref"] == "the customer"


def test_expire_lifts_a_hold_older_than_30_minutes(proj, asker, monkeypatch):
    """ORCH-4047: 38 tickets kept "Waiting for: Monitor: Processor overloaded" for 36 h after it was fine."""
    old, fresh = _new(proj), _new(proj, "Fresh")
    _held(proj, old, ago=startask.HOLD_S + 60)
    _held(proj, fresh)
    real = startask._ask
    monkeypatch.setattr(startask, "_ask", lambda *a: pytest.fail("expire asked an add-on (a go may switch)"))
    key = tickets.load(proj, old).get("key") or old
    assert startask.expire(proj) == [f"{key}: the hold ran for 30 minutes; the next start asks again"]
    monkeypatch.setattr(startask, "_ask", real)
    t = tickets.load(proj, old)
    assert t["status"] == "open" and t["waiting_on"] is None
    assert tickets.load(proj, fresh)["status"] == "waiting"  # under 30 min: it stays
    asker({"go": False, "why": "Monitor: Processor overloaded (load 9 per core)."})
    with pytest.raises(startask.Wait) as e:  # still true: the next start holds it again, with a fresh time
        startask.ask(proj, old, "agent:automation", None, "generic", False)
    startask.hold(proj, old, e.value)
    assert startask.held_by(tickets.load(proj, old))[0] == "hello"
    assert startask.expire(proj) == []


def test_expire_lifts_a_hold_of_an_addon_that_is_gone_at_once(proj):
    tid = _new(proj)
    _held(proj, tid, name="gone")
    assert [line.split(": ", 1)[1] for line in startask.expire(proj)] == ["gone is not on any more"]
    assert tickets.load(proj, tid)["waiting_on"] is None


def test_expire_knows_a_hold_written_before_the_fix(proj, asker):
    """The waits on file since 10 Dec have no `hold` field: their own history line names the add-on."""
    tid = _new(proj)

    def op(t):
        t["status"] = "waiting"
        t["waiting_on"] = {"kind": "external", "ref": "Monitor: Processor overloaded."}
        tickets.add_history(
            t, "agent:hello", "Waiting: Monitor: Processor overloaded.", at="2026-12-10T17:33:00Z"
        )

    tickets.apply_op(proj, tid, op, by="agent:hello")
    assert startask.held_by(tickets.load(proj, tid), {"hello"}, proj)[0] == "hello"
    assert startask.held_by(tickets.load(proj, tid), {"hello"}) is None  # without the root: not read
    assert len(startask.expire(proj)) == 1
    t = tickets.load(proj, tid)
    assert t["status"] == "ready" and t["waiting_on"] is None


def test_stale_line_names_a_hold_nothing_lifted(proj):
    t = _held(proj, _new(proj), ago=startask.NAMED_S + 60)
    assert "longer than a hold lasts" in startask.stale_line(t)
    assert '"Monitor: Processor overloaded (load 9 per core)."' in startask.stale_line(t)
    assert startask.stale_line(_held(proj, _new(proj, "New"), ago=startask.HOLD_S + 60)) is None
    assert startask.stale_line(tickets.load(proj, _new(proj, "Free"))) is None


def test_a_held_ticket_started_by_a_person_is_working(proj):
    tid = _new(proj)
    _held(proj, tid)
    tickets.mark_working(proj, tid, "human:t", "Helper")
    t = tickets.load(proj, tid)
    assert t["status"] == "active" and t["waiting_on"] is None


pytestmark_wrap = pytest.mark.skipif(os.name == "nt", reason="detached wrapper tests use shell stubs")


@pytestmark_wrap
def test_automatic_start_waits_and_nothing_is_claimed(proj, gen, asker, monkeypatch):
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    gen("--silent 0.2")
    tid = _new(proj)
    asker({"go": False, "why": "No room for Helpers."})
    with pytest.raises(Refused, match="waits in line: No room for Helpers."):
        runs.start(proj, tid, "agent:automation")
    assert runs.read(proj, tid) is None
    assert tickets.load(proj, tid)["status"] == "waiting"


@pytestmark_wrap
@pytest.mark.parametrize("asker", [MUST], indirect=True)
def test_automatic_start_waits_when_a_required_answer_does_not_come(proj, gen, asker, monkeypatch):
    """ORCH-5454: nothing is claimed, the ticket says why; a person's own start goes ahead with the reason."""
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    gen("--silent 0.2")
    _switch(proj)
    tid = _new(proj)
    asker("crash")
    with pytest.raises(Refused, match="waits in line: hello did not answer"):
        runs.start(proj, tid, "agent:automation")
    assert runs.read(proj, tid) is None
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and "hello did not answer" in t["waiting_on"]["ref"]
    r = runs.start(proj, tid, "human:t")
    assert any(n.startswith("Started anyway: hello did not answer") for n in r["notes"])
    _wait(proj, tid)


@pytestmark_wrap
def test_a_persons_start_goes_ahead_with_the_reason_as_a_note(proj, gen, asker, monkeypatch):
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    gen("--silent 0.2")
    tid = _new(proj)
    asker({"go": False, "why": "No room for Helpers."})
    r = runs.start(proj, tid, "human:t")
    assert "Started anyway: No room for Helpers." in r["notes"]
    _wait(proj, tid)


@pytestmark_wrap
def test_a_start_that_must_not_wait_goes_ahead_with_the_reason_as_a_note(proj, gen, asker, monkeypatch):
    """#2692: an over_limit start (a red develop, ORCH-699) waited when every account was full."""
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    gen("--silent 0.2")
    tid = _new(proj)
    asker({"go": False, "why": "No room for Helpers."})
    r = runs.start(proj, tid, "agent:automation", over_limit=True)
    assert "Started anyway: No room for Helpers." in r["notes"]
    assert tickets.load(proj, tid)["status"] != "waiting"
    _wait(proj, tid)


@pytestmark_wrap
def test_a_helper_at_work_gets_the_message_and_no_addon_is_asked(proj, gen, asker, monkeypatch):
    """Only a real new start asks: a helper already holds the ticket, so no switch, hold or re-route."""
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    gen("--silent 0.2")
    tid = _new(proj)
    runs.claim(proj, tid, "human:t", "fake", "oneshot", pid=os.getpid())  # a helper at work (this process)
    asker({"go": False, "why": "No room for Helpers."})
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, "agent:automation", text="One more thing.")
    assert not (proj / "asked.json").exists()
    assert tickets.load(proj, tid)["status"] != "waiting"
    assert runs.read(proj, tid)["pending"] is True  # the message went to the helper at work


@pytestmark_wrap
def test_a_key_start_names_its_credit_and_may_only_be_refused(proj, gen, asker, monkeypatch):
    from orch import keystart

    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    gen("--silent 0.2")
    monkeypatch.setattr(
        keystart, "check", lambda root, name, credit: {"account": "OpenAI credit", "key": "oa", "why": ""}
    )
    tid = _new(proj)
    asker({"go": False, "why": "OpenAI credit has nothing left. Set what is left on the Usage page."})
    credit = {"account": "OpenAI credit", "key": "oa", "why": ""}
    with pytest.raises(Refused, match="Not started on OpenAI credit: OpenAI credit has nothing left"):
        runs.start(proj, tid, "human:t", credit=credit)  # a person too: a spent credit is never used
    req = json.loads((proj / "asked.json").read_text())
    assert _valid("request", req) == [] and req["credit"] == {"account": "OpenAI credit"}
    assert "oa" not in json.dumps(req["credit"])  # the label only, never the key's name
    assert runs.read(proj, tid) is None and tickets.load(proj, tid)["status"] != "waiting"


@pytestmark_wrap
def test_a_key_start_is_checked_for_its_credit_even_when_a_helper_looked_busy(proj, gen, asker, monkeypatch):
    """The helper may end between the busy look and the claim: the refusal-only credit check runs anyway."""
    from orch import keystart

    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    gen("--silent 0.2")
    monkeypatch.setattr(
        keystart, "check", lambda root, name, credit: {"account": "OpenAI credit", "key": "oa", "why": ""}
    )
    monkeypatch.setattr(runs, "_helper_at_work", lambda root, tid, take_over: True)  # looked busy
    tid = _new(proj)
    asker({"go": False, "why": "OpenAI credit has nothing left. Set what is left on the Usage page."})
    with pytest.raises(Refused, match="Not started on OpenAI credit"):
        runs.start(proj, tid, "human:t", credit={"account": "OpenAI credit", "key": "oa", "why": ""})
    assert runs.read(proj, tid) is None


@pytestmark_wrap
@pytest.mark.parametrize("asker", [MUST], indirect=True)
def test_a_picked_key_that_cannot_be_used_waits_while_the_switch_is_on(proj, gen, asker, monkeypatch):
    """ORCH-5550: with Only API keys on, a picked key that is gone still started on the subscription."""
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)  # busy CI runner
    monkeypatch.setattr(runs_live, "auto_hold", lambda *a, **k: None)  # several starts right after another
    gen("--silent 0.2")
    asker({"go": True, "account": "OpenAI credit", "keyname": "gone-key", "say": "On the key."})
    _switch(proj)
    tid = _new(proj)
    with pytest.raises(runs.Busy, match="waits in line: OpenAI credit cannot be used here: There is no key"):
        runs.start(proj, tid, "agent:automation")
    t = tickets.load(proj, tid)
    assert runs.read(proj, tid) is None and t["status"] == "waiting"
    assert t["waiting_on"]["hold"] == "hello" and "no key named gone-key" in t["waiting_on"]["ref"]
    with pytest.raises(Refused, match="No helper sent: OpenAI credit cannot be used here"):
        runs.start(proj, _new(proj), "human:t", addons_win=True)

    # a person's own start goes ahead with the reason, as with every wait
    mine = _new(proj)
    r = runs.start(proj, mine, "human:t")
    assert any(n.startswith("Started anyway: OpenAI credit cannot be used here") for n in r["notes"])
    _wait(proj, mine)

    _switch(proj, False)  # without the switch nothing changes
    usual = _new(proj)
    r = runs.start(proj, usual, "agent:automation")
    assert any(n.startswith("Not started on OpenAI credit: There is no key") for n in r["notes"])
    _wait(proj, usual)


def test_a_start_without_a_credit_does_not_name_one(proj, asker):
    startask.ask(proj, _new(proj), "agent:automation", None, "generic", False)
    assert "credit" not in json.loads((proj / "asked.json").read_text())


# ---------------------------------------------------------------- ORCH-4807: a held start waits in line

BUSY = "Monitor: Processor overloaded."


@pytest.fixture
def held_start(proj, asker, monkeypatch):
    """A start no person made that an add-on holds; returns the refusal. No helper is needed for it."""
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)  # busy CI runner
    monkeypatch.setattr(runs_live, "auto_hold", lambda root, tid, by: None)
    monkeypatch.setattr(adapters, "chosen", lambda root: "generic")

    def start(tid, until=None, **kw):
        asker({"go": False, "why": BUSY, **({"until": until} if until else {})})
        with pytest.raises(runs.Busy) as e:
            runs.start(proj, tid, "agent:manager", **kw)
        return e.value

    return start


def test_a_held_start_waits_in_line_with_its_priority(proj, held_start):
    """22 Dec: `orch run start` said "Not started: Monitor: Processor overloaded" and forgot the ticket; a
    full house puts it in line."""
    low, high = _new(proj), _new(proj, "Urgent")
    e = held_start(low, priority="low")
    assert e.extra["pending"] is True and e.extra["held"] == BUSY
    key = tickets.load(proj, low).get("key") or low
    assert str(e) == f"{key} waits in line: {BUSY} It starts by itself when that passes."
    held_start(high, priority="high", text="Read the new numbers.")
    assert runs_live.waiting_line(proj) == [(high, "high"), (low, "low")]
    assert [i["text"] for i in runs.undelivered(proj, high)] == ["Read the new numbers."]
    assert startask.held_by(tickets.load(proj, high))[0] == "hello"  # the ticket still says why it waits
    held_start(high, priority="low")  # asked again: one place, never a lower priority
    assert runs_live.waiting_line(proj)[0] == (high, "high") and len(runs.undelivered(proj, high)) == 1


@pytest.mark.parametrize("status", ["open", "ready"])
def test_a_held_start_starts_from_the_line_once_the_hold_is_over(proj, held_start, monkeypatch, status):
    """From Backlog too: the ticket went back there when the hold ended and nothing ever started it."""
    tid = _new(proj)
    tickets.set_status(proj, tid, status, "human:t")
    held_start(tid, agent="generic", fresh=True)
    assert startask.lift(proj, tid, "hello", "the computer is fine again")
    assert tickets.load(proj, tid)["status"] == status
    calls = []
    monkeypatch.setattr(runs, "start", lambda root, t, by, **kw: calls.append((t, by, kw)))
    assert runs_live.start_waiting(proj) == [tid]
    assert calls == [(tid, "agent:manager", {"mode": "oneshot", "agent": "generic", "fresh": True})]


def test_a_held_ticket_asked_again_keeps_one_line_and_where_it_goes_back_to(proj):
    """In line it is asked about every few minutes, and Monitor's reason names the load of the moment."""
    tid = _new(proj)  # in Backlog

    def hold(why):
        startask.hold(proj, tid, startask.Wait("hello", why, None))
        return [h["text"] for h in tickets.load(proj, tid)["history"] if h["text"].startswith("Waiting: ")]

    assert len(hold("Processor overloaded: load 1.1")) == 1
    assert len(hold("Processor overloaded: load 12")) == 1
    assert hold("The disk is full")[1:] == ["Waiting: The disk is full"]  # another reason is said
    assert startask.lift(proj, tid, "hello", "fine again")
    assert tickets.load(proj, tid)["status"] == "open"  # Backlog, not Ready


def test_a_start_held_until_a_time_keeps_its_place_and_starts_after_it(proj, held_start):
    tid = _new(proj)
    held_start(tid, until="2999-01-01T08:00:00Z", priority="high")
    assert tickets.load(proj, tid)["waiting_on"]["until"] == "2999-01-01T08:00:00Z"
    assert runs_live.waiting_line(proj) == []  # not before its time (ORCH-4530)
    tickets.set_status(proj, tid, "ready", "human:t")
    assert runs_live.waiting_line(proj) == [(tid, "high")]


def test_a_held_start_on_a_closed_ticket_is_refused_and_not_held(proj, asker, monkeypatch):
    monkeypatch.setattr(adapters, "chosen", lambda root: "generic")
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    tid = _new(proj)
    tickets.set_status(proj, tid, "dropped", "human:t")
    asker({"go": False, "why": BUSY})
    with pytest.raises(Refused, match="is closed"):
        runs.start(proj, tid, "agent:manager")
    assert tickets.load(proj, tid)["status"] == "dropped" and runs_live.waiting_line(proj) == []


def test_the_line_says_what_an_add_on_waits_for(proj, held_start):
    tid = _new(proj)
    held_start(tid)
    said = {"waiting": [tid], "why": BUSY.rstrip("."), "limit": None, "stands": None}
    assert runs_live.line_status(proj) == said
    assert runs_live.line_why(proj, tid).why == BUSY.rstrip(".")  # `orch run status` says the same


# ---------------------------------------------------------------- ORCH-5433: told once the start has begun


def _began(proj) -> list[dict]:
    p = proj / "began.txt"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


@pytestmark_wrap
def test_a_start_that_waits_in_line_is_told_only_once_it_began(proj, gen, asker, monkeypatch):
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "auto_hold", lambda root, tid, by: None)
    gen("--silent 0.2")
    tid = _new(proj)
    ans = {"go": True, "account": "first", "tell": "s-1"}
    assert _valid("answer", ans) == []
    asker(ans)
    monkeypatch.setattr(runs_live, "_full", lambda root: "2 of 2")
    monkeypatch.setattr(runs_live, "limit_words", lambda n, ticket: "waits in line")
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, "agent:automation")
    assert json.loads((proj / "asked.json").read_text())["tells"] is True
    assert _valid("request", json.loads((proj / "asked.json").read_text())) == []
    assert _began(proj) == []  # asked, but nothing began
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    r = runs.start(proj, tid, "agent:automation")
    (msg,) = _began(proj)
    assert _valid("began", msg) == []
    assert msg["tell"] == "s-1" and msg["run"] == r["run"] and msg["account"] is None
    _wait(proj, tid)


@pytestmark_wrap
def test_an_answer_that_does_not_ask_is_not_told(proj, gen, asker, monkeypatch):
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    gen("--silent 0.2")
    tid = _new(proj)
    asker({"go": True, "account": "first"})
    runs.start(proj, tid, "human:t")
    assert _began(proj) == []
    _wait(proj, tid)


@pytestmark_wrap
def test_a_credit_an_add_on_picked_is_asked_for_again_from_the_line(proj, gen, asker, monkeypatch):
    """The line kept the add-on's pick as the caller's own: the add-on never heard of the real start."""
    from orch import keystart

    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "auto_hold", lambda root, tid, by: None)
    monkeypatch.setattr(runs_live, "_full", lambda root: "2 of 2")
    monkeypatch.setattr(runs_live, "limit_words", lambda n, ticket: "waits in line")
    monkeypatch.setattr(keystart, "check", lambda root, name, credit, picked=False: dict(credit))
    gen("--silent 0.2")
    tid = _new(proj)
    asker({"go": True, "account": "Credit", "keyname": "k-1", "tell": "s-1"})
    kept = []
    real = runs_live._queue_for_slot
    monkeypatch.setattr(
        runs_live, "_queue_for_slot", lambda *a, **kw: (kept.append(kw["start"]), real(*a, **kw))
    )
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, "agent:automation")
    assert "credit" not in kept[0] and _began(proj) == []


def _valid_ticket(t):
    schema = json.loads((Path(__file__).parents[2] / "contracts/ticket.schema.json").read_text())
    return [e.message for e in Draft202012Validator(schema).iter_errors(t)]


def test_a_start_held_until_a_time_can_be_lifted_before_it(proj, held_start, monkeypatch):
    """ORCH-6729: "until Friday" stayed until Friday, although the reason was over after a second."""
    tid = _new(proj)
    held_start(tid, until="2999-01-01T08:00:00Z")
    assert _valid_ticket(tickets.load(proj, tid)) == []
    assert startask.held_by(tickets.load(proj, tid))[0] == "hello"
    assert startask.expire(proj, time.time() + 90000) == []  # it has its own end
    assert startask.stale_line(tickets.load(proj, tid), time.time() + 90000) is None
    assert startask.lift(proj, tid, "hello", "an account has room again")
    t = tickets.load(proj, tid)
    assert t["status"] == "open" and t["waiting_on"] is None
    monkeypatch.setattr(runs, "start", lambda *a, **kw: None)
    assert runs_live.start_waiting(proj) == [tid]


def test_a_time_hold_from_before_is_known_and_a_persons_own_wait_is_not(proj, held_start):
    tid, own = _new(proj), _new(proj)
    held_start(tid, until="2999-01-01T08:00:00Z")

    def old(ticket):
        for k in ("hold", "at", "was"):
            ticket["waiting_on"].pop(k)

    tickets.apply_op(proj, tid, old, by="agent:hello")

    def wait(ticket):
        ticket["status"] = "waiting"
        ticket["waiting_on"] = {"kind": "time", "until": "2999-01-01T08:00:00Z", "ref": "the fair"}

    tickets.apply_op(proj, own, wait, by="human:t")
    assert [t["id"] for t, _, _ in startask.held(proj, {"hello"})] == [tid]
    assert not startask.lift(proj, own, "hello", "x")


def test_a_hold_with_a_time_still_wakes_the_ticket_at_that_time(proj):
    """ORCH-6729: with its `hold` field the wait must stay one that a time wakes (tickets.active_waits)."""
    from orch import tickets

    tid = tickets.create(proj, "Write the flyer", by="human:t")["id"]
    startask.hold(proj, tid, startask.Wait("hello", "No room.", "2099-01-02T08:00:00Z"))
    w = tickets.load(proj, tid)["waiting_on"]
    assert tickets.active_waits(tickets.load(proj, tid)) == [w]
    assert tickets.clear_wait_if(proj, tid, w, by="agent:automation") is True
    assert tickets.load(proj, tid)["status"] == "ready"
    startask.hold(proj, tid, startask.Wait("hello", "Too busy.", None))
    assert (
        tickets.active_waits(tickets.load(proj, tid)) == []
    )  # without a time nothing but the add-on ends it
