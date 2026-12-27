"""Flaky checks quarantined out of the merge queue (ORCH-2363, owner 27 Nov).

The click-throughs on QUARANTINED in the click-through runner leave every run of ci.yml (so queue groups, pull
requests and the final ci check) and run in quarantine.yml instead: nightly on develop, on every push to a release
branch and by hand, never on a pull request. The suites at a fake clock (clock.yml) and the three click-throughs of
27 Nov are back in the merge queue since ORCH-2427. Plain text over the workflow files (no YAML package), like
test_ci_queue_skip.py.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
CI = (WORKFLOWS / "ci.yml").read_text()
QUARANTINE = (WORKFLOWS / "quarantine.yml").read_text()
JOB = re.compile(r"^  ([a-z0-9-]+):\n", re.MULTILINE)


def jobs(text: str) -> dict[str, str]:
    """{job name: its block} for the jobs of a workflow file (as in test_ci_queue_skip.py)."""
    body = text[text.index("\njobs:\n") :]
    found = list(JOB.finditer(body))
    return {
        m.group(1): body[m.end() : (found[i + 1].start() if i + 1 < len(found) else len(body))]
        for i, m in enumerate(found)
    }


def needs_of_last(text: str) -> list[str]:
    last = list(jobs(text).values())[-1]
    return [n.strip() for n in re.search(r"^    needs: \[(.*)\]$", last, re.MULTILINE).group(1).split(",")]


RUNNER = (ROOT / "workspace-addons" / "dashboard" / "clickthrough" / "run.cjs").read_text()


def test_ci_calls_the_clock_suites_again_and_the_final_check_waits_for_them():
    # ORCH-2427: out of quarantine; a queue group runs them always, a pull request when it touches their files
    ci_jobs = jobs(CI)
    assert "uses: ./.github/workflows/clock.yml" in ci_jobs["clock"]
    assert "clock" in needs_of_last(CI) and "addons" in needs_of_last(CI)
    assert "clock: ${{ !contains(steps.tested.outputs.tested, ',clock,') && steps.f.outputs.clock || '' }}" in CI
    cond = re.search(r"^    if: (.*)$", ci_jobs["clock"], re.MULTILINE).group(1)
    assert "outputs.queue == 'true'" in cond and "outputs.clock == 'true'" in cond and "outputs.light != 'true'" in cond


def test_quarantine_runs_nightly_on_release_branches_and_by_hand_never_on_a_pull_request():
    on = QUARANTINE.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    # nightly: no cron since ORCH-3132 (GitHub fired it 7-9 h late); an orch repeat runs it with nightly=true
    assert "schedule:" not in on and re.search(r"^      nightly:\n", on, re.MULTILINE)
    assert "run-name: ${{ inputs.nightly && 'quarantine (nightly)' || github.workflow }}" in QUARANTINE
    assert 'branches: ["release/**"]' in on
    assert "workflow_dispatch:" in on
    assert "pull_request" not in on and "merge_group" not in on
    assert re.search(r"^name: quarantine$", QUARANTINE, re.MULTILINE)


def test_quarantine_runs_only_the_quarantined_click_throughs():
    q = jobs(QUARANTINE)
    assert "clock" not in q and "clock.yml" not in "\n".join(x for x in QUARANTINE.splitlines() if not x.lstrip().startswith("#"))
    assert "clickthrough/run.cjs --quarantined" in q["clickthroughs"]
    # the queue's click-through job runs the default set, which leaves the quarantined ones out
    click = jobs((WORKFLOWS / "addons.yml").read_text())["dashboard-clickthroughs"]
    assert "--quarantined" not in click and "--only" not in click


def test_the_runner_and_the_release_keeper_know_the_quarantine():
    assert "const QUARANTINED = {" in RUNNER
    for name in ("a-board-families.cjs", "f-sync-page.cjs", "q-automation-repeats.cjs"):  # back since ORCH-2427
        assert f"'{name}': 'ORCH-" not in RUNNER, name
    keeper = (ROOT / "workspace" / "src" / "orch" / "releasekeeper.py").read_text()
    assert 'QUARANTINE_WORKFLOW = "quarantine"' in keeper and "QUARANTINE_FILE = ghmerge.QUARANTINE_FILE" in keeper
    # the Merge click and tend-releases tell the quarantine checks by the workflow file (ORCH-2399)
    merge = (ROOT / "workspace" / "src" / "orch" / "ghmerge.py").read_text()
    assert 'QUARANTINE_FILE = "quarantine.yml"' in merge and (WORKFLOWS / "quarantine.yml").is_file()
    assert 'QUARANTINE_NAME = "quarantine"' in merge  # the name in quarantine.yml: when to ask, never the proof


def test_the_docs_say_where_the_quarantined_checks_run():
    doc = (ROOT / "docs" / "ci-checks.md").read_text()
    assert "## Quarantine (ORCH-2363)" in doc
    row = next(r for r in doc.splitlines() if r.startswith("| clock "))
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells[2] == "required, always", row  # back in every queue group (ORCH-2427)
    row = next(r for r in doc.splitlines() if r.startswith("| quarantined click-throughs "))
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells[1] == "" and cells[2] == "", row  # no pull request, no queue group


QUARANTINED_BLOCK = re.compile(r"^const QUARANTINED = \{\n(.*?)^\};", re.MULTILINE | re.DOTALL)
ENTRY = re.compile(r"^\s*'([\w.-]+)\.cjs': '(ORCH-\d+)'", re.MULTILINE)
SAYS_EMPTY = re.compile(r"QUARANTINED`? is empty|empty since|nothing is quarantined", re.IGNORECASE)
ON_IT_NOW = "**On it now:** "


def quarantined(runner: str) -> dict[str, str]:
    """{click-through name without .cjs: its ticket} as QUARANTINED in the click-through runner holds it now."""
    return dict(ENTRY.findall(QUARANTINED_BLOCK.search(runner).group(1)))


def stale_quarantine_texts(runner: str, doc: str, workflow: str) -> list[str]:
    """What the docs and the workflow comment say about the list that the list itself does not (ORCH-5618)."""
    now = quarantined(runner)
    line = next((x for x in doc.splitlines() if x.startswith(ON_IT_NOW)), None)
    if line is None:
        return [f"docs/ci-checks.md has no '{ON_IT_NOW.strip()}' line"]
    wrong = []
    named = dict(re.findall(r"`([\w.-]+)` \((ORCH-\d+)\)", line))
    if named != now:
        wrong.append(f"docs/ci-checks.md names {named or 'nothing'} as on it now, QUARANTINED holds {now or 'nothing'}")
    if now:
        for where, text in (("docs/ci-checks.md", doc), (".github/workflows/quarantine.yml", workflow)):
            flat = " ".join(x.lstrip("# ") for x in text.splitlines())
            wrong += [f"{where} says '{m.group(0)}' while QUARANTINED holds {sorted(now)}" for m in SAYS_EMPTY.finditer(flat)]
    return wrong


def test_the_docs_and_the_workflow_say_what_is_quarantined_now():
    # ORCH-5618: both said "empty" for weeks while a-review-walk-28nov (ORCH-3194) was out of every queue group
    doc = (ROOT / "docs" / "ci-checks.md").read_text()
    assert stale_quarantine_texts(RUNNER, doc, QUARANTINE) == []


def test_a_text_that_calls_a_filled_list_empty_is_caught():
    runner = "const QUARANTINED = {\n  // why\n  'x-walk.cjs': 'ORCH-1',\n};\n"
    empty = "const QUARANTINED = {\n};\n"
    good = ON_IT_NOW + "`x-walk` (ORCH-1).\n"
    assert quarantined(runner) == {"x-walk": "ORCH-1"} and quarantined(empty) == {}
    assert stale_quarantine_texts(runner, good, "# see QUARANTINED\n") == []
    assert stale_quarantine_texts(empty, ON_IT_NOW + "nothing.\n`QUARANTINED` is empty\n", "") == []
    assert len(stale_quarantine_texts(runner, ON_IT_NOW + "nothing.\n", "")) == 1  # the entry is not named
    assert len(stale_quarantine_texts(empty, good, "")) == 1  # names one that left
    assert len(stale_quarantine_texts(runner, good + "| x (`QUARANTINED`, empty since ORCH-2) |\n", "")) == 1
    assert len(stale_quarantine_texts(runner, good, "# all left: QUARANTINED is\n# empty and so on\n")) == 1
    assert len(stale_quarantine_texts(runner, "", "")) == 1  # the line is gone
