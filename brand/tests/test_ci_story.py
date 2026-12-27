"""The story run MSG-STORY runs by itself: on pull requests by path, and nightly (ORCH-5736, owner's focus F7).

One ticket from New ticket to Done across two workspaces, by clicks in both dashboards (e2e/scenarios_story.py).
ci.yml calls e2e-story.yml on a pull request that touches the relay path or the dashboard. It is shown, never
required: the merge queue reads every check, so the story step never fails the job, the final ci check does not need
it and a queue group never runs it (a group gets no job more). The nightly full e2e runs it in part `long`.
Plain text over the workflow files (no YAML package), like test_ci_w2w.py.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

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
    step = _story_step()
    assert "        continue-on-error: true" in step and "        id: story\n" in step
    assert "if: steps.story.outcome != 'success'" in job and "::warning title=MSG-STORY is red::" in job
    assert not re.search(r"^    continue-on-error:", STORY, re.MULTILINE)  # never on the job: that reports a failed check


def _story_step() -> str:
    steps = re.split(r"\n      - ", _job(STORY, "story"))
    return next(s for s in steps if "e2e/run.sh MSG-STORY --mode local" in s)


def _run_story_step(tmp_path: Path, out: str, rc: int, times: str) -> tuple[int, int]:
    """The step's own shell lines with a stand-in run.sh: (exit code, how many stories ran)."""
    run = _story_step().split("        run: |\n", 1)[1]
    (tmp_path / "e2e").mkdir()
    (tmp_path / "said").write_text(out + "\n", encoding="utf-8")
    fake = tmp_path / "e2e" / "run.sh"
    fake.write_text(f"#!/bin/sh\necho x >> count\ncat said\nexit {rc}\n", encoding="utf-8")
    fake.chmod(0o755)
    (tmp_path / "npm").write_text("#!/bin/sh\necho /pw\n", encoding="utf-8")
    (tmp_path / "npm").chmod(0o755)
    env = {"PATH": f"{tmp_path}{os.pathsep}/usr/bin:/bin", "TIMES": times, "RUNNER_TEMP": str(tmp_path)}
    r = subprocess.run(["bash", "-eo", "pipefail", "-c", run], cwd=tmp_path, env=env, capture_output=True, check=False)
    return r.returncode, len((tmp_path / "count").read_text().splitlines())


@pytest.mark.skipif(os.name == "nt", reason="the step runs in bash on Linux")
@pytest.mark.parametrize(
    ("out", "rc", "times", "want"),
    [
        ("MSG-STORY PASS New ticket to Done", 0, "1", (0, 1)),
        ("MSG-STORY PASS New ticket to Done", 0, "5", (0, 5)),
        ("MSG-STORY FAIL 1 fault(s)", 1, "5", (1, 1)),  # behind tee, and no second try
        ("MSG-STORY SKIP no Playwright", 0, "1", (1, 1)),
        ("MSG-STORY XFAIL known product bug", 0, "1", (1, 1)),
        ("SUMMARY local: 0 pass, 0 fail", 0, "1", (1, 1)),  # the story is missing
    ],
)
def test_only_a_story_that_says_pass_is_green(tmp_path, out, rc, times, want):
    assert "        shell: bash" in _story_step()  # GitHub's bash with pipefail
    assert "TIMES: ${{ inputs.times || '1' }}" in _story_step()  # a pull request runs it once
    assert _run_story_step(tmp_path, out, rc, times) == want


def test_by_hand_a_red_story_is_a_red_run():
    last = re.split(r"\n      - ", _job(STORY, "story"))[-1]
    assert "if: inputs.times && steps.story.outcome != 'success'" in last and "run: exit 1" in last


def test_in_ci_a_story_without_a_browser_is_red_not_skipped():
    text = (ROOT / "e2e" / "scenarios_story.py").read_text(encoding="utf-8")
    assert 'raise Fail(why) if os.environ.get("CI") else Skip(why)' in text
    assert 'CI="${CI:-}"' in (ROOT / "e2e" / "run.sh").read_text(encoding="utf-8")  # run.sh hands CI on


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
    on = head.split("\non:\n", 1)[1]
    assert re.findall(r"^  (\S+):$", on.split("\npermissions:")[0], re.MULTILINE) == ["workflow_call", "workflow_dispatch"]
    assert on.endswith("\npermissions:\n  contents: read")  # reads the code, nothing more
    assert "${{ secrets" not in STORY
    assert re.findall(r"^  ([a-z0-9-]+):\n", body, re.MULTILINE) == ["story"]
    job = _job(STORY, "story")
    assert "runs-on: ubuntu-latest" in job and "    timeout-minutes: ${{ inputs.times && 60 || 30 }}" in job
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
