#!/usr/bin/env python3
"""The light check set of a pull request into develop: one job, about 5 minutes (ORCH-556, ORCH-545).

A pull request on its own runs only what its files can break: the words and style checks, ruff and the workspace
tests that read the modules it changed, and the suite of every add-on it changed. Next to it ci.yml runs the e2e
smoke and the Windows CLI smoke when their files changed (R3.4, ORCH-1118 q6). The full suite (all add-ons, click-throughs,
clock, page smoke, both Linux workspace parts, Windows for file, process or path code, relay, publish) runs once per
merge queue group on top of develop (`orch-queue/...` branches), so nothing reaches develop without it
(docs/ci-checks.md).

On 18 Nov nearly every pull request ran the full set (any change under workspace/ turned on everything): 365 ci
runs for 62 merges, and GitHub ran about two full runs at once, so pull requests waited up to two hours.

Which workspace tests: every changed test file, and every test file that imports a changed module of
workspace/src/orch (`orch.<module>` or `from orch import ..., <module>`). A change to what all tests share
(conftest, fakes, pyproject, uv.lock), a changed module no test imports, or test files bigger than one part runs
one hash part of the suite (--part 1/BROAD_PARTS) instead: a sample in about 4 minutes; the queue group runs all.
The changed test files run by name next to that sample (ORCH-4834), unless they alone are bigger than one part; the
sample leaves out every file that ran whole before it (ORCH-4872).

The group set (--group, ORCH-1177): the before-merge checks of a merge queue group, run on this computer in a clean
copy of the group commit (the queue's local check, ORCH-1123/1124). Every text check, brand wording, contracts,
ruff check and format check of the workspace and of every add-on CI checks, the whole-tree rule tests and the
workspace tests that are changed or name a changed file (--all-tests: every not-slow one), then the suites of the
add-ons the group touched; at most WORKERS test workers. The brand tests and the smokes run next to the others; a
"step times:" line says how long the longest steps took. The rest runs after the merge (ORCH-1120). It stops at the
first red and ends with one line: "local check: PASS (...)" or "local check: FAIL at <step> (...)"; exit 0 green,
1 red, 2 GitHub checks the group: it changes what only GitHub can check, workspace code or a contract (which tests
that can break cannot be told, ORCH-6563), or a smoke still runs past its limit (TIMEOUT line). The failed step's name
goes to the file named by ORCH_CHECK_FAILED when that is set. A step red only in single tests runs those once more, one
after the other (second_try, ORCH-6597): green then goes on, and the last line and ORCH_CHECK_AGAIN name them.

Usage: python3 scripts/ci_light.py --base origin/develop --plan   prints the steps as JSON, runs nothing
       python3 scripts/ci_light.py --base origin/develop          runs the steps in order, stops at the first red
       python3 scripts/ci_light.py --base origin/develop --parts  the jobs CI splits the steps over: ["all"], or
                                                                  ["core", "dashboard"] and "add-ons" (ORCH-4872; --part runs one)
       python3 scripts/ci_light.py --rules                        only the whole-tree rule checks (seconds; the
                                                                  merge queue's precheck on a group's tree)
       node scripts/spare_mac.cjs light --base origin/develop     the same steps on a spare Mac (--steps: the plan it
                                                                  hands over, as the copy there has no git history)
       python3 scripts/ci_light.py --base <base> --group [--plan]  the group set
Plain Python, no packages.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BROAD_PARTS = 4  # the sample is one part of this many (workspace/tests/ci_parts.py; 2 parts take 7-9 min each)
# picked test files bigger than one sample part (by text size): the sample instead. Measured 18 Nov: worktrees.py
# picks 12 files, 13 % of the suite, 947 tests.
MAX_SHARE = 1 / BROAD_PARTS
# what every workspace test reads: a change here can break any of them. Every Python file of workspace/tests that
# is not a test file is such a helper (conftest imports proc_guard, agent_guard and svc_guard; before ORCH-5140 a
# change of one of them ran no workspace test at all).
BROAD = re.compile(
    r"^workspace/(pyproject\.toml|uv\.lock|tests/(?!test_)[^/]+\.py|tests/fakes/.*"
    r"|src/orch/__init__\.py)$"
)
TEST_FILE = re.compile(r"^workspace/tests/(test_[^/]+\.py)$")
CORE_MODULE = re.compile(r"^workspace/src/orch/([A-Za-z0-9_]+)\.py$")
ADDON = re.compile(r"^workspace-addons/([^/]+)/")
UI = re.compile(r"^workspace/src/orch_ui/")
# an add-on's skill text (ORCH-536): a change of only these runs the add-on tests that read skill files, not its
# whole suite. A header line added to every shipped skill otherwise ran all add-on suites and passed the 10 minutes.
ADDON_SKILL = re.compile(r"^workspace-addons/[^/]+/(.*/)?skills/.*\.md$")
READS_SKILLS = re.compile(r"SKILL\.md|skills/")
OTHER_PY = re.compile(r"^workspace/src/.*\.py$")  # a module the picker cannot name (a sub-package): the sample
# Rule tests that read the whole tree (source text, skills, commands, tool names), not one module, so the picker
# never chooses them. In the night of 18-19 Nov they made most red queue groups (cli_seams 6, tool names 6, skills
# and history lint 3 each, next_step 1): each red group costs a full run. Together about 15 s, so every pull
# request that changes workspace/ or workspace-addons/ runs them (ORCH-545).
RULE_TESTS = (
    "test_adapters.py",  # tool names only in the adapter (also reads workspace-addons/)
    "test_cli_seams.py",
    "test_skills_lint.py",
    "test_history_lint.py",
    "test_guarded_reads_lint.py",
    "test_next_step.py",
    "test_core_names_no_addon.py",
    "test_no_ui_import.py",
    "test_record_io.py",
    "test_addon_power_limit.py",  # every detached start of an add-on is known (reads workspace-addons/, ORCH-4834)
)
# Every rule test by its name, so a new one runs on each pull request by itself (owner 19 Nov: of 20 red queue
# groups, 7 were tool names and others history lint, core names, skills lint and spawn argv): a file named
# test_no_<thing>.py, test_<thing>_lint.py, test_<thing>_seams.py, test_<thing>_scan_doors.py, test_<...>names<...>.py
# or test_spawn_argv.py (not test_relay_secret_scan.py: it tests the scanner itself, 10 s). A rule test that sits in a
# bigger file is named here by its node id.
RULE_NAME = re.compile(r"^test_(no_.+|.+_lint|.+_seams|.+_scan_doors|.*names.*|spawn_argv)\.py$")
RULE_NODES = (
    "test_cli_status_start.py::test_no_function_reimports_a_module_level_orch_name",
    # core text names no add-on: both red queue groups of 21 Nov that ORCH-1180 measured (61ada1974, c4bc60751)
    "test_addons.py::test_core_text_names_no_addon",
    # they list everything through the parser or a helper, which tree_walk_nodes does not follow (ORCH-4834)
    "test_cli_help_text.py::test_every_listed_screen_has_examples_and_a_next_step",
    "test_power_limit.py::test_every_detached_orch_start_is_known_and_orchs_own_go_through_the_budget",
)
# A rule test inside any other file is found by itself (ORCH-1124: the queue's local check passed group 2402 of 21 Nov,
# GitHub failed it on test_pagesession_remote.py::test_no_same_computer_limit_is_left_in_the_product): a top-level
# test that takes no fixture and walks the tree (rglob, os.walk or git ls-files) in its own body.
TREE_WALK = re.compile(r"\.rglob\(|\bos\.walk\(|\bls-files\b")
CLICK = re.compile(r"^workspace-addons/dashboard/clickthrough/features/([^/]+)\.cjs$")
# An add-on's documentation (contracts/docs-pages.md): its docs.json, or an orch-addon.toml whose change is only the
# docs = line. orch's own tests/test_docs.py checks every docs file, so such a change runs that file, not the add-on's
# suite (owner 21 Nov, ORCH-735: one docs file in each of 11 add-ons ran every suite past light's 10 minutes).
DOCS_FILE = re.compile(r"^workspace-addons/[^/]+/src/[^/]+/docs\.json$")
ADDON_TOML = re.compile(r"^workspace-addons/[^/]+/src/[^/]+/orch-addon\.toml$")
DOCS_LINE = re.compile(r"^[+-]\s*docs\s*=")
PLAYWRIGHT = "1.64.1"  # the version of the page-smoke and dashboard-clickthroughs jobs (.github/actions/playwright-chromium)
# The group set's two smokes (ORCH-1124, manager 22 Nov): of the four red queue groups of 21 Nov, three were red on
# GitHub only in e2e-smoke or page-smoke, and a red develop puts the queue back to one at a time. They wait on
# servers and the browser more than they compute, so they run next to the other steps (background).
E2E_SMOKE = re.compile(r"^(workspace/|workspace-addons/|e2e/|install\.sh$)")  # ci.yml's e2e filter
# smoke-offline: e2e-smoke.yml's set without W0 (it installs GitHub's develop, not the group, and needs the internet)
E2E_SMOKE_STEP = {"name": "e2e smoke", "cwd": ".", "cmd": "e2e/run.sh smoke-offline --mode local", "background": True}
# What only GitHub's group run can check (ORCH-1124): the Rust servers and the phone app (relay.yml, publish.yml,
# mobile.yml, and what those read: contracts, the shared styles and icons a server program holds (ORCH-5182), the page
# templates, the relay admin page's demo data that relay/tests/portal-polish.cjs runs on, ORCH-5337), the Windows
# installer, and the
# services add-on, whose job also runs a real Linux service and its browser click-through (SVC-1); on this Mac that
# would go through launchd, which is the real user's. Group 2445 of 22 Nov passed here and was red there in SVC-1.
# A group that changes one of them ends with exit 2 = broken: the local check sends it to GitHub, unchecked here.
# So does a group whose GitHub run has the Windows parts (windows_parts below, ORCH-1120).
# Of contracts/ only what those servers and the phone app read (manager 22 Nov: add-on manifests and the ticket
# schema sent groups to GitHub that no server reads); the rest is checked here by contracts/validate.py and the
# workspace tests. brand/tests/test_ci_group_set.py fails when server or phone code names a contract not listed.
SERVER_CONTRACTS = (
    r"contracts/(look|relay-api|relay-signin|publish-api|crypto|msgsig|tool-alert|blocks|chat-groups|transcription"
    r"|message-standard|relay-partners|mcp-return|mcp-shared|common)[^/]*$"
    r"|contracts/(message|message-v2|phone-api|workspaces|subscriber-event)\.schema\.json$"
    r"|contracts/reach[^/]*$|contracts/(look|vectors|review|examples/message)/|contracts/examples/ticket/valid-refs\.json$"
)
# The relay path outside relay/ (ORCH-2552): ci.yml's filter w2w. A group that changes it runs the workspace-to-workspace
# flows MSG-A to MSG-G on GitHub (e2e-w2w.yml: they need the built relay), so it is never checked here alone.
# brand/tests/test_ci_w2w.py keeps this and the filter the same over every file of the repository.
W2W = (
    r"workspace/src/orch/builtin/relay/|workspace/src/orch/(relay|chat|msg|phone_)[^/]*\.py$"
    r"|workspace/src/orch/(cli_chat|people|cli_people|ticketchats|cli|nextstep|refusals|errors)\.py$"
    r"|workspace-addons/automation/src/"
    r"|contracts/(relay-api|message|phone-api)[^/]*$|e2e/scenarios_w2w\.py$|e2e/dash_chat_lines\.cjs$|e2e/fixtures/w2w-agent/"
    r"|\.github/workflows/e2e-w2w\.yml$"
)
GITHUB_ONLY = re.compile(
    r"^(relay/|publish/|mobile/|transcription/|install\.ps1$|workspace-addons/services/|e2e/walkthrough/"
    r"|e2e/scenarios_services\.py$|e2e/dash_services_tab\.cjs$"
    r"|workspace/src/orch_ui/static/((tokens|components|widgets|motion)\.css|icons\.js)$"
    r"|workspace/src/orch/templates/|workspace-addons/dashboard/mockup/relay/portal-demo\.js$|" + W2W + "|" + SERVER_CONTRACTS + ")"
)
# What no picker can bound (ORCH-6563): most workspace tests drive the command line and import none of the code they
# break (pull request 7139: tickets_files.py broke test_refusals.py, the group passed on a sample, develop turned red).
# So a group that changes anything under workspace/ but test files, or a contract, is checked on GitHub, which runs
# every test. Not with --all-tests, which runs the whole not-slow suite here.
UNPICKABLE = re.compile(r"^(contracts/|workspace/(?!tests/test_[^/]+\.py$))")
GITHUB_ONLY_EXIT = 2  # the local check's code for broken: the group is checked on GitHub as before
# Focus or Usage, or a script the page smoke itself runs (group 2409 of 21 Nov: red in e2e/focus_d/ on GitHub),
# or the dashboard's own code: Focus is served by the dashboard (its Chat, sessions, live panes), and group 2718 of
# 23 Nov changed only the dashboard's Chat data and was red on GitHub in the Focus Chat step
GROUP_PAGE_SMOKE = re.compile(
    r"^(workspace-addons/(focus|usage)/|workspace-addons/dashboard/src/"
    r"|e2e/(focus_insights|focus_d/|headless\.cjs$|dash_[^/]+\.cjs$)"
    r"|docs/wording\.md$)"  # its plain words are banned on every page (dash_page_health, ORCH-6151)
)
# Playwright in a folder of the check's own home, never a global install on a shared Mac. The browser goes to
# PLAYWRIGHT_BROWSERS_PATH when the runner sets it (then it is kept between checks); else it is downloaded into the
# throwaway home each time (about a minute; only groups that touch Focus or Usage run this)
PAGE_SMOKE_PARTS = ("pages", "focus-1", "focus-2")  # e2e/focus_insights_smoke.cjs --part, together all of it
PAGE_SMOKE_STEP = {
    "name": "Focus and Usage pages load in a browser",
    "cwd": ".",
    "cmd": 'P="$HOME/.orch-check-pw" && npm install -s --no-audit --no-fund --prefix "$P" playwright@'
    + PLAYWRIGHT
    + ' && export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$P/browsers}"'
    + " && export SMOKE_LANES=1"  # three parts at once is enough here: no lanes inside a part (ORCH-6997)
    + ' && "$P/node_modules/.bin/playwright" install chromium'
    + ' && export NODE_PATH="$P/node_modules" PW_DIR="$P/node_modules" && D="$(mktemp -d)" && rc=0'
    # the three parts CI runs as jobs of their own, here at once (ORCH-1124, 24 Nov: run one after another they took
    # about 6 of the 9 minutes of every group that touches the dashboard). Each part has its own free port and temp
    # folders; the step is one process group, so a red elsewhere still stops all three. Output in part order.
    + " && { for p in "  # braces: a failed install above ends the step red, never runs these
    + " ".join(PAGE_SMOKE_PARTS)
    + '; do node e2e/focus_insights_smoke.cjs --part "$p" >"$D/$p.log" 2>&1 & done'
    + "; for j in $(jobs -p); do wait $j || rc=1; done"
    + "; for p in "
    + " ".join(PAGE_SMOKE_PARTS)
    + '; do echo "-- page smoke part $p"; cat "$D/$p.log"; done; rm -rf "$D"; exit $rc; }',
    "background": True,
}


def rule_tests(texts: dict[str, str]) -> list[str]:
    """The rule tests over the whole tree (pytest arguments relative to workspace/), in a stable order."""
    names = list(RULE_TESTS) + sorted(n for n in texts if RULE_NAME.match(n) and n not in RULE_TESTS)
    nodes = [n for n in RULE_NODES if n.split("::")[0] not in names]
    nodes += [n for n in tree_walk_nodes(texts, set(names)) if n not in nodes]
    return names + nodes


def tree_walk_nodes(texts: dict[str, str], skip: set[str] = frozenset()) -> list[str]:
    """Node ids of the tests that walk the whole tree in files not run whole (see TREE_WALK), in a stable order."""
    out = []
    for name in sorted(texts):
        text = texts[name]
        if name in skip or not TREE_WALK.search(text):
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue  # the test run itself names a broken file
        lines = text.splitlines()
        for fn in tree.body:
            a = getattr(fn, "args", None)
            test = isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name.startswith("test_")
            if not test or a is None:
                continue
            if a.args or a.posonlyargs or a.kwonlyargs or a.vararg or a.kwarg:
                continue  # fixtures or parameters: a test of one piece, not of the tree
            if TREE_WALK.search("\n".join(lines[fn.lineno - 1 : fn.end_lineno])):
                out.append(f"{name}::{fn.name}")
    return out


def changed(base: str) -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--name-only", "-z", f"{base}...HEAD"], capture_output=True, text=True, check=True, cwd=ROOT
    ).stdout
    return [x for x in out.split("\0") if x]  # -z: no quoting of unusual names


def toml_docs_only(diff: str) -> bool:
    """A `git diff -U0` of one orch-addon.toml changes nothing but its docs = line."""
    lines = [x for x in diff.splitlines() if x[:1] in "+-" and not x.startswith(("+++", "---"))]
    return bool(lines) and all(DOCS_LINE.match(x) for x in lines)


def docs_only(files: list[str], base: str) -> frozenset[str]:
    """The changed add-on files that are only documentation (DOCS_FILE, or an orch-addon.toml per toml_docs_only)."""
    renamed = subprocess.run(  # a file renamed to docs.json (from code) is not documentation
        ["git", "diff", "--name-only", "-z", "--diff-filter=R", f"{base}...HEAD"],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    ).stdout.split("\0")
    out = {f for f in files if DOCS_FILE.match(f) and f not in renamed}
    for f in files:
        if ADDON_TOML.match(f):
            diff = subprocess.run(
                ["git", "diff", "-U0", f"{base}...HEAD", "--", f], capture_output=True, text=True, check=True, cwd=ROOT
            ).stdout
            if toml_docs_only(diff):
                out.add(f)
    return frozenset(out)


def imports(module: str) -> re.Pattern[str]:
    """A test reads <module> when it names orch.<module> or imports it from the orch package."""
    m = re.escape(module)
    return re.compile(rf"\borch\.{m}\b|^\s*from orch import (?:\([^)]*|[^\n(]*)\b{m}\b", re.MULTILINE)


def test_texts() -> dict[str, str]:
    return {
        p.name: p.read_text(encoding="utf-8", errors="replace") for p in (ROOT / "workspace/tests").glob("test_*.py")
    }


def addon_test_texts(addons: set[str]) -> dict[str, dict[str, str]]:
    """{add-on: {test file: text}}: what the skill-only pick reads."""
    out: dict[str, dict[str, str]] = {}
    for name in addons:
        tests = ROOT / "workspace-addons" / name / "tests"
        out[name] = {
            p.relative_to(tests).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in sorted(tests.rglob("test_*.py"))
        }
    return out


def addons_known() -> set[str]:
    """Add-on folders with code. A placeholder for a removed add-on (pyproject.toml only, no src/, ORCH-1369)
    has nothing to lint or test."""
    return {
        p.name
        for p in (ROOT / "workspace-addons").iterdir()
        if (p / "pyproject.toml").is_file() and (p / "src").is_dir()
    }


def pick_tests(files: list[str], texts: dict[str, str]) -> tuple[list[str], bool]:
    """(test files to run, broad) for the changed files. broad: run the hash sample instead."""
    if any(BROAD.match(f) for f in files):
        return [], True
    picked: set[str] = set()
    for f in files:
        t = TEST_FILE.match(f)
        if t and t.group(1) in texts:
            picked.add(t.group(1))
            continue
        c = CORE_MODULE.match(f)
        if c:
            rx = imports(c.group(1))
            found = {name for name, text in texts.items() if rx.search(text)}
            if not found:  # no test imports it (read through the CLI): the sample instead
                return [], True
            picked.update(found)
            continue
        if OTHER_PY.match(f) and not UI.match(f):
            return [], True
    total = sum(len(x) for x in texts.values()) or 1
    if sum(len(texts[n]) for n in picked) / total > MAX_SHARE:
        return [], True
    return sorted(picked), False


def own_tests(files: list[str], texts: dict[str, str]) -> list[str]:
    """The changed test files themselves, which run next to the sample of a broad change: the sample is always the
    same part, so it misses most of them (ORCH-4834). Bigger than one part together (a sweep over the suite): none,
    it would cost another 4 minutes or more; of 464 pull requests merged 8-22 Dec the most was 7.5 % of the suite."""
    own = sorted({m.group(1) for f in files if (m := TEST_FILE.match(f)) and m.group(1) in texts})
    total = sum(len(x) for x in texts.values()) or 1
    return own if sum(len(texts[n]) for n in own) / total <= MAX_SHARE else []


def left_out(ran: list[str]) -> str:
    """The sample's --ignore words for the test files that ran whole before it, so nothing runs twice (ORCH-4872: about
    a quarter of them). Whole files only: a file with a test run by its node id stays in, as pytest's --deselect
    matches by prefix and could drop another test."""
    return "".join(" " + shlex.quote(f"--ignore=tests/{t}") for t in ran if "::" not in t)


# With xdist (ORCH-4872): one after another they took 130-168 s on GitHub, most of it waiting for a shell or a lock
BRAND_RUN = (
    "uv run -q --no-project --python '>=3.11' --with pytest --with pytest-xdist python -m pytest -q -n {}"
    " -p no:cacheprovider brand/tests"
)
BRAND_CMD = BRAND_RUN.format("auto")
GENERATED = {
    "name": "generated files are current (shipped_addons.json)",
    "cwd": "workspace",
    "cmd": "uv run python ../scripts/gen_shipped_addons.py --check"
    " || { echo 'run: python3 scripts/gen_shipped_addons.py and commit the result'; exit 1; }",
}


def plan(
    files: list[str],
    texts: dict[str, str],
    addons: set[str],
    addon_texts: dict[str, dict[str, str]] | None = None,
    docs: frozenset[str] = frozenset(),
) -> list[dict]:
    """The steps in order: {name, cwd, cmd}. Pure: reads nothing but its arguments. addon_texts (add-on test files
    and their text) lets an add-on whose only change is skill text run just its tests that read skill files.
    docs: the changed add-on files that are only documentation (docs_only): they run orch's docs test instead of
    their add-on's suite."""
    steps: list[dict] = [
        {"name": "brand: words, tokens, CI time limits", "cwd": ".", "cmd": BRAND_CMD},
        {"name": "style rules", "cwd": ".", "cmd": "python scripts/check_style.py"},
    ]
    if any(f.startswith(("workspace/", "workspace-addons/")) for f in files):
        # generated files (ORCH-699): two pull requests that are each fine can leave one out of date together
        steps.append(dict(GENERATED))
    if any(f.startswith("workspace/") for f in files):
        steps += [
            {
                "name": "workspace: ruff",
                "cwd": "workspace",
                "cmd": "uv run ruff check . && uv run ruff format --check .",
            },
        ]
    if any(f.startswith(("workspace/", "workspace-addons/")) for f in files):
        steps.append(
            {
                "name": "rule tests over the whole tree",
                "cwd": "workspace",
                "cmd": "uv run pytest -q -n auto --budget 90 " + " ".join(f"tests/{t}" for t in rule_tests(texts)),
            }
        )
    if any(f.startswith("workspace/") for f in files):
        tests, broad = pick_tests(files, texts)
        if broad:
            tests = own_tests(files, texts)
        rules = rule_tests(texts)
        tests = [t for t in tests if t not in rules]  # they ran in the step above
        if tests:
            what = "this pull request changed" if broad else "that read the changed code"
            steps.append(
                {
                    "name": f"workspace: {'the ' if broad else ''}{len(tests)} test file(s) {what}",
                    "cwd": "workspace",
                    "cmd": "uv run pytest -q -n auto --budget 90 " + " ".join(shlex.quote(f"tests/{t}") for t in tests),
                }
            )
        if broad:
            steps.append(
                {
                    "name": f"workspace: test sample (part 1/{BROAD_PARTS}; the queue group runs all)",
                    "cwd": "workspace",
                    "cmd": f"uv run pytest -q -n auto --part 1/{BROAD_PARTS} --budget 90" + left_out(rules + tests),
                }
            )
    if docs:
        steps.append(
            {
                "name": "add-on documentation files (orch's docs test)",
                "cwd": "workspace",
                "cmd": "uv run pytest -q tests/test_docs.py",
            }
        )
    code = [f for f in files if f not in docs]  # what can break an add-on's suite or its pages
    ui = any(UI.match(f) for f in files)
    touched = sorted({m.group(1) for f in code if (m := ADDON.match(f)) and m.group(1) in addons})
    if ui and "dashboard" in addons and "dashboard" not in touched:
        touched.append("dashboard")  # the dashboard job runs the orch_ui page tests
    for name in touched:
        own = [f for f in code if f.startswith(f"workspace-addons/{name}/")]  # its docs files left out
        page_lib = ui and name == "dashboard"  # the page library needs the whole dashboard suite
        skill_only = bool(own) and all(ADDON_SKILL.match(f) for f in own)
        if addon_texts is not None and name in addon_texts and skill_only and not page_lib:
            picked = sorted(t for t, text in addon_texts[name].items() if READS_SKILLS.search(text))
            if picked:
                steps.append(
                    {
                        "name": f"add-on {name}: {len(picked)} test file(s) that read the skills"
                        " (the queue group runs all)",
                        "cwd": f"workspace-addons/{name}",
                        "cmd": "uv sync -q && uv run pytest -q -n auto "
                        + " ".join(shlex.quote(f"tests/{t}") for t in picked),
                    }
                )
            continue
        cmd = "uv sync -q && uv run ruff check . && uv run ruff format --check . && uv run pytest -q -n auto"
        if name == "dashboard":
            cmd += (
                " && node --check src/orch_dashboard/web/app.js && node --check src/orch_dashboard/web/blocks.js"
                " && node --test tests/*.test.js ../../workspace/src/orch_ui/tests/*.test.mjs"
            )
        steps.append({"name": f"add-on {name}", "cwd": f"workspace-addons/{name}", "cmd": cmd})
    clicks = sorted({m.group(1) for f in files if (m := CLICK.match(f))})
    # The Focus and Usage page smoke (e2e/focus_insights_smoke.cjs, with the whole Focus click-through: about
    # 6 minutes) is not a step here: it runs in the queue group (addons.yml page-smoke, ORCH-1118 q6).
    if clicks:  # the browser only when a click-through of this pull request needs it (about a minute)
        steps.append(
            {
                "name": "headless Chromium for the page tests",
                "cwd": ".",
                # on a spare Mac (scripts/spare_mac.cjs) run.cjs brings its own Playwright, and nobody installs packages
                "cmd": f'[ -n "$ORCH_SPARE_MAC_FROM" ] || {{ npm install -g -s playwright@{PLAYWRIGHT}'
                " && playwright install --with-deps chromium; }",
            }
        )
    if clicks:  # deleted ones are left out: run.cjs refuses a name it does not know
        clicks = [c for c in clicks if (ROOT / f"workspace-addons/dashboard/clickthrough/features/{c}.cjs").is_file()]
    if clicks:
        steps.append(
            {
                "name": f"dashboard: the {len(clicks)} click-through(s) this pull request changed",
                "cwd": ".",
                "cmd": 'PW_DIR="$(npm root -g)" node workspace-addons/dashboard/clickthrough/run.cjs --only '
                + ",".join(clicks),
            }
        )
    return steps


