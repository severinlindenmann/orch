"""The light check set of a pull request and the proven develop push (ORCH-545, scripts/ci_light.py, ci_proven.py)."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


light = _load("ci_light")
proven = _load("ci_proven")

TEXTS = {
    "test_store.py": "from orch import store\n",
    "test_tickets.py": "import orch.tickets\nfrom orch import store, tickets\n",
    "test_cli.py": "from orch.cli import main\n",
    "test_storey.py": "from orch import storeyard\n",
    "test_rest.py": "x" * 10_000,  # the rest of the suite: a few picked files stay under one part
}
ADDONS = {"dashboard", "sync", "pull-requests"}


def names(steps):
    return [s["name"] for s in steps]


def test_words_and_style_always_run():
    steps = light.plan(["docs/x.md"], TEXTS, ADDONS)
    assert names(steps) == ["brand: words, tokens, CI time limits", "style rules"]


def test_a_workspace_or_addon_change_checks_the_generated_files():
    for f in ("workspace/src/orch/store.py", "workspace-addons/sync/src/orch_sync/orch-addon.toml"):
        steps = light.plan([f], TEXTS, ADDONS)
        assert "generated files are current (shipped_addons.json)" in names(steps)
    assert "generated files are current (shipped_addons.json)" not in names(light.plan(["docs/x.md"], TEXTS, ADDONS))


def test_a_changed_module_runs_the_tests_that_import_it_and_no_others():
    steps = light.plan(["workspace/src/orch/store.py"], TEXTS, ADDONS)
    cmd = steps[-1]["cmd"]
    assert "tests/test_store.py" in cmd and "tests/test_tickets.py" in cmd
    assert "test_storey.py" not in cmd and "test_cli.py" not in cmd  # a longer name is another module
    assert "--part" not in cmd


def test_a_multiline_import_counts():
    texts = {"test_m.py": "from orch import (\n    other,\n    store,\n)\n", "test_rest.py": "x" * 10_000}
    assert light.pick_tests(["workspace/src/orch/store.py"], texts) == (["test_m.py"], False)


def test_a_module_in_a_sub_package_runs_the_sample():
    assert light.pick_tests(["workspace/src/orch/sub/helper.py"], TEXTS) == ([], True)


def test_a_changed_test_file_runs_itself():
    tests, broad = light.pick_tests(["workspace/tests/test_cli.py"], TEXTS)
    assert tests == ["test_cli.py"] and not broad


def test_shared_test_code_runs_the_sample():
    for f in ("workspace/tests/conftest.py", "workspace/pyproject.toml", "workspace/uv.lock"):
        steps = light.plan([f], TEXTS, ADDONS)
        assert f"--part 1/{light.BROAD_PARTS}" in steps[-1]["cmd"], f


def test_a_module_no_test_imports_runs_the_sample():
    tests, broad = light.pick_tests(["workspace/src/orch/nobodyreads.py"], TEXTS)
    assert broad and tests == []


def test_test_files_bigger_than_one_part_run_the_sample():
    texts = {"test_big.py": "from orch import big\n" + "x" * 1000, "test_rest.py": "y" * 1000}
    assert light.pick_tests(["workspace/src/orch/big.py"], texts) == ([], True)
    texts["test_rest.py"] = "y" * 10_000
    assert light.pick_tests(["workspace/src/orch/big.py"], texts) == (["test_big.py"], False)


def test_a_broad_change_still_runs_its_own_changed_test_files():
    """ORCH-4834: the sample is always the same quarter, so a pull request's own red tests were first run in its queue
    group (5389, 5514, 5518, 5557)."""
    own = ["workspace/tests/test_cli.py", "workspace/tests/test_storey.py", "workspace/tests/test_deleted.py"]
    for why in ("workspace/tests/conftest.py", "workspace/src/orch/nobodyreads.py", "workspace/src/orch/sub/helper.py"):
        steps = light.plan([why, *own], TEXTS, ADDONS)
        mine, sample = steps[-2:]
        assert mine["name"].startswith("workspace: the 2 test file(s) this pull request changed"), why
        assert mine["cmd"].endswith(" tests/test_cli.py tests/test_storey.py") and "--part" not in mine["cmd"]
        assert f"--part 1/{light.BROAD_PARTS}" in sample["cmd"]
    # a module read by more tests than one part: broad as well
    texts = {"test_big.py": "from orch import big\n" + "x" * 5000, "test_mine.py": "", "test_rest.py": "y" * 5000}
    steps = light.plan(["workspace/src/orch/big.py", "workspace/tests/test_mine.py"], texts, ADDONS)
    assert steps[-2]["cmd"].endswith(" tests/test_mine.py") and "--part" in steps[-1]["cmd"]


def test_a_broad_change_runs_no_changed_test_file_twice_and_no_sweep_over_the_suite():
    broad = "workspace/tests/conftest.py"
    texts = {**TEXTS, "test_no_scan.py": ""}  # a rule test: it ran in the rule step
    steps = light.plan([broad, "workspace/tests/test_no_scan.py"], texts, ADDONS)
    assert not any("this pull request changed" in n for n in names(steps))
    # changed test files bigger than one part (a sweep) would cost as long as the sample again: the sample alone
    steps = light.plan([broad, "workspace/tests/test_rest.py"], TEXTS, ADDONS)
    assert not any("this pull request changed" in n for n in names(steps)) and "--part" in steps[-1]["cmd"]


def test_the_sample_of_a_broad_change_leaves_out_only_the_files_that_ran_whole_before_it():
    """ORCH-4872: a quarter of the rule tests and of the changed test files ran a second time in the sample. A file of
    which only one test ran by name stays in the sample whole: --deselect matches by prefix and could drop another."""
    texts = {**TEXTS, "test_no_scan.py": "", "test_walks.py": "def test_tree():\n    list(ROOT.rglob('*'))\n"}
    files = ["workspace/tests/conftest.py", "workspace/tests/test_cli.py"]
    group = light.group_plan(files, {}, "origin/develop", texts=texts)
    for steps in (light.plan(files, texts, ADDONS), group):
        at = next(i for i, s in enumerate(steps) if "--part" in s["cmd"])
        ran = {w for s in steps[:at] for w in s["cmd"].split() if w.startswith("tests/")}
        out = {w.removeprefix("--ignore=") for w in steps[at]["cmd"].split() if w.startswith("--ignore=")}
        assert "tests/test_no_scan.py" in out and "tests/test_cli.py" in out
        assert out <= ran, "left out of the sample, but not run before it"
        assert "tests/test_walks.py::test_tree" in ran and "tests/test_walks.py" not in out
        assert "--deselect" not in steps[at]["cmd"]


def test_the_brand_tests_run_on_every_processor():
    """ORCH-4872: one after another they took 2.2 to 2.8 of the light job's minutes, most of it waiting."""
    brand = light.plan(["docs/x.md"], TEXTS, ADDONS)[0]
    assert "--with pytest-xdist" in brand["cmd"] and brand["cmd"].endswith(" -n auto -p no:cacheprovider brand/tests")


