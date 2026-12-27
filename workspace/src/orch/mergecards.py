"""ORCH-4722: an open Merge card (orch ask --link --open PR --merge) is outdated once its pull request got a
new commit: its click could only fail. orch replaces it by itself with the same card for the new commit,
once the checks of that commit have passed (so several pushes make one new card); nobody has to ask a
helper for it. The person still clicks Merge, on exactly the version the new card shows. A release card
is left alone (review.tend_releases may merge it without a click, so only a helper makes one). Called by
the detached look at the pull requests (stuck.look).
"""

from __future__ import annotations

import json
from pathlib import Path

from orch import ghmerge, history, tickets
from orch.errors import Refused

NEW_COMMIT = "The pull request has a new commit; a new card replaces this one."
SINCE = "New commits came after the first card; its checks have passed."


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
    from orch import cli_review, review

    head = seen.get("head")
    if seen.get("state") != "OPEN" or seen.get("green") is not True or head == q["action"].get("head"):
        return False
    if not history.asked_here(root, {"id": tid}, q):  # before GitHub is read or a card is prepared
        return False
    try:
        info = ghmerge.summary(url, head)
        if info is None:  # GitHub did not answer, or yet another commit came: the next look tries again
            return False
        wf = ghmerge.workflow_check(url, head, must_read=True)  # not readable: no card without its warning
        new = {**q["card"], "preview": cli_review.merge_preview(root, url, head, info, wf)}
        new["why"] = cli_review.MERGE_WHY[bool(wf)]  # orch's own reason, never the helper's old one
        cli_review.say_approval(new, url, head, wf)
        card, shown = review.prepare_card(root, tid, new)
        links = [x for x in q.get("links") or [] if x.get("label") != cli_review.WORKFLOW_LINK]
        kept = {k: q[k] for k in ("group", "if_wait") if q.get(k)}
        if cids := tickets.checks_of(q):
            steps = {str(c.get("id")) for c in tickets.load(root, tid).get("checklist") or []}
            kept["check"] = [c for c in cids if c in steps or f"c{c}" in steps]  # a removed step is let go
        if str(q.get("due") or "") > tickets.now():  # a passed one is refused
            kept["due"] = q["due"]
        tickets.ask(
            root,
            tid,
            q["text"],
            q.get("options"),
            None,
            q.get("asked_by") or "agent:orch",  # the answer goes to the helper that asked
            action=json.dumps({**q["action"], "head": head}),
            card=card,
            shown=shown,
            facts=[SINCE],
            links=cli_review.merge_links(links, url, wf) or None,
            instead_of=(q["id"], tickets.question_digest(q), NEW_COMMIT),
            **kept,
        )
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return False  # not readable now, answered or changed meanwhile: nothing was written
    return True