# A broad core change that also touches the dashboard took about 12 minutes in one job (rule tests 1.4-1.9, sample
# 5-6, dashboard 4.5, brand and set-up; ORCH-4872): only then CI runs the steps as jobs side by side. Everything else
# keeps its one machine. Three jobs, not two: with a few other add-ons touched, two still left one at 13 minutes.
SAMPLE = "workspace: test sample"
PARTS = ("core", "dashboard", "add-ons")


def part_name(step: dict) -> str:
    """The job of one step when they are split. dashboard: its suite, its click-throughs with the browser they need,
    and the rule tests (they keep core under 10 minutes). add-ons: the other add-ons' suites. core: all the rest."""
    if step["cwd"] == "workspace-addons/dashboard":
        return "dashboard"
    if step["name"].startswith(("dashboard: ", "headless Chromium", "rule tests")):
        return "dashboard"
    return "add-ons" if step["cwd"].startswith("workspace-addons/") else "core"


def parts(steps: list[dict]) -> list[str]:
    """The light jobs these steps run in."""
    split = any(s["name"].startswith(SAMPLE) for s in steps) and any(s["name"] == "add-on dashboard" for s in steps)
    return [p for p in PARTS if any(part_name(s) == p for s in steps)] if split else ["all"]


def part_of(steps: list[dict], part: str) -> list[dict]:
    """The steps of one light job. The parts together are always every step."""
    return steps if part == "all" else [s for s in steps if part_name(s) == part]