def test_a_changed_addon_runs_its_own_suite_only():
    steps = light.plan(["workspace-addons/sync/src/orch_sync/x.py"], TEXTS, ADDONS)
    assert names(steps)[-1] == "add-on sync"
    assert steps[-1]["cwd"] == "workspace-addons/sync"
    assert not any("workspace:" in n for n in names(steps))


def test_an_addon_docs_change_runs_the_docs_test_not_its_suite():
    files = [
        "workspace-addons/sync/src/orch_sync/docs.json",
        "workspace-addons/sync/src/orch_sync/orch-addon.toml",
        "workspace-addons/focus/src/orch_focus/docs.json",
    ]
    steps = light.plan(files, TEXTS, ADDONS | {"focus"}, docs=frozenset(files))
    assert "add-on sync" not in names(steps) and "add-on focus" not in names(steps)
    assert "Focus and Usage pages load in a browser" not in names(steps)
    docs = next(s for s in steps if s["name"] == "add-on documentation files (orch's docs test)")
    assert docs["cwd"] == "workspace" and docs["cmd"].endswith("tests/test_docs.py")
    assert "generated files are current (shipped_addons.json)" in names(steps)
    # the same files without the docs marking, or next to a code change, still run the suite
    assert "add-on sync" in names(light.plan(files, TEXTS, ADDONS))
    mixed = light.plan([*files, "workspace-addons/sync/src/orch_sync/x.py"], TEXTS, ADDONS, docs=frozenset(files))
    assert "add-on sync" in names(mixed)


def test_only_a_toml_change_of_its_docs_line_counts_as_docs():
    assert light.toml_docs_only("--- a/x\n+++ b/x\n@@ -7,0 +8 @@\n+docs = \"docs.json\"   # its pages\n")
    assert not light.toml_docs_only("@@ -7,0 +8,2 @@\n+docs = \"docs.json\"\n+background = true\n")
    assert not light.toml_docs_only("@@ -1 +1 @@\n-version = \"0.1.0\"\n+version = \"0.2.0\"\n")
    assert not light.toml_docs_only("")
    assert light.DOCS_FILE.match("workspace-addons/sync/src/orch_sync/docs.json")
    assert not light.DOCS_FILE.match("workspace-addons/sync/tests/docs.json")


def test_an_addon_docs_and_skill_change_runs_only_its_tests_that_read_skills():
    docs = "workspace-addons/sync/src/orch_sync/docs.json"
    steps = light.plan([docs, SKILL], TEXTS, ADDONS, ADDON_TEXTS, docs=frozenset({docs}))
    assert any(n.startswith("add-on sync: 1 test file(s) that read the skills") for n in names(steps))
    assert "add-on documentation files (orch's docs test)" in names(steps)


SKILL = "workspace-addons/sync/src/orch_sync/skills/orch-sync/SKILL.md"
ADDON_TEXTS = {
    "sync": {"test_package.py": "x = 'skills/orch-sync/SKILL.md'\n", "test_cli.py": "from orch_sync import cli\n"},
    "dashboard": {"test_views.py": "pass\n"},
}


def test_an_addon_skill_text_change_runs_only_its_tests_that_read_skills():
    steps = light.plan([SKILL], TEXTS, ADDONS, ADDON_TEXTS)
    step = steps[-1]
    assert step["cwd"] == "workspace-addons/sync"
    assert step["name"].startswith("add-on sync: 1 test file(s) that read the skills")
    assert "tests/test_package.py" in step["cmd"] and "test_cli.py" not in step["cmd"]


def test_an_addon_skill_change_with_no_test_reading_skills_runs_no_addon_step():
    f = "workspace-addons/dashboard/src/orch_dashboard/skills/orch-dashboard/SKILL.md"
    assert not any(n.startswith("add-on") for n in names(light.plan([f], TEXTS, ADDONS, ADDON_TEXTS)))


