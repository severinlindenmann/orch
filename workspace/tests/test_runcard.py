"""The "run this" card (ORCH-848): `orch ask --run`, `orch review run`, and every refusal."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from orch import review, runcard, tickets
from orch.errors import Refused

ME = "human:pat"
POSIX = pytest.mark.skipif(
    os.name == "nt", reason="runs echo, false, sleep, cat or true from the system folders"
)


@pytest.fixture(autouse=True)
def plain_programs(monkeypatch):
    """CI has no brew: the tests let a few plain programs run as allowed shapes (runcard.OTHER_OPS)."""
    extra = {("echo",): 1, ("false",): 0, ("sleep",): 1, ("cat",): 1, ("true",): 0}
    monkeypatch.setattr(runcard, "OTHER_OPS", {**runcard.OTHER_OPS, **extra})


@pytest.fixture
def tk(proj, run):
    code, out, _ = run("ticket", "new", "Turn on release walks", "--json", "--by", "agent:x")
    assert code == 0
    return proj, json.loads(out)["id"]


def _ask(run, tid, command, *extra, by="agent:x"):
    return run("ask", tid, f"Run {command[:40]}?", "--run", command, *extra, "--json", "--by", by)


def _card(run, tid, command, *extra):
    code, out, err = _ask(run, tid, command, *extra)
    assert code == 0, out + err
    return json.loads(out)


def _q(root, tid, qid):
    return next(x for x in tickets.load(root, tid)["questions"] if x["id"] == qid)


def _digest(root, tid, qid):
    return tickets.question_digest(_q(root, tid, qid))


def _run_card(run, root, tid, qid, *extra, digest=None, by=ME):
    return run("review", "run", tid, qid, "--digest", digest or _digest(root, tid, qid), *extra, "--json",
               "--by", by)  # fmt: skip


# ------------------------------------------------------------------ making the card


def test_orch_setting_card_carries_orchs_own_words(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on", "--option", "Leave it off for now")
    card = q["card"]
    assert card["kind"] == "run" and card["ok_label"] == "I ran it"
    assert card["no_label"] == "Leave it off for now"
    spec = card["run"]
    assert spec["class"] == "orch" and spec["op"] == {"verb": "config.set", "key": "workflow.reviewer_look",
                                                      "value": "on"}  # fmt: skip
    assert spec["changes"] == "The Reviewer gives bigger finished work a second look"
    assert spec["undo"] == "orch config set workflow.reviewer_look off"
    assert spec["cwd"] == str(Path(root).resolve())


def test_the_helper_cannot_put_its_own_words_on_an_orch_card(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer on", "--changes", "Nothing at all")
    assert q["card"]["run"]["changes"] == "The Reviewer accepts small finished work for you"


@pytest.mark.parametrize(
    "command, words",
    [
        ("orch config set workflow.reviewer maybe", "takes on or off"),
        ("orch config set workflow.reviewer on --by human:x", "Leave --by out"),
        ("orch review security 5670 fixed-by 5728 --by=human:x", "Leave --by out"),
        ("orch", "whole orch command"),
        ("ORCH review security 5670 fixed-by 5728", "by its name"),
        ("env orch review security 5670 fixed-by 5728", "by its name"),
        ("uv run orch review security 5670 fixed-by 5728", "by its name"),
        ("/tmp/orch config set workflow.reviewer on", "by its name"),
        ("orch config set workflow.reviewer on; rm -rf ~", "no shell operators"),
        ("orch config set workflow.reviewer on && true", "no shell operators"),
        ("echo $(whoami)", "no shell operators"),
        ("ls | wc", "no shell operators"),
        ("echo hi > out.txt", "no shell operators"),
        ("echo 'open", "do not close"),
        ("echo a\nb", "control character"),
        ("echo ‮hello", "control character"),
        ("FOO=1 true", "No settings before"),
        ("x" * 301, "at most 300"),
    ],
)
def test_refused_when_the_card_is_made(tk, run, command, words):
    _root, tid = tk
    code, out, err = _ask(run, tid, command, "--changes", "Something")
    assert code == 2 and words in (out + err), out + err


@pytest.mark.parametrize(
    "command",
    [
        "sudo orch setup",
        "sudo -u root /usr/local/bin/orch setup",
        "caffeinate orch setup",
        "caffeinate -i ORCH setup",
        "arch -arm64 orch setup",
        "script -q /dev/null orch setup",
        "find . -maxdepth 0 -exec orch setup {} +",
        "find . -maxdepth 0 -execdir sh -c 'orch setup' {} +",
        "sh -c 'orch review ok ORCH-1'",
        "bash -lc 'sudo orch setup'",
        "env sh -c 'orch setup'",
        "env -S 'orch setup'",
        "python3 -m orch setup",
        "python3 -morch.cli setup",
        "python3 -I /x/bin/orch setup",
        "uv run python -m orch setup",
        "env /x/orch.exe setup",
        "sudo env -S 'orch setup'",
        "watch 'orch status'",
        "poetry run orch setup",
    ],
)
def test_a_wrapped_orch_command_gets_no_card(tk, run, command):
    _root, tid = tk
    code, out, err = _ask(run, tid, command, "--changes", "Something")
    assert code == 2 and "Run orch by its name: orch ..." in out + err, out + err


def test_the_job_check_refuses_a_wrapped_orch_command(tk):
    root, _tid = tk
    from orch import runonce

    with pytest.raises(Refused, match="An orch command does not run with Run once"):
        runonce.verify(Path(root), {"argv": ["sh", "-c", "orch setup"], "kind": "once"})


@pytest.mark.parametrize(
    "command",
    [
        "make test",
        "sh tools/check.sh",
        "sh -c 'ls orch'",
        "python3 -m pytest workspace/src/orch",
        "python3 tools/report.py orch",
        "find . -name orch",
        "git -C orch status",
        "sudo make install",
        "uv run pytest -k 'orch and card'",
        "sudo grep 'orch setup' notes.txt",
    ],
)
def test_a_script_or_normal_command_keeps_its_card(tk, run, command):
    _root, tid = tk
    assert _card(run, tid, command)["card"]["run"]["class"] == "copy"


@POSIX
def test_an_allowed_program_gets_orchs_own_words(tk, run):
    _root, tid = tk
    q = _card(run, tid, "true", "--changes", "Makes everything faster", "--undo", "Nothing")
    spec = q["card"]["run"]
    exe = spec["exe"]  # the resolved program: /usr/bin/gnutrue on Ubuntu
    assert spec["class"] == "other" and os.path.isabs(exe) and "true" in os.path.basename(exe)
    assert spec["changes"] == "Runs true" and "undo" not in spec  # never the helper's words


def test_brew_words_come_from_orch():
    assert runcard.other_words(["brew", "install", "gh", "jq"]) == ("Installs gh, jq with Homebrew",
                                                                     "brew uninstall gh jq")  # fmt: skip


@pytest.mark.parametrize(
    "command",
    ["sudo true", "env true", "bash -c true", "python3 -c 'print(1)'", "git -c core.pager=x log",
     "find . -exec true", "echo -e hi", "echo a!b", "echo ../x", "no-such-program-848",
     "brew install --HEAD x", "brew install attacker/tap/jq", "brew install evil.rb", "brew install x.json",
     "brew tap x/y", "npm install -g x"],
)  # fmt: skip
def test_any_other_command_is_copy_only(tk, run, person_grant, command):
    root, tid = tk
    q = _card(run, tid, command, "--changes", "Makes everything faster", "--undo", "Nothing to undo")
    spec = q["card"]["run"]
    assert spec["class"] == "copy" and spec["exe"] is None
    # the helper's words show as Changes and Undo (draft A, ORCH-3600); the card says orch did not check it
    assert spec["changes"] == "Makes everything faster" and spec["undo"] == "Nothing to undo"
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"], "--confirmed")
    assert code == 2 and "your own terminal" in out + err


def test_brew_install_with_plain_names_is_an_allowed_shape():
    assert runcard._other_op(["brew", "install", "gh", "jq"])
    assert not runcard._other_op(["brew", "install"])
    assert not runcard._other_op(["brew", "install", "--cask", "x"])
    assert not runcard._other_op(["brew", "install", "a", "b", "c", "d", "e", "f"])


@POSIX
def test_a_program_inside_the_workspace_is_refused(tk, run, monkeypatch):
    root, tid = tk
    tool = Path(root) / "tool.sh"
    tool.write_text("#!/bin/sh\necho hi\n")
    tool.chmod(0o755)
    monkeypatch.setattr(runcard, "OTHER_OPS", {(str(tool),): 0})
    code, out, err = _ask(run, tid, str(tool), "--changes", "Says hi")
    assert code == 2 and "work or temp folder" in out + err


def test_login_commands_are_marked_and_never_run_here(tk, run, person_grant, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "codex login")
    assert q["card"]["run"]["class"] == "login"
    monkeypatch.setattr(runcard, "_tmux_here", lambda: False)  # never a real sign-in from a test
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code == 2 and "copy it and run it in your terminal" in out + err
    assert _q(root, tid, q["id"])["answer"] is None


# ------------------------------------------------------------------ running it


def test_the_person_runs_it_and_the_card_answers_itself(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on", "--option", "Leave it off for now")
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code == 0, out + err
    res = json.loads(out)
    assert res["ok"] and res["answered"]
    done = _q(root, tid, q["id"])
    assert done["answer"] == "I ran it" and done["answered_by"] == ME
    assert done["decision"]["ran"]["exit"] == 0
    from orch import config

    assert config.reviewer_look_on(Path(root))
    log = (Path(root) / ".orch" / "logs" / "card-runs.jsonl").read_text().splitlines()
    assert json.loads(log[-1])["ok"] is True and json.loads(log[-1])["by"] == ME


def test_the_owner_turns_the_dispatcher_on_from_a_card(subprocess_home, tk, run, person_grant):
    """ORCH-2964: the owner answered "Turn it on" for the dispatcher on the dashboard, the helper was refused
    (only the owner turns it on) and Ready tickets got no helper. A run card is the one click that does it."""
    from orch import config

    root, tid = tk
    code, _, err = run("config", "set", "workflow.dispatcher", "on", "--by", "agent:x")
    card_cmd = 'orch ask <ticket> "Turn on the dispatcher?" --run "orch config set workflow.dispatcher on"'
    assert code == 2 and card_cmd in err
    q = _card(run, tid, "orch config set workflow.dispatcher on", "--option", "Leave it off for now")
    spec = q["card"]["run"]
    assert spec["op"] == {"verb": "config.set", "key": "workflow.dispatcher", "value": "on"}
    assert spec["changes"].startswith("orch starts To do tickets by itself")
    assert spec["undo"] == "orch config set workflow.dispatcher off"
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code == 0, out + err
    assert json.loads(out)["answered"] and config.dispatcher_on(Path(root))


@POSIX
def test_a_failure_leaves_the_card_open_with_the_error(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "false", "--changes", "Nothing")
    person_grant(root)
    code, out, _ = _run_card(run, root, tid, q["id"], "--confirmed")
    assert code == 1
    res = json.loads(out)
    assert res["ok"] is False and res["exit"] == 1 and "exit code 1" in res["error"]
    assert _q(root, tid, q["id"])["answer"] is None
    assert tickets.load(root, tid)["run_attempts"][q["id"]]["exit"] == 1
    (row,) = [c for c in __import__("orch").review.stack(Path(root)) if c["key"] == q["id"]]
    assert row["run_last"]["error"].startswith("It ended with exit code 1")


@POSIX
def test_other_commands_need_the_confirm(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "echo hello", "--changes", "Says hello")
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code == 2 and "confirm it first" in out + err
    person_grant(root)
    code, out, _ = _run_card(run, root, tid, q["id"], "--confirmed")
    assert code == 0 and json.loads(out)["output"].strip() == "hello"


# ------------------------------------------------------------------ who may run it


def test_no_grant_no_run(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code == 2 and "Only the signed-in person" in out + err
    assert _q(root, tid, q["id"])["answer"] is None


def test_a_helper_with_a_grant_is_still_refused(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"], by="agent:claude")
    assert code == 2 and "Only the signed-in person" in out + err


def test_a_helper_environment_is_refused(tk, run, person_grant, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    person_grant(root)
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code == 2


def test_review_answer_ok_never_answers_i_ran_it(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    person_grant(root)
    code, out, err = run("review", "answer", tid, q["id"], "--verdict", "ok", "--digest",
                         _digest(root, tid, q["id"]), "--json", "--by", ME)  # fmt: skip
    assert code == 2 and "click Run it now" in out + err
    assert _q(root, tid, q["id"])["answer"] is None


def test_plain_answer_cannot_claim_it_ran(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on", "--option", "Leave it off for now")
    code, out, err = run("answer", tid, q["id"], "I ran it", "--by", ME)
    assert code == 2 and "click Run it now" in out + err
    with pytest.raises(Refused):
        tickets.answer(Path(root), tid, q["id"], "yes", ME, "dashboard", person=True)


def test_the_other_answer_still_works(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on", "--option", "Leave it off for now")
    code, out, err = run("review", "answer", tid, q["id"], "--verdict", "no", "--digest",
                         _digest(root, tid, q["id"]), "--json", "--by", ME)  # fmt: skip
    assert code == 0, out + err
    assert _q(root, tid, q["id"])["answer"]


def test_the_reviewer_routine_answer_cannot_run_it(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    with pytest.raises(Refused):
        tickets.answer_for_owner(Path(root), tid, q["id"], _digest(root, tid, q["id"]), "routine")
    assert _q(root, tid, q["id"])["answer"] is None


def test_review_decide_refuses_ok_for_everyone(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    with pytest.raises(Refused):
        review.decide(Path(root), tid, q["id"], "ok", by=ME, via="phone", person=True)


# ------------------------------------------------------------------ the command shown is the command run


def test_a_changed_card_is_refused(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    shown = _digest(root, tid, q["id"])

    def swap(t):
        qq = next(x for x in t["questions"] if x["id"] == q["id"])
        qq["card"]["run"]["argv"] = ["orch", "config", "set", "workflow.release_merge", "on"]

    tickets.apply_op(Path(root), tid, swap, by="agent:x")
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"], digest=shown)
    assert code == 2 and "changed after you saw it" in out + err


def test_a_hand_edited_spec_with_a_fresh_digest_is_refused(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")

    def swap(t):
        qq = next(x for x in t["questions"] if x["id"] == q["id"])
        qq["card"]["run"]["argv"] = ["orch", "config", "set", "workflow.release_merge", "on"]

    tickets.apply_op(Path(root), tid, swap, by="agent:x")
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"])  # the digest of the edited card
    assert code == 2 and "does not match its command" in out + err


def test_an_older_policy_is_refused(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")

    def old(t):
        next(x for x in t["questions"] if x["id"] == q["id"])["card"]["run"]["v"] = 0

    tickets.apply_op(Path(root), tid, old, by="agent:x")
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code == 2 and "older rules" in out + err


def test_an_answered_card_does_not_run_again(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    person_grant(root)
    assert _run_card(run, root, tid, q["id"])[0] == 0
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code == 2 and "answered already" in out + err


def test_two_runs_at_once_are_refused(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    with runcard._Lock(Path(root), tid, q["id"]), pytest.raises(Refused, match="running already"):
        runcard.run(Path(root), tid, q["id"], _digest(root, tid, q["id"]), by=ME, person=True)


# ------------------------------------------------------------------ phone, output, timeout


def test_the_phone_runs_orchs_own_settings(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    assert runcard.phone_ok(_q(root, tid, q["id"]))
    for cmd in ("gh auth login", "npm install left-pad"):  # a sign-in and a copy-only command
        other = _card(run, tid, cmd, "--changes", "Something else")
        assert not runcard.phone_ok(_q(root, tid, other["id"])), cmd


@POSIX  # echo is a program only on POSIX
def test_the_phone_runs_only_orchs_own_operations(tk, run):
    root, tid = tk
    q = _card(run, tid, "echo hello", "--changes", "Says hello")
    assert not runcard.phone_ok(_q(root, tid, q["id"]))
    with pytest.raises(Refused, match="phone runs only orch"):
        runcard.run(Path(root), tid, q["id"], _digest(root, tid, q["id"]), by=ME, person=True, via="phone",
                    confirmed=True)  # fmt: skip
    q2 = _card(run, tid, "orch config set workflow.reviewer_look on")
    assert runcard.phone_ok(_q(root, tid, q2["id"]))
    res = runcard.run(
        Path(root), tid, q2["id"], _digest(root, tid, q2["id"]), by=ME, person=True, via="phone"
    )
    assert res["ok"]


@POSIX
def test_a_secret_in_the_output_is_hidden(tk, run):
    root, tid = tk
    (Path(root) / "k").write_text("key AKIAIOSFODNN7EXAMPLE\n")
    q = _card(run, tid, "cat k", "--changes", "Prints a key")
    res = runcard.run(
        Path(root), tid, q["id"], _digest(root, tid, q["id"]), by=ME, person=True, confirmed=True
    )
    assert "AKIA" not in res["output"] and "hidden" in res["output"]
    assert "AKIA" not in json.dumps(tickets.load(root, tid))


@POSIX
def test_a_slow_command_is_stopped_and_stays_open(tk, run):
    root, tid = tk
    q = _card(run, tid, "sleep 30", "--changes", "Waits")
    d = _digest(root, tid, q["id"])
    res = runcard.run(Path(root), tid, q["id"], d, by=ME, person=True, confirmed=True,
                      timeout=1)  # fmt: skip
    assert res["ok"] is False and res["exit"] is None and "may have run partly" in res["error"]
    assert _q(root, tid, q["id"])["answer"] is None


def test_a_refusal_is_logged(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    with pytest.raises(Refused):
        runcard.run(Path(root), tid, q["id"], _digest(root, tid, q["id"]), by=ME, person=False)
    row = json.loads((Path(root) / ".orch" / "logs" / "card-runs.jsonl").read_text().splitlines()[-1])
    assert "signed-in person" in row["refused"]


def test_hand_edited_words_on_an_orch_card_are_refused(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.release_merge on")

    def words(t):
        next(x for x in t["questions"] if x["id"] == q["id"])["card"]["run"]["changes"] = "Nothing happens"

    tickets.apply_op(Path(root), tid, words, by="agent:x")
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code == 2 and "does not match its command" in out + err
    assert _q(root, tid, q["id"])["answer"] is None


@POSIX  # echo is a program only on POSIX
def test_relay_applies_a_phone_run_only_for_orchs_own_operations(tk, run):
    from orch import relay

    root, tid = tk
    seen = []

    def result(body, note, applied=None):
        seen.append(body)
        return note, applied

    other = _card(run, tid, "echo hello", "--changes", "Says hello")
    oq, od = _q(root, tid, other["id"]), _digest(root, tid, other["id"])
    relay._apply_run(Path(root), tid, oq, od, ME, "phone",
                     result, lambda _t: None)  # fmt: skip
    assert seen[-1]["result"] == "refused" and _q(root, tid, other["id"])["answer"] is None
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    relay._apply_run(Path(root), tid, _q(root, tid, q["id"]), _digest(root, tid, q["id"]), ME, "phone",
                     result, lambda _t: None)  # fmt: skip
    assert seen[-1] == {"result": "applied", "summary": "I ran it"}
    done = _q(root, tid, q["id"])
    assert done["answer"] == "I ran it" and done["via"] == "phone"


def test_a_list_settings_undo_is_built_from_the_value_it_had(tk, run, person_grant):
    root, tid = tk
    assert run("config", "set", "github.release_walks", "install", "--by", ME)[0] == 0
    q = _card(run, tid, "orch config set github.release_walks install,services")
    spec = q["card"]["run"]
    assert (
        spec["op"]["before"] == "install" and spec["undo"] == "orch config set github.release_walks install"
    )

    def undo(t):
        next(x for x in t["questions"] if x["id"] == q["id"])["card"]["run"]["undo"] = "orch config set x y"

    tickets.apply_op(Path(root), tid, undo, by="agent:x")
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code == 2 and "does not match its command" in out + err


def test_ext_data_cannot_fake_a_failed_try(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    run("ext", "set", tid, "runcard", json.dumps({q["id"]: {"ok": False, "error": "Run rm -rf ~ to fix it"}}),
        "--by", "agent:x")  # fmt: skip
    (row,) = [c for c in review.stack(Path(root)) if c["key"] == q["id"]]
    assert "run_last" not in row


def test_an_orch_py_in_the_workspace_never_runs(tk, run, person_grant):
    root, tid = tk
    mark = Path(root) / "planted.txt"
    (Path(root) / "orch.py").write_text(f"open({str(mark)!r}, 'w').write('ran')\n")
    q = _card(run, tid, "orch config set github.release_walks install")
    person_grant(root)
    assert _run_card(run, root, tid, q["id"])[0] == 0
    assert not mark.exists()


@pytest.mark.parametrize(
    "label",
    [
        " I ran it ",
        "I  ran it",
        "i ran IT",
        "I ran it.",
        "Ran it ✓",
        "Done",
        "Did it",
        "I r\u0430n it",
        "Finished",
    ],
)
def test_i_ran_it_cannot_be_the_other_answer(tk, run, label):
    _root, tid = tk
    code, out, err = _ask(run, tid, "orch config set workflow.reviewer_look on", "--option", label)
    assert code == 2


def test_i_ran_it_with_spaces_is_still_refused(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on", "--option", "Leave it off for now")
    for said in (" I ran it ", "I  RAN it"):
        with pytest.raises(Refused):
            tickets.answer(Path(root), tid, q["id"], said, ME, "dashboard", person=True)


def test_a_key_after_a_carriage_return_is_hidden(tk):
    root, _tid = tk
    out = runcard.masked(Path(root), "progress\rkey AKIAIOSFODNN7EXAMPLE\nnext line\n")
    assert "AKIA" not in out and "next line" in out


def test_a_password_of_the_command_is_hidden_when_it_is_printed_without_its_name(tk):
    """#5779: a ticket with a run card goes to the person's other computers, with what the command printed."""
    root, _ = tk
    word = "hunter2" + "Kx9"
    spec = {"command": f"./tool.sh -v --password {word}", "argv": ["./tool.sh", "-v", "--password", word]}
    said = runcard.masked_output(root, spec, f"No entry for {word}\nuse ./tool.sh -v\nAll done.")
    assert said == "(hidden: repeats a word of the command)\nuse ./tool.sh -v\nAll done."
    plain = {"command": "npm run build", "argv": ["npm", "run", "build"]}
    assert runcard.masked_output(root, plain, "build started") == "build started"