def rules_plan(texts: dict[str, str]) -> list[dict]:
    """--rules: the checks of the whole tree that take seconds and need no browser (words, style, generated files,
    ruff, every rule test), whatever changed. The merge queue runs them on a group's merged tree before it pushes
    the group (setting pull_requests.precheck, ORCH-545), so a pull request that breaks one leaves the group at
    once instead of after a 16 minute run."""
    every = plan(["workspace/", "workspace-addons/"], texts, set())
    keep = ("brand:", "style rules", "generated files", "workspace: ruff", "rule tests")
    steps = [s for s in every if s["name"].startswith(keep)]
    for s in steps:  # the computer's own orch writes ~/.orch-tool meanwhile: the guard warns (tests/conftest.py)
        if s["name"].startswith("rule tests"):
            s["cmd"] = "ORCH_TEST_GUARD=warn " + s["cmd"]
    return steps


# -- the group set (--group) -----------------------------------------------------------------------------------
BRAND_WORKERS = 4  # of the brand tests in the group set, which run next to the other steps
WORKERS = 8  # test workers at most when the host has no slots; else its worker budget (host_slot, ORCH-4863)
ADDON_JOB = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")
ADDON_DIR = re.compile(r"^\s+working-directory:\s*workspace-addons/([A-Za-z0-9_-]+)\s*$")
WINDOWS_JOB = re.compile(r"^    runs-on:\s*windows-")  # a job on GitHub's Windows machine: not this computer's set
ADDON_PYTEST = re.compile(r"^\s+(?:- )?run:\s*uv run pytest\b.*?-n\s+(\S+)")  # a step line or a run: under a named step
SHARED_ADDON_TEST = "workspace-addons/_orch_test_guard.py"  # every add-on's tests import it


