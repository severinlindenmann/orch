"""ORCH-4722: an open Merge card (orch ask --link --open PR --merge) is outdated once its pull request got a
new commit: its click could only fail. orch replaces it by itself with the same card for the new commit,
once the checks of that commit have passed (so several pushes make one new card); nobody has to ask a
helper for it. The person still clicks Merge, on exactly the version the new card shows. A release card
is left alone (review.tend_releases may merge it without a click, so only a helper makes one). Called by
the detached look at the pull requests (stuck.look).

ORCH-6658: the new commit has run only its own checks, so the new card says just that and never carries the
merge queue's "checked green in its own queue group" over. The new version is put in the merge queue for that
full check (a pull request with a Merge card is only checked there, never merged by the queue); when its group
is green the queue replaces the card once more (`checked`).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from orch import ghmerge, history, mergequeue, procs, tickets
from orch.errors import Refused

NEW_COMMIT = "The pull request has a new commit; a new card replaces this one."
CHECKED_COMMIT = "The merge queue checked this version; a new card replaces this one."
SINCE = "New commits came after the first card; its checks have passed."
# the queue's own question says CLAIM about the version it proved; a version no group ran says LIGHT instead
CLAIM = "It was checked green in its own queue group."
LIGHT = "Only this version's own checks ran."
NO_FULL_CHECK = "New commits: only this version's own checks ran, not a full check."
# true also when its group is red or waits: only a green group brings a card that says it passed
ASKED = "A full check was asked of the merge queue. Until a new card says it passed, it has not."
NOT_RUNNING = "No full check is running. A helper can add the pull request to the merge queue for one."
NO_QUEUE = "This workspace has no merge queue that could run a full check."
QUEUE_CHECKED = "The merge queue checked this version green in its own queue group."
# the words of `queue add` when a group of its own was green on this very commit already
ALREADY = "was checked green in its own queue group already"


def open_cards(tickets_: list[dict]) -> list[tuple[str, dict, str]]:
    """(ticket id, question, pull request) for every open Merge card that is no release card."""
    from orch import review

    out = []
    for t in tickets_:
        if t.get("status") in ("done", "dropped"):
            continue
        for q in t.get("questions") or []:
            if not isinstance(q, dict) or q.get("answer") is not None:
                continue
            url = review.merge_url(q)
            if url is not None and q["action"].get("release") is not True:
                out.append((t["id"], q, url))
    return out


def renew(root: Path, tid: str, q: dict, url: str, seen: dict) -> bool:
    """Replace the card when GitHub (`seen`, ghmerge.checks) shows a newer commit with green checks. The new
    card takes the old one's place in one write, so there is always exactly one. What the helper said about
    the old commit (its reason, suggestion and facts) is not repeated for the new one.
    With sync on, only a card asked on this computer is renewed (history.asked_here): the new card counts
    as asked here, so renewing one that arrived through sync would vouch for it. tickets.ask checks it again
    under the ticket lock."""
    head = seen.get("head")
    if seen.get("state") != "OPEN" or seen.get("green") is not True or head == q["action"].get("head"):
        return False
    if not history.asked_here(root, {"id": tid}, q):  # before GitHub is read or a card is prepared
        return False

    def words() -> tuple[str, list[str]]:
        # asked for only once the new card is ready to be written: one full check for one new card
        full = _ask_full_check(root, tid, url)
        if full == ALREADY:
            return q["text"].replace(LIGHT, CLAIM), [SINCE, QUEUE_CHECKED]
        return q["text"].replace(CLAIM, LIGHT), [NO_FULL_CHECK, full]

    return _replace(root, tid, q, url, head, words, NEW_COMMIT)


def checked(root: Path, url: str, head: str) -> None:
    """The merge queue's own group was green on `head` (called by the queue): every open Merge card of the
    pull request that shows an older commit, or says no full check ran, is replaced by one that says it was
    checked. A card a helper asked for this very commit stays as it is. One that cannot be written now stays
    too; the next look at the pull requests renews it (renew)."""
    for tid, q, card_url in open_cards(tickets.list_all(root)):
        if card_url.lower() != url.lower():
            continue
        if q["action"].get("head") == head and NO_FULL_CHECK not in (q.get("facts") or []):
            continue
        if history.asked_here(root, {"id": tid}, q):
            words = (q["text"].replace(LIGHT, CLAIM), [QUEUE_CHECKED])
            _replace(root, tid, q, url, head, lambda w=words: w, CHECKED_COMMIT)


def _ask_full_check(root: Path, tid: str, url: str) -> str:
    """Put the pull request in the merge queue, which only checks one that has a Merge card. The line the new
    card says about it, or ALREADY when a group of its own was green on this commit."""
    try:
        # --check-only: said outright, so a card answered before the add is in line never lets the queue merge.
        # A queue too old to know it refuses, and nothing is added
        argv = [*mergequeue.Queue(root).add_args(url, tid), "--check-only"]
    except Refused:
        return NO_QUEUE
    try:
        r = subprocess.run(
            procs.orch_python_argv(*argv),
            cwd=root,
            env={**os.environ, "ORCH_ROOT": str(root)},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return NOT_RUNNING
    if r.returncode == 0:
        return ASKED
    return ALREADY if ALREADY in (r.stderr or "") else NOT_RUNNING


def _replace(root: Path, tid: str, q: dict, url: str, head: str, words, why: str) -> bool:
    """The card `q` again for `head`, with the question and facts `words()` gives, in the old one's place.
    False: nothing was written."""
    from orch import cli_review, review

    try:
        info = ghmerge.summary(url, head)
        if info is None:  # GitHub did not answer, or yet another commit came: the next look tries again
            return False
        wf = ghmerge.workflow_check(url, head, must_read=True)  # not readable: no card without its warning
        new = {**q["card"], "preview": cli_review.merge_preview(root, url, head, info, wf)}
        new["why"] = cli_review.MERGE_WHY[bool(wf)]  # orch's own reason, never the helper's old one
        cli_review.say_review(new, url, head, wf)
        card, shown = review.prepare_card(root, tid, new)
        links = [x for x in q.get("links") or [] if x.get("label") != cli_review.WORKFLOW_LINK]
        kept = {k: q[k] for k in ("group", "if_wait") if q.get(k)}
        if cids := tickets.checks_of(q):
            steps = {str(c.get("id")) for c in tickets.load(root, tid).get("checklist") or []}
            kept["check"] = [c for c in cids if c in steps or f"c{c}" in steps]  # a removed step is let go
        if str(q.get("due") or "") > tickets.now():  # a passed one is refused
            kept["due"] = q["due"]
        text, facts = words()
        tickets.ask(
            root,
            tid,
            text,
            q.get("options"),
            None,
            q.get("asked_by") or "agent:orch",  # the answer goes to the helper that asked
            action=json.dumps({**q["action"], "head": head}),
            card=card,
            shown=shown,
            facts=facts,
            links=cli_review.merge_links(links, url, wf) or None,
            instead_of=(q["id"], tickets.question_digest(q), why),
            **kept,
        )
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return False  # not readable now, answered or changed meanwhile: nothing was written
    return True
