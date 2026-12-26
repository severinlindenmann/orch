#!/usr/bin/env python3
"""The new and changed test files of a pull request, run once on Windows before it can join a group (ORCH-4807).

A pull request into develop runs no Windows part (ORCH-1118 q6): a new test that fails only on Windows was first seen
in the merge queue group and stopped everyone in it (15-22 Dec: 45 groups; group 5768 of 22 Dec with eight pull
requests, one new test each from #5755 and #5760). ci.yml's job windows-tests runs only those files, in one job.

Also the workspace test files the light job picks for the changed modules (ci_light.pick_tests; its sample rule for a
broad change is left out): 23-26 Dec, 8 of 18 real Windows red groups were in such a file, which no pull request had
run on Windows.

Which files: SUITES, the test files some Windows job runs after the light check too (the workspace parts, and the
add-on jobs of addons.yml). A test no Windows job ever runs is left out: it could stop a pull request for nothing.
The job stays short (BUDGET_S, by the measured Windows times of workspace/tests/ci_times_windows.json): of a file that
does not fit (test_bring_back.py alone takes 2.6 hours) only the tests the change touches run; the rest is named in
the log and runs in the group. Nothing runs while Windows is known red (docs/ci-checks.md).

Usage: python3 scripts/ci_windows_tests.py --base origin/develop --any   prints true or false (ci.yml, job changes)
       python3 scripts/ci_windows_tests.py --base origin/develop --plan  prints the steps as JSON, runs nothing
       python3 scripts/ci_windows_tests.py --base origin/develop         runs them all; exit 1 when one is red
Plain Python, no packages.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_light  # noqa: E402

# folder -> its test files that a Windows job runs (brand/tests/test_ci_windows_tests.py checks it against addons.yml)
SUITES = {
    "workspace": re.compile(r"^tests/test_[^/]+\.py$"),
    "workspace-addons/factory": re.compile(r"^tests/(.+/)?test_[^/]+\.py$"),
    "workspace-addons/sync": re.compile(r"^tests/test_(windows|view_time)\.py$"),
}
TIMES = "workspace/tests/ci_times_windows.json"  # seconds per slow test on Windows; a test not in it is quick
BUDGET_S = 1500  # test seconds in one job: two of the 20 Windows parts, about 10 minutes with the runner's workers
HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")


def suite_of(path: str) -> tuple[str, str] | None:
    """(suite folder, path inside it) of a test file a Windows job runs, else None."""
    for folder, rx in SUITES.items():
        if path.startswith(folder + "/") and rx.match(path[len(folder) + 1 :]):
            return folder, path[len(folder) + 1 :]
    return None


def touched_lines(diff: str) -> dict[str, set[int]]:
    """{file: its new or changed line numbers} of a `git diff -U0`. Lines only taken out count as the line there."""
    out: dict[str, set[int]] = {}
    path, in_head = None, False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            path, in_head = None, True
        elif in_head and line.startswith("+++ "):
            path = line[6:].rstrip("\t") if line.startswith("+++ b/") else None  # /dev/null: deleted
        elif m := HUNK.match(line):
            in_head = False
            if path is not None:
                start, n = int(m.group(1)), int(m.group(2) or 1)
                out.setdefault(path, set()).update(range(start, start + max(n, 1)))
    return out


def touched_tests(text: str, lines: set[int]) -> list[str]:
    """The tests (function, or Class::method) that hold one of these lines, decorators included."""
    try:
        body = ast.parse(text).body
    except SyntaxError:
        return []
    found = []
    for node in body:
        inside = [(f"{node.name}::", n) for n in node.body] if isinstance(node, ast.ClassDef) else [("", node)]
        for prefix, fn in inside:
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or not fn.name.startswith("test"):
                continue
            first = min([fn.lineno, *(d.lineno for d in fn.decorator_list)])
            if lines & set(range(first, (fn.end_lineno or fn.lineno) + 1)):
                found.append(prefix + fn.name)
    return found


def seconds(times: dict[str, float], name: str, test: str = "") -> float:
    """Measured seconds on Windows of a workspace test file, or of one of its tests with all its parameters."""
    want = f"{name}::{test}" if test else f"{name}::"
    return sum(s for t, s in times.items() if t.startswith(want) and (not test or t[len(want) :][:1] in ("", "[")))


def plan(
    lines: dict[str, set[int]], texts: dict[str, str], times: dict[str, float], extra: frozenset[str] = frozenset()
) -> tuple[list[dict], list[str]]:
    """([{cwd, tests}], what is left to the group). Pure. lines: touched_lines; texts: the files' text; times:
    {test of the workspace suite: seconds}; extra: files picked for a changed module, not changed themselves. The quickest files first, so one long file never pushes out the rest."""
    picked: dict[str, list[str]] = {}
    left: list[str] = []
    room = float(BUDGET_S)

    def cost(folder: str, name: str, test: str = "") -> float:
        return seconds(times, name, test) if folder == "workspace" else 0.0

    files = [(*s, p) for p in texts if (s := suite_of(p))]
    # the new and changed files first, then the ones picked for a changed module: these never push out those
    for folder, name, path in sorted(files, key=lambda f: (f[2] in extra, cost(f[0], f[1]), f[2])):
        need = cost(folder, name)
        if need <= room:
            room -= need
            picked.setdefault(folder, []).append(name)
            continue
        if path in extra:  # picked for a changed module and too long: it runs in the group, as before
            continue
        ran = 0
        for test in sorted(touched_tests(texts[path], lines.get(path, set())), key=lambda t: cost(folder, name, t)):
            need = cost(folder, name, test)
            if need <= room:
                room -= need
                ran += 1
                picked.setdefault(folder, []).append(f"{name}::{test}")
        left.append(f"{path} is too long for this job: {ran} of its changed tests run here, the rest in the group")
    return [{"cwd": f, "tests": t} for f, t in sorted(picked.items())], left


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, encoding="utf-8", errors="replace", check=True, cwd=ROOT
    ).stdout


def read(base: str) -> tuple[list[dict], list[str]]:
    # AMR: added, modified, renamed (a file whose lines did not change is as good as before: no hunk, not in lines)
    lines = touched_lines(git("diff", "--no-color", "--no-ext-diff", "-U0", "--diff-filter=AMR", f"{base}...HEAD"))
    texts = {p: (ROOT / p).read_text(encoding="utf-8", errors="replace") for p in lines if suite_of(p)}
    times = json.loads((ROOT / TIMES).read_text(encoding="utf-8"))["tests"]
    changed = git("diff", "--name-only", "--no-renames", f"{base}...HEAD").split()
    extra = frozenset(picked_for(changed, workspace_tests())) - set(texts)
    return plan(lines, {**texts, **dict.fromkeys(extra, "")}, times, extra)


def workspace_tests() -> dict[str, str]:
    """{file name: text} of the workspace suite's test files."""
    return {p.name: p.read_text(encoding="utf-8", errors="replace") for p in (ROOT / "workspace/tests").glob("test_*.py")}


