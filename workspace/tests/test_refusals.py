"""Every common refusal says the command that works, and refusals are counted over all workspaces (ORCH-4719).

The ten most common refusals of ten days of real helper sessions (12 to 22 Dec 2026). Each test is refused for
real, takes the line after `Next: ` exactly as printed, runs it, and expects it to work.
"""

import json
import re
import shlex

import pytest

from orch import addons, cli, diag, refusals, runs, secretscan, tickets
from orch.errors import Refused

HELPER = "agent:claude"
LONG = "word " * 60


@pytest.fixture
def helper(monkeypatch):
    monkeypatch.setenv("ORCH_AGENT", "claude")


@pytest.fixture
def tid(proj, run, new_ticket):
    """The ticket's key, as a helper types it."""
    t = tickets.load(proj, new_ticket())
    assert run("check", "add", t["id"], "Fix the page")[0] == 0
    return t.get("key") or t["id"]


def _refused(run, *argv) -> tuple[str, list[str]]:
    code, _, err = run(*argv)
    assert code == 2 and "Refused: " in err, err
    return err, re.findall(r"^(?:[\w ]+: )?(orch [a-z].*)$", err, re.M)


def _copy(run, line: str):
    """Run a printed line as a shell would read it: an unquoted < > or a leftover placeholder fails here."""
    bare = re.sub(r"\"[^\"]*\"|'[^']*'", "", line)
    assert "<" not in bare and ">" not in bare, f"a shell cannot run this: {line}"
    code, out, err = run(*shlex.split(line)[1:])
    assert code == 0, f"{line}\n{err}"
    return out


def test_a_summary_that_is_too_long(proj, run, tid, helper):
    err, lines = _refused(run, "ticket", "summary", tid, LONG)
    assert "at most 200 characters" in err and tid in lines[0]
    _copy(run, lines[0])


def test_a_secret_shows_every_place_at_once(proj, run, helper):
    f = proj / "my notes.md"
    f.write_text("password = hunter2Xy77Qq\ntext\npassword = other9Zz81Pp\n", encoding="utf-8")
    _, lines = _refused(run, "secret", "scan", str(f))
    code, out, _ = run(*shlex.split(lines[0])[1:])
    assert code == 2 and {x["line"] for x in json.loads(out)["found"]} == {1, 3}
    f.write_text("text\n", encoding="utf-8")  # both gone after one look: the same line now passes
    _copy(run, lines[0])


def test_a_question_that_is_too_long(run, tid, helper):
    err, lines = _refused(run, "ask", tid, LONG + "?", "--option", "a", "--option", "b")
    assert "at most 40 words" in err
    _copy(run, lines[0])


def test_no_summary_at_the_finish(proj, run, tid, helper):
    assert run("check", "done", tid, "c1", "--note", "did it")[0] == 0
    code, _, err = run("ticket", "status", tid, "done")
    assert code == 2
    _copy(run, re.search(r"orch ticket status .*", err)[0])
    assert tickets.load(proj, tickets.resolve(proj, tid))["status"] == "review"


def test_a_question_nobody_answered(proj, run, tid, helper):
    assert run("ask", tid, "Which one?", "--option", "a", "--option", "b", "--recommend", "a")[0] == 0
    _, lines = _refused(run, "ticket", "status", tid, "done")
    assert len(lines) == 2
    _copy(run, lines[0])
    assert tickets.load(proj, tickets.resolve(proj, tid))["status"] == "waiting"
    _copy(run, lines[1])


def test_a_step_that_is_not_checked(run, tid, helper):
    _, lines = _refused(run, "ticket", "status", tid, "done", "--summary", "Fixed.")
    assert f"orch check done {tid} c1" in lines[0]
    _copy(run, lines[0])


def test_waiting_for_nothing(run, tid, helper):
    code, _, err = run("ticket", "status", tid, "waiting")
    assert code == 2
    _copy(run, re.search(r"orch wait \S+ --until [\w:-]+", err)[0])
    _copy(run, re.search(r'orch ask .*--recommend "<answer>"', err)[0])