def ci_addons(text: str) -> dict[str, int]:
    """{add-on folder: test workers} for every add-on job of addons.yml: CI's own -n, at most WORKERS (auto =
    WORKERS). A job on GitHub's Windows machine is left out. Plain text over the block style of our workflow files, like check_ci_timeouts.py."""
    found: dict[str, int] = {}
    name = None
    windows = False  # factory-windows (-n auto) overwrote the Linux factory job's -n 2 (ORCH-5140)
    for line in text.splitlines():
        if ADDON_JOB.match(line):
            name, windows = None, False
        elif WINDOWS_JOB.match(line):
            name, windows = None, True
        elif windows:
            continue
        elif d := ADDON_DIR.match(line):
            name = d.group(1)
            found.setdefault(name, WORKERS)
        elif name and (p := ADDON_PYTEST.match(line)):
            n = p.group(1)
            found[name] = min(int(n), WORKERS) if n.isdigit() else WORKERS
    return found


def _workers(n: int) -> int:
    return max(1, min(n, WORKERS))


def github_only(files: list[str]) -> list[str]:
    """The changed files only GitHub's group run can check (GITHUB_ONLY), in order."""
    return [f for f in files if GITHUB_ONLY.match(f)]


def handed_pattern(all_tests: bool = False) -> str:
    """The paths whose groups this check hands to GitHub."""
    return GITHUB_ONLY.pattern if all_tests else f"{GITHUB_ONLY.pattern}|{UNPICKABLE.pattern}"


