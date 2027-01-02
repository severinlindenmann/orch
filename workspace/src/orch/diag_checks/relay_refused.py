"""ORCH-3012: the relay answers, but it refused the same kind of send again and again.

Apart from `relay_unreachable` on purpose: a refusal ("No such chat.") means the relay works
and said no, so a report must not call it unreachable. The evidence names what was refused and the relay's
own words."""

from collections import Counter

from orch.diag_checks import data, verdict
from orch.diag_checks.relay_unreachable import FAILS, refused, send_failures

NAME = "relay_refused"
FIX = "The relay works and said no to these sends. If it goes on, report the problem."
SHOWN = 3  # refusal kinds named in the evidence


def _kind(kv: dict) -> str:
    what = " ".join(str(kv.get("what") or "a send").split()[:6])
    return f"{what}: {kv.get('why') or kv.get('reason') or 'refused'}"[:160]


def check(snap):
    queues = data(snap, "queues")
    if "relay_outbox" not in queues:
        if queues:
            return None  # the relay is off: nothing to check, nothing to show
        return verdict(NAME, "cannot_check", "queues were not collected")
    no = [kv for kv in send_failures(snap) if refused(kv)]
    if len(no) >= FAILS:
        kinds = Counter(_kind(kv) for kv in no).most_common(SHOWN)
        return verdict(
            NAME,
            "problem",
            "the relay answers but refused some sends",
            # one line: orch doctor shows only the first
            [f"{len(no)} refused: " + "; ".join(f"{c}x {k.rstrip('.')}" for k, c in kinds) + "."],
        )
    return verdict(NAME, "ok", f"the relay refused {len(no)} send(s)" if no else "the relay refused no send")
