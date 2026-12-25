"""AGENTS.md R2.7: every orch command ends with a `Next:` line (one table: orch/nextstep.py)."""

import argparse
import io
import json
import re

import pytest

from orch import addons, cli, nextstep


def _leaves(monkeypatch):
    monkeypatch.setattr(cli, "_drop_hidden", lambda p: None)  # keep help=SUPPRESS to tell hidden apart
    top = cli.build_parser(show_all=True)
    out = []

    def walk(p, path):
        subs = [a for a in p._actions if isinstance(a, argparse._SubParsersAction)]
        if not subs:
            out.append(" ".join(path))
            return
        for s in subs:
            helps = {a.dest: a.help for a in s._choices_actions}
            for name, sp in s.choices.items():
                # top level: hidden commands were removed from the list, except the built-in add-ons
                # (listed only when on, but real commands); below it: hidden means help=SUPPRESS
                if helps.get(name) == argparse.SUPPRESS:
                    continue
                if not path and name not in helps and name not in addons.CORE_ADDONS:
                    continue
                walk(sp, [*path, name])

    walk(top, [])
    return out


def test_every_visible_command_has_a_next_step_or_a_reason(monkeypatch):
    leaves = _leaves(monkeypatch)
    assert "ticket new" in leaves and "relay send" in leaves
    missing = [p for p in leaves if p not in nextstep.EXEMPT and nextstep.entry(p) is None]
    assert not missing, f"add them to nextstep.HINTS (or EXEMPT with a reason): {missing}"
    assert all(nextstep.EXEMPT.values()) and len(nextstep.EXEMPT) <= 3


def _last(out):
    lines = [x for x in out.strip().splitlines() if x]
    return lines[-1] if lines else ""


def test_flow_every_output_ends_with_a_next_line(proj, run):
    run("init", "--yes")
    t1 = json.loads(run("ticket", "new", "Do it", "--json")[1])["key"]
    steps = [
        ("ticket", "new", "Another"),
        ("check", "add", t1, "step one"),
        ("check", "add", t1, "step two"),
        ("check", "done", t1, "c1", "--note", "ok"),
        ("check", "done", t1, "c2", "--note", "ok"),
        ("ticket", "summary", t1, "all done"),
        ("ticket", "status", t1, "active"),
        ("ticket", "list"),
        ("ticket", "show", t1),
        ("ask", t1, "Which one?", "--option", "a", "--option", "b", "--recommend", "a"),
        ("wait", t1, "--on", "external:x"),
        ("needs",),
    ]
    seen = []
    for argv in steps:
        code, out, err = run(*argv)
        assert code == 0, (argv, out, err)
        line = _last(out)
        assert line.startswith("Next: "), (argv, out)
        seen.append(line)
        m = re.search(r"orch ([a-z-]+)", line)
        if m:
            assert m.group(1) in ("ticket", "check", "needs", "answer", "addon", "review", "init", "stop"), (
                line
            )
    assert "orch check add" in seen[0]
    assert "orch check done" in seen[1] and "orch check done" in seen[2]  # after check add
    assert "orch check done" in seen[3]  # one task is still open
    assert "orch ticket summary" in seen[4]  # all tasks done, no summary yet
    # summary written: hand it to the person (ORCH-2140: a helper's Done is never accepted, so it is never the
    # hint)
    assert re.search(r"hand it to the person: orch ticket status \S+ review", seen[5])


def test_review_ticket_next_step_names_a_list_that_holds_it(proj, run):
    """ORCH-2110: a ticket in Review is not an `orch needs` row: its Next lines and the one of `orch counts`
    name `orch review list`, which lists it."""
    run("init", "--yes")
    key = json.loads(run("ticket", "new", "A", "--json")[1])["key"]
    run("check", "add", key, "x")
    run("check", "done", key, "c1", "--note", "ok")
    run("ticket", "summary", key, "Done.")
    _, out, _ = run("ticket", "status", key, "done", "--by", "agent:copilot")
    assert _last(out).endswith("orch review list"), out
    _, out, _ = run("counts")
    assert _last(out).endswith("orch review list"), out
    _, out, _ = run("review", "list")
    assert key in out, out


def test_lines_a_person_reads_name_the_key_not_the_id(proj, run):
    """ORCH-1876: Next lines, `orch needs` rows and `orch run status` say MPU-2, never t_xxxxxx."""
    run("init", "--yes")
    made = json.loads(run("ticket", "new", "Do it", "--json")[1])
    key, tid = made["key"], made["id"]
    _, out, _ = run("check", "add", key, "step one")
    assert f"orch check done {key} c1" in _last(out) and tid not in out
    _, out, _ = run("run", "status", key)
    assert f"orch run start {key}" in out and tid not in out
    run("ask", key, "Which one?", "--option", "a", "--option", "b", "--recommend", "a")
    _, out, _ = run("needs")
    assert f"  {key}  " in out and tid not in out
    # ORCH-2140: the row says how to answer; the Next line never fills in the person's answer
    assert f'you answer: orch answer {key} q1 "<your choice>"' in out
    assert _last(out) == "Next: this one waits for a person, not for a helper."


