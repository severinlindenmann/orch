"""mobile/scripts/ci_parts.py cuts the full phone suite into parts of about the same time (ORCH-4972): every UI test
class runs in exactly one part, whatever the times say, and a class nobody named runs in part 1."""

import importlib.util
import json
import re
from pathlib import Path

import pytest

MOBILE = Path(__file__).resolve().parents[2] / "mobile"
SCRIPT = MOBILE / "scripts" / "ci_parts.py"
spec = importlib.util.spec_from_file_location("phone_ci_parts", SCRIPT)
parts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parts)
# every test class of the folder, found another way than the script does it
IN_FOLDER = {
    m[1]
    for f in (MOBILE / "OrchMobileUITests").glob("*.swift")
    for line in f.read_text(encoding="utf-8").splitlines()
    if (m := re.search(r"\bclass (\w+Tests)\b", line)) and "XCTestCase" in line
}


def names(args: str, flag: str) -> list[str]:
    got = args.split()
    assert all(a.startswith(f"-{flag}:OrchMobileUITests/") for a in got), got
    return [a.rsplit("/", 1)[1] for a in got]


@pytest.mark.parametrize("n", [2, 3, 4])
def test_every_class_runs_in_exactly_one_part(n):
    plan = parts.plan(n, [])
    assert list(plan) == [f"{k}/{n}" for k in range(1, n + 1)]
    named = [c for k in range(2, n + 1) for c in names(plan[f"{k}/{n}"], "only-testing")]
    skipped = names(plan[f"1/{n}"], "skip-testing")
    assert len(set(named)) == len(named) and len(set(skipped)) == len(skipped)
    # part 1 leaves out what the others run and the harness classes, nothing else: a class unknown here runs there
    assert set(skipped) == set(named) | set(parts.HARNESS) and not set(named) & set(parts.HARNESS)
    assert set(named) < set(parts.classes())


def test_the_script_knows_every_class_of_the_folder():
    assert set(parts.classes()) | set(parts.HARNESS) == IN_FOLDER
    assert set(parts.HARNESS) <= IN_FOLDER, "a harness class was renamed: it would run without its harness"


def test_the_three_parts_take_about_the_same_time(capsys):
    parts.plan(3, [])
    said = [float(m) for m in re.findall(r": ([0-9.]+) min expected", capsys.readouterr().err)]
    assert len(said) == 3 and max(said) - min(said) < 3, said


def test_the_newest_time_of_a_class_counts_and_a_new_class_counts_as_usual(tmp_path):
    old, new, broken = tmp_path / "old.json", tmp_path / "new.json", tmp_path / "broken.json"
    old.write_text(json.dumps({"at": "2026-12-20T00:00:00Z", "seconds": {"A": 10, "B": 20}}))
    new.write_text(json.dumps({"at": "2026-12-28T00:00:00Z", "seconds": {"A": 300}}))
    broken.write_text("{")
    secs = parts.seconds([new, broken, old, tmp_path / "missing.json"])
    assert secs == {"A": 300, "B": 20}
    assert parts.deal(["A", "B", "New"], secs, 2) == [["A"], ["New", "B"]]
    # the unit tests' time counts for part 1
    assert parts.deal(["A", "B"], {**secs, "unit": 500}, 2) == [[], ["A", "B"]]


def test_the_times_of_a_run_come_from_its_log(tmp_path):
    log = tmp_path / "xcb.log"
    log.write_text(
        "Test Case '-[OrchMobileTests.FeedTests testA]' passed (0.500 seconds).\n"
        "Test Case '-[OrchMobileTests.ChatTests testB]' passed (1.500 seconds).\n"
        "Test Case '-[OrchMobileUITests.InboxUITests testC]' started (Iteration 1 of 2).\n"
        "Test Case '-[OrchMobileUITests.InboxUITests testC]' failed (20.000 seconds).\n"
        "Test Case '-[OrchMobileUITests.InboxUITests testC]' passed (10.040 seconds).\n"
        "Test Case '-[OrchMobileUITests.ShotsUITests testD]' skipped (0.200 seconds).\n"
    )
    out = tmp_path / "times.json"
    assert parts.main(["times", str(log), str(out)]) == 0
    doc = json.loads(out.read_text())
    assert doc["seconds"] == {"InboxUITests": 30.0, "ShotsUITests": 0.2, "unit": 2.0}
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", doc["at"])
    assert parts.seconds([out]) == doc["seconds"]


def test_the_unit_tests_count_by_the_clock_until_the_ui_tests_start():
    """Run 52076989813: 483 seconds of tests took 503, and part 1 ended last."""
    log = (
        "Test Suite 'OrchMobileTests.xctest' started at 2026-12-27 07:59:58.198.\n"
        "Test Case '-[OrchMobileTests.FeedTests testA]' passed (0.500 seconds).\n"
        "Test Suite 'OrchMobileUITests.xctest' started at 2026-12-27 08:08:21.623.\n"
    )
    assert parts.times(log, "now") == {"at": "now", "seconds": {"unit": 503.4}}


def test_only_a_wait_before_a_tap_of_the_same_element_skips_the_first_second():
    """waitToTap looks at once. Before a read that would weaken the test: what must not show gets less time to show.
    Not after typing or swiping either: the app is still taking that in (run 52103395412: a tap 0.15 s after typing left
    no error message, as a late text change clears it)."""
    seen = 0
    for f in sorted((MOBILE / "OrchMobileUITests").glob("*.swift")):
        if f.name == "WaitHelper.swift":
            continue
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"\.waitToTap\(timeout: [\w.]+\)", text):
            seen += 1
            rest = text[m.end() :].split(".tap()", 1)[0]
            assert not re.search(r"\.exists|\.label|\.value|waitFor|isHittable|swipe|shot|snap", rest), (
                f"{f.name}: {text[m.start() - 60 : m.end() + 60]!r}"
            )
            before = text[: m.start()].rsplit("func ", 1)[1]
            did = re.findall(r"\.(typeText|swipe\w+|tap|press|launch)\(", before)
            assert not did or not re.match("typeText|swipe", did[-1]), (
                f"{f.name}: waitToTap right after {did[-1]}: {text[m.start() - 60 : m.end()]!r}"
            )
    assert seen > 100