def tell_queue(files: list[str], all_tests: bool = False) -> None:
    """Tell the merge queue (file ORCH_CHECK_GITHUB_ONLY, when it set one) which paths only GitHub can check and
    which files of this group are the reason, so it keeps such pull requests in groups of their own: a phone or
    server change held up to nine others at GitHub (ORCH-1124, 25 Dec: 8 of 8 groups). Extra: never fails."""
    out = os.environ.get("ORCH_CHECK_GITHUB_ONLY")
    if not out:
        return
    try:
        Path(out).write_text(json.dumps({"pattern": handed_pattern(all_tests), "files": files}), encoding="utf-8")
    except OSError as e:
        print(f"local check: the paths only GitHub checks were not written ({e})", flush=True)


def windows_files(why: list[str]) -> list[str]:
    """The files windows_parts' reasons name ("<path>: <line>" or "<path> changed")."""
    return list(dict.fromkeys(r.split(": ", 1)[0].removesuffix(" changed") for r in why))


def windows_parts(base: str) -> list[str]:
    """Why GitHub's group run also runs the Windows parts for this group, or [] when it does not: the answer of
    scripts/touches_os_code.py --pr, which ci.yml asks for every queue group (file, process or path code, while
    Windows is not known red). This computer cannot run them, so such a group is checked on GitHub. Group 3953 of
    4 Dec changed how a run's process is started and stopped: red on GitHub in three Windows parts only, and the
    local set would have passed it."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import touches_os_code

    if touches_os_code.windows_known_red():
        return []
    diff = subprocess.run(
        ["git", "diff", "--no-color", "-U0", f"{base}...HEAD"], capture_output=True, text=True, check=True, cwd=ROOT
    ).stdout
    return list(dict.fromkeys(touches_os_code.reasons(touches_os_code.parse(diff))))


def group_plan(
    files: list[str], addons: dict[str, int], base: str, labels: str = "", texts: dict[str, str] | None = None
) -> list[dict]:
    """The group set in order, cheap first: {name, cwd, cmd}. Pure: reads nothing but its arguments.
    addons: {add-on folder: test workers} of the add-ons CI checks (ci_addons). labels: the group's pull request
    labels, comma separated, as rules.yml passes them (owner-approved lifts the banned words).
    texts: {workspace test file: its text} picks the workspace tests (workspace_steps); None runs every not-slow
    workspace test (--all-tests: 12-21 min on this Mac, measured by ORCH-1180)."""
    q = shlex.quote
    words = f"python3 scripts/check_banned_words.py --base {q(base)}" + (f" --labels {q(labels)}" if labels else "")
    steps: list[dict] = [
        {"name": "banned words", "cwd": ".", "cmd": words},
        {"name": "style rules", "cwd": ".", "cmd": "python3 scripts/check_style.py"},
        {"name": "CI time limits", "cwd": ".", "cmd": "python3 scripts/check_ci_timeouts.py"},
        {"name": "headless launch", "cwd": ".", "cmd": "python3 scripts/check_headless_launch.py"},
        {"name": "Windows paths", "cwd": ".", "cmd": "python3 scripts/check_windows_paths.py"},
        {"name": "contract vectors", "cwd": ".", "cmd": f"python3 scripts/check_contracts.py --base {q(base)}"},
        {
            # next to the others with a few workers (ORCH-1124): alone and one after another it was 119-173 s of every
            # group on this Mac, most of it waiting; few, because the rule tests run at the same time on all workers
            "name": "brand wording and tokens",
            "cwd": ".",
            "cmd": BRAND_RUN.format(min(BRAND_WORKERS, WORKERS)),
            "background": True,
            "again": BRAND_RUN.format(0).removesuffix(" brand/tests"),
        },
        {
            "name": "contracts",
            "cwd": ".",
            "cmd": "uv run -q --no-project --python '>=3.11' --with jsonschema --with rfc3339-validator"
            " --with cryptography python contracts/validate.py",
        },
    ]
    if any(f.startswith(("workspace/", "workspace-addons/")) for f in files):
        # generated files (ORCH-699): a group is exactly where two fine pull requests leave one out of date
        steps.append(dict(GENERATED))
    steps.append(
        {
            "name": "workspace: ruff",
            "cwd": "workspace",
            "cmd": "uv sync -q && uv run ruff check . && uv run ruff format --check .",
        }
    )
    for name in sorted(addons):
        steps.append(
            {
                "name": f"add-on {name}: ruff",
                "cwd": f"workspace-addons/{name}",
                "cmd": "uv sync -q && uv run ruff check . && uv run ruff format --check .",
            }
        )
    if texts is None:
        steps.append(
            {
                "name": "workspace: tests (not slow)",
                "cwd": "workspace",
                "cmd": f'uv run pytest -q -n {WORKERS} -m "not slow"',
                "again": AGAIN,
            }
        )
    else:
        steps += workspace_steps(files, texts)
    every = SHARED_ADDON_TEST in files
    touched = {m.group(1) for f in files if (m := ADDON.match(f))}
    if any(UI.match(f) for f in files):
        touched.add("dashboard")  # the dashboard suite runs the orch_ui page tests
    for name in sorted(addons):
        if not (every or name in touched):
            continue
        cmd = f"uv run pytest -q -n {_workers(addons[name])}"
        if name == "dashboard":
            cmd = (
                "node --check src/orch_dashboard/web/app.js && node --check src/orch_dashboard/web/blocks.js"
                " && node --test tests/*.test.js ../../workspace/src/orch_ui/tests/*.test.mjs && " + cmd
            )
        steps.append({"name": f"add-on {name}: tests", "cwd": f"workspace-addons/{name}", "cmd": cmd, "again": AGAIN})
    if any(E2E_SMOKE.match(f) for f in files):
        steps.append(dict(E2E_SMOKE_STEP))
    if any(GROUP_PAGE_SMOKE.match(f) for f in files):
        steps.append(dict(PAGE_SMOKE_STEP))
    return steps


def with_users(files: list[str], texts: dict[str, str]) -> list[str]:
    """The changed workspace test files and, over as many steps as it takes, the test files that import one of them."""
    want = {m.group(1).removesuffix(".py") for f in files if (m := TEST_FILE.match(f))}
    more = set(want)
    while more:
        rx = re.compile(rf"^\s*(?:from|import)\s+(?:{'|'.join(map(re.escape, sorted(more)))})\b", re.MULTILINE)
        more = {n.removesuffix(".py") for n, text in texts.items() if rx.search(text)} - want
        want |= more
    return sorted(f"{n}.py" for n in want if f"{n}.py" in texts)


def naming(files: list[str], texts: dict[str, str]) -> set[str]:
    """The workspace test files that name what changed outside workspace/: they read it as a file, so no import says
    so (ORCH-6563). An add-on: every test that reads workspace-addons/. Else the file's name, and a script's module."""
    words: set[str] = set()
    for f in files:
        if f.startswith(("workspace/", "contracts/")):
            continue
        if f.startswith("workspace-addons/"):
            words.add("workspace-addons")
            continue
        p = Path(f)
        words.add(p.name)
        if p.suffix == ".py" and "_" in p.stem:
            words.add(p.stem)
    if not words:
        return set()
    rx = re.compile(rf"(?<![\w-])(?:{'|'.join(map(re.escape, sorted(words)))})(?![\w])")
    return {n for n, text in texts.items() if rx.search(text)}


def workspace_steps(files: list[str], texts: dict[str, str]) -> list[dict]:
    """The workspace tests of the group set (ORCH-1123): every not-slow workspace test took 12-21 min here, no faster
    than GitHub (ORCH-1180), so before the merge only what can be told runs here: the rule tests over the whole tree
    (always, about 15 s), then the test files the group changed, those that use them and those that name a changed
    file outside workspace/ (naming). A group that changes workspace code or a contract never gets this far: GitHub
    checks it (UNPICKABLE, ORCH-6563)."""
    rules = rule_tests(texts)
    steps = [
        {
            "name": "workspace: rule tests over the whole tree",
            "cwd": "workspace",
            "cmd": f"uv run pytest -q -n {WORKERS} " + " ".join(shlex.quote(f"tests/{t}") for t in rules),
            "again": AGAIN,
        }
    ]
    whole = {r.split("::")[0] for r in rules if "::" not in r}
    tests = sorted({*with_users(files, texts), *naming(files, texts)} - whole)
    if tests:
        steps.append(
            {
                "name": f"workspace: {len(tests)} test file(s) this group changed or that read a changed file",
                "cwd": "workspace",
                "cmd": f'uv run pytest -q -n {WORKERS} -m "not slow" '
                + " ".join(shlex.quote(f"tests/{t}") for t in tests),
                "again": AGAIN,
            }
        )
    return steps


# A smoke still running this long after it started ends the check with exit 2 (broken: GitHub checks the group;
# the check's own limit is 15). The e2e smoke takes about 2 min; groups 2579 and 2582 of 22 Nov hit this limit on
# this Mac while the same smoke on the same commit passed here in 108 s later and on GitHub: not a red of the group.
BACKGROUND_SECS = 10 * 60


# A step with "again" (the pytest command without its files) is watched by scripts/pytest_again: when only single tests
# failed, they run once more, one after the other (ORCH-6597). On 28 Dec three different tests of two groups were red
# once each at load 23 to 35 and none of them was the group's fault.
AGAIN = "uv run pytest -q -n 0"
AGAIN_DIR = ROOT / "scripts" / "pytest_again"
AGAIN_SECS = 3 * 60  # a second try still running then proves nothing: red


def _read_again(path: Path) -> dict:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def failed_tests(code: int | str, path: Path) -> list[str]:
    """The tests a red step can run once more; [] when it is red for anything else too."""
    got = _read_again(path) if code == 1 else {}
    return list(got.get("failed") or []) if got.get("only_tests") else []


def passed_now(code: int | None, path: Path, tests: list[str]) -> bool:
    """The second try ended green and every one of the tests ran and passed (one that was skipped did not)."""
    got = _read_again(path) if code == 0 else {}
    return bool(got.get("only_tests")) and not got.get("failed") and set(tests) <= set(got.get("passed") or [])


def _kill(p: subprocess.Popen) -> None:
    """Stop a step's whole process group (its servers, its browser): TERM, a short wait, then KILL in any case,
    since the shell may end at TERM while a child that ignores it lives on."""
    if p.poll() is None:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except (OSError, AttributeError):  # gone already; no process groups on Windows
            p.terminate()
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
    try:
        os.killpg(p.pid, signal.SIGKILL)  # what is left of the group, even when its shell has ended
    except (OSError, AttributeError):
        if p.poll() is None:
            p.kill()


def _tail(log, lines: int = 60) -> str:
    try:
        log.seek(0)
        text = log.read().decode("utf-8", "replace").rstrip()
    except (OSError, ValueError):
        return ""
    return "\n".join(text.splitlines()[-lines:])


def run_group(steps: list[dict], env: dict[str, str], out=lambda line: print(line, flush=True)) -> int:
    """Run the steps in order; stop at the first red. Last line: PASS or FAIL. 0 green, 1 red, 2 a smoke past its limit.
    A step with background=True starts before the others and runs next to them; its output is printed when it ends.
    Every step runs in a process group of its own, so a red anywhere (or the check being stopped) stops everything
    still running, servers and browsers included. A background step running BACKGROUND_SECS is red.
    A step with "again" that is red only in single tests runs those once more (second_try); one that runs next to the
    others does so when the step in front has ended, never beside it."""
    start, n = time.monotonic(), len(steps)
    order = {id(s): i for i, s in enumerate(steps, 1)}
    back: list[list] = []  # [step, process, log, started]
    running: list[subprocess.Popen] = []
    notes = Path(tempfile.mkdtemp(prefix="orch-again-"))  # what scripts/pytest_again wrote, one file per step
    twice: dict[str, list[str]] = {"green": [], "red": []}  # tests that failed first: how their second try ended
    took_s: dict[str, float] = {}  # step name -> seconds; a step next to the others: when it was first seen ended

    def times() -> None:
        """One line, longest first: a slower check says by itself which step it was (the queue logs it)."""
        most = sorted(took_s.items(), key=lambda x: -x[1])[:8]
        if most:
            out("step times: " + ", ".join(f"{name} {secs:.0f} s" for name, secs in most))

    def spawn(s: dict, **kw) -> subprocess.Popen:
        cmd, e = s["cmd"], env
        if s.get("again"):
            note(s).unlink(missing_ok=True)
            path = os.pathsep.join(x for x in (str(AGAIN_DIR), env.get("PYTHONPATH")) if x)
            e = {**env, "ORCH_AGAIN_FILE": str(note(s)), "PYTHONPATH": path}
            # its warnings (hundreds of lines about temp folders) pushed the failed tests out of the kept output
            cmd += " -p orch_again --disable-warnings"
        p = subprocess.Popen(cmd, shell=True, cwd=ROOT / s["cwd"], env=e, stdin=subprocess.DEVNULL,
                             start_new_session=True, **kw)  # fmt: skip
        running.append(p)
        return p

    def note(s: dict) -> Path:
        return notes / f"{order[id(s)]}.json"

    def second_try(s: dict, code: int | str) -> bool:
        """The step is red only in single tests and all of them pass when they run once more, alone."""
        tests = failed_tests(code, note(s)) if s.get("again") else []
        if not tests:
            return False
        full = [t if s["cwd"] == "." else f"{s['cwd']}/{t}" for t in tests]
        out(f"== {s['name']}: {len(tests)} test(s) failed, once more one after the other: {', '.join(full)}")
        cmd = f"{s['again']} -x " + " ".join(shlex.quote(t) for t in tests)
        once = {**s, "cmd": cmd}
        order[id(once)] = order[id(s)]
        began, p = time.monotonic(), spawn(once)
        try:
            got = p.wait(timeout=AGAIN_SECS)
        except subprocess.TimeoutExpired:
            _kill(p)
            got = None
            out(f"(the second try still ran after {AGAIN_SECS} s)")
        took_s[f"{s['name']} (second try)"] = time.monotonic() - began
        ok = passed_now(got, note(once), tests)
        twice["green" if ok else "red"] += full
        if env.get("ORCH_CHECK_AGAIN"):
            try:
                Path(env["ORCH_CHECK_AGAIN"]).write_text(json.dumps(twice), encoding="utf-8")
            except OSError as e:
                out(f"(could not write ORCH_CHECK_AGAIN: {e})")
        out(f"{s['name']}: " + ("passed on the second try" if ok else "red on the second try too"))
        return ok

    def settle() -> int | None:
        """The steps next to the others that ended red in single tests: their second try. An exit code when red."""
        for b in list(back):
            if b[1].poll() and failed_tests(b[1].poll(), note(b[0])):
                code = ended(b)
                if not second_try(b[0], code):
                    return red(b[0], code)
                back.remove(b)
                b[2].close()
        return None

    def red(s: dict, code: int | str) -> int:
        times()
        for b in back:
            _kill(b[1])
        for b in back:  # what each smoke said, also when it was stopped
            if b[0] is not s:
                text = _tail(b[2], 20)
                if text:
                    out(f"-- {b[0]['name']} (stopped or done; last lines):\n{text}")
        if code == "timeout":  # this computer stalled, not the group: exit 2 = broken, GitHub checks the group
            took = time.monotonic() - start
            out(
                f"local check: TIMEOUT at {s['name']} (step {order[id(s)]} of {n}, still running after "
                f"{BACKGROUND_SECS} s, {took:.0f} s in): GitHub checks this group"
            )
            return 2
        if env.get("ORCH_CHECK_FAILED"):
            try:
                Path(env["ORCH_CHECK_FAILED"]).write_text(s["name"] + "\n", encoding="utf-8")
            except OSError as e:  # the marker is extra; the FAIL line must still come
                out(f"(could not write ORCH_CHECK_FAILED: {e})")
        took = time.monotonic() - start
        out(f"local check: FAIL at {s['name']} (step {order[id(s)]} of {n}, exit {code}, {took:.0f} s)")
        return 1

    def ended(b: list) -> str | int | None:
        """A background step's exit code once it ended (its output printed), 'timeout' past its limit, else None."""
        code = b[1].poll()
        if code is None and time.monotonic() - b[3] > BACKGROUND_SECS:
            _kill(b[1])
            code = "timeout"
        if code is None:
            return None
        took_s.setdefault(b[0]["name"], time.monotonic() - b[3])
        out(f"== [{order[id(b[0])]}/{n}] {b[0]['name']} (ran next to the others, {time.monotonic() - start:.0f} s in)")
        out(_tail(b[2], 10_000))
        return code

    def stopped(signum, frame):  # the caller stops the check: nothing of it may keep running
        raise SystemExit(128 + signum)

    try:
        old = signal.signal(signal.SIGTERM, stopped)
    except (ValueError, AttributeError):  # not the main thread: the finally below still stops every step
        old = None
    try:
        for s in steps:
            if s.get("background"):
                out(f"== [{order[id(s)]}/{n}] {s['name']} starts next to the others  $ (cd {s['cwd']} && {s['cmd']})")
                log = tempfile.TemporaryFile()
                back.append([s, spawn(s, stdout=log, stderr=subprocess.STDOUT), log, time.monotonic()])
        for s in steps:
            if s.get("background"):
                continue
            out(f"== [{order[id(s)]}/{n}] {s['name']}  $ (cd {s['cwd']} && {s['cmd']})")
            p, began = spawn(s), time.monotonic()
            while p.poll() is None:  # a smoke that turns red stops this step at once, not when it ends
                try:
                    p.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
                for b in list(back):
                    # red at once: a smoke that ended red, or one still running past its limit. A smoke that ended
                    # green waits for its turn below, however long this step takes (groups 2579, 2582 and 2628 of
                    # 22 Nov: a green e2e smoke was called red, exit 0, when a long step passed its 600 s mark)
                    done = b[1].poll()
                    if done is not None:
                        took_s.setdefault(b[0]["name"], time.monotonic() - b[3])
                    late = done is None and time.monotonic() - b[3] > BACKGROUND_SECS
                    if done and failed_tests(done, note(b[0])):
                        continue  # single tests: tried once more when this step has ended (settle)
                    if done is not None and done != 0 or late:
                        _kill(p)
                        return red(b[0], ended(b))
            took_s[s["name"]] = time.monotonic() - began
            if p.returncode != 0 and not second_try(s, p.returncode):
                return red(s, p.returncode)
            if (code := settle()) is not None:
                return code
        while back:  # all of them, not the first in line: a red one is told at once and under its own name
            for b in list(back):
                code = ended(b)
                if code is None:
                    continue
                if code != 0 and not second_try(b[0], code):
                    return red(b[0], code)
                back.remove(b)
                b[2].close()
            if back:
                time.sleep(1)
        times()
        more = f"; passed on the second try: {', '.join(twice['green'])}" if twice["green"] else ""
        out(f"local check: PASS ({n} steps, {time.monotonic() - start:.0f} s){more}")
        return 0
    finally:
        for p in running:  # an error, a stop or a red: no step of this check outlives it
            _kill(p)
        for b in back:
            try:
                b[2].close()
            except OSError:
                pass
        shutil.rmtree(notes, ignore_errors=True)
        if old is not None:
            signal.signal(signal.SIGTERM, old)