def test_evidence_from_outside_the_workspace(proj, run, tid, helper, tmp_path_factory):
    f = tmp_path_factory.mktemp("else where") / "my log.txt"
    f.write_text("3 passed\n", encoding="utf-8")
    err, lines = _refused(run, "check", "done", tid, "c1", "--file", str(f))
    words = shlex.split(lines[0])
    assert words[:4] == ["orch", "ticket", "attach", tid] and words[-2:] == ["<", str(f)]
    assert "path it prints" in err


def test_orchs_own_secrets_get_no_way_in(proj, run, tid, helper):
    f = proj / ".orch" / "secrets" / "x.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("x", encoding="utf-8")
    code, _, err = run("check", "done", tid, "c1", "--file", str(f))
    assert code == 2 and "Next:" not in err


@pytest.mark.parametrize("where", [".ssh/id.txt", "repo/.git/config", "other/.orch/tickets/t.json"])
def test_no_copy_is_offered_from_a_hidden_folder(proj, run, tid, helper, tmp_path_factory, where):
    f = tmp_path_factory.mktemp("away") / where
    f.parent.mkdir(parents=True)
    f.write_text("x\n", encoding="utf-8")
    code, _, err = run("check", "done", tid, "c1", "--file", str(f))
    assert code == 2 and "must be inside" in err
    assert "ticket attach" not in err  # the way on is named (ORCH-6532), a copy of this file is not


CARD = ("--plan", "The plan", "--file", "plan.md")


@pytest.mark.parametrize(
    "flags",
    [
        CARD,  # no --then
        (*CARD, "--then", "I build it", "--kind", "plain"),
        (*CARD, "--then", "I build it", "--kind=plain"),
        (*CARD, "--then", "I build it", "--option", "a"),
    ],
)
def test_a_card_with_the_wrong_options(proj, run, tid, helper, flags):
    (proj / "plan.md").write_text("The plan\n", encoding="utf-8")
    err, lines = _refused(run, "ask", tid, "Shall I build this?", *flags)
    assert lines, err
    _copy(run, lines[0])


def test_what_i_found_that_is_too_long(proj, run, tid, helper, monkeypatch):
    import io

    def found(n):
        text = json.dumps({"sources": [{"name": "Mail", "lines": "x" * n}]})
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(text.encode("utf-8"))))

    found(301)
    _, lines = _refused(run, "ticket", "found", tid)
    assert lines[0] == f"orch ticket found {tid} < found.json"
    found(300)
    _copy(run, lines[0].removesuffix(" < found.json"))


def test_a_long_message_names_the_whole_command(run, tid, helper):
    _, lines = _refused(run, "chat", "reply", LONG)
    assert shlex.split(lines[0])[:3] == ["orch", "chat", "reply"] and " --summary " in lines[0]


def test_a_closed_ticket_points_to_a_new_one(proj, run, tid, monkeypatch):
    tickets.set_status(proj, tickets.resolve(proj, tid), "dropped", "human:t")
    monkeypatch.setenv("ORCH_AGENT", "claude")
    _, lines = _refused(run, "log", tid, "late")
    _copy(run, lines[0])


def test_the_evidence_check_names_proves(proj, run, tid, helper):
    run("ticket", "edit", tid, "--done-when", "The owner's invoices open again")
    assert run("check", "done", tid, "c1", "--note", "did it")[0] == 0
    err, lines = _refused(run, "ticket", "status", tid, "done", "--summary", "Fixed.")
    assert "--proves" in lines[0]
    _copy(run, lines[0])
    assert run("ticket", "status", tid, "done", "--summary", "Fixed.")[0] == 0


def test_json_carries_the_command_and_the_dashboard_text_stays_plain(run, tid, helper):
    code, out, _ = run("ticket", "summary", tid, LONG, "--json")
    d = json.loads(out)
    assert code == 2 and d["hint"].startswith(f"orch ticket summary {tid} ") and d["hint"] not in d["error"]


# --- counting -------------------------------------------------------


def _rows():
    p = addons.home() / refusals.FILE
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


@pytest.fixture
def home(proj):
    addons.home().mkdir(parents=True, exist_ok=True)


