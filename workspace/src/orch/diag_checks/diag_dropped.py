"""The debug log itself lost events, so what is shown may be incomplete.

Only lines the log could not write are a problem (a failed write, no folder, the hider off). Events left out
because one source went over the log's own budget (1200 a minute, 60 MB a day) are the limit doing its job:
nothing is broken and a person can do nothing about it, so they are named in the fact and never counted as a
thing to fix (ORCH-3152: quick page reloads made doctor say "1 thing to fix").

Only losses of the last hour (or of this process) are a problem: older ones are named in the fact, so a
burst in the morning does not keep the check red all day."""

from orch.diag_checks import data, verdict

NAME = "diag_dropped"


def check(snap):
    d = data(snap, "diag")
    if not d:
        return verdict(NAME, "cannot_check", "the debug log state was not collected")
    recent = d.get("lost_last_hour", 0) + d.get("lost_in_this_process", 0)
    last = d.get("last_lost_at")  # None while the losses are only counted in this process
    if recent:
        return verdict(
            NAME,
            "problem",
            "debug log events were dropped: the picture may have holes",
            [f"{recent} dropped in the last hour" + (f", last {last}" if last else "")],
        )
    over = (
        d.get("dropped_last_hour", 0)
        + d.get("dropped_in_this_process", 0)
        - d.get("lost_last_hour", 0)
        - d.get("lost_in_this_process", 0)
    )
    limit = ""
    if over > 0:
        limit = f"; {over} over the log's own limit were left out at a busy time, nothing to do"
    earlier = d.get("lost_events_24h", 0)
    if earlier:
        return verdict(
            NAME,
            "ok",
            f"no debug log event dropped in the last hour ({earlier} earlier today, last {last}){limit}",
        )
    if limit:
        return verdict(NAME, "ok", "no debug log event was lost" + limit)
    return verdict(NAME, "ok", "no debug log event was dropped")
