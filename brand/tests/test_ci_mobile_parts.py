"""The full phone suite runs as two jobs (ORCH-4972): together they run every test once.

One job took about 66 minutes and a release check waited for it alone. Part 2 of mobile.yml names its UI classes;
part 1 skips exactly those, so the unit tests and every other UI class (a new one too) run there. The choice is a
piece of shell in the workflow: run here as it stands, without Xcode.
"""

import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WF = (ROOT / ".github" / "workflows" / "mobile.yml").read_text(encoding="utf-8")
HARNESS = {"RealRelayE2ETests", "RealRelayUITests", "SignedTwoWorkspacesE2ETests", "W2WPhoneE2ETests"}
CLASSES = {
    m
    for f in (ROOT / "mobile" / "OrchMobileUITests").glob("*.swift")
    for m in re.findall(r"^(?:@\w+ )*(?:final )?class (\w+)\s*:", f.read_text(encoding="utf-8"), re.M)
}


def choose(**env) -> list[str]:
    """What the "Build and test" step hands xcodebuild for these variables."""
    block = WF.split('          ONLY=""\n', 1)[1].split('          echo "UI tests:', 1)[0]
    script = 'ONLY=""\n' + textwrap.dedent(block) + '\nprintf "%s" "$ONLY"\n'
    base = {"PATH": "/usr/bin:/bin", "HUNT": "", "HUNT_TIMES": "", "W2W": "", "SMOKE": "", "PART": "1/1"}
    return subprocess.run(["bash", "-c", script], env={**base, **env}, capture_output=True, text=True, check=True).stdout.split()


@pytest.mark.skipif(sys.platform == "win32", reason="the step is bash on a Mac")
def test_the_two_parts_together_run_every_test_once():
    one, two = choose(PART="1/2"), choose(PART="2/2")
    assert all(a.startswith("-skip-testing:OrchMobileUITests/") for a in one)
    assert all(a.startswith("-only-testing:OrchMobileUITests/") for a in two)
    skipped = [a.rsplit("/", 1)[1] for a in one]
    named = [a.rsplit("/", 1)[1] for a in two]
    assert len(named) > 5 and len(set(named)) == len(named)
    assert set(skipped) == HARNESS | set(named) and not HARNESS & set(named)
    missing = set(named) - CLASSES
    assert not missing, f"part 2 names classes that do not exist: {sorted(missing)}"


def test_only_the_full_suite_is_split():
    assert (
        "part: ${{ fromJSON((inputs.w2w || (github.event_name == 'pull_request' && github.base_ref != 'main') || "
        "(github.event_name == 'workflow_dispatch' && inputs.only)) && '[\"1/1\"]' || '[\"1/2\", \"2/2\"]') }}"
    ) in WF
    assert "fail-fast: false" in WF and "PART: ${{ matrix.part }}" in WF


def test_the_two_jobs_upload_under_names_of_their_own():
    for name in ("phone-shots", "mobile-red-run"):
        assert f"name: {name}${{{{ strategy.job-total > 1 && format('-{{0}}', strategy.job-index + 1) || '' }}}}" in WF
