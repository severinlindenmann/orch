"""The full phone suite is built once and runs as three jobs (ORCH-4972): together they run every test once.

Two jobs took 72 to 81 and 38 to 50 minutes, each with its own build beside its simulator's first start. Which class
runs where comes from mobile/scripts/ci_parts.py (test_phone_parts.py); here: that mobile.yml uses its answer as it
stands, and that no part waits in the line for a Mac twice. The choice is a piece of shell in the workflow, run here
without Xcode.
"""

import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WF = (ROOT / ".github" / "workflows" / "mobile.yml").read_text(encoding="utf-8")
_JOBS = WF.split("\njobs:\n", 1)[1]
PLAN, _rest = _JOBS.split("\n  build:\n", 1)
BUILD, TEST = _rest.split("\n  test:\n", 1)
SCRIPTS = ROOT / "mobile" / "scripts"
PARTS = ["1/3", "2/3", "3/3"]


def plan() -> str:
    """What the plan job hands on: the step's own command."""
    cmd = re.search(r'plan="\$\((python3 .*)\)"', PLAN)[1].split()
    assert cmd[1:3] == ["scripts/ci_parts.py", "plan"]
    got = subprocess.run([sys.executable, *cmd[1:]], cwd=ROOT / "mobile", capture_output=True, text=True, check=True)
    return got.stdout.strip()


def choose(**env) -> list[str]:
    """What the "Test" step hands xcodebuild for these variables."""
    block = TEST.split('          ONLY=""\n', 1)[1].split('          echo "UI tests:', 1)[0]
    script = 'set -eu\nONLY=""\n' + textwrap.dedent(block) + '\nprintf "%s" "$ONLY"\n'
    base = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HUNT": "", "HUNT_TIMES": "", "W2W": "", "SMOKE": "", "PART": "1/1"}
    got = subprocess.run(["bash", "-c", script], env={**base, **env}, capture_output=True, text=True, check=True)
    return got.stdout.split()


@pytest.mark.skipif(sys.platform == "win32", reason="the step is bash on a Mac")
def test_the_three_jobs_run_the_plan_as_it_stands():
    answer = plan()
    assert "\n" not in answer and list(json.loads(answer)) == PARTS
    one, *others = [choose(PART=p, PLAN=answer) for p in PARTS]
    named = [a.removeprefix("-only-testing:") for args in others for a in args]
    skipped = [a.removeprefix("-skip-testing:") for a in one]
    assert all(n.startswith("OrchMobileUITests/") for n in [*named, *skipped])
    assert len(named) > 20 and len(set(named)) == len(named) and set(named) < set(skipped)
    assert {s.split("/")[1] for s in set(skipped) - set(named)} == {
        "RealRelayE2ETests",
        "RealRelayUITests",
        "SignedTwoWorkspacesE2ETests",
        "W2WPhoneE2ETests",
    }


@pytest.mark.skipif(sys.platform == "win32", reason="the step is bash on a Mac")
def test_a_part_the_plan_does_not_know_is_red_and_never_runs_everything_or_nothing():
    for given in ({"PART": "4/3", "PLAN": plan()}, {"PART": "1/3", "PLAN": ""}):
        with pytest.raises(subprocess.CalledProcessError):
            choose(**given)


def test_only_the_full_suite_is_split():
    assert (
        "parts: ${{ (inputs.w2w || (github.event_name == 'pull_request' && github.base_ref != 'main') || "
        '(github.event_name == \'workflow_dispatch\' && inputs.only)) && \'["1/1"]\' || \'["1/3", "2/3", "3/3"]\' }}'
    ) in PLAN
    assert "part: ${{ fromJSON(needs.plan.outputs.parts) }}" in TEST and "PART: ${{ matrix.part }}" in TEST
    assert "fail-fast: false" in TEST
    assert "if: needs.plan.outputs.parts != '[\"1/1\"]'" in BUILD, "one job alone builds for itself"


def test_the_plan_is_made_once_before_any_mac_starts():
    """Two parts with a plan of their own could read different times, and a class could fall between them."""
    assert WF.count("ci_parts.py plan") == 1 and "ci_parts.py plan" in PLAN
    assert "runs-on: ubuntu-latest" in PLAN and "PLAN: ${{ needs.plan.outputs.plan }}" in TEST


def test_no_part_waits_for_the_build_job_and_every_part_gets_a_build():
    """A second wait in the line for a Mac took 46 minutes on a busy day (27 Dec)."""
    assert "    needs: plan\n" in TEST and "    needs: plan\n" in BUILD and "needs: build" not in WF
    assert "name: phone-build" in BUILD and TEST.count("name: phone-build") == 2
    assert TEST.count("continue-on-error: true\n        uses: actions/download-artifact") == 2
    step = TEST.split("- name: Unpack the build, or build here", 1)[1].split("- name: Test\n", 1)[0]
    here = step.split("          else\n", 1)[1]
    assert here.index("ci-build.sh") < here.index("ci-calm.sh"), "a build makes the machine busy again"
    assert "build-for-testing" not in WF and "xcodebuild test-without-building -xctestrun" in TEST
    build = (SCRIPTS / "ci-build.sh").read_text(encoding="utf-8")
    assert build.count("xcodebuild build-for-testing") == 1 and "lock.sh run xcode" in build


def test_the_jobs_upload_under_names_of_their_own():
    assert 'if [ "$PART" != 1/1 ]; then echo "PART_NAME=-${PART%/*}"; fi' in TEST
    for name in ("phone-shots", "mobile-red-run"):
        assert f"name: {name}${{{{ env.PART_NAME }}}}" in TEST


def test_the_times_of_a_green_run_on_develop_reach_the_next_plan():
    """Saved under the names the plan job looks for; only develop's cache can be read from every branch."""
    assert "key: phone-times${{ env.PART_NAME }}-${{ github.run_id }}" in TEST
    assert "path: mobile/times${{ env.PART_NAME }}.json" in TEST
    assert TEST.count("if: success() && env.PART_NAME != '' && github.ref == 'refs/heads/develop'") == 2
    for k in range(1, len(PARTS) + 1):
        assert f"path: mobile/times-{k}.json, " in PLAN and f"restore-keys: phone-times-{k}- }}" in PLAN
        assert f"times-{k}.json" in re.search(r"ci_parts\.py plan 3 (.*)\)", PLAN)[1]


def test_a_simulator_that_has_only_just_started_is_not_called_calm():
    calm = (SCRIPTS / "ci-calm.sh").read_text(encoding="utf-8")
    assert calm.index("-lt 180 ]") < calm.index("sysctl -n vm.loadavg")
    assert TEST.index('echo "SIM_STARTED=$(date +%s)"') < TEST.index('simctl boot "$NAME"') < TEST.index("ci-calm.sh")