def test_an_addon_skill_and_code_change_runs_the_whole_suite():
    steps = light.plan([SKILL, "workspace-addons/sync/src/orch_sync/x.py"], TEXTS, ADDONS, ADDON_TEXTS)
    assert names(steps)[-1] == "add-on sync"


def test_a_page_library_change_with_a_dashboard_skill_change_runs_the_whole_dashboard_suite():
    f = "workspace-addons/dashboard/src/orch_dashboard/skills/orch-dashboard/SKILL.md"
    steps = light.plan([f, "workspace/src/orch_ui/static/x.js"], TEXTS, ADDONS, ADDON_TEXTS)
    assert "add-on dashboard" in names(steps)


def test_a_focus_or_usage_skill_change_starts_no_browser():
    for name in ("focus", "usage"):
        f = f"workspace-addons/{name}/src/orch_{name}/skills/orch-{name}/SKILL.md"
        assert not any("browser" in n or "Chromium" in n for n in names(light.plan([f], TEXTS, ADDONS, ADDON_TEXTS)))
    # A Focus or Usage page change runs its browser smoke in the queue group (addons.yml page-smoke, ORCH-1118 q6).


def test_without_addon_texts_a_skill_change_runs_the_whole_suite():
    assert names(light.plan([SKILL], TEXTS, ADDONS))[-1] == "add-on sync"


def test_addon_test_texts_reads_every_known_addon():
    texts = light.addon_test_texts({"sync"})
    assert texts["sync"] and all(k.startswith("test_") or "/test_" in k for k in texts["sync"])


def test_rule_tests_over_the_whole_tree_run_on_workspace_and_addon_changes():
    for f in ("workspace/src/orch/store.py", "workspace-addons/sync/src/orch_sync/x.py", "workspace/README.md"):
        steps = light.plan([f], TEXTS, ADDONS)
        rules = next(s for s in steps if s["name"] == "rule tests over the whole tree")
        assert rules["cwd"] == "workspace"
        for t in light.RULE_TESTS:
            assert f"tests/{t}" in rules["cmd"], (f, t)
    assert "rule tests over the whole tree" not in names(light.plan(["docs/x.md"], TEXTS, ADDONS))


def test_a_rule_test_is_not_run_twice():
    texts = {**TEXTS, "test_cli_seams.py": "from orch import store\n"}
    steps = light.plan(["workspace/src/orch/store.py"], texts, ADDONS)
    assert "test_cli_seams.py" not in steps[-1]["cmd"]
    assert "tests/test_store.py" in steps[-1]["cmd"]


def test_every_rule_test_exists():
    have = {p.name for p in (ROOT / "workspace" / "tests").glob("test_*.py")}
    assert set(light.RULE_TESTS) <= have


def test_every_rule_node_exists():
    for node in light.RULE_NODES:
        f, name = node.split("::")
        assert f"def {name}(" in (ROOT / "workspace" / "tests" / f).read_text(encoding="utf-8"), node


def test_a_new_rule_test_runs_by_its_name_alone():
    """Owner 19 Nov: test_spawn_argv and others were never on the hand list, so their red reached queue groups."""
    texts = {**TEXTS, "test_spawn_argv.py": "", "test_no_new_thing.py": "", "test_words_lint.py": "",
             "test_relay_secret_scan.py": "", "test_secret_scan_doors.py": "", "test_storage.py": ""}  # fmt: skip
    got = light.rule_tests(texts)
    for t in (
        "test_spawn_argv.py",
        "test_no_new_thing.py",
        "test_words_lint.py",
        "test_secret_scan_doors.py",
    ):
        assert t in got
    assert "test_relay_secret_scan.py" not in got and "test_storage.py" not in got
    assert list(light.RULE_TESTS) == got[: len(light.RULE_TESTS)]
    assert light.RULE_NODES[0] in got
    rules = next(s for s in light.plan(["workspace-addons/sync/x.py"], texts, ADDONS) if s["name"].startswith("rule"))
    assert "tests/test_spawn_argv.py" in rules["cmd"] and f"tests/{light.RULE_NODES[0]}" in rules["cmd"]


def test_a_tree_walking_test_inside_any_file_runs_with_the_rule_tests():
    """ORCH-1124: the local check passed group 2402 of 21 Nov; GitHub failed it on a tree scan in a normal file."""
    walks = (
        "import os, subprocess\n"
        "def test_no_old_words_in_the_product():\n    for f in REPO.rglob('*'):\n        pass\n\n"
        "def test_every_module_by_git():\n    subprocess.run(['git', 'ls-files'])\n\n"
        "def test_walked():\n    for _ in os.walk('.'):\n        pass\n\n"
        "def test_one_piece(tmp_path):\n    list(tmp_path.rglob('*'))\n\n"
        "def test_plain():\n    assert 1\n\n"
        "class TestX:\n    def test_in_class(self):\n        list(REPO.rglob('*'))\n\n"
        "async def test_async_walk():\n    list(REPO.rglob('*'))\n"
    )
    broken = "def test_x(:\n    REPO.rglob('*')"  # passes the quick text look, fails to parse
    texts = {**TEXTS, "test_store.py": walks, "test_broken.py": broken, "test_no_scan.py": walks}
    got = light.rule_tests(texts)
    assert "test_store.py::test_no_old_words_in_the_product" in got
    assert "test_store.py::test_every_module_by_git" in got and "test_store.py::test_walked" in got
    assert "test_store.py::test_async_walk" in got
    assert not [n for n in got if n.endswith(("test_one_piece", "test_plain", "test_in_class"))]
    assert "test_no_scan.py" in got and not [n for n in got if n.startswith("test_no_scan.py::")]  # whole file
    assert not [n for n in got if n.startswith("test_broken.py")]
    assert len(got) == len(set(got))