def step_env(base: dict[str, str]) -> dict[str, str]:
    """The environment of every step: uv runs the tests with its own Python (in the runner user's home), never the
    job's setup-python one in /opt/hostedtoolcache. That folder is writable by a group the runner user is not in, so
    `orch secret exec` refuses its interpreter (secretrun._check_chain) and test_cli_secret.py goes red whenever a
    pull request picks it (#1566). The full workspace job never installs that Python, so it never saw this."""
    return {**base, "UV_PYTHON_PREFERENCE": "only-managed"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="origin/develop")
    ap.add_argument("--plan", action="store_true", help="print the steps as JSON, run nothing")
    ap.add_argument("--rules", action="store_true", help="only the whole-tree rule checks (the merge queue's precheck)")
    ap.add_argument("--group", action="store_true", help="the before-merge set of a merge queue group")
    # the merge queue's local check hands a member's owner-approved label over in ORCH_CHECK_LABELS (ORCH-1363)
    ap.add_argument(
        "--labels",
        default=os.environ.get("ORCH_CHECK_LABELS", ""),
        help="--group: the pull request labels, comma separated (default: ORCH_CHECK_LABELS)",
    )
    ap.add_argument(
        "--all-tests", action="store_true", help="--group: every not-slow workspace test, not the picked ones"
    )
    ap.add_argument("--steps", type=json.loads, help="run these steps (the JSON of --plan) instead of working them out")
    ap.add_argument("--parts", action="store_true", help="print the names of the jobs the steps run in, run nothing")
    ap.add_argument("--part", choices=("all", *PARTS), default="all", help="only the steps of this job")
    a = ap.parse_args(argv)
    if a.group and not a.plan and (code := hand_to_github(a.base, a.all_tests)) is not None:
        return code  # before the test slot: such a group waited up to 6.7 minutes for one to run nothing
    slot = None if a.plan or a.parts else host_slot(first=bool(a.group and os.environ.get("ORCH_CHECK_BASE")))
    try:
        with contextlib.nullcontext() if a.plan or a.parts else own_temp():
            return _main(a)
    finally:
        if slot is not None:
            slot.release()