def picked_for(changed: list[str], texts: dict[str, str]) -> list[str]:
    """The test files the light job picks for the changed files, as paths in the repository. A broad change (its
    hash sample) adds none: the changed test files are in the list already."""
    files = [f for f in changed if f.startswith("workspace/")]
    tests, broad = ci_light.pick_tests(files, texts) if files else ([], False)
    return [] if broad else [f"workspace/tests/{t}" for t in tests]


def command(suite: str, tests: list[str]) -> list[str]:
    # as the Windows parts of workspace.yml: a hung test stops with every thread's stack (the add-ons have no
    # pytest-timeout: the job's own limit stops them)
    hung = ["--timeout-method", "thread"] if suite == "workspace" else []
    return ["uv", "run", "pytest", "-q", "-n", "auto", *hung, *tests]


def environment(suite: str) -> dict[str, str]:
    """The virtual environment outside the project: orch's safe git runs its python as `true` and refuses one
    inside the project folder, so every git test failed on Windows (ORCH-32)."""
    temp = os.environ.get("RUNNER_TEMP")
    venv = {"UV_PROJECT_ENVIRONMENT": str(Path(temp) / f"venv-{suite.rsplit('/', 1)[-1]}")} if temp else {}
    return {**os.environ, **venv}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", required=True, help="the base branch, such as origin/develop")
    ap.add_argument("--any", action="store_true", help="print true when there is something to run, else false")
    ap.add_argument("--plan", action="store_true", help="print the steps as JSON, run nothing")
    args = ap.parse_args(argv)
    import touches_os_code

    steps, left = ([], []) if touches_os_code.windows_known_red() else read(args.base)
    if args.any:
        print("true" if steps else "false")
        return 0
    if args.plan:
        print(json.dumps({"steps": steps, "left": left}, indent=1))
        return 0
    for line in left:
        print(f"::warning title=Left to the merge queue group::{line}", flush=True)
    red = []
    for s in steps:
        print(f"== {s['cwd']}: {' '.join(s['tests'])}", flush=True)
        r = subprocess.run(command(s["cwd"], s["tests"]), cwd=ROOT / s["cwd"], env=environment(s["cwd"]), check=False)
        if r.returncode not in (0, 5):  # 5: no test left in the files (skipped at import): nothing is red
            red.append(s["cwd"])
    print("red: " + ", ".join(red) if red else "green")
    return 1 if red else 0


if __name__ == "__main__":
    sys.exit(main())
