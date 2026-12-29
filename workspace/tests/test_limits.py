"""Every text limit a refusal names is shown next to its command (ORCH-3557).

ORCH-3543 counted 124 refusals in 7 days for limits helpers only learned by hitting them. orch.limits is the
one table; these tests keep it in step three ways: each line stands in the command's --help and word for word
in the shipped orch skill, each limit holds exactly at its edge, and everything a refusal names (a number, a
flag, .orch) is in that command's limit lines, so a changed refusal fails here until the skill says it too.
"""

import re
from pathlib import Path

import pytest

from orch import cardkinds, cli, limits, msgsummary, runs, tickets
from orch.errors import Refused

SKILL = Path(__file__).resolve().parents[1] / "skills" / "orch"  # SKILL.md and its topics/ pages


def _flat(text: str) -> str:
    return " ".join(text.split())


def _screen(path: str) -> str:
    p = cli.build_parser(True)
    for word in path.split():
        sp = next(a for a in p._actions if a.__class__.__name__ == "_SubParsersAction")
        p = sp.choices[word]
    return p.format_help()


def _named(refusal: str) -> set[str]:
    """What a refusal names as a rule: numbers, flags and .orch (not the count of what was given)."""
    rule = re.sub(r"(this one has|these have|this has|Summary is|Source|Fact) \d+", "", refusal)
    return set(re.findall(r"(?<![\w.-])(--[a-z][a-z-]*|\.orch|\d+)(?![\w-])", rule))


@pytest.mark.parametrize("path", sorted(limits.LIMITS))
def test_each_limit_is_in_the_help_and_the_skill(path):
    pages = [SKILL / "SKILL.md", *sorted((SKILL / "topics").glob("*.md"))]
    skill = next(
        (
            s
            for s in (_flat(p.read_text(encoding="utf-8")) for p in pages)
            if f"Limits of `orch {path}`:" in s
        ),
        "",
    )
    help_text = _flat(_screen(path))
    assert f"Limits of `orch {path}`:" in skill
    for line in limits.LIMITS[path]:
        assert _flat(line) in skill, (
            f"say it in skills/orch (SKILL.md or topics/) next to orch {path}: {line}"
        )
        assert _flat(line) in help_text, f"orch {path} --help misses: {line}"


def _refusal(fn, *a, **kw) -> str:
    with pytest.raises(Refused) as e:
        fn(*a, **kw)
    return str(e.value)


def _found(**src):
    return {"sources": [{"name": "n", "lines": "l", **src}], "facts": []}


