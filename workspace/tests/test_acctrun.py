"""ORCH-4396: one helper on one stored subscription; the computer's login is never switched for it.

The before-start answer names subscriptions in order; the core probes each with the tool's account_runner,
keeps the first that opens on the run record and wraps every process of that run with it.
"""

import json
import os
import sys
from pathlib import Path

import pytest
import test_run_wrap
from jsonschema import Draft202012Validator
from test_addons import install, make_addon, uv_calls  # noqa: F401  (fixture)
from test_startask import ASK_MAIN, _new

from orch import acctrun, adapters, addons, runs, runs_live, startask, tickets

gen = test_run_wrap.gen
_wait = test_run_wrap._wait

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "contracts/before-start.schema.json").read_text(encoding="utf-8")
)
SUBS = [
    {"account": "second", "slot": 2, "key": "c_2222222222222222"},
    {"account": "TEAMCO", "slot": 3, "key": "c_3333333333333333"},
]
RUNNER = {
    "binary": "switcher",
    "program": "/bin/switcher",
    "probe": ["run", "{slot}", "--alone", "--", "--version"],
    "run": ["run", "{slot}", "--alone", "--"],
}


def _valid_answer(value) -> list:
    sub = {**SCHEMA["$defs"]["answer"], "$defs": SCHEMA["$defs"]}
    return list(Draft202012Validator(sub).iter_errors(value))


@pytest.fixture
def fake_runner(monkeypatch):
    monkeypatch.setattr(acctrun, "runner", lambda name, root=None: dict(RUNNER))


def test_clean_keeps_three_good_entries_and_drops_the_rest():
    bad = [
        {"account": "", "slot": 1, "key": "c_1111"},
        {"account": "x", "slot": True, "key": "c_1111"},
        {"account": "x", "slot": 0, "key": "c_1111"},
        {"account": "x", "slot": 2, "key": "a@b.c"},  # never an address
        "nope",
    ]
    assert acctrun.clean(bad) == []
    many = [{"account": f"a{i}", "slot": i, "key": f"c_000{i}"} for i in range(1, 6)]
    assert [s["slot"] for s in acctrun.clean(many)] == [1, 2, 3]
    assert acctrun.clean([SUBS[0], SUBS[0]]) == [SUBS[0]]


def test_pick_tries_each_in_order_and_says_which_it_passed_over(fake_runner):
    tried = []

    def probe(r, slot):
        tried.append(slot)
        return (slot == 3, "the account switcher could not open it")

    sub, notes = acctrun.pick("claude", SUBS, probe=probe)
    assert sub == SUBS[1] and tried == [2, 3]
    assert notes == ["Could not start on second: the account switcher could not open it."]


def test_pick_prefers_the_account_of_the_tickets_last_run(fake_runner):
    sub, _ = acctrun.pick("claude", SUBS, previous={"key": SUBS[1]["key"]}, probe=lambda r, s: (True, ""))
    assert sub == SUBS[1]


def test_pick_none_opens_starts_on_the_computers_login(fake_runner):
    sub, notes = acctrun.pick("claude", SUBS, probe=lambda r, s: (False, "it did not answer in time"))
    assert sub is None and notes[-1] == "The helper starts on the computer's own login."


def test_pick_without_a_runner_starts_as_usual(monkeypatch):
    monkeypatch.setattr(acctrun, "runner", lambda name, root=None: None)
    sub, notes = acctrun.pick("generic", SUBS)
    assert sub is None and "cannot run on it alone" in notes[0]


def test_wrap_puts_the_runner_before_the_tools_own_arguments(fake_runner):
    argv = ["/usr/local/bin/claude", "-p", "--model", "opus", "--", "Do it"]
    assert acctrun.wrap(argv, SUBS[0], "claude") == [
        "/bin/switcher", "run", "2", "--alone", "--", "-p", "--model", "opus", "--", "Do it",
    ]  # fmt: skip
    assert acctrun.wrap(argv, None, "claude") == argv
    assert acctrun.wrap(argv, {"account": "x", "slot": "2", "key": "c_2222"}, "claude") == argv


def test_the_claude_adapter_declares_its_runner_on_posix_only():
    r = adapters.load("claude").get("account_runner")
    assert r["binary"] == "cswap" and "--require-session" in r["run"] and r["os"] == ["posix"]
    assert r["run"][-1] == "--" and "{slot}" in r["probe"]


def test_runner_needs_the_program_and_the_system(monkeypatch):
    monkeypatch.setattr(acctrun.shutil, "which", lambda b: None)
    assert acctrun.runner("claude") is None
    monkeypatch.setattr(acctrun.shutil, "which", lambda b: f"/opt/{b}")
    if os.name != "nt":
        assert acctrun.runner("claude")["program"] == "/opt/cswap"
    assert acctrun.runner("codex") is None  # declares none


