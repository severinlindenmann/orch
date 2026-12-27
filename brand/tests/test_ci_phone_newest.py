"""After a merge only the newest full phone suite waits, and a replaced one turns nothing red (ORCH-6346).

`ci.yml` puts the `mobile` call of every develop push into one group: the running suite ends, the newest waits and
replaces the one that waited. GitHub cancels the replaced call without one step (tried on a throwaway branch, run
52083200995: the job `mobile / build`, cancelled, no steps). The final check's own script runs here with a stand-in `gh`;
the release keeper's half is in workspace/tests/test_releasekeeper.py.
"""

import json
import re
import subprocess
import sys
import textwrap

import pytest
from test_ci_one_run_per_branch import CI, _value

JOB = re.search(
    r"^  mobile:\n(.*?)(?=^  [\w-]+:\n)", CI, re.MULTILINE | re.DOTALL
).group(1)
LAST = CI[CI.rindex("\n    needs: [") :]  # the roll-up job, the last one
SCRIPT = textwrap.dedent(
    LAST.split("python3 - <<'PY'\n", 1)[1].split("\n          PY", 1)[0]
)


def group(event, ref="refs/heads/develop", run_id=1, attempt=1):
    expr = re.search(r"^      group: \$\{\{ (.+) \}\}$", JOB, re.MULTILINE).group(1)
    ctx = {"event_name": event, "ref": ref, "run_id": run_id, "run_attempt": attempt}
    return _value(expr, ctx)


def test_develop_pushes_share_one_group_and_the_running_suite_ends():
    assert group("push", run_id=1) == group("push", run_id=2) == "ci-mobile-develop"
    assert "\n      cancel-in-progress: false\n" in JOB


@pytest.mark.parametrize(
    "event,ref",
    [
        ("schedule", "refs/heads/develop"),
        (
            "workflow_dispatch",
            "refs/heads/develop",
        ),  # the nightly and the release check
        ("workflow_dispatch", "refs/heads/release/next"),
        (
            "pull_request",
            "refs/pull/7/merge",
        ),  # the smoke set, and a release pull request
        ("push", "refs/heads/main"),
    ],
)
def test_every_other_run_keeps_a_group_of_its_own(event, ref):
    assert group(event, ref, run_id=1) != group(event, ref, run_id=2)
    assert "develop" not in group(event, ref)


def test_a_rerun_neither_replaces_nor_is_replaced():
    assert group("push", run_id=9, attempt=2) == "ci-mobile-9"


def test_the_phone_suite_asks_for_its_turn_without_waiting_for_the_route():
    assert "\n    needs: changes\n" in JOB and "needs.route" not in JOB


def test_nightly_and_release_check_still_run_the_full_suite():
    cond = re.search(r"^    if: (.+)$", JOB, re.MULTILINE).group(1)
    assert "github.event_name == 'schedule' || inputs.nightly" in cond
    assert "needs.changes.outputs.queue != 'true'" in cond


def final_check(
    tmp_path,
    jobs,
    *,
    mobile="cancelled",
    event="push",
    ref="refs/heads/develop",
    gh_ok=True,
    **more,
):
    """(exit code, what it printed) of the final check's script, with `jobs` as the run's job list."""
    needs = {"changes": {"result": "success"}, "mobile": {"result": mobile}, **more}
    (tmp_path / "needs.json").write_text(json.dumps(needs), encoding="utf-8")
    fake = tmp_path / "fake.py"
    lines = "".join(json.dumps(j) + "\n" for j in jobs)
    fake.write_text(
        "import subprocess, types\n"
        "def run(cmd, **kw):\n"
        f"    if not {gh_ok!r}:\n"
        "        raise subprocess.CalledProcessError(1, cmd)\n"
        f"    return types.SimpleNamespace(stdout={lines!r})\n"
        "subprocess.run = run\n",
        encoding="utf-8",
    )
    env = {
        "GITHUB_EVENT_NAME": event,
        "GITHUB_REF": ref,
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_RUN_ID": "1",
        "GITHUB_RUN_ATTEMPT": "1",
        "SYSTEMROOT": "C:\\Windows",
    }
    code = f"exec(open({str(fake)!r}).read())\n{SCRIPT}"
    p = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert not p.stderr, p.stderr
    return p.returncode, p.stdout


def j(name, conclusion="cancelled", steps=0):
    return {"name": name, "conclusion": conclusion, "steps": steps}


REPLACED = [j("brand", "success", 6), j("mobile / build")]


def test_a_replaced_phone_suite_does_not_turn_the_older_push_red(tmp_path):
    code, out = final_check(tmp_path, REPLACED)
    assert code == 0 and "another push to develop took the phone suite's turn" in out


@pytest.mark.parametrize(
    "jobs,how",
    [
        (
            [j("mobile / build", "success", 9), j("mobile / test (1/2)", steps=4)],
            {},
        ),  # it had started
        (REPLACED, {"gh_ok": False}),  # GitHub did not answer
        ([j("brand", "success", 6)], {}),  # no phone job listed
        (REPLACED, {"event": "workflow_dispatch"}),  # the release check
        (REPLACED, {"ref": "refs/heads/main"}),
        (REPLACED, {"mobile": "failure"}),
        (
            REPLACED,
            {"relay": {"result": "cancelled"}},
        ),  # another cancelled job stays bad
    ],
)
def test_every_other_cancelled_or_failed_run_stays_red(tmp_path, jobs, how):
    assert final_check(tmp_path, jobs, **how)[0] == 1


def test_the_final_check_may_read_its_own_run():
    assert "      actions: read" in LAST
    assert "GH_TOKEN: ${{ github.token }}" in LAST
