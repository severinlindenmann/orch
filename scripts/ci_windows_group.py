#!/usr/bin/env python3
"""The workspace tests a merge queue group runs on Windows: the files its change can break (ORCH-6235).

A group that changes file, process or path code ran the whole Windows suite: 134 of its 320 machine minutes (23-26
Dec). Now its Windows parts run every test file that reads a changed module (however many: no size limit), the changed
test files, those that name another part of the project the group changed (an add-on, install.ps1, docs), and the rule
tests over the whole tree. Anything this cannot place (what all tests share, contracts, data
files, a module no test imports, the CI files themselves) runs the whole suite, as before. "Reads" is a direct import
(ci_light.imports), not one through another module.

Only queue groups ask this. The whole Windows suite still runs on every push to develop, at night, in the release check
and on pull requests into main (docs/ci-checks.md). Replayed on 12-26 Dec: of 509 red Windows jobs in groups, no
failure the group caused was in a file this leaves out.

Usage: python3 scripts/ci_windows_group.py --base origin/develop
Prints {"parts": n, "tests": [...]} as one JSON line, or an empty line = run everything (also when this breaks).
Plain Python, no packages.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_light  # noqa: E402

TIMES = "workspace/tests/ci_times_windows.json"  # seconds per slow test on Windows, default_s for the others
PARTS = 16  # the Windows parts of the whole suite (.github/workflows/workspace.yml, job plan)
# files that decide what runs, or how: a change is proven by the whole suite
RUNS_ALL = re.compile(
    r"^(contracts/|\.github/(workflows/(ci|workspace)\.yml$|actions/|pytest/)"
    r"|scripts/(ci_windows_group|ci_light|touches_os_code|ci_known_red)\.py$)"
)
ADDON = re.compile(r"^workspace-addons/([^/]+)/")
SKILL_TEXT = re.compile(r"^workspace/(README\.md|src/orch/(.+/)?skills/.+\.md)$")  # the rule tests read them
SAFE_NAME = re.compile(r"^test_\w+\.py(::\w+)?$", re.ASCII)  # they reach a command line
TEST_DEF = re.compile(r"^\s*(?:async )?def test_", re.MULTILINE)


def outside(path: str) -> re.Pattern[str] | None:
    """What a workspace test that reads this file of another part of the project says; None = cannot tell."""
    if addon := ADDON.match(path):
        return re.compile(rf"workspace-addons|\borch_{re.escape(addon.group(1).replace('-', '_'))}\b")
    if path.startswith("workspace/src/orch_ui/"):
        return re.compile("orch_ui")
    if "/" in path:  # by its top folder, as a piece of a path
        return re.compile(rf"""["'/ ]{re.escape(path.split("/")[0])}["'/]""")
    return re.compile(re.escape(path)) if path.startswith("install.") or path.endswith(".md") else None


def pick(files: list[str], texts: dict[str, str]) -> tuple[list[str] | None, str]:
    """(test files and rule test ids, why), None = the whole suite. Pure. texts: {test file: text}."""
    picked: set[str] = set()
    for f in files:
        if RUNS_ALL.match(f) or ci_light.BROAD.match(f):
            return None, f"{f} can change any test"
        if test := ci_light.TEST_FILE.match(f):
            picked |= {test.group(1)} & set(texts)  # not there: deleted
        elif module := ci_light.CORE_MODULE.match(f):
            rx = ci_light.imports(module.group(1))
            found = {name for name, text in texts.items() if rx.search(text)}
            if not found:
                return None, f"no test imports {f}"
            picked |= found
        elif f.startswith("workspace/src/orch_ui/") or not f.startswith("workspace/"):
            if (rx := outside(f)) is None:
                return None, f"{f} is not a file it knows"
            picked |= {name for name, text in texts.items() if rx.search(text)}
        elif not SKILL_TEXT.match(f):
            return None, f"{f} is not a module or a test"
    rules = ci_light.rule_tests(texts)
    picked |= {r for r in rules if "::" not in r and r in texts}
    out = sorted(picked | {r for r in rules if "::" in r and r.split("::")[0] in texts.keys() - picked})
    if odd := [t for t in out if not SAFE_NAME.match(t)]:
        return None, f"{odd[0]} has an odd name"
    return out, f"{len(picked)} of {len(texts)} test files"


def parts(tests: list[str], texts: dict[str, str], times: dict[str, float], default: float) -> int:
    """How many of the PARTS Windows parts these tests fill, by the measured times; at least one."""
    slow: dict[str, float] = {}
    for test, seconds in times.items():
        name = test.split("::")[0].removeprefix("tests/")
        slow[name] = slow.get(name, 0.0) + seconds
    cost = {n: slow.get(n, 0.0) + default * len(TEST_DEF.findall(text)) for n, text in texts.items()}
    share = sum(cost[t] for t in tests if "::" not in t) / (sum(cost.values()) or 1)
    return min(PARTS, max(1, math.ceil(PARTS * share)))


def answer(base: str) -> str:
    """The line ci.yml hands to workspace.yml; the reason goes to stderr."""
    # --no-renames: a renamed module is also a deleted one, which no test imports any more
    out = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", f"{base}...HEAD"],
        capture_output=True, encoding="utf-8", errors="replace", check=True, cwd=ROOT,
    ).stdout  # fmt: skip
    texts = ci_light.test_texts()
    tests, why = pick([f for f in out.split("\0") if f], texts)
    print(f"Windows tests of this group: {'all, ' if tests is None else ''}{why}", file=sys.stderr)
    if tests is None:
        return ""
    data = json.loads((ROOT / TIMES).read_text(encoding="utf-8"))
    n = parts(tests, texts, data["tests"], float(data["default_s"]))
    return json.dumps({"parts": n, "tests": [f"tests/{t}" for t in tests]})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", required=True, help="the base branch, such as origin/develop")
    args = ap.parse_args(argv)
    try:
        print(answer(args.base))
    except Exception as e:  # noqa: BLE001 - never fewer tests because this broke
        print(f"::warning title=Windows picker::it broke, the whole Windows suite runs ({e})", file=sys.stderr)
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
