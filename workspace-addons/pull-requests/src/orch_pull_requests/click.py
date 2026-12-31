"""A person's Merge click while a queue group is being checked (ORCH-6770). No AI call.

The click merges at once with the person's own login. When it changes files a running group changes too, that group
could no longer merge after its checks (what is merged was checked together): on 30 Dec two green groups of five and
three pull requests were thrown away for it. So the core asks here first (`queue add <url> --on-click <commit>`). Then
the click is taken: the pull request goes in line and the queue carries the click out right after the group
(runner.move_clicked_up, merge_proved, merge_said). It is taken only when the queue can do that now; every doubt
means "not taken", and the click merges at once as before.
"""

from __future__ import annotations

import contextlib
import statistics
import time
from pathlib import Path

from orch import prwait

from . import picture, store
from .runner import _tell_ticket, admit, approved_merges, pr_key
from .store import FINISHED, MERGED, RUNNING, Refused

SHOWN = 2  # files named in the line
LATE_SECS = 24 * 3600  # a Merge older than this is never put back in line by itself
AGAIN_SECS = 600  # GitHub did not answer, or would not take it: looked at again after this long


def files_of(url: str) -> list[str] | None:
    """The files a pull request changes, read as the core waiter reads them; None: GitHub did not say."""
    return prwait.Live(url).changed_files()


def merging_groups(rows: list[dict], repo: str, base: str) -> dict[str, list[dict]]:
    """{group: its members} of the groups checked now that merge when green. Not a part of a red group that waits for
    its turn, nor a round that only checks one for its Merge card (it merges nothing, so nothing is lost)."""
    out: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("state") != RUNNING or r.get("split") or r.get("repo") != repo or r.get("base") != base:
            continue
        built = r.get("group") or r.get("held")
        if built and (not r.get("only_checked") or r.get("clicked")):  # a clicked one the queue merges itself
            out.setdefault(str(r.get("group") or r.get("taken") or r["url"]), []).append(r)
    return out


def shared_files(members: list[dict], mine: list[str], files) -> list[str]:
    """The files of the click that would make this group "behind": the waiter's own rule (prwait.run_one)."""
    group = members[0].get("group")
    got = [files(u) for u in ([group] if group else [m["url"] for m in members])]
    theirs = [f for one in got for f in one or []]
    if not theirs:
        return []
    return mine[:3] if len(mine) >= prwait.MANY_FILES else prwait.overlap(theirs, mine)


def minutes_left(rows: list[dict], members: list[dict], now: float) -> int | None:
    """About how long the group still takes, from the last groups; None when nobody can tell."""
    from .view import _finished_groups

    m = members[0]
    known = _finished_groups([r for r in rows if r.get("repo") == m["repo"] and r.get("base") == m["base"]])
    ran = picture.since(m.get("taken"), now)
    if not known or ran is None:
        return None
    left = round(statistics.median(g["mins"] for g in known[-20:]) - ran / 60)
    return left if left > 0 else None


def take(
    root: Path, gh, url: str, ticket: str | None, by: str, head: str, alive: bool, files=files_of
) -> str:
    """Take the click on `url` at commit `head` when merging it now would throw a running group away: it is in line
    after this, and the line for the person comes back. "" : not taken, nothing was changed."""
    rows = store.read(root)
    repo = store.parse_url(url)[0]
    if not alive or picture.paused_words(root) or not any(r.get("state") == RUNNING for r in rows):
        return ""
    v = gh.pr(url)
    if v is None or v.get("headRefOid") != head:
        return ""
    base, now = str(v.get("baseRefName") or ""), time.time()
    if picture.block_now(store.blocks(root), repo, base, now):
        return ""
    old = store.find(rows, url)
    groups = {k: m for k, m in merging_groups(rows, repo, base).items() if url not in [r["url"] for r in m]}
    mine = files(url) if groups else None
    if not mine:
        return ""
    hit = {k: got for k, m in groups.items() if (got := shared_files(m, mine, files))}
    if not hit:
        return ""
    try:
        seen = {} if old and old.get("state") not in FINISHED else admit(root, gh, url)
    except Refused:  # closed, another base, a login the queue is not: the person's own click still can
        return ""
    # only checked until the click is written down (runner.approved_merges): this line alone never merges it
    store.add(root, url, ticket, by, move=True, check_only=True, **seen)
    names = list(dict.fromkeys(f for got in hit.values() for f in got))
    shown = ", ".join(names[:SHOWN]) + (f" and {len(names) - SHOWN} more" if len(names) > SHOWN else "")
    left = [n for k in hit if (n := minutes_left(rows, groups[k], now)) is not None]
    until = f" (about {max(left)} min left)" if left else ""
    line = (
        f"Your Merge is taken: {url} goes in right after the group the merge queue is checking now{until}, because "
        f"it touches what that group changes ({shown}). If that group merges, the queue checks yours once on top of it, then merges it "
        "by itself. Nothing more to press."
    )
    # the reference says it at once; the runner says it again when its turn comes
    with contextlib.suppress(Exception):
        from orch import tickets

        if ticket:
            tickets.ref_set(root, ticket, url, "next to merge", by)
    return line


