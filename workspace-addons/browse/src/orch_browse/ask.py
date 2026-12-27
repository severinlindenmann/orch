"""One card for a site that is not on the list (ORCH-6376): the helper asks, only a person's answer changes anything.

`orch browse ask-site <site> "<why>"` puts one question on the ticket with two ways to say yes: this site for this
ticket, or every site from now on. `ask-site "*"` asks for every site only. The next `orch browse` command of the
ticket acts on the answer (`settle`): once per question, and only when a person gave it here (history.answer_proven,
their right still stands, and with a people list only the owner: the same who as on the Browser page). A helper's,
the Reviewer's or a synced answer changes nothing.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from . import netcheck, paths

KIND = "browse:sites"
ALLOW_ALL = "Allow all sites"
NO = "No"
WHY_MAX = 200
READS_ONLY = "The browser only reads either way: no sign-in, nothing sent."


def _allow(site: str) -> str:
    return f"Allow {site}"


def _question(site: str) -> str:
    """The card's own first sentence: an answer counts only on a card that asked this."""
    if site == netcheck.ALL:
        return "May the browser open every site from now on?"
    return f"May the browser open {site}?"


def _options(site: str) -> list[str]:
    return [ALLOW_ALL, NO] if site == netcheck.ALL else [_allow(site), ALLOW_ALL, NO]


def _load(root: Path, tid: str) -> tuple[dict, dict] | None:
    """(the ticket as stored, as shown here), or None: no core here, or it cannot be read now."""
    try:
        from orch import history, tickets

        raw = tickets.load(root, tid)
        return raw, history.shown_ticket(root, raw)
    except Exception:  # noqa: BLE001 - no answer is read then, so nothing changes
        return None


def _cards(ticket: dict) -> list[tuple[dict, str]]:
    """(question, its site or "*") of this add-on's own cards, in the exact words it asks them."""
    out = []
    for q in ticket.get("questions") or []:
        if not isinstance(q, dict) or q.get("kind") != KIND:
            continue
        action = q.get("action")
        site = action.get("site") if isinstance(action, dict) else None
        if not isinstance(site, str):
            continue
        try:
            plain = site == netcheck.ALL or netcheck.norm_site(site) == site
        except ValueError:
            continue
        said = str(q.get("text") or "")
        if plain and q.get("options") == _options(site) and said.startswith(_question(site)):
            out.append((q, site))
    return out


def _by_owner(root: Path, raw: dict, q: dict) -> bool:
    """A person answered it here and may change which sites open. Any doubt is a no."""
    try:
        from orch import history, people

        by = str(q.get("answered_by") or "")
        raw_q = next((x for x in raw.get("questions") or [] if x.get("id") == q.get("id")), None)
        if not by.startswith("human:") or q.get("person") is not True:
            return False
        if not history.answer_proven(root, raw, raw_q):
            return False
        if not people.answer_still_ok(root, raw["id"], q["id"], by, "decide", via=q.get("via")):
            return False
        doc = people.load(root)
        if doc is None or not by.startswith("human:pr_"):
            return True  # no people list, or the person at this computer
        owner = people.owner(doc)
        return owner is not None and by == "human:" + owner["id"]
    except Exception:  # noqa: BLE001 - fail closed
        return False


def _done_file(root: Path, tid: str) -> Path:
    return paths.base(root) / "sites" / "asked" / f"{tid}.json"


def _done(root: Path, tid: str) -> list[str]:
    f = _done_file(root, tid)
    if not f.exists():
        return []
    doc = json.loads(f.read_text(encoding="utf-8"))
    if not isinstance(doc, list) or not all(isinstance(x, str) for x in doc):
        raise ValueError("which cards were acted on cannot be read")
    return doc


