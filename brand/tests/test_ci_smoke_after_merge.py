"""The macOS half of the CLI smoke runs after the merge, not in queue groups (ORCH-6591).

On 28 Dec queue groups waited up to 46 minutes for one of GitHub's five Macs, for a check of two minutes. A group now
runs the Windows half only; a pull request that touches the command line keeps both (R3.4), and every push to develop
runs the macOS half. Works ci.yml's own two lines out for every kind of run."""

import json
import re

from test_ci_queue_skip import CI, CI_JOBS, ROOT, WORKFLOWS, line

BOTH = ["windows-latest", "macos-15"]
SMOKE = CI_JOBS["cli-smoke"]


def work_out(expr: str, ctx: dict[str, str]):
    """A GitHub expression (==, &&, ||, brackets, 'text') over plain strings; a name that is not set is ''."""
    expr = expr.removeprefix("${{").removesuffix("}}").strip()
    parts = re.split(r"('[^']*')", expr)  # names only outside the quoted texts
    parts[::2] = [re.sub(r"[a-z_]+(?:\.[a-z_]+)+", lambda m: repr(ctx.get(m[0], "")), p) for p in parts[::2]]
    text = "".join(parts).replace("&&", " and ").replace("||", " or ")
    return eval(text, {"__builtins__": {}})  # our own workflow file


def machines(event: str, ref: str = "", **changes: str) -> list[str]:
    ctx = {"github.event_name": event, "github.ref": ref}
    ctx |= {f"needs.changes.outputs.{k}": v for k, v in changes.items()}
    return json.loads(work_out(line(SMOKE, "systems"), ctx)) if work_out(line(SMOKE, "if"), ctx) else []


def test_a_queue_group_never_asks_for_a_mac():
    for touched in ("true", "false"):
        assert machines("pull_request", "refs/pull/1/merge", queue="true", smoke=touched) == ["windows-latest"]


def test_every_push_to_develop_runs_the_mac_half_also_when_a_group_proved_it():
    for proven in ("true", "false"):
        assert machines("push", "refs/heads/develop", queue="false", proven=proven, smoke="false") == ["macos-15"]


def test_a_pull_request_that_touches_the_cli_keeps_both_systems():
    assert machines("pull_request", "refs/pull/1/merge", queue="false", smoke="true") == BOTH  # light, and into main
    assert machines("pull_request", "refs/pull/1/merge", queue="false", smoke="false") == []


def test_other_runs_stay_as_they_were():
    assert machines("push", "refs/heads/main", queue="false", smoke="true") == []
    assert machines("workflow_dispatch", "refs/heads/develop", queue="false", smoke="true") == []


def test_the_smoke_runs_on_the_machines_it_is_given_and_on_both_by_default():
    text = (WORKFLOWS / "cli-smoke.yml").read_text(encoding="utf-8")
    assert "os: ${{ fromJSON(inputs.systems) }}" in text and "runs-on: ${{ matrix.os }}" in text
    assert json.loads(re.search(r"^        default: '(.+)'$", text, re.MULTILINE)[1]) == BOTH


def test_the_final_check_counts_the_smoke_and_names_no_machine():
    # it reads the result of the called workflow as a whole, so no group waits for a Mac job that never starts
    (final,) = (block for block in CI_JOBS.values() if "every called job passed or was skipped" in block)
    assert "cli-smoke" in line(final, "needs")
    assert "macos-15" not in final
    assert CI.count("macos-15") == 2  # only the line that hands out the machines


def test_the_docs_table_says_where_each_half_runs():
    rows = {
        r.split("|")[1].strip(): [c.strip() for c in r.strip("|").split("|")][1:]
        for r in (ROOT / "docs" / "ci-checks.md").read_text(encoding="utf-8").splitlines()
        if r.startswith("| CLI smoke")
    }
    windows, mac = rows["CLI smoke, Windows"], rows["CLI smoke, macOS (ORCH-6591)"]
    assert windows[1] == "required, always" and windows[2] == ""
    assert mac[1] == "" and mac[2] == "runs, also when proven"  # queue group, push to develop
