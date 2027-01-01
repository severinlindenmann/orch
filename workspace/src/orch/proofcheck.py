"""ORCH-4329 (owner picked plan A on ORCH-3588, Part C): the proof check before Review.

Stage 1, a program (no AI), runs when a helper moves its ticket to Review (or Done): it finds the kind of
work, checks the must-proofs of that kind (the workspace's own list, else orch's
defaults below), that every part of Done when has
evidence as on the Review card (ORCH-4425) and that visual work shows its result (ORCH-4328,
`pictures.check`). The points go on the ticket (`proof_check`) and on its Review card ("Evidence check: 4
of 4 shown").

A must-proof that is missing sends the work back to the helper at once (the move is refused with the list).
Send-backs share ONE counter with the Reviewer, its second look and the Auto Reviewer (`reviewer.rounds`): at
most two rounds in all, then the ticket goes to Review with the missing points marked, never blocked. A point
the helper cannot fix (no picture possible: `--no-picture`) is marked, it does not burn a round.

Only what a program can see counts as a must: a linked pull request, a check that ran (`--command`, `orch
check record`), a file or link, a picture of the result. "Also" points are shown and never send anything back;
nor do the must-proofs of a kind guessed only from the ticket's words (campaign, data, ...): they show as
missing.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

from orch import pictures

# the fixed proof words (a workspace's own list uses the same ones: prooflist.py)
PROOFS = {
    "pull request": "a pull request",
    "tests": "a check or test that ran",
    "pictures": "pictures of the result",
    "file": "the result itself (a file or a link)",
    "preview": "a rendered view (picture, pdf or page)",
    "sources": "a source (a link)",
    "check": "a check that ran, with its output",
    "write-up": "the write-up (a file, a link or a long note)",
    "video": "a video of the result",
}

# kind of work -> (label, must, also). orch's defaults (proposal table on ORCH-3588, Part A); a workspace's
# own list (.orch/proof.md, prooflist.py) wins over them
KINDS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "code": ("code", ("pull request", "tests"), ()),
    "screen": ("screen", ("pull request", "tests", "pictures"), ()),
    "security": ("security fix", ("pull request", "tests"), ()),
    "design": ("visual", ("pictures",), ()),
    "document": ("document", ("file", "preview"), ()),
    "campaign": ("campaign", ("file", "preview"), ("sources",)),
    "research": ("research", ("write-up",), ("sources",)),
    "data": ("data", ("file", "check"), ("preview",)),
    "ops": ("servers and settings", ("check",), ()),
    "speed": ("speed", ("check",), ()),
    "other": ("other", (), ()),
}

MAX_ROUNDS = 2
SURE_KINDS = ("code", "screen", "security", "design")  # seen in a pull request or a picture, not only words
POINTS_MAX = 12
LINE_MAX = 1500
NOTE_LONG = 200  # a note this long counts as a write-up

SECURITY_WORDS = re.compile(r"\b(security|vulnerab\w*|exploit\w*|cve-\d|xss|csrf|injection)\b", re.I)
DOCUMENT_WORDS = re.compile(
    r"\b(presentations?|slides?|decks?|posters?|flyers?|brochures?|documents?|letters?|handouts?)\b", re.I
)
RESEARCH_WORDS = re.compile(
    r"\b(research|investigate|investigation|compare|comparison|study|survey|find out|look into)\b", re.I
)
OPS_WORDS = re.compile(r"\b(servers?|deploy\w*|dns|firewall|backups?|vps|tls|ssl)\b", re.I)
SPEED_WORDS = re.compile(r"\b(speed|faster|slow|latency|performance)\b", re.I)
# work asked for as data; "report", "data" or "table" alone are in too many notes (count, 31 Dec 2026)
DATA_ASKED = re.compile(r"\b(datasets?|exports?|imports?|csv|spreadsheets?)\b", re.I)
DOC_EXT = (".pdf", ".pptx", ".key", ".docx", ".odt", ".odp", ".html", ".htm")
VIDEO_EXT = (".mp4", ".mov", ".webm")
NOTE_EXT = (".md",)  # a written note: orch shows it rendered on the ticket, so it needs no picture of it
LINK = re.compile(r"https?://\S+")


# orch's own programs: work they make (security reviews, release walks) or finish is checked by its own role,
# not by the kind-of-work table (a security review links a pull request it did not write)
PROGRAMS = (
    "agent:release-keeper",
    "agent:dev-expert",
    "agent:helper-watcher",
    "agent:dispatcher",
    "agent:relay",
    "agent:sync",
)


MAKERS = (
    "agent:release-keeper",
    "agent:dev-expert",
)  # their own role tickets (security reviews, release walks)


def by_program(root: Path, ticket: dict, actor: str) -> bool:
    """Moved by one of orch's programs, or a role ticket the release keeper or the dev expert made (a helper
    finishes those: a security review links a pull request it did not write). Tickets the relay or the
    dispatcher made are ordinary work and are checked."""
    from orch import history

    hist = [h for h in history.lines(root, ticket) if isinstance(h, dict)]
    made = str(min(hist, key=lambda h: str(h.get("at") or "")).get("by") or "") if hist else ""
    return actor.split(" ", 1)[0] in PROGRAMS or made.split(" ", 1)[0] in MAKERS


def _items(ticket: dict) -> list[dict]:
    return [c for c in ticket.get("checklist") or [] if isinstance(c, dict) and not c.get("wont_do")]


def _evidence(ticket: dict) -> list[dict]:
    out: list[dict] = []
    for c in _items(ticket):
        out += [e for e in c.get("evidence") or [] if isinstance(e, dict)]
    return out


def _words(ticket: dict) -> str:
    return " ".join(str(ticket.get(k) or "") for k in ("title", "note", "done_when", "description"))


def kind_of_work(root: Path, ticket: dict, prs: list[str], pics: dict) -> str:
    """The kind of work, from what a program sees offline: linked pull requests, the pictures on tasks and the
    ticket's own words. A pull request makes it code (screen when the work is visual); words never make a
    ticket with a pull request a screen ticket (orch tickets say "dashboard" a lot)."""
    from orch import autoreview

    words = _words(ticket)
    if prs:
        if SECURITY_WORDS.search(str(ticket.get("title") or "")):
            return "security"
        return "screen" if pics["visual"] else "code"
    if pics["visual"]:
        return "document" if DOCUMENT_WORDS.search(words) else "design"
    files = [str(e.get("ref") or "").lower() for e in _evidence(ticket) if e.get("type") == "file"]
    if autoreview.CAMPAIGN_WORDS.search(words):
        return "campaign"
    if DOCUMENT_WORDS.search(words) or any(f.endswith(DOC_EXT) for f in files):
        return "document"
    if any(f.endswith(autoreview.DATA_EXT) for f in files):
        return "data"
    if RESEARCH_WORDS.search(words):
        return "research"
    if DATA_ASKED.search(words):
        return "data"
    if OPS_WORDS.search(words):
        return "ops"
    if SPEED_WORDS.search(words):
        return "speed"
    if any(f.endswith(NOTE_EXT) for f in files):  # last: a note beside other work never hides what it needs
        return "research"
    return "other"


def _has(proof: str, ticket: dict, prs: list[str], pics: dict) -> str:
    """shown | missing | marked (cannot be shown, said with a fixed reason: no round burnt)."""
    evs = _evidence(ticket)
    types = {str(e.get("type") or "") for e in evs}
    files = [str(e.get("ref") or "") for e in evs if e.get("type") == "file"]
    if proof == "pull request":
        return "shown" if prs else "missing"
    if proof in ("tests", "check"):
        # a run recorded as failed (`orch check record --exit 1`) shows no result; one without an exit counts
        ran = [e for e in evs if e.get("type") == "command"]
        return "shown" if any(e.get("exit") in (None, 0) for e in ran) else "missing"
    if proof == "pictures":
        if pics["results"]:
            return "shown"
        return "marked" if pics["no_picture"] else "missing"
    if proof == "file":
        return "shown" if files or "url" in types else "missing"
    if proof == "preview":
        return "shown" if any(f.lower().endswith(pictures.RESULTS) for f in files) else "missing"
    if proof == "sources":
        said = " ".join(str(e.get("ref") or "") for e in evs if e.get("type") in ("url", "note"))
        return "shown" if "url" in types or LINK.search(said) else "missing"
    if proof == "write-up":
        long_note = any(e.get("type") == "note" and len(str(e.get("ref") or "")) >= NOTE_LONG for e in evs)
        return "shown" if files or "url" in types or long_note else "missing"
    if proof == "video":
        return "shown" if any(f.lower().endswith(VIDEO_EXT) for f in files) else "missing"
    return "missing"


def _prs(root: Path, ticket: dict) -> list[str]:
    """Pull requests the work made: linked to the ticket or put on a task with --pr. A pull request only named
    in a link (--url, a source of research) does not make the ticket code work."""
    from orch import ghmerge, refs

    found = [str(refs.target(r) or "") for _, r in refs.all_refs(root, ticket)]
    found += [str(e.get("ref") or "") for e in _evidence(ticket) if e.get("type") == "pr"]
    return list(dict.fromkeys(m.group(0) for u in found if (m := ghmerge.PR_URL.search(u))))


def check(root: Path, ticket: dict, pics: dict | None = None) -> dict:
    """Stage 1. {kind, label, points: [{name, state, must}], shown, total, missing: [names], marked: [names],
    line}. Pure reading: files only, no network, runs nothing."""
    from orch import prooflist

    pics = pics if pics is not None else pictures.check(root, ticket)
    prs = _prs(root, ticket)
    kind = kind_of_work(root, ticket, prs, pics)
    label, must, also = prooflist.kinds(root)[kind]
    # a kind guessed from the ticket's words alone is not sure enough to send work back: its missing points
    # show on the card (and the challenger looks at them), the move goes on
    sure = kind in SURE_KINDS
    points: list[dict] = []
    for p in must:
        points.append({"name": PROOFS[p], "state": _has(p, ticket, prs, pics), "must": True, "sure": sure})
    if pics["visual"] and "pictures" not in must:  # Part B: visual work always shows its result
        points.append(
            {
                "name": PROOFS["pictures"],
                "state": _has("pictures", ticket, prs, pics),
                "must": True,
                "sure": True,
            }
        )
    if str(ticket.get("done_when") or "").strip():
        # ORCH-4425: the Review card's own rule (review.check_parts), so no part reaches the person as
        # missing: a part needs a task that is done with evidence (a Won't do or open task, or one whose
        # newest run failed, does not count)
        from orch import review

        open_parts = [r["asked"] for r in review.check_parts(ticket, limit=None) if r["state"] != "ok"]
        points.append(
            {
                "name": "every part of Done when has evidence",
                "state": "missing" if open_parts else "shown",
                "must": True,
                "sure": True,
                "what": "; ".join(f"“{_short(u)}”" for u in open_parts[:3]),
                "parts": open_parts,
            }
        )
    for p in also:
        points.append({"name": PROOFS[p], "state": _has(p, ticket, prs, pics), "must": False})
    points = points[:POINTS_MAX]
    musts = [p for p in points if p["must"]]
    out = {
        "kind": kind,
        "label": label,
        "points": points,
        "shown": sum(1 for p in musts if p["state"] == "shown"),
        "total": len(musts),
        "missing": [p["name"] for p in musts if p["state"] == "missing" and p.get("sure")],
        "unsure": [p["name"] for p in musts if p["state"] == "missing" and not p.get("sure")],
        "marked": [p["name"] for p in musts if p["state"] == "marked"],
    }
    out["line"] = line(out)
    return out


def _short(text: str, n: int = 80) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def point_text(p: dict) -> str:
    word = {"shown": "shown", "missing": "missing", "marked": "cannot be shown"}[p["state"]]
    extra = f" ({p['what']})" if p.get("what") and p["state"] == "missing" else ""
    return f"{p['name']}: {word}{extra}" + ("" if p["must"] else " (welcome, not needed)")


def line(res: dict) -> str:
    """One plain line for the ticket's history and its card."""
    head = f"Evidence check ({res['label']} work): {res['shown']} of {res['total']} shown"
    if not res["total"]:
        head = f"Evidence check ({res['label']} work): nothing to check by program"
    body = "; ".join(point_text(p) for p in res["points"])
    return (head + (f". {body}" if body else "") + ".")[:LINE_MAX]


