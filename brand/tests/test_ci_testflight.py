"""The TestFlight workflow builds the phone app on GitHub's Mac only, with least rights (ORCH-2951).

Owner rule: phone builds only on CI, never Xcode on the helpers' Mac. The job holds the App Store Connect key, so it
must stay read-only, on a GitHub-hosted machine, use only known actions, and never put a secret or a free-text input
straight into a shell line. Plain text over the workflow file (no YAML package), like test_ci_w2w.py.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WF = (ROOT / ".github" / "workflows" / "testflight.yml").read_text(encoding="utf-8")
SECRETS = {"ASC_KEY_P8", "ASC_KEY_ID", "ASC_ISSUER_ID", "ASC_TEAM_ID"}
KNOWN_ACTIONS = {"actions/checkout@v4", "actions/upload-artifact@v4", "./.github/actions/setup-uv"}


def _run_blocks() -> list[str]:
    """Every run: script (single line or block)."""
    blocks = []
    lines = WF.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)(?:- )?run: ?(.*)$", line)
        if not m:
            continue
        if m.group(2) not in ("|", ""):
            blocks.append(m.group(2))
            continue
        indent = len(m.group(1))
        body = []
        for nxt in lines[i + 1 :]:
            if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= indent:
                break
            body.append(nxt)
        blocks.append("\n".join(body))
    return blocks


def test_triggers_are_manual_and_mobile_release_tags_only():
    on = WF[WF.index("\non:\n") : WF.index("\npermissions:")]
    assert "workflow_dispatch:" in on
    assert re.search(r"tags:\n\s+- \"mobile-v\*\"", on)
    for other in ("pull_request", "schedule", "workflow_run", "repository_dispatch", "branches:"):
        assert other not in on


def test_least_rights_and_a_github_hosted_mac():
    assert re.search(r"^permissions:\n  contents: read\n(?!  \S)", WF, re.MULTILINE)
    assert WF.count("permissions:") == 1  # no job widens it
    # ORCH-3184: GitHub's hosted Xcode 27 image; macos-latest has Xcode 26.x only
    assert re.search(r"^    runs-on: xcode-27$", WF, re.MULTILINE)
    assert "self-hosted" not in WF.split("runs-on:", 1)[1].split("\n", 1)[0]
    guard = WF.index('"${RUNNER_ENVIRONMENT:-}" != "github-hosted"')
    assert guard < WF.index("${{ secrets.")  # stops before any step gets the key
    assert re.search(r"^    timeout-minutes: \d+$", WF, re.MULTILINE)
    assert "persist-credentials: false" in WF
    assert "if: github.repository == 'severinlindenmann/orch'" in WF


def test_only_known_actions():
    used = set(re.findall(r"uses: (\S+)", WF))
    assert used <= KNOWN_ACTIONS, used - KNOWN_ACTIONS


def test_secrets_reach_the_shell_only_through_env_and_are_named_for_the_owner():
    named = set(re.findall(r"\$\{\{ secrets\.([A-Z0-9_]+) \}\}", WF))
    assert named == SECRETS
    for block in _run_blocks():
        assert "${{" not in block, block  # no expression (secret or free text) inside a script
    header = WF.split("\non:", 1)[0]
    for name in SECRETS:
        assert name in header  # the comment lists every secret the owner has to add


def test_it_runs_the_one_upload_script_and_removes_the_key():
    assert "sh mobile/scripts/testflight.sh" in WF  # R4.3: the same path as a hand upload
    assert re.search(r"- name: Remove the key\n\s+if: always\(\)\n\s+run: rm -rf \"\$RUNNER_TEMP/asc\"", WF)
    assert "umask 077" in WF


def test_it_builds_with_xcode_27_or_later():
    """ORCH-2960: macos-latest's default Xcode 26.5 built 2.0.0 (Apple ITMS-90725); App Store Connect needs the iOS 27 SDK."""
    pick = WF.index("name: Use Xcode 27 or later")
    assert pick < WF.index("sh mobile/scripts/testflight.sh \"$GITHUB_SHA\"")
    step = WF[pick : WF.index("- name:", pick + 1)]
    assert "DEVELOPER_DIR=" in step and "$1 >= 27" in step and "exit 1" in step
    script = (ROOT / "mobile" / "scripts" / "testflight.sh").read_text(encoding="utf-8")
    guard = script.index("--show-sdk-version")
    assert guard < script.index("tf-next-build.py")  # stops before a build number is taken
    assert "TF_MIN_SDK:-27" in script


def test_it_revokes_the_dev_cert_it_made():
    # ORCH-4121: each fresh Mac made a new dev cert; ten runs filled the account and R83 failed
    snap = WF.index("tf_certs.py snapshot")
    assert snap < WF.index("sh mobile/scripts/testflight.sh") < WF.index("tf_certs.py revoke-new")
    assert re.search(r"- name: Revoke the dev cert this run made\n\s+if: always\(\)\n", WF)
    assert WF.index("tf_certs.py revoke-new") < WF.index("- name: Remove the key")  # needs the key
    for block in _run_blocks():
        assert "tf_certs.py prune" not in block.split("::warning::")[0]  # the wide cleanup is by hand only


def test_the_key_comes_from_the_testflight_environment_only():
    """ORCH-5168: a hand start or a tag takes this file from any branch, so the key must not be a repository secret.

    The job names the environment that holds it; GitHub then gives the key only to the refs the environment allows.
    """
    jobs = WF.split("\njobs:\n", 1)[1]
    assert re.findall(r"^  ([\w-]+):$", jobs, re.MULTILINE) == ["upload"]  # no second job that could take the key
    head = jobs[: jobs.index("\n    steps:\n")]
    assert re.search(r"^    environment: testflight$", head, re.MULTILINE)
    readme = (ROOT / "mobile" / "scripts" / "README-testflight.md").read_text(encoding="utf-8")
    for step in ("environments/testflight", "deployment-branch-policies", "gh secret delete", "mobile-v*"):
        assert step in readme  # the owner's one-time GitHub setup stays written down


def test_the_job_with_the_key_loads_only_fixed_package_versions():
    """ORCH-5168: `uv run --with pyjwt` took whatever was newest on the day, in the job that holds the key."""
    req = "testflight-requirements.txt"
    script = (ROOT / "mobile" / "scripts" / "testflight.sh").read_text(encoding="utf-8")
    for text in (WF, script):
        assert not re.search(r"--with[ =]", text)  # no loose package beside the key
        runs = [line for line in text.splitlines() if "uv run" in line and not line.lstrip().startswith("#")]
        assert len(runs) == 2
        for line in runs:
            assert "--with-requirements" in line and req in line, line
    pins = [
        line.strip()
        for line in (ROOT / "mobile" / "scripts" / req).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    for pin in pins:
        assert re.fullmatch(r"[a-z0-9-]+==\d+(\.\d+)+", pin), pin
    assert {"pyjwt", "cryptography"} <= {pin.split("==")[0] for pin in pins}