def host_slot(first: bool = False):
    """One host test slot for the whole set (orch.hostslots, ORCH-4007): its pytest runs use it (they run below
    this process) and WORKERS is the host's worker budget. The merge queue's own check waits first in line.
    Never on GitHub's machines; a failure here only prints a line."""
    global WORKERS
    if os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted":
        return None
    try:
        try:
            from orch import hostslots
        except ImportError:
            sys.path.insert(0, str(ROOT / "workspace" / "src"))
            from orch import hostslots
        d = hostslots.folder()
        WORKERS = hostslots.limits(d)["workers"]
        say = lambda line: print(line, flush=True)  # noqa: E731
        return hostslots.acquire("tests", "ci_light " + ROOT.name, say=say, d=d, first=first, workers=WORKERS)
    except Exception as e:  # noqa: BLE001 - the check runs anyway
        print(f"local check: host test slot not used ({e.__class__.__name__}: {e})", flush=True)
        return None


def hand_to_github(base: str, all_tests: bool = False) -> int | None:
    """GITHUB_ONLY_EXIT when this group can only be checked on GitHub (the queue is told why), else None."""
    files = changed(base)
    only = github_only(files)
    if not all_tests:
        only = [f for f in files if f in only or UNPICKABLE.match(f)]
    tell_queue(only, all_tests)
    if only:  # first: nothing else is read or run for a group GitHub checks
        print(f"local check: GitHub only: the group changes {', '.join(only[:3])}", flush=True)
        return GITHUB_ONLY_EXIT
    win = windows_parts(base)
    if win:
        tell_queue(windows_files(win), all_tests)
        print(f"local check: GitHub only: the group runs the Windows parts ({win[0]})", flush=True)
        return GITHUB_ONLY_EXIT
    return None


