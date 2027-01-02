"""A claim or lock held by a process that is gone. The process start time is compared, not only the pid."""

from orch.diag_checks import data, verdict

NAME = "dead_lock_holder"
FIX = "If no orch command is running, delete the lock file named here, then run orch doctor again."
CLAIM_FIX = (
    "Free it now with: orch run release {tid} (orch also does this by itself a day after the helper ended)."
)


def check(snap):
    locks = data(snap, "locks").get("locks")
    run_recs = data(snap, "runs").get("runs") or {}
    if locks is None:
        return verdict(NAME, "cannot_check", "locks were not collected")
    bad, claims = [], []
    for lk in locks:
        if lk.get("holder_dead"):
            bad.append(
                f"{lk['path']}: held by pid {lk.get('holder_pid')} (started {lk.get('holder_start')}), gone"
            )
    for tid, r in run_recs.items():
        if r.get("pid") and r.get("process") == "dead" and not r.get("elsewhere"):
            claims.append(tid)
            bad.append(
                f"claim of {tid} run {r['run']} - pid {r['pid']} (started {r.get('pid_started')}) is gone"
            )
    if bad:
        got = verdict(NAME, "problem", "a lock or claim is held by a process that no longer exists", bad)
        if claims and len(claims) == len(bad):  # the one line shows the first: its own next step
            got["fix"] = CLAIM_FIX.format(tid=claims[0])
        return got
    return verdict(NAME, "ok", f"{len(locks)} lock file(s), none held by a dead process")