def test_counts_over_two_workspaces(proj, run, tid, helper, home, tmp_path, monkeypatch):
    for n in (201, 340):
        run("ticket", "summary", tid, "x" * n)
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    monkeypatch.delenv("ORCH_AGENT")
    assert run("init")[0] == 0
    second = json.loads(run("ticket", "new", "Two", "--json")[1])["id"]
    run("ticket", "summary", second, "x" * 500)
    code, out, _ = run("diag", "refusals", "--json")
    top = json.loads(out)["refusals"][0]
    assert code == 0 and top["times"] == 3 and top["workspaces"] == 2, out
    assert top["text"].startswith("A summary is at most 200 characters; this one has ….")
    assert top["commands"] == ["ticket summary"]
    assert "3  A summary is at most" in run("diag", "refusals")[1]


def test_no_private_text_is_kept(proj, run, tid, helper, home):
    run("check", "done", tid, "c1", "--file", "private/Anna Keller divorce.pdf")
    run("ticket", "show", "Anna-Keller-divorce")
    run("wait", tid, "--until", "Anna Keller at noon")
    raw = json.dumps(_rows(), ensure_ascii=False)
    assert len(_rows()) == 3 and "Anna" not in raw and "divorce" not in raw and "noon" not in raw
    assert "doesn't exist. Check the path and try again." in raw


def test_a_value_a_module_holds_and_a_bare_word_are_not_the_programs_text(monkeypatch):
    who = " ".join(["Zoe", "Quint", "summary"])
    monkeypatch.setattr(tickets, "_seen_name", who, raising=False)
    with pytest.raises(Refused) as e:
        tickets._plain("x" * 9, who, 3)
    assert refusals.template(e.value) == "… is at most … characters; this one has …. Shorten it."


def test_the_words_of_a_module_imported_inside_the_function_are_counted(proj, run, tid, helper, home):
    # the evidence check's text comes from proofcheck, which tickets imports only where used (ORCH-6082)
    run("ticket", "edit", tid, "--done-when", "The owner's invoices open again")
    assert run("check", "done", tid, "c1", "--note", "did it")[0] == 0
    assert run("ticket", "status", tid, "done", "--summary", "Fixed.")[0] == 2
    text = _rows()[-1]["text"]
    assert text.startswith("Not done yet: the evidence check ("), text
    assert "invoices" not in text


def test_a_file_that_cannot_turn_over_is_written_on(proj, run, tid, helper, home, monkeypatch):
    monkeypatch.setattr(refusals, "ROTATE_BYTES", 10)

    def busy(*a):
        raise PermissionError("in use")

    monkeypatch.setattr(refusals.os, "replace", busy)
    for _ in range(2):
        refusals.count(proj, "ticket summary", Refused("x"))
    assert len(_rows()) == 2


def test_off_means_off_and_a_broken_home_never_breaks_the_command(proj, run, tid, helper, home, monkeypatch):
    monkeypatch.setattr(refusals.diag, "enabled", lambda root: False)
    assert run("ticket", "summary", tid, LONG)[0] == 2 and _rows() == []
    monkeypatch.setattr(refusals.diag, "enabled", lambda root: True)

    def boom():
        raise Refused("no home")

    monkeypatch.setattr(refusals, "_path", boom)
    code, _, err = run("ticket", "summary", tid, LONG)
    assert code == 2 and "A summary is at most" in err


def test_the_file_turns_over(proj, run, tid, helper, home, monkeypatch):
    monkeypatch.setattr(refusals, "ROTATE_BYTES", 10)
    for _ in range(3):
        run("ticket", "summary", tid, LONG)
    assert len(_rows()) == 1 and (addons.home() / (refusals.FILE + ".1")).exists()


def test_an_addon_that_refuses_is_counted(proj, run, home, monkeypatch):
    monkeypatch.setattr(cli.addons, "active", lambda root: {"demo": {}})
    monkeypatch.setattr(cli.addons, "dispatch", lambda root, name, argv: 2)
    assert run("demo", "add", "Anna Keller")[0] == 2
    assert [(r["cmd"], r["text"]) for r in _rows()] == [("demo", None)]


def test_a_start_kept_in_line_is_not_a_fault_that_gets_reported(proj, home):
    why = "WEB-1 waits in line: another helper that orch started by itself is just starting."
    refusals.count(proj, "run start", runs.Busy(why, {"pending": True, "held": why}))
    assert refusals.summary()["total"] == 0
    refusals.count(proj, "run start", runs.Busy("Somebody already works on WEB-1.", {"pending": False}))
    assert refusals.summary()["total"] == 1


