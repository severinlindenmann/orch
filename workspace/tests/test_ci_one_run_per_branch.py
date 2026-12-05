"""One branch never runs the full CI twice at once (ORCH-3112).

On 3 Dec a manual full run and the pull request run of one branch started within 5 s, about 30 jobs each,
and 67 jobs waited for a machine. The two `concurrency` lines of ci.yml are worked out here for every kind of
run, with a small reader for the GitHub expressions they use (&&, ||, !, ==, !=, >, format, startsWith).
"""

import re
from pathlib import Path

CI = (Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
REPO = "severinlindenmann/orch"


def _expr(key):
    return re.search(rf"^  {key}: (?:ci-)?\$\{{\{{ (.+) \}}\}}$", CI, re.M).group(1)


def _value(expr, ctx):
    def lookup(path):
        node = ctx
        for part in path.split(".")[1:]:
            node = node.get(part) if isinstance(node, dict) else None
        return node

    py = re.sub(r"github(?:\.\w+)+", lambda m: f"lookup({m.group(0)!r})", expr)
    py = py.replace("&&", " and ").replace("||", " or ")
    py = re.sub(r"!(?!=)", " not ", py)
    names = {
        "lookup": lookup,
        "format": lambda text, *args: text.format(*args),
        "startsWith": lambda text, start: str(text or "").startswith(start),
    }
    return eval(py, {"__builtins__": {}}, names)  # noqa: S307 - our own workflow file, read in a test


def run(event, *, branch="", action="", number=None, fork=False, attempt=1, run_id=1, sha="s1"):
    """(group, cancels the run before it) of one ci run."""
    ctx = {"event_name": event, "run_attempt": attempt, "run_id": run_id, "sha": sha, "repository": REPO}
    if event == "pull_request":
        head = {"repo": {"full_name": "someone/orch" if fork else REPO}}
        ctx |= {"head_ref": branch, "ref": f"refs/pull/{number}/merge", "ref_type": "branch"}
        ctx["event"] = {"action": action, "pull_request": {"number": number, "head": head}}
    else:
        ctx |= {"head_ref": "", "ref": f"refs/heads/{branch}", "ref_name": branch, "ref_type": "branch"}
        ctx["event"] = {}
    return "ci-" + str(_value(_expr("group"), ctx)), bool(_value(_expr("cancel-in-progress"), ctx))


BR = "copilot/orch-2748-relay-connect-token"


def test_a_manual_run_and_the_pull_request_run_of_one_branch_share_a_group():
    manual, _ = run("workflow_dispatch", branch=BR, run_id=47075115721)
    opened, _ = run("pull_request", branch=BR, action="opened", number=3850, run_id=47075130428)
    assert manual == opened == f"ci-branch-{BR}"
    assert run("workflow_dispatch", branch=BR, run_id=2)[0] == manual  # two manual runs neither


def test_opening_the_pull_request_never_throws_a_running_manual_run_away():
    # 3 Dec order: the manual full run first, the pull request 5 s later; the pull request run waits
    assert run("pull_request", branch=BR, action="opened", number=3850)[1] is False
    assert run("pull_request", branch=BR, action="ready_for_review", number=3850)[1] is False
    # the other order: the manual run waits for the pull request's quick run, which keeps its checks
    assert run("workflow_dispatch", branch=BR)[1] is False


def test_new_commits_cancel_the_older_run_of_the_branch():
    assert run("pull_request", branch=BR, action="synchronize", number=3850) == (f"ci-branch-{BR}", True)
    assert run("pull_request", branch=BR, action="reopened", number=3850) == (f"ci-branch-{BR}", True)


def test_other_branches_never_share_a_group():
    assert run("workflow_dispatch", branch="copilot/a")[0] != run("workflow_dispatch", branch="copilot/b")[0]
    one = run("pull_request", branch="copilot/a", action="opened", number=1)[0]
    assert one != run("pull_request", branch="copilot/b", action="opened", number=2)[0]


def test_queue_groups_develop_and_main_are_as_before():
    # a queue group: one group per pull request number, a new push cancels its older run
    queue = "orch-queue/develop-1796434411-505a95"
    for action in ("opened", "synchronize"):
        assert run("pull_request", branch=queue, action=action, number=4064) == ("ci-4064", True)
    # a pull request from a fork: its branch name is not ours to trust, so the number as before
    assert run("pull_request", branch=BR, action="opened", number=7, fork=True) == ("ci-7", True)
    # a push to develop: one group per commit, never cancelled, never cancelling
    assert run("push", branch="develop", sha="abc") == ("ci-develop-abc", False)
    assert run("push", branch="develop", sha="def")[0] != run("push", branch="develop", sha="abc")[0]
    assert run("push", branch="main") == ("ci-push-refs/heads/main", True)
    # manual and nightly runs on develop or main: a group of their own, never cancelling
    for branch in ("develop", "main"):
        assert run("workflow_dispatch", branch=branch, run_id=5) == ("ci-workflow_dispatch-5", False)
        assert run("workflow_dispatch", branch=branch, run_id=6)[0] == "ci-workflow_dispatch-6"
    assert run("schedule", branch="develop", run_id=9) == ("ci-schedule-9", False)


def test_a_rerun_keeps_a_group_of_its_own_and_cancels_nothing():
    for event, extra in (
        ("pull_request", {"action": "synchronize", "number": 3850}),
        ("workflow_dispatch", {}),
    ):
        assert run(event, branch=BR, attempt=2, run_id=77, **extra) == ("ci-rerun-77", False)