def settle(root: Path, tid: str, record) -> list[str]:
    """Act on the ticket's answered cards, each once; the lines to tell the helper. record(scope, site, before,
    after, by) writes the rules log. The question is marked first: a stop half way loses a yes, never repeats one."""
    try:
        text = (root / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8")
    except OSError:
        return []
    if KIND not in text:  # nearly every command: no card, nothing more to read
        return []
    got = _load(root, tid)
    if got is None:
        return []
    raw, shown = got
    out: list[str] = []
    with paths.sites_lock(root):
        try:
            done = _done(root, tid)
        except (OSError, ValueError):
            return ["The answers to this ticket's site questions cannot be read, so they changed nothing."]
        for q, site in _cards(shown):
            if q.get("answer") is None or q.get("taken_back") or q["id"] in done:
                continue
            done.append(q["id"])
            f = _done_file(root, tid)
            paths._private(f.parent)
            paths._replace_text(f, json.dumps(done))
            line = _act(root, tid, raw, q, site, record)
            if line:
                out.append(line)
    return out


def _act(root: Path, tid: str, raw: dict, q: dict, site: str, record) -> str | None:
    answer, by = q["answer"], str(q.get("answered_by") or "")
    if answer not in (_allow(site), ALLOW_ALL):
        return None
    if not _by_owner(root, raw, q):
        return f"{q['id']} changed nothing: only the owner's own answer allows a site."
    try:
        if answer == ALLOW_ALL:
            on, at = paths.own_switch(root, None)
            if at and str(q.get("answered_at") or "") <= at:
                return f"{q['id']} changed nothing: a person changed All sites after that answer."
            if not on:
                paths.save_workspace_sites(root, paths.load_workspace_sites(root), True)
                record(None, netcheck.ALL, False, True, by)
            return "A person allowed all sites: every site opens from now on. The browser still only reads."
        before = paths.load_ticket_sites(root, tid)
        if site not in before:
            paths.save_sites(root, tid, [*before, site])
            record(tid, site, before, [*before, site], by)
        return f"A person allowed {site} for this ticket."
    except (OSError, ValueError) as e:
        return f"{q['id']} changed nothing: the site list could not be changed ({e})."


def ask(root: Path, tid: str, entry: str, why: str, orch_cmd: list[str]) -> tuple[int, str]:
    """Put the one card on the ticket. The question goes through `orch ask`, as every question does."""
    if entry.strip() == netcheck.ALL:
        site = netcheck.ALL
    else:
        try:
            site = netcheck.norm_site(entry)
        except ValueError as e:
            return 2, f"Not asked: {e}. No answer could open it."
    why = " ".join(why.split())
    if not why:
        return 2, 'Say why you need it, in one line: orch browse ask-site <site> "<why>"'
    if len(why) > WHY_MAX:
        return 2, f"Keep the reason to one line of at most {WHY_MAX} characters."
    try:
        sites, every = paths.rule(root, tid)
    except (OSError, ValueError):
        return 2, "The site list is damaged, so no page opens until a person fixes it."
    if every or (site != netcheck.ALL and netcheck.site_allowed(site, sites)):
        return 0, "Not asked: it may open already. Next: orch browse open <address>"
    got = _load(root, tid)
    for q, asked in _cards(got[1]) if got else []:
        if q.get("answer") is None:
            return 0, (
                f"Not asked again: {q['id']} on this ticket waits for the person already. Go on with work that does "
                "not need the page."
            )
        if asked == site and q["answer"] == NO:
            return 2, f"The person said no to this ({q['id']}). Say on the ticket what you could not do."
    facts = [
        f"{ALLOW_ALL}: every ticket opens any site, until you turn it off on the Browser page.",
        READS_ONLY,
    ]
    if site != netcheck.ALL:
        facts.insert(0, f"{_allow(site)}: it opens for this ticket only.")
    options = _options(site)
    argv = [*orch_cmd, "ask", tid, f"{_question(site)} {why}", "--kind", KIND]
    argv += ["--action", json.dumps({"site": site}), "--recommend", options[0]]
    for o in options:
        argv += ["--option", o]
    for x in facts:
        argv += ["--fact", x]
    argv += ["--if-wait", "The page stays closed.", "--json"]
    try:
        r = subprocess.run(
            argv,
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 2, "The question could not be asked. Try again."
    if r.returncode != 0:
        said = (r.stderr or r.stdout or "").strip().splitlines()
        return 2, "Not asked: " + (said[0][:300] if said else "orch ask did not work.")
    try:
        qid = json.loads(r.stdout).get("id") or "The question"
    except (ValueError, AttributeError):
        qid = "The question"
    return 0, (
        f"{qid} is on the ticket: one card with your question. Go on with work that does not need the page. "
        "When it is answered: orch browse open <address>"
    )