def test_fill_touches_only_orch_commands():
    known = {"ticket": "WEB-1", "step": "c2"}
    assert refusals.fill("orch check note <ticket> <step> <x>", known) == "orch check note WEB-1 c2 <x>"
    assert refusals.fill("the tag <ticket> stays", known) == "the tag <ticket> stays"


def _lines(*rows):
    from datetime import UTC, datetime

    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = addons.home() / refusals.FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for text, ticket in rows:
            row = {
                "at": now,
                "ws": "w",
                "cmd": "ask",
                "v": refusals._version(),
                "text": text,
                "ticket": ticket,
            }
            f.write(json.dumps(row) + "\n")


def test_a_counted_refusal_names_the_running_version(proj, run, tid, monkeypatch, tmp_path):
    monkeypatch.setattr(refusals, "BUILT", tmp_path / "built.txt")
    (addons.home() / "installed.json").write_text(json.dumps({"sha": "b" * 40}), encoding="utf-8")
    assert refusals._version() == "b" * 12
    refusals.BUILT.write_text("a" * 40 + "\n", encoding="utf-8")  # the code's own word comes first
    _refused(run, "ticket", "summary", tid, LONG)
    assert json.loads((addons.home() / refusals.FILE).read_text(encoding="utf-8"))["v"] == "a" * 12


def test_the_same_refusal_twice_on_one_ticket_is_known_without_its_name(proj, run, tid, helper, monkeypatch):
    monkeypatch.setenv("ORCH_TICKET", "t_secret1")
    _refused(run, "ticket", "summary", tid, LONG)
    assert refusals.twice(proj, "t_secret1") == []
    _refused(run, "ticket", "summary", tid, LONG + "more")
    (text,) = refusals.twice(proj, "t_secret1")
    assert "characters" in text and refusals.twice(proj, "t_other01") == []
    assert "t_secret1" not in (addons.home() / refusals.FILE).read_text(encoding="utf-8")
    assert refusals.here(proj, 7) == 2 and refusals.here(proj / "elsewhere", 7) == 0


SECRET = (  # what the log held on 24 and 25 Dec: one refusal, a report and a ticket for each wording
    "The text has … on line … at column …, after the name …. Remove it and try again.",
    "The text has … on line … at column …. Remove it and try again.",
    "The … has … in … at column …, after the name …, so nothing was …. Remove it and try again.",
    "The evidence file '…' has … on line … at column …, after the name … (and … more), so nothing was …. "
    "Remove it and try again.",
    "The … has … in … (its …), so nothing was …. Remove it and send again.",
)


def test_every_wording_of_the_secret_check_is_one_refusal(proj):
    # each ticket met it twice, in two wordings (once per ticket is no report, ORCH-6067)
    _lines(*[(SECRET[0], f"t{i}") for i in range(3)], *[(SECRET[1 + i % 2], f"t{i}") for i in range(3)])
    assert [(r["times"], r["tickets"]) for r in refusals.due()] == [(6, 3)]
    _lines(*[(SECRET[3], f"t{i}") for i in range(3)], (SECRET[4], "t1"))
    assert refusals.due() == []  # 10 in all: told at 6, so not before 12
    assert refusals.summary()["different"] == 1


def test_a_refusal_told_in_an_older_wording_is_not_told_again(proj):
    _lines(*[(SECRET[1], f"t{i % 3}") for i in range(6)])
    path = addons.home() / refusals.TOLD
    path.write_text(json.dumps({SECRET[0]: 4, SECRET[1]: 5}), encoding="utf-8")
    assert refusals.due() == []


def test_the_advice_to_keep_a_key_is_the_same_refusal():
    # the log cuts a long refusal, so the advice may end anywhere
    text = SECRET[2] + " To give a helper a password or token, keep it as a key: save the ticket with…"
    assert refusals.same(text) == refusals.SECRET_CHECK


@pytest.mark.parametrize(
    "text",
    [
        "Ticket … has no copy folder yet: it is made when its helper starts. Start the helper again.",
        "… is a link; orch will not use it. Remove it and try again.",
        "The summary has … characters. Make it shorter.",
    ],
)
def test_other_refusals_keep_their_own_words(text):
    assert refusals.same(text) == text