def test_the_real_tree_runs_the_tree_scan_that_missed_group_2402():
    got = light.rule_tests(light.test_texts())
    assert "test_pagesession_remote.py::test_no_same_computer_limit_is_left_in_the_product" in got
    for node in got:
        if "::" in node:
            f, name = node.split("::")
            assert f"def {name}(" in (ROOT / "workspace" / "tests" / f).read_text(encoding="utf-8"), node


def test_the_list_everything_tests_that_walk_through_a_helper_are_rule_tests():
    """ORCH-4834: they read the tree through a helper or the parser, so tree_walk_nodes cannot see them; with the
    dropped changed test files they made 55 queue groups red from 15 to 22 Dec."""
    assert {
        "test_cli_help_text.py::test_every_listed_screen_has_examples_and_a_next_step",
        "test_power_limit.py::test_every_detached_orch_start_is_known_and_orchs_own_go_through_the_budget",
        "test_addon_power_limit.py",
    } <= set(light.rule_tests(light.test_texts()))


def test_the_real_tree_runs_spawn_argv_and_history_lint():
    got = light.rule_tests(light.test_texts())
    assert {
        "test_spawn_argv.py",
        "test_history_lint.py",
        "test_core_names_no_addon.py",
        "test_skills_lint.py",
    } <= set(got)


def test_a_changed_click_through_runs_itself_in_a_browser():
    f = "workspace-addons/dashboard/clickthrough/features/f-links.cjs"
    steps = light.plan([f], TEXTS, ADDONS)
    assert "headless Chromium for the page tests" in names(steps)
    click = next(s for s in steps if s["name"].startswith("dashboard: the 1 click-through"))
    assert click["cmd"].endswith("run.cjs --only f-links")
    assert names(steps).index("headless Chromium for the page tests") < names(steps).index(click["name"])
    gone = "workspace-addons/dashboard/clickthrough/features/zz-deleted.cjs"
    assert not any(n.startswith("dashboard: the") for n in names(light.plan([gone], TEXTS, ADDONS)))


def test_a_focus_or_usage_change_loads_their_pages_in_the_queue_group_only():
    """ORCH-1118 q6 (owner 24 Nov): the page smoke (the whole Focus click-through, about 6 minutes) left the ready pull
    request; it runs in the queue group (addons.yml page-smoke), neither in the light job nor as a job of ci.yml."""
    for f in (
        "workspace-addons/focus/src/x.py",
        "workspace-addons/usage/web/a.js",
        "e2e/focus_insights_smoke.cjs",
    ):
        steps = names(light.plan([f], TEXTS, ADDONS))
        assert not any("pages load" in n for n in steps), f
        assert "headless Chromium for the page tests" not in steps, f  # no click-through changed: no browser
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "\n  page-smoke:\n" not in ci and "focus_insights_smoke.cjs" not in ci
    addons = (ROOT / ".github" / "workflows" / "addons.yml").read_text(encoding="utf-8")
    assert "\n  page-smoke:\n" in addons and "node e2e/focus_insights_smoke.cjs" in addons
    steps = light.plan(["workspace/src/orch/store.py"], TEXTS, ADDONS)
    assert "headless Chromium for the page tests" not in names(steps)


def test_a_ready_pull_request_runs_the_quick_set_and_keeps_the_r34_checks():
    """ORCH-1118 q6 (owner 24 Nov): a light pull request runs the e2e smoke and the CLI smoke when it touches their
    files (R3.4); the heavy jobs run in the queue group only."""
    for job in ("cli-smoke", "e2e-smoke"):
        assert "light != 'true'" not in _job_if(job), job
        assert "github.event_name == 'pull_request'" in _job_if(job), job
    for job in ("publish", "relay", "transcription"):
        assert "needs.changes.outputs.light != 'true'" in _job_if(job), job
    # file, process or path code: Windows in the queue group (and a pull request into main), not on the light one
    ws = _job_if("workspace")
    assert "(needs.changes.outputs.oscode == 'true' && needs.changes.outputs.light != 'true')" in ws
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    windows = re.search(r"^      windows: (.+)$", ci, re.MULTILINE).group(1)
    assert "(needs.changes.outputs.oscode == 'true' && needs.changes.outputs.light != 'true')" in windows
    assert "orch-queue/" not in windows


