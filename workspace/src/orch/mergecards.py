"""ORCH-4722: an open Merge card (orch ask --link --open PR --merge) is outdated once its pull request got a
new commit: its click could only fail. orch replaces it by itself with the same card for the new commit,
once the checks of that commit have passed (so several pushes make one new card); nobody has to ask a
helper for it. The person still clicks Merge, on exactly the version the new card shows. A release card
is left alone (review.tend_releases may merge it without a click, so only a helper makes one). Called by
the detached look at the pull requests (stuck.look).
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

from orch import ghmerge, tickets
from orch.errors import Refused

NEW_COMMIT = "The pull request has a new commit; a new card replaces this one."
NO_NEW_CARD = "The Merge card of {url} was outdated and a new one could not be made: ask again with orch ask."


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
    """Replace the card when GitHub (`seen`, ghmerge.checks) shows a newer commit with green checks.
    Everything is read and prepared first, so a card never goes away without its successor being ready."""
    from orch import cli_review, review

    head = seen.get("head")
    if seen.get("state") != "OPEN" or seen.get("green") is not True or head == q["action"].get("head"):
        return False
    info = ghmerge.summary(url, head)
    if info is None:  # GitHub did not answer, or yet another commit came: the next look tries again
        return False
    by = q.get("asked_by") or "agent:orch"
    try:
        wf = ghmerge.workflow_check(url, head)
        new = {**q["card"], "preview": cli_review.merge_preview(root, url, head, info, wf)}
        card, shown = review.prepare_card(root, tid, new)
        tickets.take_back(root, tid, q["id"], NEW_COMMIT, by, None, tickets.question_digest(q))
    except (Refused, OSError, ValueError):
        return False  # answered, changed or not readable now: nothing was touched
    try:
        tickets.ask(
            root,
            tid,
            q["text"],
            q.get("options"),
            q.get("recommended"),
            by,
            action=json.dumps({**q["action"], "head": head}),
            card=card,
            shown=shown,
            **{k: q[k] for k in ("group", "links", "if_wait", "facts") if q.get(k)},
            **(
                {"due": q["due"]} if str(q.get("due") or "") > tickets.now() else {}
            ),  # a passed one is refused
        )
    except (Refused, OSError, ValueError):
        with contextlib.suppress(Refused, OSError):
            tickets.log(root, tid, NO_NEW_CARD.format(url=url), "orch")
        return False
    return True
