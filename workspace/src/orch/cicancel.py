"""A CI run that was only called off (ORCH-6436).

Every job that is not green was cancelled, no step of it failed, and GitHub's note on it says who or what
cancelled it. Such a run is not red: no second try, no red ticket. A release's test runs are dropped and the
next pass takes the newest green develop; the same commit cancelled twice waits for develop to move. A job
stopped at its time limit, a lost runner, a missing note and a run the release keeper gave up on as hung
(cihang.gave_up) stay red.
"""

from __future__ import annotations

import re
import subprocess

from orch.errors import Refused

# GitHub's note on a job somebody (or a newer run) called off; a time limit or a lost runner says otherwise
CALLED_OFF_RE = re.compile(r"run was canceled by @|higher priority waiting request", re.I)


def called_off(w, job_id) -> bool | None:
    """GitHub's note on the job's check run says the run was cancelled; None when GitHub gave no answer."""
    if w.sim is not None:
        return str(job_id) in {str(x) for x in w.sim.get("called_off", [])}
    try:
        notes = w._gh_json(["api", f"repos/{w.cfg.repo}/check-runs/{int(job_id)}/annotations"])
    except (Refused, ValueError, TypeError, subprocess.TimeoutExpired):
        return None
    return any(CALLED_OFF_RE.search(str(a.get("message") or "")) for a in notes or [])


def only_called_off(w, bad: list[dict]) -> bool | None:
    """True when every one of these not-green jobs was cancelled with no failed step; None when GitHub did not
    say. What the job list shows is judged for every job before any note is read, so a failed job is red even
    when GitHub gives no notes."""
    for j in bad:
        steps = j.get("steps") or []
        if j.get("conclusion") != "cancelled" or any(s.get("conclusion") == "failure" for s in steps):
            return False
        if not j.get("databaseId"):
            return False
    for j in bad:
        off = called_off(w, j["databaseId"])
        if not off:
            return off
    return True


def drop_release(w, st: dict, role: str, rel: dict, names: list[str]) -> list[str]:
    """A release whose test runs were only cancelled: dropped without a red ticket. The next pass takes the
    newest green develop; the same commit a second time waits for develop to move."""
    st["release"] = None
    w.drop_test_branch(rel.get("test_branch"))
    sha = rel["sha"]
    head = f"release {rel['n']}: {', '.join(names)} on {sha[:8]} cancelled, not red"
    if st.get("cancelled_sha") != sha:
        st["cancelled_sha"] = sha
        return [f"{head}; the next pass takes the newest green develop"]
    st["skip_sha"] = sha
    line = f"{head} for the second time; this commit is not tested again, waiting for develop to move"
    w.note(role, line)
    return [line]
