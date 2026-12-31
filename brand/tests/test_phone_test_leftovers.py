"""Phone tests that no pull request check runs must not keep leftovers (ORCH-5622).

The real relay walk (RealRelayE2ETests) is left out of the pull request run of mobile.yml and needs a harness, so a
screen removed from the app does not turn it red anywhere a change is checked: test16 looked for the Done fold and
the Archived row of Chats for weeks after draft A removed both. And mobile.yml kept a switch that set a variable no
test read. Plain text over the files, like test_ci_quarantine.py.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MOBILE = ROOT / "mobile"
WALK = (MOBILE / "OrchMobileUITests" / "RealRelayE2ETests.swift").read_text()
MOBILE_YML = (ROOT / ".github" / "workflows" / "mobile.yml").read_text()
LITERAL = re.compile(r'"((?:[^"\\\n]|\\\((?:[^()"\n]|\([^()"\n]*\))*\)|\\.)*)"')
HOLE = re.compile(r"\\\((?:[^()]|\([^()]*\))*\)")


def app_literals() -> tuple[set[str], list[re.Pattern]]:
    """The app's string literals: the fixed ones, and one pattern per literal with a value put into it."""
    fixed, built = set(), []
    for path in (MOBILE / "OrchMobile").rglob("*.swift"):
        for lit in LITERAL.findall(path.read_text()):
            parts = HOLE.split(lit)
            if len(parts) == 1:
                fixed.add(lit)
            elif len("".join(parts)) >= 3:  # "\(kind)-toast", "answer-\(option)"; a bare "\(x)" would match anything
                built.append(re.compile(".+".join(re.escape(p) for p in parts)))
    return fixed, built


def looked_for(test: str) -> set[str]:
    """The fixed names a test looks up on screen: el(app, "x") and app.buttons["x"] (also other element kinds)."""
    return set(re.findall(r'\bel\(app, "([^"\\]+)"\)', test)) | set(re.findall(r'\bapp\.[a-zA-Z]+\["([^"\\]+)"\]', test))


def test_the_real_relay_walk_looks_only_for_things_the_app_has():
    fixed, built = app_literals()
    names = looked_for(WALK)
    assert len(names) > 20, "the walk's lookups were not found: has its helper changed?"
    gone = sorted(n for n in names if n not in fixed and not any(p.fullmatch(n) for p in built))
    assert not gone, f"RealRelayE2ETests looks for names no app file has: {gone}"


def test_no_phone_test_expects_the_done_fold_or_the_archived_row_of_chats():
    for path in sorted((MOBILE / "OrchMobileUITests").glob("*.swift")):
        for n, line in enumerate(path.read_text().splitlines(), 1):
            assert "archived-row-all" not in line, f"{path.name}:{n}"
            if "done-toggle" in line:  # draft A (ORCH-2599) has no Done fold: a test may only say it is gone
                assert "XCTAssertFalse(" in line, f"{path.name}:{n}"


def test_every_variable_mobile_yml_hands_to_the_tests_is_read_by_one():
    swift = "\n".join(p.read_text() for p in MOBILE.rglob("*.swift"))
    exported = set(re.findall(r"\bexport (?:[A-Z_]+=\S+ )*TEST_RUNNER_(ORCH_[A-Z0-9_]+)=", MOBILE_YML))
    exported |= set(re.findall(r" TEST_RUNNER_(ORCH_[A-Z0-9_]+)=", "\n".join(x for x in MOBILE_YML.splitlines() if "export " in x)))
    assert exported, "mobile.yml exports no TEST_RUNNER_ORCH_ variable: has the step changed?"
    unread = sorted(v for v in exported if f'"{v}"' not in swift)
    assert not unread, f"mobile.yml sets TEST_RUNNER_ variables no Swift file reads: {unread}"
    assert "quarantined" not in MOBILE_YML  # the switch went with its last test (ORCH-5622)


def test_the_full_run_knows_no_phone_failure_without_a_live_reason():
    lanes = (ROOT / "e2e" / "full" / "harness" / "lanes_py.py").read_text()
    assert "KNOWN_PHONE_FAILURES: dict[str, str] = {}" in lanes  # test16's was 'harness Done topics', fixed long ago
    assert "def mk_done_topic(" in (ROOT / "e2e" / "scenarios_sim.py").read_text()
