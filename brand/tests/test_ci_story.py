"""The story run MSG-STORY runs by itself: on pull requests by path, and nightly (ORCH-5736, owner's focus F7).

One ticket from New ticket to Done across two workspaces, by clicks in both dashboards (e2e/scenarios_story.py).
ci.yml calls e2e-story.yml on a pull request that touches the relay path or the dashboard. It is shown, never
required: the merge queue reads every check, so the story step never fails the job, the final ci check does not need
it and a queue group never runs it (a group gets no job more). The nightly full e2e runs it in part `long`.
Plain text over the workflow files (no YAML package), like test_ci_w2w.py.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"
CI = (WF / "ci.yml").read_text(encoding="utf-8")
STORY = (WF / "e2e-story.yml").read_text(encoding="utf-8")
sys.path.insert(0, str(ROOT / "e2e"))
import parts  # noqa: E402


def _job(text: str, name: str) -> str:
    body = text[text.index("\njobs:\n") :]
    m = re.search(rf"^  {re.escape(name)}:\n((?:(?!  \S).*\n|\n)*)", body + "\n", re.MULTILINE)
    assert m, f"no job {name}"
    return m.group(1)


def _globs(name: str) -> list[str]:
    m = re.search(rf"^            {name}: \[(.+)\]$", CI, re.MULTILINE)
    assert m, f"ci.yml has no paths filter {name}"
    return re.findall(r"'([^']+)'", m.group(1))


def _glob_re(glob: str) -> re.Pattern[str]:
    out = ""
    for part in re.split(r"(\*\*|\*)", glob):
        out += ".*" if part == "**" else "[^/]*" if part == "*" else re.escape(part)
    return re.compile(out + "$")


def test_ci_runs_the_story_on_pull_requests_by_path_and_never_in_a_queue_group():
    job = _job(CI, "e2e-story")
    cond = re.search(r"^    if: (.+)$", job, re.MULTILINE).group(1)
    assert cond == (
        "github.event_name == 'pull_request' && needs.changes.outputs.queue != 'true'"
        " && (needs.changes.outputs.w2w == 'true' || needs.changes.outputs.story == 'true')"
    )
    assert re.search(r"^    uses: \./\.github/workflows/e2e-story\.yml$", job, re.MULTILINE)
    assert "secrets" not in job
    assert "      story: ${{ contains(steps.tested.outputs.tested, ',w2w,') && steps.f.outputs.w2w == 'true' && 'true' || steps.f.outputs.story }}\n" in CI


def test_the_story_is_shown_and_cannot_stop_a_merge():
    # not needed by the roll-up job GitHub requires (the last job of ci.yml)
    last = CI[CI.rindex("\n    needs: [") :].split("\n", 2)[1]
    assert "e2e-story" not in [n.strip() for n in last.split("[", 1)[1].rstrip("]").split(",")]
    # the queue reads every check: the story step never fails the job, and a red story is said as a warning
    job = _job(STORY, "story")
    step = next(s for s in re.split(r"\n      - ", job) if "e2e/run.sh MSG-STORY --mode local" in s)
    assert "        continue-on-error: true" in step and "        id: story\n" in step
    assert "if: steps.story.outcome != 'success'" in job and "::warning title=MSG-STORY is red::" in job
    assert not re.search(r"^    continue-on-error:", STORY, re.MULTILINE)  # never on the job: that reports a failed check


def test_the_filter_names_the_dashboard_and_the_story_itself():
    hit = [_glob_re(g) for g in _globs("story")]
    for f in (
        "workspace-addons/dashboard/src/orch_dashboard/data.py",
        "workspace-addons/dashboard/src/orch_dashboard/static/app.js",
        "workspace/src/orch_ui/static/components.css",
        "e2e/scenarios_story.py",
        "e2e/story_walk.cjs",
        "e2e/fixtures/story-agent/agent.py",
        ".github/workflows/e2e-story.yml",
    ):
        assert any(r.match(f) for r in hit), f
    for f in (
        "docs/x.md",
        "workspace/src/orch/tickets.py",
        "workspace-addons/dashboard/tests/test_x.py",
        "workspace-addons/dashboard/clickthrough/run.cjs",
        "workspace-addons/focus/src/orch_focus/page.py",
        "e2e/scenarios_w2w.py",  # the relay path is the filter w2w, which the job reads too
    ):
        assert not any(r.match(f) for r in hit), f


def test_the_workflow_is_one_read_only_job_that_reads_the_w2w_build_cache():
    head, body = STORY.split("\njobs:\n", 1)
    assert head.endswith("\non:\n  workflow_call:\npermissions:\n  contents: read")  # called only; reads the code
    assert "${{ secrets" not in STORY and "${{ inputs" not in STORY
    assert re.findall(r"^  ([a-z0-9-]+):\n", body, re.MULTILINE) == ["story"]
    job = _job(STORY, "story")
    assert "runs-on: ubuntu-latest" in job and re.search(r"^    timeout-minutes: \d+", job, re.MULTILINE)
    assert "uses: ./.github/actions/playwright-chromium" in job  # the story needs a browser
    # the servers' build comes from the cache the workspace-to-workspace job writes on develop; never written here
    assert re.search(r"uses: Swatinem/rust-cache@[0-9a-f]{40}\s+#", job)
    assert "shared-key: e2e-w2w" in job and "save-if: false" in job
    assert "shared-key: e2e-w2w" in (WF / "e2e-w2w.yml").read_text(encoding="utf-8")


def test_the_story_exists_and_the_nightly_full_e2e_runs_it_in_the_long_part():
    text = (ROOT / "e2e" / "scenarios_story.py").read_text(encoding="utf-8")
    assert '@scenario("MSG-STORY", slow=True, local_only=True)' in text
    assert "scenarios_story" in (ROOT / "e2e" / "main.py").read_text(encoding="utf-8")  # registered: `all` has it
    assert "MSG-STORY" in parts.LONG  # `rest` has no 5 minutes left of its 60
    assert parts.select("long", ["A0", "MSG-STORY", "MSG-A"]) == ["MSG-STORY"]
    assert "|M*|" in (ROOT / "e2e" / "run.sh").read_text(encoding="utf-8")  # by name: publish and relay are built


def test_the_docs_table_has_the_row():
    doc = (ROOT / "docs" / "ci-checks.md").read_text(encoding="utf-8")
    row = next(r for r in doc.splitlines() if r.startswith("| story run MSG-STORY"))
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert "ORCH-5736" in cells[0]
    assert cells[1].startswith("shown") and cells[2] == "not run"  # pull request, queue group
    assert "full e2e" in cells[4]  # nightly