def refusal(res: dict, key: str, round_no: int) -> str:
    """The plain refusal at the move to Review (exit 2): every missing point at once (round 1 lists all)."""
    miss = [p for p in res["points"] if p["must"] and p.get("sure") and p["state"] == "missing"]
    lines = [
        f"Not done yet: the evidence check ({res['label']} work) found {len(miss)} "
        f"thing{'s' if len(miss) != 1 else ''} "
        f"missing (send-back {round_no} of {MAX_ROUNDS}):"
    ]
    for p in miss:
        lines.append(f"- {point_text(p)}")
    lines.append(
        f"Put each on the task it belongs to (orch check done {key} <step> --command/--pr/--file/--url ...), "
        f"or add a task for a part of Done when that has none, then move it to Review again."
    )
    return "\n".join(lines)


def hint(res: dict, ticket: dict) -> str:
    """The command that links a part of Done when to the task that shows it (ORCH-4719): helpers repeated
    their evidence because nothing here named --proves. One line per part, on the newest finished task."""
    parts = [u for p in res["points"] if p["state"] == "missing" for u in p.get("parts") or []]
    items = [c for c in ticket.get("checklist") or [] if isinstance(c, dict) and not c.get("wont_do")]
    done = [c for c in items if c.get("done")]
    if not parts or not items:
        return ""
    step = (done or items)[-1]["id"]
    return "\n".join(
        f'orch check done <ticket> {step} --proves {shlex.quote(u)} --note "<what shows it>"'
        for u in parts[:3]
    )


