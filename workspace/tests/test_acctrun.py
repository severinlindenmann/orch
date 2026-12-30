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


# ---- ORCH-5417: a conversation is continued only where the run's account keeps it --------------------------

SID = "f88ec2ca-0930-42dd-9d5e-00fbbd59067d"
PROFILES = {"homes": [".switcher/sessions"], "name": "{slot}-*"}


@pytest.fixture
def homes(proj, tmp_path, monkeypatch):
    """The tool's usual folder and the switcher's own folder of account 2, each able to hold conversations of
    this workspace: (save in the usual one, save in the account's, the account's folder)."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(acctrun, "runner", lambda name, root=None: {**RUNNER, "profile": PROFILES})
    folder = "".join(c if c.isalnum() else "-" for c in str(proj.resolve()))
    usual = home / ".claude" / "projects" / folder
    own = home / ".switcher" / "sessions" / "2-someone" / "projects" / folder

    def save(where):
        where.mkdir(parents=True, exist_ok=True)
        (where / f"{SID}.jsonl").write_text("{}\n", encoding="utf-8")

    return (lambda: save(usual)), (lambda: save(own)), own


def test_a_conversation_the_account_does_not_hold_is_not_saved_there(proj, homes):
    usual, own, folder = homes
    usual()
    assert acctrun.transcript_exists("claude", None, SID, proj) is True  # the computer's login: as before
    assert acctrun.transcript_exists("claude", SUBS[0], SID, proj) is True  # the account has no history yet
    folder.mkdir(parents=True)  # the account keeps its own history (the switcher did not share it)
    assert acctrun.transcript_exists("claude", SUBS[0], SID, proj) is False
    assert acctrun.transcript_exists("claude", SUBS[1], SID, proj) is True  # another account: no folder
    own()
    assert acctrun.transcript_exists("claude", SUBS[0], SID, proj) is True


def test_a_shared_history_is_found_through_the_accounts_folder(proj, homes, tmp_path):
    if os.name == "nt":
        pytest.skip("the account runner is posix only")
    usual, _own, folder = homes
    usual()
    folder.parent.parent.mkdir(parents=True)
    folder.parent.symlink_to(tmp_path / "home" / ".claude" / "projects", target_is_directory=True)
    assert acctrun.transcript_exists("claude", SUBS[0], SID, proj) is True


def test_a_run_on_another_account_starts_fresh_when_the_conversation_is_not_there(proj, new_ticket, homes):
    """ORCH-4876, ORCH-5305: the conversation was held on the computer's login, Usage started the next run on
    another account whose folder has its own history: `--resume` found nothing there and ended at once."""
    usual, own, folder = homes
    usual()
    folder.mkdir(parents=True)
    tid = new_ticket()
    tickets.record_session(proj, tid, "claude", SID, runs.host())
    assert runs.plan(proj, tid, agent="claude")["resumed"] is True  # on the computer's login it is continued
    rec = runs.claim(proj, tid, "human:t", "claude", "oneshot", pid=os.getpid())
    runs.keep_subscription(proj, tid, rec["run"], SUBS[0], "agent:automation")
    p = runs.plan(proj, tid, agent="claude")
    assert p["resumed"] is False and p["session"] != SID and "--resume" not in p["argv"]
    assert p["fresh_why"] == "Started fresh from the ticket: the earlier conversation is not kept on second."
    own()  # held on that account: continued there
    p = runs.plan(proj, tid, agent="claude")
    assert p["resumed"] is True and p["session"] == SID
    assert p["argv"][:5] == ["/bin/switcher", "run", "2", "--alone", "--"]
    runs.release(proj, tid, rec["run"])


def test_the_claude_adapter_says_where_the_switcher_keeps_an_accounts_folder():
    p = adapters.load("claude")["account_runner"]["profile"]
    assert ".claude-swap-backup/sessions" in p["homes"] and p["name"] == "{slot}-*"
