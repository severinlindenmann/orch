"""Phone messages wait in the outbox, or sends failed: the relay is not reachable, or it answers and refuses.

A refusal (the relay answered 4xx, other than 408/429) is not "not reachable": it is named apart, with what
was refused and the relay's own words, so a report does not call the relay down while it works (ORCH-3001)."""

from collections import Counter

from orch.diag_checks import data, verdict

NAME = "relay_unreachable"
STUCK_S = 10 * 60
FAILS = 3
SHOWN = 3  # refusal kinds named in the evidence


def _refused(kv: dict) -> bool:
    status = kv.get("status")
    return isinstance(status, int) and 400 <= status < 500 and status not in (408, 429)


def _kind(kv: dict) -> str:
    what = " ".join(str(kv.get("what") or "a send").split()[:6])
    return f"{what}: {kv.get('why') or kv.get('reason') or 'refused'}"[:160]


def check(snap):
    q = data(snap, "queues").get("relay_outbox")
    if q is None:
        if data(snap, "queues"):
            return None  # the optional part is off: nothing to check, nothing to show
        return verdict(NAME, "cannot_check", "queues were not collected")
    bad = []
    if q.get("problem"):
        bad.append(f"outbox problem: {q['problem']}")
    if q.get("oldest_age_s") is not None and q["oldest_age_s"] > STUCK_S:
        bad.append(f"{q['count']} message(s) waiting, the oldest for {int(q['oldest_age_s'] // 60)} min")
    fails = [e.get("kv") or {} for e in snap["events"] if e.get("ev") == "relay.send_failed"]
    refused = [kv for kv in fails if _refused(kv)]
    n = len(fails) - len(refused)
    if n >= FAILS:
        bad.append(f"{n} send failures in the log")
    if bad:
        return verdict(NAME, "problem", "the relay is not taking messages", bad)
    if len(refused) >= FAILS:
        kinds = Counter(_kind(kv) for kv in refused).most_common(SHOWN)
        return verdict(
            NAME,
            "problem",
            "the relay answers but refused some sends",
            [f"{len(refused)} refused"] + [f"{c}x {k}" for k, c in kinds],
        )
    return verdict(NAME, "ok", f"{q.get('count', 0)} message(s) in the outbox, none stuck")