def test_json_shape_is_unchanged(proj, run):
    run("init", "--yes")
    run("ticket", "new", "Do it")
    code, out, _ = run("ticket", "list", "--json")
    assert code == 0 and "Next:" not in out


def test_fresh_init_core_next_lines_name_no_part(proj, run):
    bad = re.compile(r"relay|publish|phone|automation|dashboard|sync|focus|insights", re.I)
    t1 = None
    for argv in (
        ("init", "--yes"),
        ("ticket", "new", "x"),
        ("ticket", "list"),
        ("ticket", "show", "T1"),
        ("check", "add", "T1", "s"),
        ("addon", "list"),
        ("needs",),
        ("status",),
        ("diag", "query"),
    ):
        argv = tuple(t1 if a == "T1" else a for a in argv)
        code, out, err = run(*argv)
        if argv[:2] == ("ticket", "new"):
            t1 = re.search(r"Created (\S+)", out).group(1)
        nxt = [x for x in out.splitlines() if x.startswith("Next:")]
        assert not any(bad.search(x) for x in nxt), (argv, nxt)


def test_diag_says_what_looks_saves_and_deletes(proj, run, capsys):
    run("init", "--yes")
    code, out, _ = run("diag", "query")
    nxt = _last(out)
    # the report is offered as optional and local before the copyable line, which stays last
    assert code == 0 and "optional" in nxt and "this workspace" in nxt and nxt.endswith(": orch diag report")
    code, out, _ = run("diag", "query", "--json")
    assert code == 0 and "Next:" not in out and set(json.loads(out)) >= {"total", "items", "window", "next"}
    try:
        cli.main(["diag", "--help"])
    except SystemExit as e:
        assert e.code == 0
    out = capsys.readouterr().out
    assert "read-only" not in out
    for word in ("look:", "save:", "delete:", "inspect and query look", "for good"):
        assert word in out, word
    assert not re.search(r"relay|publish|share", out, re.I)  # off add-ons stay unnamed (R1.1)


def _a(dry=False):
    return argparse.Namespace(dry_run=dry, orch_root=None)


def test_keeper_next_line_names_a_ticket_only_when_one_was_opened():
    # ORCH-911: the line said "a red run opened a top ticket" after every pass, also off, dry and green
    h = lambda d, dry=False: nextstep.hint("github release", d, _a(dry))  # noqa: E731
    red = "red run opened"
    assert "--help" in h({"off": True, "missing": ["github.release_keeper"]})
    assert "orch resume" in h({"off": False, "paused": True})
    assert "ticket list" not in h({"off": False, "paused": False, "did": [], "lines": []})
    dry = h({"off": False, "paused": False, "did": ["security-review:#6"]}, dry=True)
    assert "ticket list" not in dry and "dry run" in dry
    assert "opened a ticket" in h({"off": False, "paused": False, "did": ["ticket:Develop is red"]})
    assert "opened a ticket" in h({"off": False, "paused": False, "did": ["security-review:#6"]})
    assert "ticket list" not in h({"off": False, "paused": False, "did": ["security-review:#6 failed"]})
    assert not any(red in (h(d) or "") for d in ({"off": True}, {"did": []}))


def test_expert_next_line_names_a_ticket_only_after_a_red_run_opened_one():
    h = lambda d, dry=False: nextstep.hint("github expert", d, _a(dry))  # noqa: E731
    assert "dev_expert" in h({"off": True})
    assert "orch resume" in h({"paused": True})
    assert "ticket list" not in h({"off": False, "changed": [], "quiet": True})
    would = {"off": False, "changed": ["would open and start a top ticket: X"]}
    assert "ticket list" not in h(would, dry=True)
    opened = {"off": False, "changed": ["opened top ticket ORCH-1 (Nightly ci run is red), helper started"]}
    assert "a red run opened a top ticket" in h(opened)


def test_keeper_off_cli_has_no_red_run_next_line(proj, run):
    run("init", "--yes")
    for argv in (("github", "release"), ("github", "release", "--dry-run"), ("github", "expert")):
        code, out, err = run(*argv)
        assert code == 0, (argv, out, err)
        line = _last(out)
        assert line.startswith("Next: ") and "red run" not in line and "ticket list" not in line, (argv, out)


NEXT = [
    (["ticket", "new", " "], "Give it a title"),
    (["ticket", "new", "x" * 201], "Give it a title"),
    (["check", "add", "{t}", " "], "orch check add"),
    (["check", "done", "{t}", "c1"], "orch check done"),
    (["ask", "{t}", " "], "orch ask"),
    (
        ["ask", "{t}", "Which?", "--option", "a", "--option", "b", "--recommend", "c"],
        "Pick one of the options",
    ),
    (["answer", "{t}", "q9", "yes"], "orch ticket show"),
    (["answer", "{t}", "{q}", " "], "orch answer"),
    (["answer", "{t}", "{a}", "yes"], "orch ticket show"),
    (["check", "done", "{t}", "c1", "--file", "nope.txt"], "Check the path"),
    (["ticket", "attach", "{t}", "--name", "a.txt"], "Pick a file with something in it"),
    (["ref", "add", "{t}", "not a thing"], "Check it and try again"),
]