def record(ticket: dict, res: dict, at: str, rounds: int) -> dict:
    """The points as stored on the ticket for its card (the newest check only)."""
    return {
        "at": at,
        "stage": "program",
        "kind": res["kind"],
        "label": res["label"],
        "shown": res["shown"],
        "total": res["total"],
        "points": [{k: p[k] for k in ("name", "state", "must", "sure") if k in p} for p in res["points"]],
        "rounds": rounds,
    }


def chip(stored: dict | None) -> dict | None:
    """The Review card's chip for the stored check, or None."""
    if not isinstance(stored, dict) or not isinstance(stored.get("total"), int):
        return None
    total, shown = stored["total"], int(stored.get("shown") or 0)
    pts = [p for p in stored.get("points") or [] if isinstance(p, dict) and p.get("must")]
    missing = sum(1 for p in pts if p.get("state") == "missing")
    sure = sum(1 for p in pts if p.get("state") == "missing" and p.get("sure", True))
    marked = sum(1 for p in pts if p.get("state") == "marked")
    if not total:
        return None
    if missing:  # red only for what a program is sure of; a kind guessed from words is a yellow hint
        return {"text": f"Evidence check: {missing} missing", "tone": "bad" if sure else "warn"}
    if marked:
        return {"text": f"Evidence check: {shown} of {total} shown", "tone": "warn"}
    return {"text": f"Evidence check: {shown} of {total} shown", "tone": "ok"}


def strip_text(stored: dict | None) -> str:
    """The strip's line under its title ("Evidence check: 1 missing"): what is missing, without the title."""
    if not isinstance(stored, dict):
        return ""
    from orch import reviewer

    pts = [p for p in stored.get("points") or [] if isinstance(p, dict) and p.get("must")]
    bad = [p for p in pts if p.get("state") in ("missing", "marked")]
    text = "; ".join(point_text({"must": True, **p}) for p in bad[:5])
    text = text[:1].upper() + text[1:] + f" ({stored.get('label') or 'other'} work)." if text else ""
    if stored.get("rounds"):
        said = reviewer.sent_back_text(int(stored["rounds"]))
        text += f" {said[:1].upper()}{said[1:]}, so it is yours now."
    return _short(text, 400)