def test_probe_runs_the_program_quietly(tmp_path):
    if os.name == "nt":
        pytest.skip("shell stub")
    log = tmp_path / "log"
    prog = tmp_path / "switcher"
    prog.write_text(
        f"#!{sys.executable}\nimport sys\nopen({str(log)!r}, 'a').write(' '.join(sys.argv[1:]))\n"
        "sys.exit(0 if sys.argv[2] == '2' else 4)\n",
        encoding="utf-8",
    )
    prog.chmod(0o755)
    r = {**RUNNER, "program": str(prog)}
    assert acctrun._probe(r, 2) == (True, "")
    assert acctrun._probe(r, 3) == (False, "the account switcher could not open it")
    assert log.read_text(encoding="utf-8").startswith("run 2 --alone -- --version")


# ---- the core's side of the answer -------------------------------------------------------------------------


@pytest.fixture
def asker(proj, run, tmp_path, monkeypatch, request):
    request.getfixturevalue("uv_calls")
    folder = make_addon(tmp_path / "b", extra="before_start = true")
    (folder / "src/orch_hello/__main__.py").write_text(ASK_MAIN, encoding="utf-8")
    monkeypatch.syspath_prepend(str(folder / "src"))
    monkeypatch.setenv("PYTHONPATH", str(folder / "src"))
    monkeypatch.setattr(addons, "_entry_points", lambda: {"hello": "orch_hello"})
    assert run("init")[0] == 0
    install(run, folder)

    def answer(obj):
        (proj / "answer.txt").write_text(json.dumps(obj), encoding="utf-8")

    return answer


ANSWER = {"go": True, "account": "second", "subscriptions": SUBS, "say": "Runs on second for Helpers."}


def test_an_answer_naming_subscriptions_is_valid_and_passed_on(proj, asker):
    assert _valid_answer(ANSWER) == []
    assert _valid_answer({**ANSWER, "subscriptions": [{"account": "x", "slot": 2, "key": "a@b"}]}) != []
    tid = _new(proj)
    asker(ANSWER)
    out, notes = startask.ask(proj, tid, "agent:automation", None, "claude", False)
    assert out["account"] == "second" and out["subscriptions"] == SUBS and "key" not in out
    assert notes == ["Runs on second for Helpers."]


def test_a_key_answer_wins_over_subscriptions(proj, asker):
    tid = _new(proj)
    asker({**ANSWER, "keyname": "usage-key-1"})
    out, _ = startask.ask(proj, tid, "agent:automation", None, "claude", False)
    assert out["key"] == "usage-key-1" and "subscriptions" not in out


def test_every_process_of_a_run_on_a_subscription_is_wrapped(proj, gen, fake_runner):
    gen("--silent 0.2")
    tid = _new(proj)
    rec = runs.claim(proj, tid, "human:t", "fake", "oneshot", pid=os.getpid())
    plain = runs.plan(proj, tid, agent="fake")["argv"]
    runs.keep_subscription(proj, tid, rec["run"], SUBS[0], "agent:automation")
    wrapped = runs.plan(proj, tid, agent="fake")["argv"]  # a later step of the same run: the same account
    assert (
        wrapped[:5] == ["/bin/switcher", "run", "2", "--alone", "--"] and wrapped[5] == plain[1]
    )  # the prompt moves on
    assert runs.read(proj, tid)["subscription"] == SUBS[0]
    hist = " ".join(h.get("text", "") for h in tickets.load(proj, tid)["history"])
    assert "Runs on second for this helper only; the computer's login stays as it is." in hist
    runs.release(proj, tid, rec["run"])


@pytest.mark.skipif(os.name == "nt", reason="detached wrapper tests use shell stubs")
def test_a_start_keeps_the_account_that_opened_on_its_run(proj, gen, asker, monkeypatch, fake_runner):
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    monkeypatch.setattr(
        acctrun, "_probe", lambda r, slot, timeout=0: (slot == 3, "it did not answer in time")
    )
    gen("--silent 1")
    tid = _new(proj)
    asker({**ANSWER, "tell": "s-1"})
    r = runs.start(proj, tid, "agent:automation")
    assert "Could not start on second: it did not answer in time." in r["notes"]
    rec = runs.read(proj, tid)
    assert rec["subscription"] == SUBS[1]
    (told,) = [json.loads(x) for x in (proj / "began.txt").read_text().splitlines()]
    assert told["account"] == "TEAMCO" and told["key"] == SUBS[1]["key"]  # ORCH-5433: what the run uses
    assert told["why"] == "Could not start on second: it did not answer in time."
    _wait(proj, tid)


@pytest.mark.skipif(os.name == "nt", reason="detached wrapper tests use shell stubs")
def test_a_start_with_no_subscription_named_has_none_on_its_run(proj, gen, asker, monkeypatch, fake_runner):
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    gen("--silent 1")
    tid = _new(proj)
    asker({"go": True, "account": "first"})
    runs.start(proj, tid, "agent:automation")
    assert "subscription" not in (runs.read(proj, tid) or {})
    _wait(proj, tid)