def test_a_repeated_refusal_is_due_once_and_again_when_it_doubled(proj):
    _lines(*[("Often.", f"t{i % 3}") for i in range(6)], *[("One ticket only.", "t1")] * 9, ("Rare.", "t1"))
    _lines(*[(None, f"t{i}") for i in range(9)])  # an add-on's own refusal has no words to report
    assert [(r["text"], r["times"], r["tickets"]) for r in refusals.due()] == [("Often.", 6, 3)]
    assert refusals.due() == []
    _lines(*[("Often.", "t1")] * 5)
    assert refusals.due() == []
    _lines(("Often.", "t1"))
    again = refusals.due()
    assert [r["times"] for r in again] == [12]
    refusals.untold(again)  # as before: told at 6, so 12 is due again
    assert json.loads((addons.home() / refusals.TOLD).read_text(encoding="utf-8")) == {"Often.": 6}
    assert [r["times"] for r in refusals.due()] == [12]


def test_a_told_refusal_is_counted_again_only_in_the_running_version(proj, monkeypatch):
    often = [("Often.", f"t{i % 3}") for i in range(6)]
    monkeypatch.setattr(refusals, "_version", lambda: "old")
    _lines(*often)
    assert [r["times"] for r in refusals.due()] == [6]
    _lines(*often)  # 12 in the log, all from before the update
    monkeypatch.setattr(refusals, "_version", lambda: "new")
    assert refusals.due() == []
    _lines(*often, *often[:5])
    assert refusals.due() == []  # 11 of this version, told at 6
    _lines(often[5])
    (row,) = refusals.due()
    assert (row["times"], row["tickets"]) == (12, 3)


def test_single_refusals_on_many_tickets_are_no_report(proj):
    # ORCH-6067: 16 lines without a ticket and one each on 5 tickets were reported as "again and again"
    _lines(*[("Guard.", f"t{i}") for i in range(5)], *[("Guard.", None)] * 16)
    _lines(("Guard.", "t0"), ("Guard.", "t1"))
    assert refusals.due() == []
    _lines(("Guard.", "t2"))
    assert [(r["text"], r["times"], r["tickets"]) for r in refusals.due()] == [("Guard.", 24, 5)]


def test_a_loop_outside_helpers_is_not_counted_as_theirs(proj):
    _lines(*[("Often.", f"t{i % 3}") for i in range(6)], *[("Often.", None)] * 40)
    (row,) = refusals.due()
    assert (row["times"], row["by_helpers"], row["tickets"]) == (46, 6, 3)


def test_a_ticket_that_is_not_found_is_in_the_debug_log(proj, run, tid):
    assert run("ticket", "show", "ZZ-999")[0] == 2
    (e,) = [e for e in diag.read_events(proj) if e["ev"] == "cli.command" and e["err"]]
    assert e["kv"] == {"command": "ticket", "sub": "show"} and "ZZ-999" not in json.dumps(e)


def test_a_scan_that_finds_something_is_an_answer_and_not_counted(proj, run, tid, helper, home):
    f = proj / "note.md"
    f.write_text("password = hunter2Xy77Qq\n", encoding="utf-8")
    code, _, err = run("secret", "scan", str(f))
    assert code == 2 and "Remove it and try again." in err, err  # the answer is the same as before
    assert _rows() == []
    # the same text blocked on its way into a ticket is a refusal like any other
    assert run("check", "done", tid, "c1", "--note", "password = hunter2Xy77Qq")[0] == 2
    assert [r["cmd"] for r in _rows()] == ["check done"]


def test_a_scan_that_could_not_run_is_still_counted(proj, run, helper, home):
    f = proj / "big.md"
    f.write_text("x" * (secretscan.MAX_BYTES + 1), encoding="utf-8")
    assert run("secret", "scan", str(f))[0] == 2
    assert [r["cmd"] for r in _rows()] == ["secret scan"]


def test_evidence_that_names_a_place_in_orchs_code_is_saved(proj, run, tid, helper, home):
    f = proj / "report.md"
    f.write_text("Raised in cli_secret:_scan, 23 times.\n", encoding="utf-8")
    code, _, err = run("check", "done", tid, "c1", "--file", str(f), "--summary", "cli_secret:_scan:390")
    assert code == 0, err