def test_the_browser_version_is_the_page_jobs_one():
    # the page jobs install Playwright through the shared action, at its default version (ORCH-2963)
    addons = (ROOT / ".github" / "workflows" / "addons.yml").read_text(encoding="utf-8")
    # services, browse and browse-wall too, so a slow Ubuntu mirror no longer loses them a run (ORCH-2974)
    assert addons.count("uses: ./.github/actions/playwright-chromium") == 4
    wall = (ROOT / ".github" / "workflows" / "browse-wall.yml").read_text(encoding="utf-8")  # its own file: ORCH-4971
    assert wall.count("uses: ./.github/actions/playwright-chromium") == 1 and "install --with-deps" not in wall
    assert "playwright@" not in addons  # no job pins its own version beside the action's
    assert "install --with-deps" not in addons  # every browser job keeps its Ubuntu packages through the action
    # the relay's browser-page click-through as well (ORCH-2992), on the walkthrough's Playwright
    relay = (ROOT / ".github" / "workflows" / "relay.yml").read_text(encoding="utf-8")
    assert relay.count("uses: ./.github/actions/playwright-chromium") == 1
    assert "install --with-deps" not in relay and "ms-playwright" not in relay
    assert relay.index("uses: actions/setup-node@v4") < relay.index("uses: ./.github/actions/playwright-chromium")
    action = (ROOT / ".github" / "actions" / "playwright-chromium" / "action.yml").read_text(encoding="utf-8")
    assert f'default: "{light.PLAYWRIGHT}"' in action
    # a machine that reads no Ubuntu package list gets two more tries with a fresh apt-get update (ORCH-3900)
    assert "for try in 1 2 3; do" in action and "sudo apt-get update" in action
    # the dashboard pictures install through the action on Linux too, not with their own --with-deps line (ORCH-3900)
    shots = (ROOT / ".github" / "workflows" / "dash-shots.yml").read_text(encoding="utf-8")
    assert shots.count("uses: ./.github/actions/playwright-chromium") == 1
    assert "install --with-deps" not in shots
    # GitHub's x64 Linux and the ARM64 orch edge server never share one kept browser
    assert "runner.os == 'Linux' && runner.arch != 'X64' && format('-{0}', runner.arch)" in action
    # the services click-through and the browse add-on run their own Playwright on the browser the action installed
    walkthrough = json.loads((ROOT / "e2e" / "walkthrough" / "package.json").read_text(encoding="utf-8"))
    assert walkthrough["dependencies"]["playwright"] == light.PLAYWRIGHT
    browse = (ROOT / "workspace-addons" / "browse" / "pyproject.toml").read_text(encoding="utf-8")
    assert f'"playwright=={light.PLAYWRIGHT}"' in browse


def test_rules_mode_runs_only_the_whole_tree_checks_whatever_changed():
    steps = light.rules_plan(TEXTS)
    assert names(steps) == [
        "brand: words, tokens, CI time limits",
        "style rules",
        "generated files are current (shipped_addons.json)",
        "workspace: ruff",
        "rule tests over the whole tree",
    ]
    assert steps[-1]["cmd"].startswith("ORCH_TEST_GUARD=warn uv run pytest")
    light_rules = next(s for s in light.plan(["workspace/x.md"], TEXTS, ADDONS) if s["name"].startswith("rule"))
    assert "ORCH_TEST_GUARD" not in light_rules["cmd"]  # CI keeps the hard guard


def test_the_page_library_runs_the_dashboard_suite():
    steps = light.plan(["workspace/src/orch_ui/static/widgets.js"], TEXTS, ADDONS)
    assert "add-on dashboard" in names(steps)
    dash = next(s for s in steps if s["name"] == "add-on dashboard")
    assert "orch_ui/tests" in dash["cmd"]


def test_test_file_names_are_quoted_for_the_shell():
    texts = {"test_a b.py": "from orch import store\n", "test_rest.py": "x" * 10_000}
    steps = light.plan(["workspace/src/orch/store.py"], texts, ADDONS)
    assert "'tests/test_a b.py'" in steps[-1]["cmd"]


def test_every_addon_light_runs_exists_as_a_folder():
    assert {"dashboard", "sync", "pull-requests"} <= light.addons_known()


# -- proven develop push ---------------------------------------------------------------------------------------
GREEN = {
    "name": "ci",
    "event": "pull_request",
    "head_branch": "orch-queue/develop-1-abc",
    "head_repository": {"full_name": "o/r"},
    "status": "completed",
    "conclusion": "success",
    "jobs": [],  # filled below, once the job names are built
}


def test_same_files_as_a_green_queue_group_is_proven():
    ok, _ = proven.decide(["p1", "p2"], "T", "T", [GREEN], "o/r")
    assert ok


def test_not_proven_without_a_merge_commit_same_files_or_a_green_group_run():
    assert not proven.decide(["p1"], "T", "", [GREEN], "o/r")[0]
    assert not proven.decide(["p1", "p2"], "T", "U", [GREEN], "o/r")[0]
    assert not proven.decide(["p1", "p2"], "T", "T", [dict(GREEN, conclusion="failure")], "o/r")[0]
    assert not proven.decide(["p1", "p2"], "T", "T", [dict(GREEN, head_branch="feat/x")], "o/r")[0]  # its own light run
    assert not proven.decide(["p1", "p2"], "T", "T", [dict(GREEN, name="rules")], "o/r")[0]
    assert not proven.decide(["p1", "p2"], "T", "T", [dict(GREEN, event="workflow_dispatch")], "o/r")[0]
    assert not proven.decide(["p1", "p2"], "T", "T", [], "o/r")[0]


@pytest.mark.parametrize("head", [{"full_name": "stranger/r"}, {}, None])
def test_a_fork_s_branch_with_a_queue_name_proves_nothing(monkeypatch, capsys, head):
    """ORCH-5170: a pull request branch of a fork may be called orch-queue/... too."""
    fork = dict(GREEN, head_repository=head)
    assert not proven.decide(["p1", "p2"], "T", "T", [fork], "o/r")[0]
    monkeypatch.setattr(proven, "git", lambda *a: "c p1 p2" if a[0] == "rev-list" else "T")
    monkeypatch.setattr(proven, "jobs_of", lambda repo, run: GREEN["jobs"])
    for run, says in ((fork, "false"), (GREEN, "true")):
        monkeypatch.setattr(proven, "runs_of", lambda repo, sha, run=run: [dict(run)])
        assert proven.main(["--sha", "c", "--repo", "o/r"]) == 0
        assert capsys.readouterr().out.strip() == says


