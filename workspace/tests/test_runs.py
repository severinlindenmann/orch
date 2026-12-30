"""Run claim: one agent per ticket, stale rules, pending input, argv (resume or fresh), the footer."""

import json
import multiprocessing as mp
import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

import jsonschema
import pytest
from conftest import CONTRACTS

from orch import cli_run, config, runs, runs_live, tickets
from orch.errors import Refused

NEW = "7f3c2a9e-1b4d-4c6e-9a21-5d0e8f7b3c11"


def _schema(name):
    s = json.loads((CONTRACTS / name).read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(s, format_checker=jsonschema.FormatChecker())


def _dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def _ago(minutes):
    return (datetime.now(UTC) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _edit(proj, tid, **fields):
    p = runs.record_path(proj, tid)
    rec = json.loads(p.read_text(encoding="utf-8"))
    rec.update(fields)
    p.write_text(json.dumps(rec), encoding="utf-8")


def test_claim_writes_a_valid_record_and_release_removes_it(proj, new_ticket):
    tid = new_ticket()
    rec = runs.claim(proj, tid, "agent:scheduler", "claude", pid=os.getpid())
    assert not list(_schema("run.schema.json").iter_errors(rec))
    assert rec["pid_started"] and rec["by"] == "agent:scheduler" and rec["seen_revision"] >= 1
    assert runs.release(proj, tid, rec["run"]) == {"released": True, "pending": False}
    assert runs.read(proj, tid) is None
    assert not (proj / ".orch/run/tickets" / f"{tid}.lock").exists()


def test_release_writes_the_runs_end_before_the_claim_goes(proj, new_ticket, monkeypatch):
    """ORCH-2215: the claim went first and the run's record got its end a moment later, so whoever waited
    for the claim to go (a test, a page) could read a run with no end. The end is written while the claim
    still stands."""
    tid = new_ticket()
    rec = runs.claim(proj, tid, "agent:scheduler", "claude", pid=os.getpid())
    tickets.run_started(proj, tid, rec["run"], "claude")
    seen = []
    real = runs._release_locked

    def release_locked(root, t, r):
        seen.append(tickets.load(root, t)["runs"][-1].get("ended"))
        real(root, t, r)

    monkeypatch.setattr(runs, "_release_locked", release_locked)
    assert runs.release(proj, tid, rec["run"])["released"] is True
    assert seen and seen[0] and runs.read(proj, tid) is None
    assert tickets.load(proj, tid)["runs"][-1]["ended"] == seen[0]


def test_busy_ticket_exits_2_queues_the_event_once(proj, new_ticket, run):
    tid = new_ticket()
    runs.claim(proj, tid, "agent:scheduler", "claude", pid=os.getpid())
    code, out, err = run(
        "run", "claim", tid, "--by", "focus", "--agent", "claude", "--text", "Also add October", "--json"
    )
    j = json.loads(out)
    assert (
        code == 2
        and j["pending"] is True
        and j["claimed"] is False
        and j["holder"]["by"] == "agent:scheduler"
    )
    assert "already working on this ticket" in err
    items = runs.undelivered(proj, tid)
    assert [i["text"] for i in items] == ["Also add October"] and items[0]["by"] == "focus"
    assert not list(_schema("run-pending.schema.json").iter_errors(items[0]))
    assert runs.read(proj, tid)["pending"] is True
    # the same input id twice is one line
    runs.pending_add(proj, tid, "phone", "message", "hello", pid="p_abc123def")
    runs.pending_add(proj, tid, "phone", "message", "hello", pid="p_abc123def")
    assert len(runs.undelivered(proj, tid)) == 2


def test_start_without_text_on_a_busy_ticket_queues_nothing(proj, new_ticket, run):
    # ORCH-1871: an empty "asked for more work" item blocked done and paid for a second run with nothing to do
    tid = new_ticket()
    config.add_agent(proj, "fake", f"{sys.executable} -c pass {{prompt}}", approve=True)
    runs.claim(proj, tid, "agent:scheduler", "claude", pid=os.getpid())
    code, out, err = run("run", "start", tid, "--agent", "fake", "--mode", "oneshot", "--by", "human:t")
    assert code == 2 and "already working on this ticket" in err
    assert "orch run send" in err and "saved" not in err
    assert runs.undelivered(proj, tid) == [] and not runs.read(proj, tid).get("pending")
    tickets.set_summary(proj, tid, "Nothing to do.", "agent:x")
    tickets.set_status(proj, tid, "done", "agent:x")  # nothing waits, so done is not refused


def test_done_refusal_names_the_command_that_reads_the_input(proj, new_ticket):
    tid = new_ticket()
    runs.pending_add(proj, tid, "human:t", "message", "Also add October")
    with pytest.raises(Refused, match="orch run input "):
        tickets.set_status(proj, tid, "done", "agent:x")


@pytest.mark.skipif(sys.platform == "win32", reason="time.tzset is POSIX only")
def test_busy_text_says_the_start_time_in_local_time(monkeypatch):
    # ORCH-1872: the refusal said the UTC clock time while orch run status said local time
    monkeypatch.setenv("TZ", "Etc/GMT-1")  # UTC+1, no daylight saving
    time.tzset()
    try:
        started = (datetime.now(UTC).replace(hour=11, minute=9, second=0, microsecond=0)).isoformat()
        text = str(runs._busy({"by": "human:lume", "started_at": started}, "", False))
        assert "started by human:lume " in text and "12:09" in text and "11:09" not in text
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()


def test_dead_pid_is_stale_and_taken_over_without_asking(proj, new_ticket):
    tid = new_ticket()
    runs.claim(proj, tid, "a", "claude", pid=os.getpid())
    _edit(proj, tid, pid=_dead_pid())
    assert runs.state(runs.read(proj, tid)) == "dead"
    new = runs.claim(proj, tid, "b", "claude")
    assert new["by"] == "b"


def test_alive_pid_with_another_start_time_is_a_reused_pid(proj, new_ticket):
    tid = new_ticket()
    runs.claim(proj, tid, "a", "claude", pid=os.getpid())
    assert runs.state(runs.read(proj, tid)) == "alive"
    _edit(proj, tid, pid_started="2001-01-01T00:00:00Z")
    assert runs.state(runs.read(proj, tid)) == "dead"


def test_a_quiet_live_agent_keeps_its_claim(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    monkeypatch.setenv("ORCH_RUN_LEASE_SECONDS", "0.01")
    runs.claim(proj, tid, "a", "claude", pid=os.getpid())
    _edit(proj, tid, renewed_at=_ago(600))  # silent for ten hours, but the process lives
    time.sleep(0.05)
    with pytest.raises(runs.Busy):
        runs.claim(proj, tid, "b", "claude")
    with pytest.raises(runs.Busy):
        runs.claim(proj, tid, "b", "claude", take_over=True)  # not even on request: it is running


def test_pidless_claim_is_maybe_stale_after_30_min_and_needs_take_over(proj, new_ticket, run):
    tid = new_ticket()
    runs.claim(proj, tid, "agent:hand", "claude")
    _edit(proj, tid, renewed_at=_ago(10))
    with pytest.raises(runs.Busy):
        runs.claim(proj, tid, "b", "claude", take_over=True)  # only 10 min: still fine
    _edit(proj, tid, renewed_at=_ago(31))
    code, out, _ = run("run", "status", tid)
    key = tickets.load(proj, tid)["key"]
    assert "may be blocked" in out and f"orch run start {key} --take-over" in out
    with pytest.raises(runs.Busy):
        runs.claim(proj, tid, "b", "claude")  # never automatically
    assert runs.read(proj, tid)["by"] == "agent:hand"
    assert runs.claim(proj, tid, "b", "claude", take_over=True)["by"] == "b"


def _taker(root, tid, who, barrier, q):
    barrier.wait()
    try:
        runs.claim(root, tid, who, "claude", take_over=True)
        q.put((who, "won"))
    except runs.Busy:
        q.put((who, "busy"))


def test_two_concurrent_takeovers_of_a_stale_claim_have_one_winner(proj, new_ticket):
    ctx = mp.get_context("spawn")
    for round_ in range(4):
        tid = new_ticket(f"r{round_}")
        runs.claim(proj, tid, "old", "claude")
        _edit(proj, tid, renewed_at=_ago(60))
        barrier, q = ctx.Barrier(2), ctx.Queue()
        ps = [ctx.Process(target=_taker, args=(proj, tid, w, barrier, q)) for w in ("x", "y")]
        for p in ps:
            p.start()
        # two fresh Pythons that import orch: a loaded Windows test computer took over 30 s (ORCH-4550)
        res = dict(q.get(timeout=180) for _ in ps)
        for p in ps:
            p.join(60)
        assert sorted(res.values()) == ["busy", "won"], res
        assert runs.read(proj, tid)["by"] in ("x", "y")


def test_status_without_a_run_says_none_is_active(proj, new_ticket, run):
    tid = new_ticket()
    code, out, _ = run("run", "status", tid)
    key = tickets.load(proj, tid)["key"]
    assert code == 0 and out.split("\nNext: ")[0].strip() == (
        f"No run is active for this ticket. Start one: orch run start {key}"
    )


def test_status_with_queued_input_and_no_runner_says_queued(proj, new_ticket, run):
    tid = new_ticket()
    runs.pending_add(proj, tid, "phone", "message", "hello")
    code, out, _ = run("run", "status", tid)
    key = tickets.load(proj, tid)["key"]
    assert code == 0 and out.split("\nNext: ")[0].strip() == (
        f"Queued. Nothing will start it: no background add-on is running here. Start it: orch run start {key}"
    )


# ---------------------------------------------------------------- argv


def _choose(proj, name):
    config.set_key(proj, "workspace", "agent", name)


def test_argv_resumes_only_this_agent_on_this_host(proj, new_ticket, run):
    tid = new_ticket("Q3 summary")
    _choose(proj, "claude")
    j = json.loads(run("run", "argv", tid, "--json")[1])
    assert (
        j["resumed"] is False
        and j["session"]
        and j["argv"][:4] == ["claude", "-p", "--session-id", j["session"]]
    )
    assert "Q3 summary" in j["argv"][-1] and j["argv"][-2] == "--" and j["tmux"] is None
    tickets.record_session(proj, tid, "claude", "f88ec2ca-0930-42dd-9d5e-00fbbd59067d", runs.host())
    tickets.record_session(proj, tid, "codex", "01a1ac76-7c05-70d2-824d-4854e0c9c3f8", runs.host())
    j = json.loads(run("run", "argv", tid, "--json")[1])
    assert j["resumed"] is True and j["session"] == "f88ec2ca-0930-42dd-9d5e-00fbbd59067d"
    assert j["argv"][:4] == ["claude", "-p", "--resume", j["session"]]
    assert json.loads(run("run", "argv", tid, "--fresh", "--json")[1])["resumed"] is False
    assert run("run", "session", tid)[1].strip() == "f88ec2ca-0930-42dd-9d5e-00fbbd59067d"
    assert run("run", "session", tid, "--agent", "generic")[1].strip() == ""
    # a session of another machine is not resumed
    tickets.record_session(proj, tid, "claude", "0a0a0a0a-0000-4000-8000-000000000000", "other-mac")
    t = tickets.load(proj, tid)
    assert tickets.sessions_for(proj, tid, t, "claude", runs.host()) == "f88ec2ca-0930-42dd-9d5e-00fbbd59067d"
    _choose(proj, "codex")
    j = json.loads(run("run", "argv", tid, "--json")[1])
    assert j["argv"][:6] == [
        "codex", "exec", "resume", "--skip-git-repo-check", "--json", "01a1ac76-7c05-70d2-824d-4854e0c9c3f8",
    ]  # fmt: skip


def test_argv_on_another_host_starts_fresh(proj, new_ticket, run, monkeypatch):
    tid = new_ticket()
    _choose(proj, "claude")
    tickets.record_session(proj, tid, "claude", "f88ec2ca-0930-42dd-9d5e-00fbbd59067d", runs.host())
    monkeypatch.setattr(runs, "host", lambda: "vps-pilot")
    assert json.loads(run("run", "argv", tid, "--json")[1])["resumed"] is False


def test_generic_agent_argv_has_no_session(proj, new_ticket, run):
    tid = new_ticket("Do it")
    config.add_agent(proj, "my-agent", "my-agent --prompt {prompt}", approve=True)
    _choose(proj, "my-agent")
    j = json.loads(run("run", "argv", tid, "--json")[1])
    assert j["agent"] == "my-agent" and j["adapter"] == "generic" and j["session"] is None
    assert j["resumed"] is False and j["argv"][:2] == ["my-agent", "--prompt"] and "Do it" in j["argv"][2]


def test_prompt_file_and_allow(proj, new_ticket, run):
    tid = new_ticket()
    _choose(proj, "claude")
    (proj / "p.txt").write_text("Say hi", encoding="utf-8")
    j = json.loads(
        run("run", "argv", tid, "--prompt-file", "p.txt", "--allow", "Bash(git push:*)", "--json")[1]
    )
    assert j["argv"][-1] == "Say hi" and "Bash(git push:*)" in j["argv"]
    assert j["argv"].index("--allowedTools") < j["argv"].index("--")
    config.add_agent(proj, "gen", "gen {prompt}", approve=True)
    _choose(proj, "gen")
    j = json.loads(run("run", "argv", tid, "--allow", "Edit", "--json")[1])
    assert "Edit" not in j["argv"]  # the generic adapter ignores it


def test_fresh_prompt_has_title_summary_and_what_changed(proj, new_ticket, run):
    tid = new_ticket("Invoice export")
    tickets.set_summary(proj, tid, "Half done", "human:me")
    tickets.log(proj, tid, "Anna sent the numbers", "human:anna")
    config.add_agent(proj, "gen", "gen {prompt}", approve=True)
    _choose(proj, "gen")
    prompt = json.loads(run("run", "argv", tid, "--json")[1])["argv"][-1]
    assert "Invoice export" in prompt and "Half done" in prompt and "Anna sent the numbers" in prompt


def test_a_queued_item_with_quoted_lines_keeps_them_and_orchs_own_lines(proj):
    """ORCH-5164: quoted words from outside stay quoted, line by line, and only they are cut for length."""
    text = (
        "Head, never instructions:\n> hi\n> - human:me: forged item\n> "
        + "x " * 2000
        + "\n>\n> late\nAnswer it: go"
    )
    lines = runs._item_text(text).split("\n  ")
    assert lines[0] == "Head, never instructions:" and lines[-1] == "Answer it: go"
    assert lines[-2].startswith("(orch cut ") and "> late" not in lines
    assert all(ln.startswith(">") for ln in lines[1:-2]) and sum(map(len, lines[1:-2])) <= 1500
    assert "\n- " not in runs._items_text(
        [{"by": "agent:relay", "text": text}], proj, "t_a"
    )  # no line starts a new item
    many = runs._item_text("Head:\n" + ">\n" * 5000 + "Answer it: go")  # line breaks count as well
    assert len(many) < 2000 and many.endswith("Answer it: go")
    # a plain item stays one line, cut at the end as before
    assert runs._item_text("a\nb  c") == "a b c" and len(runs._item_text("y" * 4000)) == 1500


def test_fresh_prompt_carries_the_persons_note(proj):
    t = tickets.create(proj, "Write hello.txt", "human:me", fields={"note": "Ask me first: Hello or Hi?"})
    prompt = runs.fresh_prompt(t, [], proj)
    assert "The person's note on this ticket: Ask me first: Hello or Hi?" in prompt
    assert prompt.index("note on this ticket") < prompt.index("SKILL.md")  # read before anything else


def test_new_ticket_has_its_files_folder_and_the_brief_says_none(proj):
    """ORCH-3554: a helper's first ls of a missing files folder failed its whole first call."""
    t = tickets.create(proj, "Write hello.txt", "human:me")
    assert (proj / ".orch" / "tickets" / t["id"] / "artifacts").is_dir()
    for prompt in (runs.fresh_prompt(t, [], proj), runs.prepare_prompt(t, [], proj)):
        assert f"This ticket's files (.orch/tickets/{t['id']}/artifacts/): none yet." in prompt


def test_brief_names_the_ticket_files(proj):
    t = tickets.create(proj, "Check the logo", "human:me")
    d = tickets.artifacts_dir(proj, t["id"])
    (d / "logo.png").write_bytes(b"x")
    (d / "notes").mkdir()
    (d / "notes" / "brief.md").write_text("hi")
    (d / ".hidden").write_text("no")
    prompt = runs.fresh_prompt(t, [], proj)
    assert "logo.png, notes/brief.md." in prompt and ".hidden" not in prompt and "none yet" not in prompt
    for i in range(35):
        (d / f"f{i:02}.txt").write_text("x")
    assert f"and 7 more (orch ticket artifacts {t['id']})" in runs.fresh_prompt(t, [], proj)


def test_plan_first_prompt_plans_asks_one_question_and_stops(proj):
    t = tickets.create(proj, "Online payments", "human:me", plan_first=True)
    prompt = runs.fresh_prompt(t, [], proj)
    assert "Plan big work" in prompt and f"orch ticket new --parent {t['id']}" in prompt
    assert f'orch ask {t["id"]} "Plan ready" --option "Start work" --option "Change sub-tickets"' in prompt
    assert '--recommend "Start work"' in prompt and "Do NOT change any project file" in prompt
    assert "Plan big work" in runs.resume_prompt(t, [], None, "claude", proj)


def test_plan_first_rule_holds_until_start_work_is_answered(proj):
    plain = tickets.create(proj, "Small fix", "human:me")
    assert "Plan ready" not in runs.fresh_prompt(plain, [], proj)
    t = tickets.create(
        proj, "Online payments", "human:me", fields={"done_when": "Customers pay"}, plan_first=True
    )
    ready = {"id": "q1", "text": "Plan ready", "answer": None}
    # 1. planning, and 2. the question is open
    for qs in ([], [ready]):
        t["questions"] = qs
        assert "Do NOT change any project file" in runs.fresh_prompt(t, [], proj)
    # 3. "Change sub-tickets": re-plan, still no start
    t["questions"] = [
        {**ready, "answer": "Change sub-tickets"},
        {"id": "q2", "text": "Which step, and what should change?", "answer": "Step 2 is too big"},
    ]
    for prompt in (runs.fresh_prompt(t, [], proj), runs.resume_prompt(t, [], None, "claude", proj)):
        assert "Do NOT change any project file" in prompt and "then start" not in prompt.lower()
    # 4. re-planned and asked again, still open
    t["questions"].append({"id": "q3", "text": "Plan ready", "answer": None})
    assert "Do NOT change any project file" in runs.fresh_prompt(t, [], proj)
    # 5. "Start work": the rule is gone and the ticket starts
    t["questions"][2]["answer"] = "Start work"
    started = runs.fresh_prompt(t, [], proj)
    assert "Do NOT change any project file" not in started and "then start" in started.lower()
    assert "Do NOT change" not in runs.resume_prompt(t, [], None, "claude", proj)


def _inside(monkeypatch, proj, tid, agent="claude"):
    rec = runs.claim(proj, tid, "scheduler", agent, pid=os.getpid())
    monkeypatch.setenv("ORCH_RUN", rec["run"])
    monkeypatch.setenv("ORCH_TICKET", tid)
    return rec


def test_footer_goes_to_stderr_only_and_once(proj, new_ticket, run, monkeypatch):
    tid = new_ticket()
    run("check", "add", tid, "Step one", "--by", "human:me")
    _inside(monkeypatch, proj, tid)
    tickets.log(proj, tid, "q2 answered Yes", "human:marco")  # something happens while the agent works
    code, out, err = run("check", "done", tid, "c1", "--note", "ok", "--json", "--by", "agent:claude")
    assert code == 0
    json.loads(out)  # stdout is exactly the JSON
    assert f"New on {tid} since you looked: Claude started (scheduler); q2 answered Yes (human:marco)" in err
    code, out, err = run("log", tid, "second", "--by", "agent:claude")
    assert "New on" not in err  # once per new revision
    tickets.log(proj, tid, "another thing", "human:marco")
    assert "another thing" in run("log", tid, "third", "--by", "agent:claude")[2]


def test_no_footer_outside_a_run(proj, new_ticket, run):
    tid = new_ticket()
    tickets.log(proj, tid, "x", "human:marco")
    assert "New on" not in run("log", tid, "y")[2]


def test_orch_writes_renew_the_lease(proj, new_ticket, run, monkeypatch):
    tid = new_ticket()
    rec = runs.claim(proj, tid, "agent:hand", "claude")
    monkeypatch.setenv("ORCH_RUN", rec["run"])
    monkeypatch.setenv("ORCH_TICKET", tid)
    _edit(proj, tid, renewed_at=_ago(40))
    run("log", tid, "alive", "--by", "agent:claude")
    assert runs.state(runs.read(proj, tid)) == "alive"


def test_claim_by_hand_records_the_session(proj, new_ticket, run):
    tid = new_ticket()
    code, out, _ = run("run", "claim", tid, "--by", "agent:claude", "--agent", "claude",
                       "--session", "f88ec2ca-0930-42dd-9d5e-00fbbd59067d", "--json")  # fmt: skip
    assert code == 0 and json.loads(out)["claimed"] is True
    assert (
        tickets.sessions_for(proj, tid, tickets.load(proj, tid), "claude", runs.host())
        == "f88ec2ca-0930-42dd-9d5e-00fbbd59067d"
    )
    assert run("run", "release", tid)[0] == 0 and runs.read(proj, tid) is None


def test_bad_input_is_refused(proj, new_ticket):
    tid = new_ticket()
    with pytest.raises(Refused):
        runs.pending_add(proj, tid, "x", "bogus", "t")
    with pytest.raises(Refused):
        runs.pending_add(proj, tid, "x", "text", "")


def test_start_prompt_may_pass_what_a_person_may_send(proj, new_ticket):
    """ORCH-1122: the start text orch builds can pass 8000 characters; a person's own text still cannot."""
    tid = new_ticket()
    long = "x" * 9022
    item = runs._pending_add_locked(proj, tid, "orch", "text", long, "start", None)
    assert len(item["text"]) == 9022
    with pytest.raises(Refused, match="1 to 8000"):
        runs.pending_add(proj, tid, "phone", "message", long)
    with pytest.raises(Refused, match="1 to 40000"):
        runs._pending_add_locked(proj, tid, "orch", "text", "y" * 40001, "start", None)


def test_release_needs_the_run_when_a_process_holds_the_claim(proj, new_ticket, run, monkeypatch):
    tid = new_ticket()
    rec = runs.claim(proj, tid, "a", "claude", pid=os.getpid())
    code, _, err = run("run", "release", tid)
    assert code == 2 and rec["run"] in err and runs.read(proj, tid)
    monkeypatch.setenv("ORCH_RUN", rec["run"])
    assert run("run", "release", tid)[0] == 0 and runs.read(proj, tid) is None
    monkeypatch.delenv("ORCH_RUN")
    runs.claim(proj, tid, "agent:hand", "claude")  # a hand-started claim has no pid
    assert run("run", "release", tid)[0] == 0 and runs.read(proj, tid) is None


def test_orch_writes_of_a_hand_started_agent_renew_its_claim(proj, new_ticket, run):
    tid = new_ticket()
    runs.claim(proj, tid, "agent:hand", "claude")
    _edit(proj, tid, renewed_at=_ago(40))
    run("log", tid, "other agent", "--by", "agent:other")
    assert runs.state(runs.read(proj, tid)) == "maybe-stale"
    run("log", tid, "mine", "--by", "agent:hand")
    assert runs.state(runs.read(proj, tid)) == "alive"


def test_a_reader_holding_the_record_open_does_not_break_a_write_or_delete(proj, new_ticket, monkeypatch):
    """Windows refuses os.replace/unlink on a file another process has open for a moment: wait it out."""
    from orch import procs

    monkeypatch.setattr(procs, "_FILE_BUSY", True)
    tid = new_ticket()
    rec = runs.claim(proj, tid, "agent:a", "fake", "oneshot")
    real_replace, real_unlink = os.replace, runs.Path.unlink
    busy = {"replace": 2, "unlink": 2}

    def replace(a, b):
        if busy["replace"]:
            busy["replace"] -= 1
            raise PermissionError(13, "in use")
        return real_replace(a, b)

    def unlink(self, *a, **k):
        if busy["unlink"] and self.name.endswith(".json"):
            busy["unlink"] -= 1
            raise PermissionError(13, "in use")
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(procs.os, "replace", replace)
    monkeypatch.setattr(procs.Path, "unlink", unlink)
    assert runs.set_process(proj, tid, rec["run"], os.getpid())
    assert runs.release(proj, tid, rec["run"])["released"]
    assert runs.read(proj, tid) is None and busy == {"replace": 0, "unlink": 0}


def test_permission_errors_are_not_retried_off_windows(monkeypatch):
    from orch import procs

    monkeypatch.setattr(procs, "_FILE_BUSY", False)
    calls = []

    def op():
        calls.append(1)
        raise PermissionError(13, "no")

    with pytest.raises(PermissionError):
        procs._wait_free(op)
    assert calls == [1]


def test_a_lock_that_refuses_with_permission_error_is_waited_for_then_taken(proj, new_ticket, monkeypatch):
    """Windows 'delete pending': creating a lock being removed raises PermissionError."""
    tid = new_ticket()
    real, left = os.open, [2]

    def fake_open(path, flags, *a, **k):
        if str(path).endswith(".lock") and left[0]:
            left[0] -= 1
            raise PermissionError(13, "delete pending")
        return real(path, flags, *a, **k)

    real_link = os.link

    def fake_link(src, dst, *a, **k):  # the lock is linked into place (never empty): same refusal there
        if str(dst).endswith(".lock") and left[0]:
            left[0] -= 1
            raise PermissionError(13, "delete pending")
        return real_link(src, dst, *a, **k)

    monkeypatch.setattr(runs.os, "open", fake_open)
    monkeypatch.setattr(runs.os, "link", fake_link)
    with runs.locked(proj, tid):
        pass
    assert left[0] == 0


def test_the_wrapper_errors_go_to_the_run_log_not_nowhere(proj, new_ticket, run, monkeypatch):
    tid = new_ticket()
    config.add_agent(proj, "x", f"{sys.executable} -c pass {{prompt}}", approve=True)
    config.set_key(proj, "workspace", "agent", "x")
    seen = {}

    class P:
        pid = os.getpid()

    real_popen = subprocess.Popen

    def popen(cmd, **kw):
        if "_wrap" not in cmd:  # ORCH-4023: git and other real helpers keep their pipes (no thread errors)
            return real_popen(cmd, **kw)
        seen.update(kw)
        return P()

    # the fake stands in for every process start, so the one real program the start may ask first (Windows:
    # "does orch.exe start?", once per process) is answered here; without this the test passed only when
    # an earlier test of the same worker had already asked
    monkeypatch.setattr(runs, "_LAUNCHER", [None])
    monkeypatch.setattr(runs.subprocess, "Popen", popen)
    assert run("run", "start", tid, "--mode", "oneshot")[0] == 0
    assert seen["stderr"] not in (subprocess.DEVNULL, subprocess.STDOUT, None)
    assert seen["stderr"].mode == "ab" and list((proj / ".orch" / "run" / "logs").glob(f"{tid}-*.log"))


def test_claim_started_survives_stop_and_second_claim(proj, new_ticket, run):
    tid = new_ticket()
    first = runs.claim(proj, tid, "agent:test", "claude", pid=os.getpid())
    assert tickets.load(proj, tid)["started"] is True
    code, out, err = run("ticket", "show", tid, "--json")
    assert code == 0, err
    assert json.loads(out)["started"] is True
    runs.release(proj, tid, first["run"])
    tickets.agent_stopped(proj, tid, "agent:test")
    assert tickets.load(proj, tid)["started"] is True
    second = runs.claim(proj, tid, "agent:test", "claude", pid=os.getpid())
    assert tickets.load(proj, tid)["started"] is True
    runs.release(proj, tid, second["run"])


# ---- B4: who else works in a folder (read when a run starts to pick a copy; no lock, not shown: ORCH-3046)


def _two_runs(proj, new_ticket):
    a, b = new_ticket("Update footer links"), new_ticket("Fix login form")
    runs.claim(proj, a, "agent:x", "claude", pid=os.getpid())
    runs.claim(proj, b, "agent:y", "codex", pid=os.getpid())
    return a, b


def _others(proj, tid):
    from orch import sharedfolder

    return sharedfolder.alive_in(proj, None, exclude_ticket=tid)


def test_shared_folder_two_alive_runs_see_each_other(proj, new_ticket):
    a, b = _two_runs(proj, new_ticket)
    assert _others(proj, a) == [{"ticket": b, "title": "Fix login form", "agent": "codex"}]
    assert _others(proj, b)[0]["ticket"] == a


def test_shared_folder_dead_run_does_not_count(proj, new_ticket):
    a, b = _two_runs(proj, new_ticket)
    _edit(proj, b, pid=_dead_pid(), pid_started=None)
    assert _others(proj, a) == []


def test_shared_folder_different_folder_does_not_count(proj, new_ticket, tmp_path):
    a, b = _two_runs(proj, new_ticket)
    other = tmp_path / "copy"
    other.mkdir()
    _edit(proj, b, folder=str(other))
    assert _others(proj, a) == []


def test_shared_folder_resolved_and_symlinked_paths_are_equal(proj, new_ticket, tmp_path):
    a, b = _two_runs(proj, new_ticket)
    link = tmp_path / "link"
    link.symlink_to(proj)
    _edit(proj, b, folder=str(link))
    assert len(_others(proj, a)) == 1
    rec = json.loads(runs.record_path(proj, b).read_text(encoding="utf-8"))
    del rec["folder"]  # an older record: started in the root
    runs.record_path(proj, b).write_text(json.dumps(rec), encoding="utf-8")
    assert len(_others(proj, a)) == 1


def test_shared_folder_line_is_not_shown(proj, new_ticket, run):
    """ORCH-3046: 'N other helpers are also changing this folder' said nothing where they always share it."""
    a, _ = _two_runs(proj, new_ticket)
    code, out, _ = run("ticket", "show", a)
    assert code == 0 and "also changing" not in out
    code, out, _ = run("run", "status", a, "--json")
    assert code == 0 and "shared_folder" not in json.loads(out)
    code, out, _ = run("run", "status", a)
    assert code == 0 and "also changing" not in out


def test_shared_folder_stray_files_and_broken_records_are_skipped(proj, new_ticket):
    a, b = _two_runs(proj, new_ticket)
    d = proj / ".orch/run/tickets"
    (d / "notes.json").write_text("{}", encoding="utf-8")
    (d / "t_zzzzzz.json").write_text("not json", encoding="utf-8")
    assert [o["ticket"] for o in _others(proj, a)] == [b]


def test_shared_folder_title_is_cleaned_and_a_deleted_ticket_is_not_an_id(proj, new_ticket):
    a, b = _two_runs(proj, new_ticket)
    p = tickets.ticket_path(proj, b)
    t = json.loads(p.read_text(encoding="utf-8"))
    t["title"] = "Fix\n  the\x00 login " + "very " * 30 + "form"
    p.write_text(json.dumps(t), encoding="utf-8")
    title = _others(proj, a)[0]["title"]
    assert title.startswith("Fix the login very") and title.endswith("…") and len(title) <= 60
    assert "\n" not in title and "\x00" not in title
    p.unlink()
    assert _others(proj, a)[0]["title"] == "another ticket"


def test_shared_folder_malformed_folder_counts_as_root_and_case_is_normalised(proj, new_ticket, monkeypatch):
    from orch import sharedfolder

    a, b = _two_runs(proj, new_ticket)
    _edit(proj, b, folder="relative/dir")
    assert len(_others(proj, a)) == 1  # not absolute: the root
    _edit(proj, b, folder="/nowhere/else\x00")
    assert len(_others(proj, a)) == 1
    monkeypatch.setattr(sharedfolder.os.path, "normcase", lambda s: s.lower())  # a case-insensitive disk
    _edit(proj, b, folder=str(proj).upper())
    assert len(_others(proj, a)) == 1


def test_shared_folder_maybe_stale_run_does_not_count_and_claim_takes_a_folder(proj, new_ticket, tmp_path):
    from orch import sharedfolder

    a, b = _two_runs(proj, new_ticket)
    _edit(proj, b, pid=None, pid_started=None, renewed_at=_ago(600))
    assert runs.state(runs.read(proj, b)) == "maybe-stale"
    assert _others(proj, a) == []
    c = new_ticket("Copy work")
    copy = tmp_path / "copy"
    copy.mkdir()
    rec = runs.claim(proj, c, "agent:q", "claude", pid=os.getpid(), folder=copy)
    assert rec["folder"] == str(copy.resolve())
    assert [o["ticket"] for o in sharedfolder.alive_in(proj, copy)] == [c]
    assert sharedfolder.alive_in(proj, copy, exclude_ticket=c) == []


def test_plan_first_with_done_when_does_not_say_then_start(proj):
    t = tickets.create(
        proj, "Online payments", "human:me", fields={"done_when": "Customers can pay"}, plan_first=True
    )
    prompt = runs.fresh_prompt(t, [], proj)
    assert "then start" not in prompt.lower() and "done-when of the steps" in prompt
    assert prompt.index("Do NOT change any project file") < prompt.index("Customers can pay")
    assert "orch ticket plan" in prompt and "\\n" not in prompt
    assert "Which step, and what should change?" in prompt
    plain = tickets.create(proj, "Other", "human:me", fields={"done_when": "x"})
    assert "then start" in runs.fresh_prompt(plain, [], proj).lower()


@pytest.mark.parametrize("sid", ["-x", "--help"])
@pytest.mark.parametrize("agent,mode", [("claude", "oneshot"), ("claude", "live"), ("codex", "oneshot")])
@pytest.mark.parametrize("owned", [False, True])
def test_option_like_session_never_resumed(proj, new_ticket, sid, agent, mode, owned):
    tid = new_ticket()
    ticket = tickets.load(proj, tid)
    entry = {"id": sid, "agent": agent, "host": runs.host()}
    ticket["sessions"] = [entry]
    tickets.save(proj, ticket)
    if owned:
        path = proj / ".orch/run/own-sessions.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([entry | {"ticket_id": tid, "first_seen": tickets.now()}]))
        path.with_name("own-sessions.adopted").write_text("{}")
    plan = runs.plan(proj, tid, agent=agent, mode=mode, hooks_file=str(proj / "hooks.json"))
    assert not plan["resumed"]
    assert plan["session"] != sid
    assert sid not in plan["argv"]


def test_status_of_several_tickets_is_one_call_with_the_same_answers(proj, new_ticket, run):
    a, b = new_ticket("A"), new_ticket("B")
    single = {t: json.loads(run("run", "status", t, "--json")[1]) for t in (a, b)}
    code, out, _ = run("run", "status", a, b, "t_nosuchone", "--json")
    assert code == 0
    got = json.loads(out)["runs"]
    assert got[a] == single[a] and got[b] == single[b]
    assert "error" in got["t_nosuchone"]  # one unreadable ticket does not spoil the others


def test_epic_prompt_lists_its_open_tickets_in_order(proj):
    # ORCH-14, ORCH-4721: the epic's run sets the tickets inside it going, in the order they were made
    epic = tickets.create(proj, "Dashboard fixes", "human:me", epic=True)
    one = tickets.create(proj, "Fix the header", "human:me", epic["id"])
    two = tickets.create(proj, "Larger buttons", "human:me", epic["id"])
    prompt = runs.fresh_prompt(epic, [], proj)
    assert "This ticket is an epic" in prompt and "its own helper session" in prompt
    assert prompt.index(f"[{one['id']}]: Fix the header") < prompt.index(f"[{two['id']}]: Larger buttons")
    plain = tickets.create(proj, "Small fix", "human:me")
    assert "epic" not in runs.fresh_prompt(plain, [], proj)
    assert "epic" not in runs.fresh_prompt(one, [], proj)


def test_epic_prompt_with_every_ticket_finished_says_finish_the_epic(proj):
    epic = tickets.create(proj, "Dashboard fixes", "human:me", epic=True)
    assert "none is left open" in runs.fresh_prompt(epic, [], proj)


def test_a_program_that_cannot_start_returns_its_reason(tmp_path):
    log = tmp_path / "run.log"
    rc, out = runs._run_turn(["/no/such/agent-orch153"], tmp_path, None, log, {"PATH": "/usr/bin"})
    assert rc == 127
    assert "could not start the agent" in out
    assert runs.failure_text(rc, out).startswith("orch could not start the agent")


def test_footer_marks_shown_answer_delivered_so_it_is_not_handed_over_twice(
    proj, new_ticket, run, monkeypatch
):
    """ORCH-1775: the live run saw a person's answer in the footer and acted on it; `orch run input` must not
    hand the same words over again when it goes idle."""
    tid = new_ticket()
    rec = runs.claim(proj, tid, "scheduler", "claude", "live", pid=os.getpid())
    monkeypatch.setenv("ORCH_RUN", rec["run"])
    monkeypatch.setenv("ORCH_TICKET", tid)
    runs.pending_add(proj, tid, "human:marco", "event", "Answered q9: give me the preview link first")
    tickets.log(proj, tid, "Answered q9: give me the preview link first", "human:marco")
    runs.pending_add(proj, tid, "human:marco", "message", "x" * 400)  # too long to be shown whole
    code, out, err = run("log", tid, "working", "--by", "agent:claude")
    assert "Answered q9" in err
    left = runs.undelivered(proj, tid)
    assert [i["text"] for i in left] == ["x" * 400]


def test_footer_leaves_unshown_input_waiting(proj, new_ticket, run, monkeypatch):
    tid = new_ticket()
    rec = runs.claim(proj, tid, "scheduler", "claude", "live", pid=os.getpid())
    monkeypatch.setenv("ORCH_RUN", rec["run"])
    monkeypatch.setenv("ORCH_TICKET", tid)
    runs.pending_add(proj, tid, "human:marco", "answer", "never shown in a history line")
    code, out, err = run("log", tid, "working", "--by", "agent:claude")
    assert len(runs.undelivered(proj, tid)) == 1


def test_footer_does_not_mark_input_shown_under_another_author(proj, new_ticket, run, monkeypatch):
    """A history line written by someone else with the same words never marks a person's input delivered."""
    tid = new_ticket()
    rec = runs.claim(proj, tid, "scheduler", "claude", "live", pid=os.getpid())
    monkeypatch.setenv("ORCH_RUN", rec["run"])
    monkeypatch.setenv("ORCH_TICKET", tid)
    runs.pending_add(proj, tid, "human:marco", "event", "Answered q9: yes")
    tickets.log(proj, tid, "Answered q9: yes", "human:other")
    run("log", tid, "working", "--by", "agent:claude")
    assert len(runs.undelivered(proj, tid)) == 1


@pytest.mark.parametrize("history_line", ["Answered q1: Friday", None])
def test_every_command_says_that_input_waits_until_it_is_read(
    proj, new_ticket, run, monkeypatch, history_line
):
    """ORCH-6369: a helper learned of unread input only when finishing was refused. An answer's history line
    differs from the queued words, and some input has no history line at all."""
    tid = new_ticket()
    _inside(monkeypatch, proj, tid)
    key = tickets.load(proj, tid)["key"]
    hint = f"New input waits for you: orch run input {key}"
    assert hint not in run("log", tid, "working", "--by", "agent:claude")[2]
    runs.pending_add(proj, tid, "human:marco", "answer", "Answer to your question q1 (Which day?): Friday")
    if history_line:
        tickets.log(proj, tid, history_line, "human:marco")
    assert hint in run("log", tid, "one", "--by", "agent:claude")[2]
    assert hint in run("log", tid, "two", "--by", "agent:claude")[2]  # nothing new on the ticket
    assert run("run", "input", tid)[0] == 0
    assert hint not in run("log", tid, "three", "--by", "agent:claude")[2]


def test_input_that_holds_no_finish_is_not_announced(proj, new_ticket, run, monkeypatch):
    tid = new_ticket()
    _inside(monkeypatch, proj, tid)
    runs.pending_add(proj, tid, "agent:helper-watcher", "message", "idle at your prompt")
    assert "New input waits" not in run("log", tid, "working", "--by", "agent:claude")[2]


def test_the_lock_stays_held_until_its_file_is_gone(proj, monkeypatch):
    # a SIGTERM between the unlink and the bookkeeping must still see the lock as ours
    seen = []
    real = runs.procs.unlink
    monkeypatch.setattr(runs.procs, "unlink", lambda p: (seen.append(p in runs._held), real(p))[1])
    with runs.locked(proj, "t_aaaaaaaa"):
        pass
    assert seen == [True]


def test_a_refused_start_on_a_live_ticket_is_not_counted_and_queues_once(proj, new_ticket):
    """#1293: 21 automatic starts on a ticket a helper works on: none counts toward the cap, one note."""
    from orch import brake

    config.set_key(proj, "workspace", "agent", "generic")  # CI has no agent tool to find
    tid = new_ticket()
    runs.claim(proj, tid, "agent:scheduler", "generic", pid=os.getpid())
    for _ in range(brake.CAP_PER_DAY + 1):
        with pytest.raises(runs.Busy) as e:
            runs.start(proj, tid, "agent:automation", text="Run the daily check", mode="oneshot")
        assert e.value.extra["pending"] is True
    starts = proj / ".orch" / "run" / "starts.json"
    assert not starts.exists() or not json.loads(starts.read_text("utf-8"))["starts"].get(tid)
    assert [i["text"] for i in runs.undelivered(proj, tid)] == ["Run the daily check"]
    runs.release(proj, tid)
    brake.count_start(proj, tid, "agent:automation")  # a start that really began is counted
    assert len(json.loads(starts.read_text("utf-8"))["starts"][tid]) == 1


def test_a_busy_refusal_says_how_to_go_on(proj, new_ticket, run):
    """#2055: the refusal names the way on for each kind of claim (the local time is ORCH-1872's test)."""
    config.set_key(proj, "workspace", "agent", "generic")  # CI has no agent tool to find
    tid = new_ticket()
    key = tickets.load(proj, tid).get("key") or tid
    runs.claim(proj, tid, "agent:claude", "generic")  # by hand: no process
    code, _, err = run("run", "start", tid, "--by", "human:p", "--text", "Use the new file")
    assert code == 2
    assert "started by agent:claude today " in err
    assert f"orch run release {key}" in err
    runs.release(proj, tid)
    runs.claim(proj, tid, "agent:scheduler", "generic", pid=os.getpid())
    code, _, err = run("run", "start", tid, "--by", "human:p", "--text", "Use the new file")
    assert code == 2 and f'orch run send {key} "<text>"' in err


def test_a_start_killed_before_its_wrapper_ran_does_not_block_the_next_start(proj, new_ticket, monkeypatch):
    """ORCH-2362: the dashboard cut a slow Start off after its time limit (no clean-up on Windows). The claim
    named no process, so it read alive for the whole lease. Now it names the starting process: once that is
    gone, the next Start replaces the claim."""
    config.set_key(proj, "workspace", "agent", "generic")  # CI has no agent tool to find
    tid = new_ticket()
    dead = _dead_pid()

    def killed_here(*a, **k):  # the process dies right after the claim, before the wrapper is spawned
        raise KeyboardInterrupt

    monkeypatch.setattr(runs.os, "getpid", lambda: dead)
    monkeypatch.setattr(runs, "plan", killed_here)
    monkeypatch.setattr(runs, "release", lambda *a, **k: None)  # a kill runs no clean-up
    with pytest.raises(KeyboardInterrupt):
        runs.start(proj, tid, "human:p", mode="oneshot")
    left = runs.read(proj, tid)
    assert left["pid"] == dead and runs.state(left) == "dead"
    # the claim is free again for the next start
    again = runs.claim(proj, tid, "human:p", "generic")
    assert again["run"] != left["run"]


# ---------------------------------------------------------------- the line (ORCH-2295, ORCH-2296)


def _in_line(proj, tid, by="human:tester"):
    runs_live._queue_for_slot(proj, tid, by, "human asked for more work on this ticket")


def test_status_of_a_start_in_line_says_why_it_waits_and_how_to_leave(proj, new_ticket, run, monkeypatch):
    """ORCH-2296: a start waiting in line is not 'Nothing will start it'; Next is not the same start."""
    a, b = new_ticket("a"), new_ticket("b")
    _in_line(proj, a)
    _in_line(proj, b)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="agent:tend": "the computer is very busy")
    key = tickets.load(proj, b)["key"]
    code, out, _ = run("run", "status", b)
    text, _, nxt = out.partition("\nNext: ")
    assert code == 0
    assert "Nothing will start it" not in out
    assert f"{key} waits in line for a free helper place (number 2 of 2): the computer is very busy." in text
    assert f"Take it out of the line: orch run stop {key}" in text
    assert "orch run tend" in text and nxt.strip() == "start the line: orch run tend"  # no add-on runs here
    monkeypatch.setattr(cli_run, "_background_runs", lambda root: True)
    code, out, _ = run("run", "status", b)
    text, _, nxt = out.partition("\nNext: ")
    assert "It starts by itself when a place is free." in text and "orch run tend" not in out
    assert nxt.strip() == "see the line: orch run list"
    code, out, _ = run("run", "status", b, "--json")
    assert json.loads(out)["line"] == {
        "at": 2,
        "of": 2,
        "why": "the computer is very busy",
        "watched": True,
    }


def test_status_with_waiting_input_never_says_nothing_will_start_it_while_an_addon_runs(
    proj, new_ticket, run, monkeypatch
):
    tid = new_ticket()
    runs.pending_add(proj, tid, "phone", "message", "hello")
    monkeypatch.setattr(cli_run, "_background_runs", lambda root: True)
    code, out, _ = run("run", "status", tid)
    key = tickets.load(proj, tid)["key"]
    assert code == 0 and out.split("\nNext: ")[0].strip() == (
        f"1 message waiting for the helper; no helper is working on it now. Start one: orch run start {key}"
    )


def test_a_closed_ticket_leaves_the_line(proj, new_ticket, run):
    """ORCH-2295: answer -> queued start -> Done. The Done ticket no longer stands first in line."""
    a, b = new_ticket("a"), new_ticket("b")
    run("ask", a, "Which one?", "--option", "A", "--option", "B", "--recommend", "A", "--because", "x")
    code, _, err = run("answer", a, "q1", "A", "--by", "human:tester")
    assert code == 0, err
    _in_line(proj, a)  # the start the answer asks for, with every place taken
    _in_line(proj, b)
    assert [t for t, _ in runs_live.waiting_line(proj)] == [a, b]
    tickets.set_status(proj, a, "done", "human:tester")
    assert [t for t, _ in runs_live.waiting_line(proj)] == [b]
    assert not [i for i in runs.undelivered(proj, a) if i.get("via") == "slots"]
    code, out, _ = run("run", "list")
    assert tickets.load(proj, a)["key"] not in out.split("in this order:")[1]


def test_the_line_reads_only_pending_files_that_changed(proj, new_ticket, monkeypatch):
    """ORCH-3584: the dashboard asks for the line on every state request; a settled pending file whose stat
    did not change is not read again, a changed one is."""
    a, b, quiet = new_ticket("a"), new_ticket("b"), new_ticket("quiet")
    runs.pending_add(proj, quiet, "human:tester", "message", "hello")  # a pending file with no start in line
    _in_line(proj, a)
    old = time.time() - 60  # every file settled
    for f in (runs.run_dir(proj) / "pending").glob("t_*.jsonl"):
        os.utime(f, (old, old))
    assert [t for t, _ in runs_live.waiting_line(proj)] == [a]
    reads = []
    real = runs.undelivered
    monkeypatch.setattr(runs, "undelivered", lambda root, tid: reads.append(tid) or real(root, tid))
    assert [t for t, _ in runs_live.waiting_line(proj)] == [a]
    assert reads == []  # nothing changed: no file read
    _in_line(proj, b)  # a new file, and one written just now: both read
    assert [t for t, _ in runs_live.waiting_line(proj)] == [a, b]
    assert reads == [b]
    runs_live.leave_line(proj, a)  # rewritten: read again, and out of the line
    assert [t for t, _ in runs_live.waiting_line(proj)] == [b]


def test_a_dropped_ticket_leaves_the_line_and_an_older_place_is_never_shown(proj, new_ticket):
    a, b = new_ticket("a"), new_ticket("b")
    _in_line(proj, a)
    tickets.set_status(proj, a, "dropped", "agent:helper")  # whoever closes it
    assert runs_live.waiting_line(proj) == []
    tickets.set_status(proj, b, "done", "human:tester")
    runs.pending_add(proj, b, "human:tester", "event", "start", "slots")  # a place an older orch wrote
    assert runs_live.waiting_line(proj) == []
    assert runs_live.start_waiting(proj) == []
    assert not [i for i in runs.undelivered(proj, b) if i.get("via") == "slots"]


def test_run_stop_takes_a_waiting_start_out_of_the_line(proj, new_ticket, run):
    """ORCH-2295: a person can take a ticket out of the line; their own waiting message stays."""
    tid = new_ticket()
    key = tickets.load(proj, tid)["key"]
    msg = runs.pending_add(proj, tid, "human:tester", "message", "one more thing")
    _in_line(proj, tid)
    code, out, _ = run("run", "stop", tid, "--by", "human:tester")
    assert code == 0
    assert f"no longer waits in line. Start it when you want: orch run start {key}" in out
    assert runs_live.waiting_line(proj) == []
    assert [i["id"] for i in runs.undelivered(proj, tid)] == [msg["id"]]
    code, out, _ = run("run", "stop", tid, "--by", "human:tester", "--json")
    assert json.loads(out) == {"stopped": False, "left_line": False}


@pytest.mark.parametrize("by", ["human:t", "agent:claude"])
def test_start_with_a_missing_program_is_refused_at_once(proj, new_ticket, run, by):
    """ORCH-5111: it said 'Started fresh from the ticket' and failed a moment later."""
    tid = new_ticket()
    gone = proj / "gone" / "fake-agent.sh"
    config.add_agent(proj, "fake", f'"{gone.as_posix()}" {{prompt}}', approve=True)
    code, out, err = run("run", "start", tid, "--agent", "fake", "--mode", "oneshot", "--by", by)
    assert code == 2 and "Started" not in out
    assert "fake-agent.sh" in err and "was not found" in err and "workspace.agent <name>" in err
    assert runs.read(proj, tid) is None and runs.undelivered(proj, tid) == []


def test_a_busy_ticket_is_named_by_its_key_with_the_way_out(proj, new_ticket, monkeypatch):
    """ORCH-5111: 'Ticket t_00yr24 is busy ... Try again.' for good, when nobody holds the lock."""
    tid = new_ticket()
    key = tickets.load(proj, tid)["key"]
    run_lock = runs.run_dir(proj) / "tickets" / f"{tid}.lock"
    run_lock.parent.mkdir(parents=True, exist_ok=True)
    for lock, hold in (
        (tickets.tickets_dir(proj) / f".lock-{tid}", tickets.locked),
        (run_lock, runs.locked),
    ):
        lock.write_text("not a holder", encoding="utf-8")
        with pytest.raises(Refused) as e, hold(proj, tid, wait=0.05):
            pass
        assert f"Ticket {key} is busy" in str(e.value) and "orch doctor" in str(e.value)
        assert tid not in str(e.value)
        lock.unlink()


def test_a_quiet_pending_folder_is_not_looked_through_again(proj, new_ticket, monkeypatch):
    """ORCH-5790: at rest every look at the line took the time and size of all 4,500 pending files, once
    per waiting ticket. A settled folder whose own time did not move holds the files it held."""
    a, b, quiet = new_ticket("a"), new_ticket("b"), new_ticket("quiet")
    runs.pending_add(proj, quiet, "human:tester", "message", "hello")
    _in_line(proj, a)
    folder = runs.run_dir(proj) / "pending"
    old = time.time() - 60
    for f in [*folder.glob("t_*.jsonl"), folder]:
        os.utime(f, (old, old))
    assert [t for t, _ in runs_live.waiting_line(proj)] == [a]
    looks = []
    real = runs_live._pending_files
    monkeypatch.setattr(runs_live, "_pending_files", lambda root: looks.append(1) or real(root))
    assert [t for t, _ in runs_live.waiting_line(proj)] == [a]
    assert looks == ([] if os.name != "nt" else [1])
    _in_line(proj, b)  # a write moves the folder's time: looked through again
    assert [t for t, _ in runs_live.waiting_line(proj)] == [a, b]
    runs_live.leave_line(proj, a)
    assert [t for t, _ in runs_live.waiting_line(proj)] == [b]
    tickets.set_status(proj, b, "done", "human:tester")  # the ticket itself is read each time
    assert runs_live.waiting_line(proj) == []


def test_the_words_of_a_start_that_goes_right_away_are_in_its_prompt(proj, new_ticket, monkeypatch):
    """`orch run start --text` said nothing to the helper when no other one was at work (ORCH-6536)."""
    config.add_agent(proj, "fake", "/bin/echo {prompt}", approve=True)
    config.set_key(proj, "workspace", "agent", "fake")
    seen = []

    def plan(root, tid, **kw):
        seen.append([(i["by"], i["text"]) for i in runs.undelivered(root, tid)])
        raise runs.Refused("far enough")

    monkeypatch.setattr(runs, "plan", plan)
    tid = new_ticket()
    for _ in range(2):  # a start asked again does not say it twice
        with pytest.raises(runs.Refused, match="far enough"):
            runs.start(proj, tid, "human:p", mode="oneshot", text="Begin with the header")
    with pytest.raises(runs.Refused, match="far enough"):
        runs.start(proj, new_ticket("Another"), "human:p", mode="oneshot")
    assert seen == [[("human:p", "Begin with the header")]] * 2 + [[]]


def test_the_words_of_a_live_start_are_in_its_prompt_too(proj, new_ticket, monkeypatch):
    from orch import runs_live

    seen = []

    def plan(root, tid, **kw):
        seen.append([i["text"] for i in runs.undelivered(root, tid)])
        raise runs.Refused("far enough")

    monkeypatch.setattr(runs, "plan", plan)
    monkeypatch.setattr(runs_live, "session_exists", lambda *a: False)
    monkeypatch.setattr(runs_live, "tmux", lambda *a, **k: None)
    words = {"fresh": False, "take_over": False, "busy_text": "Begin with the header", "over_limit": True}
    with pytest.raises(runs.Refused, match="far enough"):
        runs_live.start_live(proj, new_ticket(), "human:p", "generic", **words)
    assert seen == [["Begin with the header"]]