@pytest.mark.parametrize("argv,hint", NEXT, ids=[" ".join(a[:3]) + f"-{i}" for i, (a, _) in enumerate(NEXT)])
def test_refusals_say_what_to_do_next(proj, run, monkeypatch, argv, hint):
    run("init", "--yes")
    t = json.loads(run("ticket", "new", "Do it", "--json")[1])["key"]
    run("check", "add", t, "One step")
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"")))
    q = json.loads(run("ask", t, "Which?", "--json")[1])["id"]
    a = json.loads(run("ask", t, "Done?", "--json")[1])["id"]
    run("answer", t, a, "ok")
    code, out, err = run(*[a.replace("{t}", t).replace("{q}", q).replace("{a}", a) for a in argv])
    assert code != 0
    assert hint in out + err


def test_needs_lists_every_thing_counts_counts(proj, run):
    """ORCH-2140: `orch counts` said 2 things need you, `orch needs` listed 1 (the result to review was
    missing)."""
    run("init", "--yes")
    q = json.loads(run("ticket", "new", "Supplier", "--json")[1])["key"]
    r = json.loads(run("ticket", "new", "Newsletter", "--json")[1])["key"]
    json.loads(run("ticket", "new", "Thank-you mail", "--json")[1])
    run("ask", q, "Which day?", "--option", "Tuesday", "--option", "Thursday", "--recommend", "Tuesday")
    run("check", "add", r, "Draft the text")
    run("check", "done", r, "c1", "--note", "180 words")
    _, out, _ = run("ticket", "summary", r, "December newsletter drafted.")
    assert _last(out) == f"Next: hand it to the person: orch ticket status {r} review"
    _, out, _ = run("ticket", "status", r, "review", "--by", "agent:claude")
    assert "orch review list" in _last(out) and "mark" not in _last(out).lower()
    _, out, _ = run("counts")
    assert "Needs you: 2 (1 question, 1 result to review)" in out
    assert "In progress: 0 (no helper running right now)" in out and "Not started: 1" in out
    assert _last(out) == "Next: see the 2 things: orch review list"
    _, out, _ = run("needs")
    assert out.startswith("Needs you (2)")
    assert f"{r}  " in out and "Result to review: December newsletter drafted." in out
    assert f"looks good: orch ticket status {r} done" in out
    assert f'send back: orch ticket changes {r} "<what should change>"' in out
    assert _last(out) == "Next: these 2 wait for a person, not for a helper."


def test_run_config_agents_are_in_help_all_and_run_help_names_no_internal_command(proj, capsys):
    # ORCH-1877: README and docs/agents.md teach these commands; --help-all listed none of them
    import pytest

    with pytest.raises(SystemExit):
        cli.main(["--help-all"])
    out = capsys.readouterr().out
    for name in ("run", "config", "agents"):
        assert re.search(rf"^\s+{name}\s+\S", out, re.M), name
    with pytest.raises(SystemExit):
        cli.main(["run", "--help"])
    out = capsys.readouterr().out
    assert re.search(r"^\s+start\s+start your helper on a ticket", out, re.M)
    assert "{" not in out and not {"_wrap", "claim", "argv", "event", "type"} & set(re.findall(r"\S+", out))


def test_run_start_ends_with_a_next_line(proj, run, monkeypatch):
    from orch import cli_run

    run("init", "--yes")
    t = json.loads(run("ticket", "new", "Do it", "--json")[1])["key"]
    fake = {"notes": [], "resumed": False, "mode": "oneshot", "agent": "fake", "run": "r_abc1", "log": "l"}
    monkeypatch.setattr(cli_run.runs, "start", lambda *a, **k: fake)
    code, out, err = run("run", "start", t)
    assert code == 0, err
    assert _last(out) == f"Next: watch it: orch run status {t}"


def test_a_failed_start_is_started_again_by_a_person(proj, run):
    """ORCH-5711: a ticket whose helper crashed twice said "Next: do c1 ..." instead of the start command."""
    from orch import crashstop, limitstop, tickets

    t = json.loads(run("ticket", "new", "Do it", "--json")[1])
    tid, key = t["id"], t["key"]
    assert run("check", "add", tid, "step one")[0] == 0
    assert run("ticket", "status", tid, "active")[0] == 0
    tickets.wait_for_start(proj, tid, crashstop.REFUSED, "agent:x")
    want = f"Next: a person starts the helper again: orch run start {key}"
    assert _last(run("ticket", "show", tid)[1]) == want
    # one that stopped on the usage limit before it got going goes on by itself: the line says so
    limitstop.note(proj, tid, {"until": None}, src=limitstop.source("claude"))
    assert "continues by itself" in _last(run("ticket", "show", tid)[1])
    limitstop.forget(proj, [tid])
    tickets.resume_after_start_wait(proj, tid, "agent:x")
    assert "do c1" in _last(run("ticket", "show", tid)[1])