def test_a_queue_group_the_local_check_checked_proves_nothing():
    """ORCH-1124: ci.yml skips every job of such a group, the run still ends 'success'; the push runs the suite."""
    skipped = [dict(j, conclusion="skipped") for j in GREEN["jobs"]]
    assert not proven.decide(["p1", "p2"], "T", "T", [dict(GREEN, jobs=skipped)], "o/r")[0]
    assert not proven.decide(["p1", "p2"], "T", "T", [dict(GREEN, jobs=[])], "o/r")[0]  # GitHub did not say


def test_ci_and_rules_skip_only_a_local_check_queue_group():
    rules = (ROOT / ".github" / "workflows" / "rules.yml").read_text(encoding="utf-8")
    skip = (
        "startsWith(github.head_ref, 'orch-queue/') && github.event.pull_request.head.repo.full_name == "
        "github.repository && vars.GROUP_CHECK == 'local' && contains(github.event.pull_request.body, 'orch-group-check: local')"
    )
    assert CI.count(skip) == 2 and rules.count(skip) == 1


# -- ci.yml wiring ---------------------------------------------------------------------------------------------
def _job_if(job: str) -> str:
    m = re.search(rf"^  {re.escape(job)}:\n(?:    .*\n|\s*\n)*?    if: (.*)$", CI, re.MULTILINE)
    assert m, job
    return m.group(1)


def test_the_full_suite_leaves_light_pull_requests_and_runs_on_every_queue_group():
    for job in ("addons", "clock", "brand"):  # clock: back from quarantine (ORCH-2427)
        cond = _job_if(job)
        assert "outputs.light != 'true'" in cond, job
        assert "outputs.queue == 'true'" in cond, job
    for job in ("cli-smoke", "e2e-smoke", "contracts"):
        assert "outputs.queue == 'true'" in _job_if(job), job
    ws = _job_if("workspace")
    assert "outputs.light != 'true'" in ws and "outputs.queue == 'true'" in ws


def test_a_proven_develop_push_runs_no_suite():
    for job in ("clock", "brand", "contracts", "publish", "relay"):  # mobile: see the phone build test below
        assert "outputs.proven != 'true'" in _job_if(job), job
    # a proven push still calls these two: addons for page-smoke only (ORCH-1457), workspace for the Windows parts
    # only, which queue groups skip; their other suites stay off (brand/tests/test_ci_queue_skip.py, ORCH-1107)
    assert _job_if("addons").startswith("needs.changes.outputs.proven == 'true' ||") or _job_if("addons").startswith(
        "${{ !cancelled() && needs.changes.result == 'success' && (needs.changes.outputs.proven == 'true' ||"
    )
    # workspace: not when the Windows parts run on our own Windows VM (ORCH-1127, test_winvm_windows.py); wrapped so a
    # failed Mac route still runs it (ORCH-1125)
    cond = _job_if("workspace")
    wrap = "${{ !cancelled() && needs.changes.result == 'success' && ("
    cond = cond.removeprefix(wrap)
    assert cond.startswith(
        "(needs.changes.outputs.proven != 'true' || vars.WINDOWS_RUNNER != 'winvm') && (needs.changes.outputs.proven == 'true' ||"
    )


def test_the_phone_build_is_not_in_queue_groups_and_runs_on_develop_even_when_proven():
    """ORCH-1118, owner yes on 20 Nov: 21 min in 47 percent of groups. A green group no longer proves the phone
    app, so a develop push that changes it runs the full suite; nightly and release pull requests keep it."""
    cond = _job_if("mobile")
    assert "needs.changes.outputs.queue != 'true'" in cond and "proven" not in cond
    assert "github.event_name == 'schedule'" in cond and "needs.changes.outputs.mobile == 'true'" in cond


def test_queue_groups_take_no_dashboard_pictures():
    assert "needs.changes.outputs.queue != 'true'" in _job_if("dash-shots")


def test_the_light_job_runs_only_on_light_pull_requests_and_the_final_check_waits_for_it():
    assert _job_if("light") == "needs.changes.outputs.light == 'true'"
    assert re.search(r"needs: \[changes, light,", CI)
    assert "scripts/ci_light.py" in CI and "scripts/ci_proven.py" in CI


BROAD_AND_DASHBOARD = ["workspace/uv.lock", "workspace-addons/dashboard/src/orch_dashboard/server.py"]


def test_only_a_broad_change_that_touches_the_dashboard_takes_several_light_jobs():
    """ORCH-4872: about 12 minutes in one job; any other pull request keeps its one machine."""
    page_library = ["workspace/uv.lock", "workspace/src/orch_ui/static/x.js"]
    for split in (BROAD_AND_DASHBOARD, page_library):
        assert light.parts(light.plan(split, TEXTS, ADDONS)) == ["core", "dashboard"], split
    more = [*BROAD_AND_DASHBOARD, "workspace-addons/sync/src/orch_sync/x.py"]
    assert light.parts(light.plan(more, TEXTS, ADDONS)) == ["core", "dashboard", "add-ons"]
    for one in (
        BROAD_AND_DASHBOARD[:1],
        BROAD_AND_DASHBOARD[1:],
        ["docs/x.md"],
        ["workspace/src/orch/tickets.py", BROAD_AND_DASHBOARD[1]],
        ["workspace/uv.lock", "workspace-addons/sync/src/orch_sync/x.py"],
    ):
        assert light.parts(light.plan(one, TEXTS, ADDONS)) == ["all"], one


