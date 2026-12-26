"""Queue groups run and count the click-throughs again (ORCH-1107); the Windows parts only for os code (ORCH-1118).

ORCH-1106 (owner 20 Nov) let groups merge without 'addons / dashboard-clickthroughs' for a while; ORCH-1107 switched
that back on 22 Nov. A push to develop that a green group proved runs no click-throughs again, only page-smoke
(ORCH-1457). 'workspace / test (windows-latest, n/N)' was out of groups since PR 1473; since ORCH-1118 q6 (owner 24 Nov)
a group that changes file, process or path code runs it (it left the ready pull request). It also runs after the
merge on every push to develop (our own Windows VM, ORCH-1127, or GitHub's machines), at night and in the release check.
Plain text over the workflow files (no YAML package), like test_ci_known_red.py.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
JOB = re.compile(r"^  ([a-z0-9-]+):\n", re.MULTILINE)


def jobs(text: str) -> dict[str, str]:
    """{job name: its block} for the jobs of a workflow file (keys indented two spaces under `jobs:`)."""
    body = text[text.index("\njobs:\n") :]
    found = list(JOB.finditer(body))
    return {
        m.group(1): body[m.end() : (found[i + 1].start() if i + 1 < len(found) else len(body))]
        for i, m in enumerate(found)
    }


def line(block: str, key: str) -> str:
    m = re.search(rf"^      {key}: (.+)$|^    {key}: (.+)$", block, re.MULTILINE)
    assert m, f"no {key} in the job"
    return (m.group(1) or m.group(2)).strip()


# A job that also waits for the Mac route keeps running when the route failed (ORCH-1125): its condition is wrapped.
ROUTE_WRAP = "${{ !cancelled() && needs.changes.result == 'success' && ("


def unwrap(cond: str) -> str:
    return cond[len(ROUTE_WRAP) : -len(") }}")] if cond.startswith(ROUTE_WRAP) else cond


CI = (WORKFLOWS / "ci.yml").read_text()
CI_JOBS = jobs(CI)


def test_the_note_at_the_top_says_groups_run_the_click_throughs_again():
    top = CI.split("\non:", 1)[0]
    for word in ("ORCH-1107", "Queue groups run and count the dashboard click-throughs again", "Windows parts run in a queue group"):
        assert word in top, word
    assert "FOR NOW" not in top and "SWITCH BACK" not in top


def test_queue_groups_run_the_click_throughs_and_a_proven_push_does_not():
    addons = CI_JOBS["addons"]
    # the click-throughs run everywhere the suites run: in queue groups too, never again on a proven push
    # a light pull request that calls the add-on workflow (filter `pages`) gets page-smoke alone
    run = ("${{ needs.changes.outputs.proven != 'true' && (needs.changes.outputs.light != 'true'"
           " || needs.route.outputs.edge_where == 'edge' || needs.route.outputs.edge_where == 'both') }}")
    assert line(addons, "clickthroughs") == run
    assert line(addons, "suites") == run
    assert "queue != 'true'" not in addons
    # a push to develop that a green group proved still calls the add-on workflow (for page-smoke, ORCH-1457)
    assert unwrap(line(addons, "if")).startswith("needs.changes.outputs.proven == 'true' ||")


def test_the_addon_workflow_honours_both_inputs():
    text = (WORKFLOWS / "addons.yml").read_text()
    assert "clickthroughs:" in text.split("\njobs:", 1)[0]
    # page-smoke (it runs the Focus click-through) has no condition: it runs in queue groups and on a develop push that
    # a green group proved, so a break there shows red on develop and opens its fix ticket (ORCH-1457)
    # services: its own input, so it also runs after a merge when it goes to orch edge (ORCH-1126)
    special = {"dashboard-clickthroughs": "inputs.clickthroughs", "services": "inputs.services"}
    for name, block in jobs(text).items():
        if name == "page-smoke":
            assert not re.search(r"^    if: ", block, re.MULTILINE), name
            continue
        assert line(block, "if") == special.get(name, "inputs.suites"), name


def test_windows_parts_run_in_os_code_groups_and_on_every_develop_push():
    ws = CI_JOBS["workspace"]
    windows = line(ws, "windows")
    # a queue group (not a light pull request) that changes file, process or path code runs them (ORCH-1118 q6)
    assert "(needs.changes.outputs.oscode == 'true' && needs.changes.outputs.light != 'true')" in windows
    assert "orch-queue/" not in windows
    assert "(github.event_name == 'push' && github.ref == 'refs/heads/develop')" in windows
    # (unless the Windows parts run on our own Windows VM, ORCH-1127, test_winvm_windows.py)
    assert unwrap(line(ws, "if")).startswith("(needs.changes.outputs.proven != 'true' || vars.WINDOWS_RUNNER != 'winvm') && (needs.changes.outputs.proven == 'true' ||")
    # on a proven push only the Windows parts run: no Linux, no macOS again
    assert line(ws, "linux") == "${{ needs.changes.outputs.proven != 'true' }}"
    assert "needs.changes.outputs.proven != 'true'" in line(ws, "full")
    plan = (WORKFLOWS / "workspace.yml").read_text()
    assert 'parts = {"ubuntu-latest": 4} if os.environ["LINUX"] == "true" else {}' in plan


def test_both_still_count_for_the_final_check():
    last = list(CI_JOBS.values())[
        -1
    ]  # the roll-up job GitHub requires: green when every called job passed or was skipped
    cond = line(last, "if")
    # always(), except a queue group the local check already decided (group_check = local, ORCH-1124): the queue
    # posts the roll-up status itself there
    assert cond == "always()" or (
        cond.startswith('"${{ always() && !(')
        and "vars.GROUP_CHECK == 'local' && contains(github.event.pull_request.body, 'orch-group-check: local')" in cond
    ), cond
    needs = line(last, "needs")
    assert "addons" in needs and "workspace" in needs


def test_the_docs_table_says_groups_run_the_click_throughs():
    doc = (ROOT / "docs" / "ci-checks.md").read_text()
    row = next(r for r in doc.splitlines() if r.startswith("| dashboard click-throughs |"))
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells[2] == "required, always", row  # queue group
    assert "proven" in cells[3] and "also when proven" not in cells[3], row  # push to develop
    assert "ORCH-1106, owner 20 Nov): queue groups skip" not in doc


def _expr(cond: str, ctx: dict[str, object]) -> bool:
    """Works a GitHub `if:` out for one kind of run: ==, !=, &&, || and brackets over the names in ctx."""
    text = re.sub(r"[a-z_]+(?:\.[a-z_]+)+", lambda m: f"ctx[{m.group(0)!r}]", cond)
    return bool(eval(text.replace("&&", " and ").replace("||", " or "), {"ctx": ctx}))  # our own workflow file


def _wall_runs(event: str, *, base: str = "", nightly: bool = False, **changes: str) -> bool:
    ctx: dict[str, object] = {"github.event_name": event, "github.base_ref": base, "inputs.nightly": nightly}
    ctx |= {f"needs.changes.outputs.{k}": changes.get(k, "") for k in ("wall", "light", "proven", "tested")}
    cond = line(CI_JOBS["browse-wall"], "if")
    cond = cond.replace("!contains(needs.changes.outputs.tested, ',wall,')", "needs.changes.outputs.tested == ''")
    return _expr(cond, ctx)


def _wall_filter() -> list[str]:
    m = re.search(r"^            wall: \[(.+)\]$", CI, re.MULTILINE)
    assert m, "no filter wall in ci.yml"
    return re.findall(r"'([^']+)'", m.group(1))


def test_a_group_that_changes_the_browser_add_on_runs_the_browser_wall():
    """ORCH-4971: the wall left every group; one that changes what the wall reads still runs it, and it counts."""
    assert "workspace-addons/browse/**" in _wall_filter()
    assert "wall: ${{ !contains(steps.tested.outputs.tested, ',wall,') && steps.f.outputs.wall || '' }}" in CI_JOBS["changes"]
    assert line(CI_JOBS["browse-wall"], "uses") == "./.github/workflows/browse-wall.yml"
    assert _wall_runs("pull_request", base="develop", wall="true", light="false")
    assert not _wall_runs("pull_request", base="develop", wall="false", light="false")
    assert _wall_runs("push", wall="true", proven="false")  # a merge no group proved
    final = next(block for block in CI_JOBS.values() if "toJSON(needs)" in block)  # the check that waits for all
    assert "browse-wall" in [n.strip() for n in line(final, "needs").strip("[]").split(",")]
    wall = (WORKFLOWS / "browse-wall.yml").read_text()
    assert "bash wall/linux-world.sh" in wall and "continue-on-error" not in wall
    assert not re.search(r"^    if: ", jobs(wall)["wall"], re.MULTILINE)  # called = run


def test_the_wall_filter_names_every_orch_module_the_browser_add_on_imports():
    src = ROOT / "workspace-addons" / "browse" / "src"
    used: set[str] = set()
    for f in src.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module == "orch":
                used |= {n.name for n in node.names}
            elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("orch."):
                used.add(node.module.split(".")[1])
            elif isinstance(node, ast.Import):
                used |= {n.name.split(".")[1] for n in node.names if n.name.startswith("orch.")}
    assert used, "the add-on imports nothing from orch any more?"
    missing = {f"workspace/src/orch/{m}.py" for m in used} - set(_wall_filter())
    assert not missing, f"add to the filter wall in ci.yml: {sorted(missing)}"
    for path in _wall_filter():
        assert (ROOT / path.removesuffix("/**")).exists(), path  # a renamed file would silently match nothing


def test_the_nightly_and_the_release_check_always_run_the_browser_wall():
    nothing = {"wall": "", "light": "false", "proven": ""}  # the nightly skips the paths filter: no output at all
    assert _wall_runs("workflow_dispatch", nightly=True, **nothing)
    assert _wall_runs("schedule", **nothing)
    assert _wall_runs("workflow_dispatch", **nothing)  # the release keeper's manual run on release-test/...
    assert _wall_runs("pull_request", base="main", **nothing)


def test_the_docs_say_when_the_browser_wall_runs():
    doc = (ROOT / "docs" / "ci-checks.md").read_text()
    row = next(r for r in doc.splitlines() if r.startswith("| browser wall "))
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells[2].startswith("required, when it touches what the wall reads"), row  # queue group
    assert cells[4:] == ["runs, always", "required, always"], row  # nightly, release


def test_the_longest_jobs_of_a_group_run_in_parts_and_the_docs_say_how_many():
    addons = jobs((WORKFLOWS / "addons.yml").read_text())
    assert 'part: ["1/3", "2/3", "3/3"]' in addons["dashboard-clickthroughs"]
    relay = jobs((WORKFLOWS / "relay.yml").read_text())
    assert "tests/browser-page/run.sh" in relay["browser-page"] and "tests/browser-page" not in relay["test"]
    assert "cargo test" in relay["test"] and "needs:" not in relay["browser-page"]
    doc = " ".join((ROOT / "docs" / "ci-checks.md").read_text().split())
    assert "the Linux workspace tests in 4 parts, the dashboard click-throughs in 3, and relay in 2 jobs" in doc
    assert "| workspace, Linux (4 parts) |" in doc


def test_queue_groups_that_touch_orch_run_perf_against_develop_and_the_final_check_needs_it():
    """ORCH-1609: the 10,000-ticket check runs in queue groups that touch orch and counts for the final check; there it
    fails only on more than 30% slower than develop (R8.3), never on the owner's absolute limits."""
    perf = CI_JOBS["perf"]
    assert line(perf, "if") == "needs.changes.outputs.queue == 'true' && needs.changes.outputs.perf == 'true'"
    assert line(perf, "uses") == "./.github/workflows/perf.yml"
    assert line(perf, "against_develop") == "true"
    assert "actions: read" in perf
    assert re.search(r"^            perf: \['workspace/\*\*', 'workspace-addons/\*\*'", CI, re.MULTILINE)
    assert "perf" in [n.strip() for n in line(list(CI_JOBS.values())[-1], "needs").strip("[]").split(",")]
    wf = (WORKFLOWS / "perf.yml").read_text()
    assert "against_develop:" in wf.split("\njobs:", 1)[0]
    assert '--against "$AGAINST"' in wf and "--branch develop" in wf


def test_queue_groups_run_the_fake_clock_at_one_hour_and_every_other_run_at_two():
    """ORCH-4970: a group runs 23:59:40 only; the nightly and the release check keep 22:30 too."""
    both, one = '["22:30:00", "23:59:40"]', '["23:59:40"]'
    at = line(CI_JOBS["clock"], "at")
    assert at == f"${{{{ needs.changes.outputs.queue == 'true' && '{one}' || '{both}' }}}}"
    wf = (WORKFLOWS / "clock.yml").read_text()
    inputs = wf.split("\njobs:", 1)[0]
    assert "      at:\n" in inputs and f"default: '{both}'" in inputs
    assert "        at: ${{ fromJSON(inputs.at) }}\n" in wf
    doc = (ROOT / "docs" / "ci-checks.md").read_text()
    row = next(r for r in doc.splitlines() if r.startswith("| clock ("))
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert "a queue group runs 23:59:40 UTC only" in cells[0], row
    assert cells[4] == "runs (both hours)", row  # nightly
    assert cells[5] == "required (both hours)", row  # release