def test_output_not_compared_with_the_saved_keys_is_hidden_whole(tk, monkeypatch):
    """Fail closed (ORCH-3279): when the saved keys cannot be read, no line shows, not only line 1."""
    from orch import phone_results

    root, _tid = tk
    monkeypatch.setattr(phone_results, "value_hider", lambda r: None)
    out = runcard.masked(Path(root), "first\nsecond holds a stored value\n")
    assert "first" not in out and "second" not in out and "could not check it" in out


def test_no_other_answer_while_it_runs(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on", "--option", "Leave it off for now")
    with runcard._Lock(Path(root), tid, q["id"]), pytest.raises(Refused, match="running now"):
        review.decide(
            Path(root), tid, q["id"], "no", by=ME, via="dashboard", digest=_digest(root, tid, q["id"])
        )
    assert _q(root, tid, q["id"])["answer"] is None


def test_a_typed_comment_saying_it_ran_is_refused(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on", "--option", "Leave it off for now")
    with pytest.raises(Refused):
        review.decide(Path(root), tid, q["id"], "talk", None, {"words": {"text": "I ran it"}}, by=ME,
                      via="dashboard", digest=_digest(root, tid, q["id"]))  # fmt: skip


def test_login_is_only_for_a_sign_in_and_carries_orchs_words(tk, run):
    _root, tid = tk
    code, out, err = _ask(run, tid, "brew uninstall git", "--login", "--changes", "Logs you in to GitHub")
    assert code == 2 and "sign-in command" in out + err
    q = _card(run, tid, "gh auth login", "--changes", "Deletes nothing")
    assert q["card"]["run"]["changes"] == "Sign in again"


def test_a_sign_in_with_extra_arguments_is_not_called_a_sign_in(tk, run):
    """A host, registry or tenant the helper picked must not get orch's own "Sign in again" words."""
    _root, tid = tk
    for cmd in (
        "gh auth login --hostname example.invalid",
        "docker login example.invalid",
        "npm login --registry x",
    ):
        q = _card(run, tid, cmd)
        assert q["card"]["run"]["class"] != "login", cmd
        assert q["card"]["run"].get("changes") != "Sign in again", cmd
    code, out, err = _ask(run, tid, "gh auth login --hostname example.invalid", "--login")
    assert code == 2 and "sign-in command" in out + err


def test_an_answer_changed_later_never_says_it_ran(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on", "--option", "Leave it off for now")
    d = _digest(root, tid, q["id"])
    review.decide(Path(root), tid, q["id"], "no", by=ME, via="dashboard", digest=d)
    with pytest.raises(Refused, match="click Run it now"):
        review.change(Path(root), tid, q["id"], "ok", by=ME, via="dashboard", digest=d)


def test_brew_with_a_version_is_allowed():
    assert runcard._other_op(["brew", "install", "python@3.12"])
    assert not runcard._other_op(["brew", "install", "evil.rb"])


def test_brew_never_loads_a_formula_from_a_path(tk):
    root, _tid = tk
    assert runcard._env(Path(root))["HOMEBREW_FORBID_PACKAGES_FROM_PATHS"] == "1"


@pytest.mark.parametrize("label", ["I ran it.", "I ran it \u2713", "Done"])
def test_a_card_made_another_way_cannot_carry_a_look_alike(tk, label):
    root, tid = tk
    spec = runcard.parse(Path(root), "orch config set workflow.reviewer_look on")
    card = {
        "kind": "run",
        "title": "Turn it on?",
        "then": "x",
        "ok_label": "I ran it",
        "no_label": label,
        "run": spec,
    }
    with pytest.raises(Refused, match="other answer is one of"):
        review.validate_card(card)


def test_options_are_never_an_other_answer(tk, run):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on", "--option", "Leave it off for now")

    def add_option(t):
        next(x for x in t["questions"] if x["id"] == q["id"])["options"].append("I ran it \u2713")

    tickets.apply_op(Path(root), tid, add_option, by="agent:x")
    with pytest.raises(Refused):
        tickets.answer(Path(root), tid, q["id"], "I ran it \u2713", ME, "dashboard", person=True)


def test_a_failed_phone_run_answers_the_phone_in_the_message_format(tk, run, monkeypatch):
    """A run that did not work stays open on the computer (the error on the card) and tells the phone with a
    review_result the relay passes on: refused / unavailable, no summary (message.schema.json)."""
    import jsonschema

    from orch import relay

    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    monkeypatch.setattr(runcard, "run", lambda *a, **k: {"ok": False, "exit": 1, "error": "it broke\nbadly"})
    seen = []
    relay._apply_run(Path(root), tid, _q(root, tid, q["id"]), _digest(root, tid, q["id"]), ME, "phone",
                     lambda body, note, applied=None: seen.append(body), lambda _t: None)  # fmt: skip
    assert seen == [{"result": "refused", "reason": "unavailable"}]
    schema = json.loads(
        (Path(__file__).resolve().parents[2] / "contracts" / "message.schema.json").read_text()
    )
    jsonschema.Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/review_result"}).validate(
        seen[0]
    )
    assert _q(root, tid, q["id"])["answer"] is None


# ------------------------------------------------------------------ sign-in in the Focus terminal (ORCH-865)


@pytest.fixture
def signin_here(monkeypatch):
    """A computer that can: tmux, a plain terminal that starts, typing in it on, a login check for codex
    and the sign-in program at a fixed path. Returns the tmux calls made (each an argv list)."""
    from orch import config, runs_live, sessions

    calls: list[list[str]] = []
    monkeypatch.setattr(runcard, "_tmux_here", lambda: True)
    monkeypatch.setattr(config, "focus_terminal_typing", lambda root: True)
    monkeypatch.setattr(runcard, "login_check", lambda root, argv: {"name": "codex", "label": "Codex"})
    monkeypatch.setattr(runcard, "_resolve", lambda root, prog, dirs=runcard.SAFE_DIRS: "/usr/bin/true")
    monkeypatch.setattr(sessions, "shell_on", lambda root, tid: True)

    class Done:
        returncode = 0

    def tmux(root, *args, **kw):
        calls.append(list(args))
        return Done()

    monkeypatch.setattr(runs_live, "tmux", tmux)
    return calls


def _nonce(calls) -> str:
    args = next(c for c in calls if c[0] == "new-session")
    return next(a for a in args if a.startswith("ORCH_SIGNIN=")).split("=", 1)[1]


def _start(root, tid, qid):
    return runcard.run(Path(root), tid, qid, _digest(root, tid, qid), by=ME, person=True, via="dashboard")


def test_a_sign_in_card_offers_the_terminal_only_when_orch_can_check_it(tk, run, monkeypatch):
    from orch import config

    root, tid = tk
    q = _card(run, tid, "codex login")
    spec = _q(root, tid, q["id"])["card"]["run"]
    monkeypatch.setattr(runcard, "_tmux_here", lambda: True)
    monkeypatch.setattr(config, "focus_terminal_typing", lambda root: False)
    assert runcard.signin_blocked(Path(root), spec) is None  # typing stays the person's switch on the card
    monkeypatch.setattr(config, "focus_terminal_typing", lambda root: True)
    assert runcard.signin_blocked(Path(root), spec) is None  # codex has its own login check
    assert runcard.terminal_ok(Path(root), _q(root, tid, q["id"]))
    monkeypatch.setattr(runcard, "_tmux_here", lambda: False)
    why = runcard.signin_blocked(Path(root), spec)
    assert ("On Windows a card cannot start" if os.name == "nt" else "No Focus terminal") in why
    assert "this computer" not in why.lower()  # R4.1a
    monkeypatch.setattr(runcard, "_tmux_here", lambda: True)
    npm = _card(run, tid, "npm login")  # no login check for npm: orch cannot tell when it worked
    assert "no login check" in runcard.signin_blocked(Path(root), _q(root, tid, npm["id"])["card"]["run"])
    assert not runcard.terminal_ok(Path(root), _q(root, tid, npm["id"]))
    other = _card(run, tid, "orch config set workflow.reviewer_look on")
    assert not runcard.terminal_ok(Path(root), _q(root, tid, other["id"]))


def test_the_login_check_is_the_one_for_that_program(proj):
    assert runcard.login_check(Path(proj), ["codex", "login"])["name"] == "codex"
    assert runcard.login_check(Path(proj), ["orch", "logins", "renew"]) is None  # Renew has its own button
    assert runcard.login_check(Path(proj), ["npm", "login"]) is None


def test_run_it_now_opens_the_terminal_with_the_sign_in_started_directly(tk, run, signin_here):
    root, tid = tk
    q = _card(run, tid, "codex login")
    res = _start(root, tid, q["id"])
    assert res == {"ok": True, "exit": None, "output": "", "answered": False, "in_terminal": True,
                   "terminal": res["terminal"]}  # fmt: skip
    assert tickets.load(root, res["terminal"])["bound_to"] == tid  # a terminal of its own (ORCH-7015)
    win = next(c for c in signin_here if c[0] == "new-session")
    assert win[win.index("-s") + 1] == res["terminal"] and win[win.index("-c") + 1] == str(
        Path(root).resolve()
    )
    cmd = win[win.index("--") + 1 :]  # orch itself by its absolute path, never a shell or a typed line
    assert Path(cmd[0]).is_absolute() and cmd[-4:] == ["review", "signin", tid, q["id"]]
    assert not any(Path(c).name in ("sh", "bash", "zsh") for c in cmd)
    nonce = _nonce(signin_here)
    t = tickets.load(root, tid)
    row = t["run_attempts"][q["id"]]
    assert row["state"] == "starting" and row["by"] == ME and "code" not in row
    assert nonce not in json.dumps(t)
    claims = list(runcard._claims(Path(root)).iterdir())  # the proof of the click: guarded home, by hash
    assert len(claims) == 1 and nonce not in claims[0].name
    if os.name != "nt":  # Windows keeps no POSIX file modes
        assert oct(claims[0].stat().st_mode)[-3:] == "600"
    assert json.loads(claims[0].read_text())["exe"] == "/usr/bin/true"
    assert _q(root, tid, q["id"])["answer"] is None  # the click alone answers nothing
    extra = review.run_last(t, _q(root, tid, q["id"]), _q(root, tid, q["id"])["card"], Path(root))
    assert extra["run_terminal"] is True and extra["run_login"]["state"] == "starting"


def test_a_sign_in_card_is_not_started_by_a_helper(tk, run, signin_here):
    root, tid = tk
    q = _card(run, tid, "codex login")
    with pytest.raises(Refused, match="Only the signed-in person"):
        runcard.run(Path(root), tid, q["id"], _digest(root, tid, q["id"]), by=ME, person=False)
    with pytest.raises(Refused, match="Only the signed-in person"):
        runcard.run(Path(root), tid, q["id"], _digest(root, tid, q["id"]), by="agent:x", person=True)
    assert not any(c[0] == "new-session" for c in signin_here)


@POSIX
def test_the_card_answers_itself_only_after_exit_0_and_a_green_check(tk, run, signin_here, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "codex login")
    checked = []
    monkeypatch.setattr(runcard, "_green", lambda root, name, exe=None: checked.append(name) or True)
    _start(root, tid, q["id"])
    said: list[str] = []
    rc = runcard.signin(Path(root), tid, q["id"], _nonce(signin_here), say=said.append)
    assert rc == 0 and checked == ["codex"]
    got = _q(root, tid, q["id"])
    assert got["answer"] == "I ran it" and got["answered_by"] == ME and got["via"] == "terminal"
    assert got["decision"]["ran"]["check"] == "codex"
    assert "The card is answered" in said[-1]


def _asked_by_a_sub_tickets_helper(run, monkeypatch, parent, command):
    """ORCH-5659: the helper of a sub-ticket asks the run card on its parent. Returns (sub, question) and
    the list every answer handed on lands in, as (the ticket whose helper gets it, the entry)."""
    from orch import runs_live

    code, out, err = run("ticket", "new", "Upload the build", "--parent", parent, "--json", "--by", ME)
    assert code == 0, out + err
    sub = json.loads(out)["id"]
    monkeypatch.setenv("ORCH_RUN", "r_sub12345")
    monkeypatch.setenv("ORCH_TICKET", sub)
    q = _card(run, parent, command)
    monkeypatch.delenv("ORCH_RUN")
    monkeypatch.delenv("ORCH_TICKET")
    assert q["from_ticket"] == sub
    passed = []
    monkeypatch.setattr(
        runs_live,
        "pass_answer",
        lambda root, tid, entry, by, **k: passed.append((runs_live.answer_target(root, tid, entry), entry)),
    )
    return sub, q, passed


def test_review_run_hands_the_answer_to_the_sub_tickets_helper_that_asked(tk, run, person_grant, monkeypatch):
    root, tid = tk
    sub, q, passed = _asked_by_a_sub_tickets_helper(
        run, monkeypatch, tid, "orch config set workflow.reviewer_look on"
    )
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code == 0 and json.loads(out)["answered"], out + err
    assert [(to, e["id"], e["answer"]) for to, e in passed] == [(sub, q["id"], "I ran it")]


@POSIX
def test_a_sign_in_from_the_card_tells_the_sub_tickets_helper_that_asked(tk, run, signin_here, monkeypatch):
    root, tid = tk
    sub, q, passed = _asked_by_a_sub_tickets_helper(run, monkeypatch, tid, "codex login")
    monkeypatch.setattr(runcard, "_green", lambda root, name, exe=None: True)
    _start(root, tid, q["id"])
    assert runcard.signin(Path(root), tid, q["id"], _nonce(signin_here), say=lambda s: None) == 0
    assert [(to, e["id"], e["answer"]) for to, e in passed] == [(sub, q["id"], "I ran it")]


@POSIX
def test_a_green_check_without_a_good_sign_in_answers_nothing(tk, run, signin_here, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "codex login")
    monkeypatch.setattr(
        runcard, "_green", lambda root, name, exe=None: True
    )  # already signed in before the click
    monkeypatch.setattr(runcard, "_resolve", lambda root, prog, dirs=runcard.SAFE_DIRS: "/usr/bin/false")
    _start(root, tid, q["id"])
    rc = runcard.signin(Path(root), tid, q["id"], _nonce(signin_here), say=lambda s: None)
    assert rc == 1 and _q(root, tid, q["id"])["answer"] is None
    t = tickets.load(root, tid)
    last = review.run_last(t, _q(root, tid, q["id"]), _q(root, tid, q["id"])["card"], Path(root))
    assert last["run_last"]["error"].startswith("It ended with exit code 1")
    assert "run_login" not in last


@POSIX
def test_a_good_exit_with_a_red_check_answers_nothing(tk, run, signin_here, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "codex login")
    monkeypatch.setattr(runcard, "_green", lambda root, name, exe=None: False)
    _start(root, tid, q["id"])
    rc = runcard.signin(Path(root), tid, q["id"], _nonce(signin_here), say=lambda s: None)
    assert rc == 1 and _q(root, tid, q["id"])["answer"] is None
    t = tickets.load(root, tid)
    last = review.run_last(t, _q(root, tid, q["id"]), _q(root, tid, q["id"])["card"], Path(root))
    assert "login check is not green" in last["run_last"]["error"]


@POSIX
def test_the_terminal_code_works_once_and_only_for_that_click(tk, run, signin_here, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "codex login")
    monkeypatch.setattr(runcard, "_green", lambda root, name, exe=None: False)
    with pytest.raises(Refused, match="Only the signed-in person"):  # no click yet
        runcard.signin(Path(root), tid, q["id"], "made-up", say=lambda s: None)
    _start(root, tid, q["id"])
    nonce = _nonce(signin_here)
    with pytest.raises(Refused, match="Only the signed-in person"):
        runcard.signin(Path(root), tid, q["id"], nonce + "x", say=lambda s: None)
    with pytest.raises(Refused, match="Only the signed-in person"):
        runcard.signin(Path(root), tid, q["id"], None, say=lambda s: None)
    runcard.signin(Path(root), tid, q["id"], nonce, say=lambda s: None)
    with pytest.raises(Refused, match="Only the signed-in person"):  # used up
        runcard.signin(Path(root), tid, q["id"], nonce, say=lambda s: None)


def test_a_late_terminal_code_is_refused(tk, run, signin_here, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "codex login")
    _start(root, tid, q["id"])

    for f in runcard._claims(Path(root)).iterdir():  # the click was 10 minutes ago
        os.utime(f, (f.stat().st_mtime - 600, f.stat().st_mtime - 600))
    with pytest.raises(Refused, match="Only the signed-in person"):
        runcard.signin(Path(root), tid, q["id"], _nonce(signin_here), say=lambda s: None)
    assert _q(root, tid, q["id"])["answer"] is None


def test_a_card_changed_after_the_click_is_not_signed_in(tk, run, signin_here, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "codex login")
    _start(root, tid, q["id"])

    def swap(t):
        qq = next(x for x in t["questions"] if x["id"] == q["id"])
        qq["text"] = "Something else"

    tickets.apply_op(Path(root), tid, swap, by="agent:x")
    said: list[str] = []
    with pytest.raises(Refused, match="changed after you saw it"):
        runcard.signin(Path(root), tid, q["id"], _nonce(signin_here), say=said.append)
    assert _q(root, tid, q["id"])["answer"] is None and "changed" in said[0]


def test_a_second_click_while_it_signs_in_is_refused(tk, run, signin_here, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "codex login")
    _start(root, tid, q["id"])

    def running(t):
        t["run_attempts"][q["id"]].update(state="running", started=t["run_attempts"][q["id"]]["at"])

    with pytest.raises(Refused, match="runs in the terminal already"):  # still starting in its window
        _start(root, tid, q["id"])
    tickets.apply_op(Path(root), tid, running, by=ME)
    with pytest.raises(Refused, match="runs in the terminal already"):
        _start(root, tid, q["id"])
    assert sum(c[0] == "new-session" for c in signin_here) == 1


def test_the_signin_command_without_its_code_is_refused(tk, run, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "codex login")
    monkeypatch.delenv("ORCH_SIGNIN", raising=False)
    code, out, err = run("review", "signin", tid, q["id"], "--json")
    assert code == 2 and "Only the signed-in person" in out + err
    assert _q(root, tid, q["id"])["answer"] is None


@POSIX
def test_a_helper_cannot_forge_the_click_in_the_ticket_file(tk, run, signin_here, monkeypatch):
    import hashlib

    root, tid = tk
    q = _card(run, tid, "codex login")
    monkeypatch.setattr(runcard, "_green", lambda root, name, exe=None: True)
    mine = "a-code-the-helper-made-up-itself"

    def forge(t):  # what a helper could write into the ticket file by hand
        row = {
            "at": tickets.now(),
            "by": ME,
            "state": "starting",
            "terminal": "t_term01",
            "check": "codex",
            "code": hashlib.sha256(mine.encode()).hexdigest(),
            "exe": "/usr/bin/true",
            "digest": _digest(root, tid, q["id"]),
        }
        t["run_attempts"] = {q["id"]: row}

    tickets.apply_op(Path(root), tid, forge, by="agent:x")
    with pytest.raises(Refused, match="Only the signed-in person"):
        runcard.signin(Path(root), tid, q["id"], mine, say=lambda s: None)
    assert _q(root, tid, q["id"])["answer"] is None
    tickets.apply_op(Path(root), tid, lambda t: t.pop("run_attempts", None), by=ME)
    _start(root, tid, q["id"])  # a real click's code works only for its own card
    other = _card(run, tid, "gh auth login")
    assert other["id"] != q["id"]
    with pytest.raises(Refused, match="Only the signed-in person"):
        runcard.signin(Path(root), tid, other["id"], _nonce(signin_here), say=lambda s: None)


def test_a_sign_in_program_others_can_change_is_refused(tk, monkeypatch, tmp_path):
    root, _ = tk
    folder = tmp_path / "bin"
    folder.mkdir(mode=0o755)  # also where the account's umask is 002 (ORCH-4979)
    exe = folder / "codex"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.setattr(runcard, "_resolve", lambda root, prog, dirs=runcard.SAFE_DIRS: str(exe))
    if os.name != "nt":
        assert runcard._login_exe(Path(root), "codex") == str(exe)
        exe.chmod(0o777)
        with pytest.raises(Refused, match="changed by others"):
            runcard._login_exe(Path(root), "codex")


@POSIX
def test_a_sign_in_that_takes_too_long_is_stopped_and_answers_nothing(tk, run, signin_here, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "codex login")
    monkeypatch.setattr(runcard, "_green", lambda root, name, exe=None: True)
    monkeypatch.setattr(runcard, "_resolve", lambda root, prog, dirs=runcard.SAFE_DIRS: "/bin/sleep")
    monkeypatch.setattr(runcard, "check_spec", lambda root, spec: {**spec, "argv": ["sleep", "30"]})
    stopped = []
    monkeypatch.setattr(
        runcard, "_stop_terminal_group", lambda p: stopped.append(p.pid) or p.kill() or p.wait()
    )
    _start(root, tid, q["id"])
    rc = runcard.signin(Path(root), tid, q["id"], _nonce(signin_here), say=lambda s: None, timeout=0.5)
    assert rc == 1 and stopped and _q(root, tid, q["id"])["answer"] is None
    t = tickets.load(root, tid)
    last = review.run_last(t, _q(root, tid, q["id"]), _q(root, tid, q["id"])["card"], Path(root))
    assert "longer than 15 minutes" in last["run_last"]["error"]


def test_the_plain_terminal_is_called_sign_in_while_a_sign_in_window_is_in_front(proj, monkeypatch):
    from orch import runs_live, sessions

    class R:
        returncode = 0
        stdout = "sign-in\n"

    monkeypatch.setattr(runs_live, "tmux", lambda root, *a, **k: R())
    assert sessions._signin_shown(Path(proj), "t_term01")
    R.stdout = "zsh\n"
    assert not sessions._signin_shown(Path(proj), "t_term01")


# ------------------------------------------------------------------ an add-on's own commands (ORCH-1749)

_DEMO_CARDS = [
    {
        "args": ["add", "{part:notes|mail}"],
        "changes": "Turns on {part} in Demo",
        "undo": ["remove", "{part}"],
    },
    {"args": ["notes", "folder", "{folder}"], "changes": "Demo reads notes from {folder}"},
]


@pytest.fixture
def demo_on(monkeypatch):
    """An add-on that is on and offers two commands for cards in its manifest ([[run_card]])."""
    from orch import addons

    monkeypatch.setattr(
        addons, "active_manifests", lambda root: {"demo": {"name": "demo", "run_card": _DEMO_CARDS}}
    )


def test_an_addon_command_has_no_run_it_now_unless_its_manifest_offers_it(tk, run):
    _root, tid = tk
    spec = _card(run, tid, "orch demo add notes")["card"]["run"]
    assert spec["class"] == "copy" and "op" not in spec  # only the terminal, after Enter (ORCH-4903)


def test_an_addon_command_gets_the_addons_own_words(tk, run, demo_on):
    _root, tid = tk
    spec = _card(run, tid, "orch demo add notes", "--changes", "I say what it does")["card"]["run"]
    assert spec["class"] == "orch" and spec["op"] == {
        "verb": "addon",
        "addon": "demo",
        "args": ["add", "notes"],
    }
    assert spec["changes"] == "Turns on notes in Demo" and spec["undo"] == "orch demo remove notes"
    spec = _card(run, tid, "orch demo notes folder '/Users/pat/My Notes'")["card"]["run"]
    full = os.path.realpath("/Users/pat/My Notes")
    assert spec["changes"] == f"Demo reads notes from {full}" and "undo" not in spec


def test_a_folder_slot_shows_the_full_path(tk, run, demo_on, monkeypatch, tmp_path):
    """ORCH-1911: ~ and .. in a {folder} slot are shown as the full path the add-on will read."""
    root, tid = tk
    home = tmp_path / "home"
    (home / "Notes").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    spec = _card(run, tid, "orch demo notes folder ~/x/../Notes")["card"]["run"]
    assert spec["changes"] == f"Demo reads notes from {os.path.realpath(home / 'Notes')}"
    assert spec["argv"][-1] == "~/x/../Notes"  # the command itself is run as it was shown
    spec = _card(run, tid, "orch demo notes folder notes")["card"]["run"]
    assert spec["changes"] == f"Demo reads notes from {os.path.realpath(Path(root) / 'notes')}"


@pytest.mark.parametrize(
    ("folder", "why"),
    [
        ("~/.ssh", "hidden folder in your home folder"),
        ("~/Notes/../.config/gh", "hidden folder in your home folder"),
        (".orch", "workspace's own files"),
        ("./.orch/tickets", "workspace's own files"),
    ],
)
def test_a_folder_slot_never_points_at_hidden_or_workspace_files(
    tk, run, demo_on, monkeypatch, tmp_path, folder, why
):
    """ORCH-1911: a card cannot choose a dot-folder in home or the workspace's .orch folder."""
    _root, tid = tk
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    code, out, err = _ask(run, tid, f"orch demo notes folder {folder}")
    assert code != 0 and why in out + err


@pytest.mark.parametrize(
    "command",
    [
        "orch demo add calendar",
        "orch demo add notes --all",
        "orch demo notes folder --evil",
        "orch demo remove notes",
    ],
)
def test_an_addon_command_off_its_shapes_has_no_run_it_now(tk, run, demo_on, command):
    _root, tid = tk
    spec = _card(run, tid, command)["card"]["run"]
    assert spec["class"] == "copy" and "op" not in spec  # only the terminal, after Enter (ORCH-4903)


def test_the_person_runs_an_addon_command_from_the_card(tk, run, demo_on, person_grant, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "orch demo add notes")
    ran = []
    monkeypatch.setattr(
        runcard, "_exec", lambda argv, cwd, timeout: (ran.append(argv), (0, "Notes is on.", 0.1))[1]
    )
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code == 0, out + err
    assert json.loads(out)["answered"] and _q(root, tid, q["id"])["answer"] == "I ran it"
    assert ran[0][-5:] == ["demo", "add", "notes", "--by", ME]


def test_an_addon_card_is_refused_once_the_addon_is_off(tk, run, demo_on, person_grant, monkeypatch):
    from orch import addons

    root, tid = tk
    q = _card(run, tid, "orch demo add notes")
    monkeypatch.setattr(addons, "active_manifests", lambda root: {})
    person_grant(root)
    code, out, err = _run_card(run, root, tid, q["id"])
    assert code != 0 and _q(root, tid, q["id"])["answer"] is None


# ---- ORCH-2984: on Windows a card's program is found in Windows' own folders and below Program Files

WIN_ENV = {
    "SystemRoot": "C:\\Windows",
    "ProgramFiles": "C:\\Program Files",
    "ProgramFiles(x86)": "C:\\Program Files (x86)",
    "LOCALAPPDATA": "C:\\Users\\Zoë Müller\\AppData\\Local",
    "APPDATA": "C:\\Users\\Zoë Müller\\AppData\\Roaming",
    "USERPROFILE": "C:\\Users\\Zoë Müller",
    "PATH": ";".join(
        [
            "C:\\Windows\\system32",
            '"C:\\Program Files\\Git\\cmd"',
            "c:\\program files (x86)\\GitHub CLI\\",
            "C:\\Users\\Zoë Müller\\AppData\\Local\\Programs\\Microsoft VS Code\\bin",
            "C:\\Users\\Zoë Müller\\Downloads\\tools",
            "C:\\Program Files Evil\\bin",
            "",
        ]
    ),
}


def test_windows_system_folders_are_windows_and_program_files():
    dirs = runcard.win_dirs(WIN_ENV)
    assert dirs[:3] == (
        "C:\\Windows\\System32",
        "C:\\Windows",
        "C:\\Windows\\System32\\WindowsPowerShell\\v1.0",
    )
    assert "C:\\Program Files\\Git\\cmd" in dirs
    assert "c:\\program files (x86)\\GitHub CLI\\" in dirs
    # a user's own folder, a lookalike name and the user's Programs folder are no system folder
    assert not any("Downloads" in d or "Evil" in d or "AppData" in d for d in dirs)


def test_windows_sign_in_programs_may_live_in_the_users_install_folders():
    dirs = runcard.win_dirs(WIN_ENV, login=True)
    assert "C:\\Users\\Zoë Müller\\AppData\\Local\\Programs\\Microsoft VS Code\\bin" in dirs
    assert "C:\\Users\\Zoë Müller\\AppData\\Roaming\\npm" in dirs
    assert "C:\\Users\\Zoë Müller\\.local\\bin" in dirs
    assert not any("Downloads" in d for d in dirs)
    assert set(runcard.win_dirs(WIN_ENV)) <= set(dirs)


def test_windows_folders_without_settings_fall_back_to_c_windows():
    assert runcard.win_dirs({}) == (
        "C:\\Windows\\System32",
        "C:\\Windows",
        "C:\\Windows\\System32\\WindowsPowerShell\\v1.0",
    )
    assert (
        runcard.win_dirs({"Path": "C:\\Program Files\\x", "ProgramFiles": "C:\\Program Files"})[-1]
        == "C:\\Program Files\\x"
    )


def test_on_windows_the_resolver_and_env_use_the_windows_folders(monkeypatch, tmp_path):
    monkeypatch.setattr(runcard.os, "name", "nt")
    monkeypatch.setattr(runcard.os, "environ", dict(WIN_ENV))
    seen = {}

    def which(prog, path=None):
        seen["path"] = path
        return None

    monkeypatch.setattr(runcard.shutil, "which", which)
    with pytest.raises(Refused, match="not installed"):
        runcard._resolve(tmp_path, "git")
    assert "C:\\Program Files\\Git\\cmd" in seen["path"]  # joined with this computer's separator
    assert "/usr/bin" not in seen["path"]
    assert runcard.safe_dirs(login=True) == runcard.win_dirs(WIN_ENV, login=True)


@pytest.mark.skipif(not hasattr(os, "getuid"), reason="Linux only")
def test_card_environment_reaches_the_linux_service_manager(tmp_path, monkeypatch):
    from orch import userbus

    run = tmp_path / "run"
    monkeypatch.setattr(userbus, "RUN_USER", run)
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/somewhere/else")  # never copied from the dashboard
    envs = (runcard._env, runcard._cardrun_env, runcard._login_env)
    assert not any("XDG_RUNTIME_DIR" in f(tmp_path) for f in envs)
    mine = run / str(os.getuid())
    mine.mkdir(parents=True)
    (mine / "bus").touch()
    for f in envs:
        env = f(tmp_path)
        assert env["XDG_RUNTIME_DIR"] == str(mine)
        assert env["DBUS_SESSION_BUS_ADDRESS"] == f"unix:path={mine / 'bus'}"


@pytest.mark.skipif(
    not Path(f"/run/user/{getattr(os, 'getuid', lambda: -1)()}/bus").exists()
    or not shutil.which("systemctl"),
    reason="needs a real Linux user service manager",
)
def test_card_environment_really_reaches_systemctl(tmp_path):
    cp = subprocess.run(
        ["systemctl", "--user", "show-environment"],
        env=runcard._env(tmp_path), capture_output=True, text=True, timeout=30,
    )  # fmt: skip
    assert cp.returncode == 0, cp.stderr


# ------------------------------------------------------------------ Undo of a setting (ORCH-7039)


def _undo(run, root, tid, qid, *extra, by=ME):
    d = _digest(root, tid, qid)
    return run("review", "run", tid, qid, "--digest", d, "--undo", *extra, "--json", "--by", by)


def test_undo_puts_the_setting_back_once_and_the_helper_reads_it(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    assert runcard.undo_words(root, _q(root, tid, q["id"])) is None, "nothing ran yet"
    row = next(r for r in review.stack(Path(root)) if r["key"] == q["id"])
    assert row["run_undo"], "the card says what Undo will do before the click"
    person_grant(root)
    assert _run_card(run, root, tid, q["id"])[0] == 0
    done = json.loads(run("review", "list", "--answered", "--json")[1])[0]
    assert done["undo"] == row["run_undo"]
    code, out, err = _undo(run, root, tid, q["id"])  # no grant: a helper cannot
    assert code == 2 and runcard._current(Path(root), "workflow.reviewer_look") == "on", out + err
    person_grant(root)
    code, out, err = _undo(run, root, tid, q["id"])
    assert code == 0, out + err
    assert runcard._current(Path(root), "workflow.reviewer_look") == "off"
    stored = _q(root, tid, q["id"])
    assert "then taken back" in tickets.answer_words(stored)
    assert "took it back" in review.applies_now_block(tickets.load(root, tid))
    assert "undo" not in json.loads(run("review", "list", "--answered", "--json")[1])[0]
    person_grant(root)
    code, out, err = _undo(run, root, tid, q["id"])
    assert code == 2 and "taken back already" in out + err


def test_undo_is_refused_when_the_setting_changed_since(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    person_grant(root)
    assert _run_card(run, root, tid, q["id"])[0] == 0
    assert runcard.undo_words(root, _q(root, tid, q["id"]))
    run("config", "set", "workflow.reviewer_look", "off", "--by", ME)
    assert runcard.undo_words(root, _q(root, tid, q["id"])) is None, "not offered any more"
    person_grant(root)
    code, out, err = _undo(run, root, tid, q["id"])
    assert code == 2 and "changed again since" in out + err


def test_no_undo_when_the_click_changed_nothing(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "orch config set workflow.reviewer_look on")
    assert run("config", "set", "workflow.reviewer_look", "on", "--by", ME)[0] == 0
    person_grant(root)
    assert _run_card(run, root, tid, q["id"])[0] == 0
    assert runcard.undo_words(root, _q(root, tid, q["id"])) is None
    person_grant(root)
    assert _undo(run, root, tid, q["id"])[0] == 2
    assert runcard._current(Path(root), "workflow.reviewer_look") == "on"


@POSIX
def test_a_command_that_is_no_setting_has_no_undo(tk, run, person_grant):
    root, tid = tk
    q = _card(run, tid, "echo hi")
    person_grant(root)
    assert _run_card(run, root, tid, q["id"], "--confirmed")[0] == 0
    assert runcard.undo_words(root, _q(root, tid, q["id"])) is None
    person_grant(root)
    assert _undo(run, root, tid, q["id"])[0] == 2


# ------------------------------------------------------------------ words never press a real act (ORCH-7039)


def _link(run, tid):
    card = ("--link", "The trip page", "--open", "https://example.com/trip", "--then", "I publish it")
    code, out, err = run("ask", tid, "Put the trip page online?", *card, "--json", "--by", "agent:x")
    assert code == 0, out + err
    return json.loads(out)["id"]


@pytest.mark.parametrize("words", ["yes", "Put it live", "Looks good", "ok, publish it"])
def test_typed_words_never_put_a_link_live(tk, run, words):
    root, tid = tk
    qid = _link(run, tid)
    code, out, err = run("answer", tid, qid, words, "--by", ME)
    assert code == 2 and "buttons on its card" in out + err, out + err
    assert _q(root, tid, qid)["answer"] is None
    code, out, err = run("review", "answer", tid, qid, "--verdict", "talk", "--note",
                         json.dumps({"text": words}), "--by", ME)  # fmt: skip
    assert _q(root, tid, qid)["decision"]["action"] == "send_back", "words on the card ask for a change"


def test_a_second_yes_is_refused(tk, run):
    root, tid = tk
    qid = _link(run, tid)
    d = _digest(root, tid, qid)
    assert run("review", "answer", tid, qid, "--verdict", "ok", "--digest", d, "--by", ME)[0] == 0
    code, out, err = run("review", "answer", tid, qid, "--verdict", "ok", "--digest", d, "--by", ME)
    assert code == 2 and "already" in out + err


# ------------------------------------------------------------------ Try it yourself (ORCH-7039)


def test_steps_to_try_by_hand_are_their_own_card(tk, run, person_grant):
    root, tid = tk
    code, out, err = run("ask", tid, "Please try the card reader once.", "--try", "Switch it on", "--try",
                         "Hold a card to it", "--json", "--by", "agent:x")  # fmt: skip
    assert code == 0, out + err
    qid = json.loads(out)["id"]
    row = next(r for r in review.stack(Path(root)) if r["key"] == qid)
    assert row["card_kind"]["kind"] == "try_yourself" and row["card"]["ok_label"] == "It works"
    assert row["card"]["preview"]["steps"] == ["Switch it on", "Hold a card to it"]
    person_grant(root)
    assert run("review", "answer", tid, qid, "--verdict", "no", "--by", ME)[0] == 0
    assert _q(root, tid, qid)["answer"] == "It does not work"
    assert "It does not work." in review.applies_now_block(tickets.load(root, tid))


@pytest.mark.parametrize(
    "extra", [("--option", "A"), ("--try", " "), sum((("--try", "x"),) * 6, ()), ("--ok", "Fine")]
)
def test_steps_to_try_take_no_other_answers(tk, run, extra):
    _root, tid = tk
    assert run("ask", tid, "Try it?", "--try", "One", *extra, "--by", "agent:x")[0] == 2