def test_the_light_jobs_together_run_every_step_once():
    click = sorted((ROOT / "workspace-addons/dashboard/clickthrough/features").glob("*.cjs"))[0]
    files = [*BROAD_AND_DASHBOARD, "workspace-addons/sync/src/orch_sync/x.py", click.relative_to(ROOT).as_posix()]
    steps = light.plan([*files, "workspace/tests/test_store.py"], TEXTS, ADDONS)
    core, dashboard, addons = (light.part_of(steps, p) for p in light.PARTS)
    assert sorted(names(core) + names(dashboard) + names(addons)) == sorted(names(steps))
    assert light.part_of(steps, "all") == steps
    assert names(addons) == ["add-on sync"]
    assert "add-on dashboard" in names(dashboard) and "rule tests over the whole tree" in names(dashboard)
    assert len(dashboard) == 4  # and the browser and the click-through
    assert "style rules" in names(core) and any(n.startswith(light.SAMPLE) for n in names(core))


def test_ci_runs_the_parts_the_script_names(monkeypatch, capsys):
    monkeypatch.setattr(light, "changed", lambda base: BROAD_AND_DASHBOARD)
    monkeypatch.setattr(light, "docs_only", lambda files, base: frozenset())
    assert light.main(["--parts"]) == 0
    assert json.loads(capsys.readouterr().out) == ["core", "dashboard"]
    for part in ("core", "dashboard"):  # the names in the matrix are names --part takes
        assert light.main(["--part", part, "--plan"]) == 0
        assert json.loads(capsys.readouterr().out)
    job = CI[CI.index("\n  light:\n") : CI.index("\n  contracts:\n")]
    assert "part: ${{ fromJSON(needs.changes.outputs.light_parts) }}" in job and "fail-fast: false" in job
    assert '--part "${{ matrix.part }}"' in job
    assert "steps.parts.outputs.parts || '[\"all\"]'" in CI  # never an empty matrix


def test_steps_use_uv_s_own_python_not_the_shared_tool_folder_one():
    """#1566: the setup-python interpreter lives in a group-writable folder; orch secret exec refuses it."""
    env = light.step_env({"PATH": "/opt/hostedtoolcache/Python/3.12/x64/bin:/usr/bin"})
    assert env["UV_PYTHON_PREFERENCE"] == "only-managed" and env["PATH"].startswith("/opt/hostedtoolcache")


def test_steps_handed_over_run_in_order_and_stop_at_the_first_red(tmp_path, monkeypatch, capfd):
    """scripts/spare_mac.cjs light: the plan is worked out where the git history is, its steps run on the spare Mac."""
    monkeypatch.setattr(light, "host_slot", lambda first=False: None)
    monkeypatch.setattr(light, "changed", lambda base: pytest.fail("the copy has no git history"))
    steps = [{"name": n, "cwd": ".", "cmd": c} for n, c in (("one", "echo 1st"), ("two", "exit 3"), ("three", "echo 3rd"))]
    assert light.main(["--steps", json.dumps(steps[:1])]) == 0
    assert light.main(["--steps", json.dumps(steps)]) == 3
    out = capfd.readouterr().out
    assert "Light check red::two" in out and "\n3rd" not in out


def test_the_relay_job_runs_the_admin_page_dom_checks():
    # ORCH-5337: relay/tests/portal-polish.cjs ran in no workflow, so it stopped at a stale expectation for weeks
    relay = (ROOT / ".github" / "workflows" / "relay.yml").read_text(encoding="utf-8")
    assert 'NODE_PATH="$RUNNER_TEMP/jsdom/node_modules" node tests/portal-polish.cjs' in relay
    assert '--prefix "$RUNNER_TEMP/jsdom" jsdom@31.0.1' in relay  # a fixed version, outside the working tree
    assert relay.index("uses: actions/setup-node@v4") < relay.index("node tests/portal-polish.cjs")
    # a change of the demo data the checks run on starts the relay job too (that is how the expectation went stale)
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    line = next(ln for ln in ci.splitlines() if ln.strip().startswith("relay: ["))
    assert "'workspace-addons/dashboard/mockup/relay/portal-demo.js'" in line
    assert "workspace-addons/dashboard/mockup/relay/portal-demo.js" in (ROOT / "relay/tests/portal-polish.cjs").read_text(encoding="utf-8")


# -- tested release pull request (ORCH-6232) ------------------------------------------------------------------
def _names(suite: str, parts: int = 3) -> list[str]:
    out = []
    for want in proven.SUITES[suite]:
        out += [want.replace("{part}", f"{k}/{parts}") for k in range(1, parts + 1)] if "{part}" in want else [want]
    return out


JOBS = [{"name": n, "conclusion": "success"} for s in proven.SUITES for n in _names(s)]
TESTED = {
    "path": ".github/workflows/ci.yml", "event": "workflow_dispatch", "head_branch": "release-test/7-abc",
    "head_sha": "c", "head_repository": {"full_name": "o/r"}, "status": "completed", "conclusion": "success",
    "display_title": "ci", "updated_at": "2026-12-26T01:00:00Z", "jobs": JOBS,
}
NOW = "2026-12-26T05:00:00+00:00"


def _release(run=TESTED, parents=("c", "m"), tree="T", first="T", merged="T", now=NOW) -> set[str]:
    return set(proven.decide_release(list(parents), tree, first, merged, [run], "o/r", now)[0])


def _with(jobs) -> set[str]:
    return _release(dict(TESTED, jobs=jobs))


GREEN["jobs"] = [*JOBS, {"name": proven.ROLLUP, "conclusion": "success"}]