def put_back(root: Path, gh, seen: dict, now: float, log=print) -> tuple[list[str], set[str]]:
    """A Merge answered after the queue had let the pull request go (its own group was green, the line ended with
    "a person merges it with the Merge card") only records the answer: put it in line again, so the queue carries
    the click out. Only checked there: it merges on nothing but the recorded click (approved_merges). Put in once
    per click (`seen`, the watcher's memory); what could not be added for now is tried again. An entry that ended
    after the click is the queue's own verdict on it, or a person taking it out, and stays, except one that left
    for its Merge card (`for_card`: the click came while the round ended). (the urls put in line, the keys of
    `seen` to keep)"""
    from orch import ticketindex

    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - LATE_SECS))
    added: list[str] = []
    keep = {k for k, v in seen.items() if k.startswith("click:") and str(v.get("at") or "") >= since}

    def fresh(q: dict) -> bool:
        return str(q.get("answered_at") or "") >= since and bool((q.get("action") or {}).get("merge"))

    # the index first: reading every ticket each minute is only worth it when a Merge card was answered lately
    lately = ticketindex.load_where(root, lambda r: str(r.get("updated_at") or "") >= since)
    if not any(fresh(q) for t in lately for q in t.get("questions") or [] if isinstance(q, dict)):
        return added, keep
    rows = store.read(root)
    for url_key, said in (approved_merges(root) or {}).items():
        if said["at"] < since:
            continue
        repo, number = url_key.rsplit("#", 1)
        url = f"https://github.com/{repo}/pull/{number}"
        mine = [r for r in rows if pr_key(r.get("url") or "") == url_key]
        row = next((r for r in mine if r.get("state") not in FINISHED), mine[-1] if mine else None)
        if row and (
            row.get("state") not in FINISHED
            or row.get("state") == MERGED
            or (not row.get("for_card") and str(row.get("ended") or "") > said["at"])
        ):
            continue
        memo = f"click:{url_key}"
        keep.add(memo)
        was = seen.get(memo) or {}
        if was.get("at") != said["at"]:
            was = {"at": said["at"]}
        if was.get("done") or now < float(was.get("after") or 0):
            continue
        url = row["url"] if row else url
        seen[memo] = {**was, "after": now + AGAIN_SECS}
        v = gh.pr(url)
        if v is None:
            continue
        if v.get("state") != "OPEN" or v.get("headRefOid") != said["head"]:
            seen[memo] = {
                **was,
                "done": True,
            }  # merged by the click itself, closed, or a commit nobody said yes to
            continue
        try:
            got = admit(root, gh, url)
        except Refused as e:
            line = f"The Merge on {said['card']} could not go in the merge queue: {str(e).rstrip('.')}."
            if was.get("said") != line:  # once per reason
                log(line)
                _tell_ticket(root, said["ticket"], url, line, "", merged=False)
                seen[memo] = {**seen[memo], "said": line}
            continue
        seen[memo] = {**was, "done": True}
        store.add(root, url, said["ticket"], said["by"], move=True, check_only=True, **got)
        log(f"{url} is in the merge queue again: {said['by']} said Merge on {said['card']}.")
        added.append(url)
    return added, keep