TEMP = "/tmp"  # where it is there; Windows: the system's own


def drop_folder(d: Path) -> bool:
    """Remove a folder this check made; True when it is gone. On a Mac a test can leave a locked or guarded file."""
    shutil.rmtree(d, ignore_errors=True)
    if d.exists() and sys.platform == "darwin":
        # two walks: at the end of one, macOS find runs the last chmod before the last chflags. Never through a link
        for what in (
            ["-exec", "chflags", "-h", "nouchg,nouappnd", "{}", "+"],
            ["(", "-type", "f", "-o", "-type", "d", ")", "-exec", "chmod", "-N", "{}", "+"],
            ["-type", "d", "-exec", "chmod", "u+rwx", "{}", "+"],
        ):
            subprocess.run(["/usr/bin/find", "-P", str(d), *what], check=False, stderr=subprocess.DEVNULL)
        shutil.rmtree(d, ignore_errors=True)
    return not d.exists()


@contextlib.contextmanager
def own_temp():
    """A temp folder of this check alone, gone at its end (ORCH-6619): all test runs of a computer shared one pytest
    folder in the system's temp folder. In /tmp: short (a socket's path may have 104 letters on a Mac) and no dot folder
    above it (services never share from one, so their tests are red there). Inside the one the queue's check made
    (localcheck.py), which removes it also when this is killed. GitHub's machines give every job its own."""
    if os.environ.get("GITHUB_ACTIONS"):
        yield
        return
    names = ("TMPDIR", "TMP", "TEMP")
    before = {k: os.environ.get(k) for k in names}
    given = Path(tempfile.gettempdir())
    if given.name.startswith("orch-check-"):
        d = Path(tempfile.mkdtemp(prefix="", dir=given))
    else:
        d = Path(tempfile.mkdtemp(prefix="orch-check-", dir=TEMP if os.access(TEMP, os.W_OK) else None))
    try:
        os.environ.update(dict.fromkeys(names, str(d)))
        tempfile.tempdir = None  # asked again: from the names above
        yield
    finally:
        for k, v in before.items():
            os.environ.pop(k, None) if v is None else os.environ.update({k: v})
        tempfile.tempdir = None
        if not drop_folder(d):
            print(f"local check: could not remove {d}", flush=True)


def _main(a) -> int:
    if a.group:
        files = changed(a.base)
        addons = ci_addons((ROOT / ".github/workflows/addons.yml").read_text(encoding="utf-8"))
        steps = group_plan(files, addons, a.base, a.labels, None if a.all_tests else test_texts())
        if a.plan:
            print(json.dumps(steps, indent=1))
            return 0
        return run_group(steps, step_env(dict(os.environ)))
    addons = addons_known()
    if a.steps is not None:
        steps = a.steps
    elif a.rules:
        steps = rules_plan(test_texts())
    else:
        files = changed(a.base)
        steps = plan(files, test_texts(), addons, addon_test_texts(addons), docs_only(files, a.base))
    if a.parts:
        print(json.dumps(parts(steps)))
        return 0
    steps = part_of(steps, a.part)
    if a.plan:
        print(json.dumps(steps, indent=1))
        return 0
    for s in steps:
        print(f"::group::{s['name']}", flush=True)
        print(f"$ (cd {s['cwd']} && {s['cmd']})", flush=True)
        env = step_env(dict(os.environ))
        got = subprocess.run(s["cmd"], check=False, shell=True, cwd=ROOT / s["cwd"], env=env)
        print("::endgroup::", flush=True)
        if got.returncode != 0:
            print(f"::error title=Light check red::{s['name']}", flush=True)
            return got.returncode
    print(f"{len(steps)} light step(s) green; the full suite runs once in the merge queue group.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