def test_a_develop_push_needs_every_suite_it_skips_green_and_whole():
    """ORCH-6232: a green final check over a skipped job or a missing part proves nothing for the push."""

    def ok(jobs, touched=()):
        return proven.decide(["p1", "p2"], "T", "T", [dict(GREEN, jobs=jobs)], "o/r", touched)[0]

    group = [j for j in GREEN["jobs"] if not re.search(r"(macos|windows)-latest|22:30|windows-standard", j["name"])]
    group.append({"name": "workspace / windows-standard-user", "conclusion": "skipped"})
    assert ok(group)
    for name in ("workspace / test (ubuntu-latest, 2/3)", "addons / sync", "brand", "clock / at 23:59:40 UTC (sync)"):
        assert not ok([j for j in group if j["name"] != name]), name
    assert not ok([j for j in group if j["name"] != proven.ROLLUP])
    no_relay = [j for j in group if not j["name"].startswith("relay / ")]
    assert ok(no_relay) and not ok(no_relay, ("relay",)) and ok(group, ("relay",))


def test_a_release_test_run_of_the_same_files_proves_every_suite():
    assert _release() == set(proven.SUITES)


def test_a_release_pull_request_is_not_proven_in_any_doubt():
    assert not _release(parents=("c",))
    assert not _release(first="U")  # the release branch brought files of its own
    assert not _release(merged="U")  # main moved
    assert not _release(now="2026-12-28T05:00:00+00:00")  # an old run
    for change in (
        {"conclusion": "failure"}, {"status": "in_progress"}, {"event": "pull_request"}, {"head_branch": "feat/x"},
        {"head_sha": "other"}, {"path": ".github/workflows/x.yml"}, {"jobs": []},
        {"head_repository": {"full_name": "fork/r"}},  # a fork's run with the very same job names
        {"display_title": "ci (nightly)"}, {"display_title": None},  # a nightly dispatch of the same shape
    ):
        assert not _release(dict(TESTED, **change)), change


def test_a_suite_with_a_missing_skipped_or_red_job_runs_again_and_only_that_suite():
    for suite in proven.SUITES:
        for name in _names(suite):
            rest = [j for j in JOBS if j["name"] != name]
            assert suite not in _with(rest), f"missing {name}"
            for word in ("skipped", "cancelled", "failure", None):
                got = _with([*rest, {"name": name, "conclusion": word}])
                assert got == set(proven.SUITES) - {suite}, f"{name} {word}"


def test_one_green_part_is_not_the_whole_system():
    one = [j for j in JOBS if "macos-latest" not in j["name"] or "1/3" in j["name"]]
    assert "workspace" not in _with(one)
    # a suite that ran as one skipped job (the path filter said no) proves nothing
    none = [j for j in JOBS if not j["name"].startswith("relay / ")] + [{"name": "relay", "conclusion": "skipped"}]
    assert _with(none) == set(proven.SUITES) - {"relay"}
    # a job of a suite's workflow that SUITES does not know yet, not green
    assert "addons" not in _with([*JOBS, {"name": "addons / new-one", "conclusion": "skipped"}])


class _Gh:
    def __init__(self, pages, total, fail=None):
        self.pages, self.total, self.fail = pages, total, fail

    def __call__(self, argv, **_):
        page = int(argv[-1].rsplit("page=", 1)[1])
        out = {"total_count": self.total, "jobs": self.pages[page - 1] if page <= len(self.pages) else []}
        return subprocess.CompletedProcess(argv, int(page == self.fail), json.dumps(out), "")


def test_the_whole_job_list_is_read_or_nothing(monkeypatch):
    many = [{"name": f"j{i}", "conclusion": "success"} for i in range(250)]
    pages = [many[:100], many[100:200], many[200:]]
    monkeypatch.setattr(proven.subprocess, "run", _Gh(pages, 250))
    assert len(proven.jobs_of("o/r", 1)) == 250
    for gh in (_Gh(pages, 250, fail=2), _Gh(pages[:2], 250), _Gh([many[:100]] * 30, 5000)):
        monkeypatch.setattr(proven.subprocess, "run", gh)
        assert proven.jobs_of("o/r", 1) == []


def test_the_suites_name_every_job_of_the_workflows_they_stand_for():
    called = {"contracts": "contracts", "workspace": "workspace", "addons": "addons", "browse-wall": "wall",
              "publish": "publish", "relay": "relay", "transcription": "transcription", "mobile": "mobile",
              "clock": "clock"}
    for file, suite in called.items():
        body = (ROOT / ".github" / "workflows" / f"{file}.yml").read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
        for job in re.findall(r"^  ([A-Za-z0-9_-]+):$", body, re.MULTILINE):
            name = job
            if file == "clock":  # job `suites` is named by hour and part
                name = "at "
            assert any(w.startswith(f"{file} / {name}") for w in proven.SUITES[suite]), f"{file}.yml: {job}"


def test_a_tested_release_pull_request_skips_only_proven_suites():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for key in proven.SUITES:
        assert f"{key}: ${{{{ !contains(steps.tested.outputs.tested, ',{key},') && steps.f.outputs.{key} || '' }}}}" in ci, key
    for key in ("smoke", "e2e", "dashshots"):  # a manual run has none of these: they always run
        assert f"{key}: ${{{{ steps.f.outputs.{key} }}}}" in ci, key
    step = ci.split("- id: tested", 1)[1].split("- id: f", 1)[0]
    for word in ("github.base_ref == 'main'", "startsWith(github.head_ref, 'release/')", "== github.repository"):
        assert word in step, word