def _refusals(proj, run, tid, monkeypatch) -> dict[str, list[str]]:
    """Each limit probed at its edge: the limit itself passes, one more is refused. Returns the refusals."""
    tickets.clean_field("summary", "x" * 200)
    summary = _refusal(tickets.clean_field, "summary", "x" * 201)
    q = cardkinds.QUESTION_WORDS_MAX
    cardkinds.refuse_bad_question(" ".join(["word"] * q) + "?", ["a", "b"], False)
    out = {"ask": [_refusal(cardkinds.refuse_bad_question, " ".join(["word"] * (q + 1)), ["a", "b"], False)]}

    out["ticket summary"] = [summary]

    found = []
    for key, limit in (
        ("name", tickets.FOUND_NAME_MAX),
        ("link", tickets.FOUND_LINK_MAX),
        ("lines", tickets.FOUND_LINES_MAX),
    ):
        tickets.clean_found(_found(**{key: "x" * limit}))
        found.append(_refusal(tickets.clean_found, _found(**{key: "x" * (limit + 1)})))
    why = {"name": "n", "could_not_open": "x" * tickets.FOUND_WHY_MAX}
    tickets.clean_found({"sources": [why]})
    found.append(
        _refusal(tickets.clean_found, {"sources": [{**why, "could_not_open": why["could_not_open"] + "x"}]})
    )
    tickets.clean_found({**_found(), "facts": ["x" * tickets.FOUND_FACT_MAX] * tickets.FOUND_MAX_FACTS})
    found.append(_refusal(tickets.clean_found, {**_found(), "facts": ["x" * (tickets.FOUND_FACT_MAX + 1)]}))
    found.append(_refusal(tickets.clean_found, {**_found(), "facts": ["f"] * (tickets.FOUND_MAX_FACTS + 1)}))
    src = {"name": "n", "lines": "l"}
    tickets.clean_found({"sources": [src] * tickets.FOUND_MAX_SOURCES})
    found.append(_refusal(tickets.clean_found, {"sources": [src] * (tickets.FOUND_MAX_SOURCES + 1)}))
    out["ticket found"] = found

    n = tickets.EVIDENCE_SUMMARY_MAX
    tickets.parse_evidence(f'{{"type": "note", "ref": "r", "summary": "{"x" * n}"}}')
    out["check done"] = [
        _refusal(tickets.parse_evidence, f'{{"type": "note", "ref": "r", "summary": "{"x" * (n + 1)}"}}')
    ]

    m = msgsummary.MAX
    monkeypatch.setattr(tickets, "current_actor", lambda *a, **k: "agent:claude")
    assert msgsummary.require("x" * m, None) is None
    out["chat reply"] = [
        _refusal(msgsummary.require, "x" * (m + 1), None),
        _refusal(msgsummary.check, "x" * (m + 1)),
    ]

    files = proj / ".orch" / "tickets" / tid / "artifacts"
    files.mkdir(parents=True, exist_ok=True)
    (files / "test.log").write_text("ok\n", encoding="utf-8")
    record = [*("check", "record", tid, "c1", "--cmd", "pytest", "--exit", "0", "--output")]
    code, _, err = run(*record, str(files / "test.log"))
    assert code == 2
    out["check record"] = [err]

    cards = []
    for flags in (
        ["--draft", "D", "--file", "a.md"],  # no --then
        ["--draft", "D", "--file", "a.md", "--then", "t", "--option", "x"],
        ["--choose", "C", "--option", "A=a", "--then", "t"],
        ["--draft", "D", "--before", "a.md", "--then", "t"],
    ):
        code, _, err = run("ask", tid, "Which one?", *flags)
        assert code == 2, flags
        cards.append(err.split("\nNext: ")[0])  # the rule; the line after it is the typed command again
    out["ask"] += cards
    return out


def test_each_limit_holds_at_its_edge_and_its_refusal_names_only_what_the_skill_says(
    proj, run, new_ticket, monkeypatch
):
    tid = new_ticket()
    run("check", "add", tid, "a step")
    (proj / "a.md").write_text("draft\n", encoding="utf-8")
    refusals = _refusals(proj, run, tid, monkeypatch)
    assert set(refusals) == set(limits.LIMITS), "probe every command of orch.limits here"
    for path, said in refusals.items():
        shown = " ".join(limits.LIMITS[path])
        for refusal in said:
            missing = {t for t in _named(refusal) - {"--help"} if t not in _named(shown) and t not in shown}
            assert not missing, f"orch {path}: the refusal names {missing}, the limits do not: {refusal}"


def test_the_output_refusal_says_why_and_where_the_log_goes(proj, run, new_ticket):
    tid = new_ticket()
    run("check", "add", tid, "a step")
    files = proj / ".orch" / "tickets" / tid / "artifacts"
    files.mkdir(parents=True, exist_ok=True)
    (files / "test.log").write_text("ok\n", encoding="utf-8")
    code, _, err = run(
        "check", "record", tid, "c1", "--cmd", "pytest", "--exit", "0", "--output", str(files / "test.log")
    )
    assert code == 2 and "orch keeps its own data there" in err and "e.g. logs/test.log" in err
    (proj / "logs").mkdir()
    (proj / "logs" / "test.log").write_text("3 passed\n", encoding="utf-8")
    code, out, err = run(
        "check", "record", tid, "c1", "--cmd", "pytest", "--exit", "0", "--output", "logs/test.log"
    )
    assert code == 0, err


def test_the_start_instructions_and_the_run_brief_name_the_question_limit(proj, new_ticket):
    """ORCH-6133: helpers were refused for long questions; where they learn to ask did not say the limit."""
    words = f"at most {cardkinds.QUESTION_WORDS_MAX} words"
    assert words in _flat((SKILL / "AGENTS-block.md").read_text(encoding="utf-8"))
    recipe = (SKILL / "SKILL.md").read_text(encoding="utf-8").split("**Ask**")[1].split("**Wait**")[0]
    assert words in _flat(recipe)
    ticket = tickets.load(proj, new_ticket())
    assert words in runs.fresh_prompt(ticket, [], proj)
