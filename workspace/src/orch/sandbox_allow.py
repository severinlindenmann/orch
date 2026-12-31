"""What a person allows ONE ticket besides the sandbox's limits (ORCH-4383, plan ORCH-4110): a folder to look
into, or an address. Nothing here loosens a workspace or another ticket.

    helper    orch ask <ticket> "<why>" --folder <path> | --address <host[:port]>
              a question of kind KIND on its own ticket; the helper goes on with its other steps
    person    Allow for this ticket / Don't allow, on the dashboard, the phone or in a terminal
              orch answer <ticket> <question> --take-back    ends it again

The ticket file is within a helper's reach, so nothing in it is believed: what is allowed lies in the orch
home (sandbox-allow.json, closed to helpers), written only by a person's own answer. The words of the question
are made here from what it asks for; an answer to a question that says anything else is refused.

A folder is to look only, and opens when the ticket's helper starts next (an engine fixes files at the start).
An address opens and closes at once (sandbox_proxy asks `addresses`). Both end with the ticket."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import sys
import unicodedata
from pathlib import Path

from orch import sandbox
from orch.errors import Refused

KIND = "sandbox:allow"
YES, NO = "Allow for this ticket", "Don't allow"
FILE = "sandbox-allow.json"
MAX_OPEN = 6  # questions of this kind that wait on one ticket
MAX_EACH = 20  # folders and addresses one ticket holds
MAX_WHAT = 160  # characters: the person reads all of it
MAX_WHY = 140
OVER = ("done", "dropped")
_SYSTEM = frozenset(
    "applications bin boot cores dev etc lib lib64 library opt private proc root run sbin sys system tmp usr "
    "var windows".split()
)
_HOMES = frozenset({"users", "home"})
_CLOUD = frozenset({"cloudstorage", "mobile documents"})  # ~/Library: OneDrive, iCloud and the like


# ------------------------------------------------------------------ what may be asked for


def _plain(text: str) -> bool:
    """Only characters a person sees: no control, direction or invisible ones, no odd spaces."""
    return all(c == " " or unicodedata.category(c)[0] not in "CZ" for c in text)


def _fold(p: str) -> str:
    return unicodedata.normalize("NFC", p).casefold()


def _inside(p: str, top: str) -> bool:
    p, top = _fold(p), _fold(top).rstrip("/\\")
    return p == top or p.startswith((top + "/", top + "\\"))


def _account() -> str:
    """The person's home folder: inside the sandbox $HOME is a private one."""
    from orch import home

    return str(home.account_home())


def folder(text: str) -> str:
    """The full path as asked for; Refused when it is none. Never says what is there: a helper asks."""
    p = str(text).strip()
    if p == "~" or p.startswith("~/"):
        p = _account() + p[1:]
    if not p or not os.path.isabs(p):
        raise Refused("Give the full path of the folder, e.g. --folder ~/Pictures/Shop")
    p = os.path.normpath(p)
    if not _plain(p):
        raise Refused("That folder's name has characters a person cannot see. Ask for the folder above it.")
    if len(p) > MAX_WHAT:
        raise Refused(f"That path is longer than {MAX_WHAT} characters. Ask for a folder above it.")
    return p


def address(text: str) -> str:
    """host or host:port, lower case. Never this computer itself: its own servers are not the internet."""
    from orch import sandbox_proxy

    v = str(text).strip().lower()
    if not sandbox._HOST.match(v) or (":" in v and not 0 < int(v.rpartition(":")[2]) <= 65535):
        raise Refused("Give the address alone, e.g. --address photos.example.com (with :port when not web).")
    host = v.partition(":")[0]
    own = host == "localhost" or host.endswith((".localhost", ".invalid"))
    # 127.1, 2130706433 and 0x7f000001 are numbers to the computer too: judge where they lead (ORCH-6767)
    with contextlib.suppress(OSError):
        own = own or sandbox_proxy._own_address(socket.inet_ntoa(socket.inet_aton(host)))
    if own:
        raise Refused("That address is this computer itself. A ticket cannot be allowed to reach it.")
    return v


def never(root: Path, path: str) -> str | None:
    """Why no ticket may open this folder, for the person; None when one may. By its name alone."""
    home = _account()
    if _inside(home, path):
        return "Holds your whole home folder. Allow a folder inside it."
    parts = [x for x in _fold(path).replace("\\", "/").split("/") if x]
    below = _fold(path)[len(_fold(home)) :] if _inside(path, home) else _fold(path)
    if any(x.startswith(".") for x in below.replace("\\", "/").split("/")):
        return "Holds keys or settings of this computer. A ticket can’t be allowed to open it."
    if _inside(path, home):
        rel = [x for x in _fold(path)[len(_fold(home)) :].replace("\\", "/").split("/") if x]
        if rel[0] in ("library", "appdata") and not (len(rel) > 2 and rel[1] in _CLOUD):
            return "Holds keys or settings of this computer. A ticket can’t be allowed to open it."
    else:
        rel = parts[1:] if parts and parts[0].endswith(":") else parts
        if len(rel) < 2 or rel[0] in _SYSTEM:
            return "Belongs to this computer’s system. A ticket can’t be allowed to open it."
        if rel[0] in _HOMES:
            return "Belongs to another person on this computer. A ticket can’t be allowed to open it."
    if any(_inside(path, w) or _inside(w, path) for w in _workspaces(root)):
        return (
            "Belongs to an orch workspace, with its tickets and keys. A ticket can’t be allowed to open it."
        )
    return None


def _workspaces(root: Path) -> list[str]:
    from orch import addons

    out = {str(Path(root).resolve())}
    with contextlib.suppress(Exception):
        out |= {str(p) for p in addons._registered_workspaces(Path(root))}
    return sorted(out)


def _on_disk(path: str) -> str | None:
    """The folder's real path as the disk spells it, None when there is no folder."""
    if not os.path.isdir(path):
        return None
    if sys.platform == "darwin":
        from orch import sandbox_macos

        return sandbox_macos._real(path)
    return os.path.realpath(path)


def _closed(root: Path, path: str) -> tuple[str, str | None, str | None]:
    """(state, why, the real path) of a folder now: "ok", "gone" (nothing there), or "never"."""
    if why := never(root, path):
        return "never", why, None
    real = _on_disk(path)
    if real is None:
        return "gone", None, None
    if _fold(real) != _fold(path):  # a link on the way: the person was shown another place
        return "never", "Leads to another folder. Your helper can ask for that one by its own name.", None
    with contextlib.suppress(OSError):  # one orch does not know yet: this folder, or one right in it
        if any((Path(real) / n / ".orch").exists() for n in (".", *os.listdir(real)[:500])):
            return (
                "never",
                "Holds an orch workspace, with its tickets and keys. A ticket can’t open it.",
                None,
            )
    return "ok", None, real


# ------------------------------------------------------------------ the question


def words(item: dict) -> tuple[str, list[str]]:
    """The question and its facts: the only ones an answer is taken for."""
    what, why = item["what"], item["why"]
    if item["kind"] == "folder":
        home = _account()
        shown = what[len(home) :].lstrip("/\\") if _inside(what, home) else what
        text = f"May your helper look into the folder “{os.path.basename(what)}” for this ticket?"
        facts = [
            shown,
            "Look only: it can’t change or delete anything there. It opens when the helper starts next.",
        ]
    else:
        text = f"May your helper reach the address {what} for this ticket?"
        facts = ["Internet: what the helper knows from this ticket can also be sent there."]
    return text, [*facts, f"Your helper says: “{why}”"]


def item_of(q: object) -> dict | None:
    """What a question of this kind asks for, when it is exactly as orch words it; else None."""
    if not isinstance(q, dict) or q.get("kind") != KIND or not isinstance(q.get("action"), dict):
        return None
    it = q["action"].get("sandbox")
    if not isinstance(it, dict) or set(it) != {"kind", "what", "why"} or set(q["action"]) != {"sandbox"}:
        return None
    if it["kind"] not in ("folder", "address") or not all(isinstance(v, str) for v in it.values()):
        return None
    try:
        good = (folder if it["kind"] == "folder" else address)(it["what"]) == it["what"]
    except Refused:
        return None
    text, facts = words(it)
    good = good and it["why"] == _why(it["why"]) and q.get("text") == text and q.get("facts") == facts
    extra = ("card", "ideas", "recommended", "because", "if_wait", "said", "links", "request")
    return it if good and q.get("options") == [YES, NO] and not any(q.get(k) for k in extra) else None


def _why(text: str) -> str:
    out = " ".join(str(text).split())
    return "".join(c for c in out if _plain(c))[:MAX_WHY].strip()


def ask(
    root: Path, tid: str, why: str, by: str, *, path: str | None = None, host: str | None = None, **kw
) -> tuple[dict, dict]:
    """The helper's question. Answered No before: not asked again."""
    from orch import tickets

    if (path is None) == (host is None):
        raise Refused("Ask for one place at a time: --folder <path> or --address <name>.")
    t = tickets.load(root, tid)
    if not sandbox.limiting(root, t["id"]):
        raise Refused("The sandbox is off or cannot limit helpers here: nothing is closed for this ticket.")
    if not _why(why):
        raise Refused("Say in one short line what the helper needs it for.")
    if len(" ".join(str(why).split())) > MAX_WHY:
        raise Refused(f"Say it in one line of at most {MAX_WHY} characters.")
    if path is not None:
        what = folder(path)
        if _inside(what, str(Path(root).resolve())):
            raise Refused("That folder is in the workspace: a helper reads it already.")
        if no := never(root, what):
            raise Refused(f"{no} Go on without it.")
        item = {"kind": "folder", "what": what, "why": _why(why)}
    else:
        what = address(host)
        limits = sandbox.effective(root, t["id"])
        if limits["network"] == "open" or (limits["network"] == "list" and what in limits["hosts"]):
            raise Refused("That address is open for this ticket already.")
        item = {"kind": "address", "what": what, "why": _why(why)}
    mine = [(q, i) for q in t.get("questions") or [] if (i := item_of(q))]
    same = [q for q, i in mine if (i["kind"], _fold(i["what"])) == (item["kind"], _fold(what))]
    if any(q.get("answer") == NO and not (q.get("decision") or {}).get("replaced_by") for q in same):
        raise Refused(f"The person said no to {what} on this ticket. Go on without it.")
    open_ = [q for q, _ in mine if q.get("answer") is None]
    if old := next((q for q in same if q in open_), None):
        return t, old
    if len(open_) >= MAX_OPEN:
        raise Refused(f"{MAX_OPEN} such questions wait already. Go on with what does not need this.")
    text, facts = words(item)
    return tickets.ask(
        root, t["id"], text, [YES, NO], None, by, KIND, json.dumps({"sandbox": item}), facts=facts, **kw
    )


def check_answer(root: Path, tid: str, q: dict, answer: str, by: str, proved: bool) -> None:
    """Before an answer is written (tickets.answer, on the locked ticket): only a person who may start work,
    only on orch's own words, only for a folder that is there and is what it says."""
    from orch import people

    if not proved or not str(by).startswith("human:"):
        raise Refused(f"{q.get('id')} opens something for a helper: only a person answers it.")
    if str(answer).strip().casefold() not in (YES.casefold(), NO.casefold()):
        raise Refused(f"{q.get('id')} takes one of its answers only: {YES} / {NO}")
    if str(answer).strip().casefold() == NO.casefold():
        return
    if not people.person_may(root, by, "start"):
        raise Refused("You may not start work in this workspace, so you cannot allow this. Ask the owner.")
    it = item_of(q)
    if it is None:
        raise Refused(
            "This question was changed after orch wrote it. Press Don't allow; the helper asks again."
        )
    if it["kind"] == "folder":
        state, why, _ = _closed(root, it["what"])
        if state == "gone":
            raise Refused("orch can't find this folder any more. Was it moved, or is its disk unplugged?")
        if why:
            raise Refused(why)


def after_answer(root: Path, tid: str, q: dict, by: str) -> None:
    """The person's yes is written: from now on it is allowed."""
    from orch import tickets

    it = item_of(q)
    if it is None or q.get("answer") != YES:
        return
    real = _closed(root, it["what"])[2] if it["kind"] == "folder" else it["what"]
    if real is None:
        tickets.log(root, tid, f"Not allowed: {it['what']} changed in this moment.", "orch")
        return
    row = {"kind": it["kind"], "what": real, "question": q["id"], "by": by, "at": tickets.now()}

    def change(rows: list[dict]) -> list[dict]:
        rows = [r for r in rows if (r["kind"], r["what"]) != (row["kind"], row["what"])]
        if len(rows) >= MAX_EACH:
            raise Refused(f"This ticket holds {MAX_EACH} places already. Take one back first.")
        return [*rows, row]

    _change(root, tid, change)


def changed(root: Path, tid: str, old: str, q: dict, by: str) -> None:
    """The person answered again (review.change): what the old answer opened ends, the new one counts."""
    _change(root, tid, lambda rows: [r for r in rows if r["question"] != old])
    after_answer(root, tid, q, by)


def close_again(root: Path, tid: str, qid: str, by: str) -> dict:
    """End what the answer to this question allowed. Narrower, so anyone may."""
    from orch import tickets

    gone: list[dict] = []

    def change(rows: list[dict]) -> list[dict]:
        gone.extend(r for r in rows if r["question"] == qid)
        return [r for r in rows if r["question"] != qid]

    tid = tickets.load(root, tid)["id"]
    _change(root, tid, change)
    if not gone:
        raise Refused(f"{qid} allows nothing on this ticket (any more).")
    late = " A helper that works right now keeps it until it stops." if gone[0]["kind"] == "folder" else ""
    tickets.log(root, tid, f"Took back: {gone[0]['what']}.{late}", by)
    return gone[0]


# ------------------------------------------------------------------ what is allowed (orch home)


_SEEN: tuple[tuple | None, dict] = (None, {})  # the file as last read; nobody changes what is in it


def _file() -> Path:
    from orch import addons

    return addons.home() / FILE


def _doc(shown: Path | None = None) -> dict:
    """{} when it is not there or cannot be read: then nothing more than the limits is open. `shown`: the
    workspace of a read that asks for every ticket (the orch folder is then worked out once per pass)."""
    global _SEEN
    try:
        if shown is None:
            p = _file()
        else:
            from orch import ticketindex

            p = ticketindex.orch_home(shown) / FILE
        st = p.stat()
        mark = (str(p), st.st_mtime_ns, st.st_size, st.st_ino)
        if _SEEN[0] != mark:  # the page asks for every ticket
            doc = json.loads(p.read_text(encoding="utf-8"))
            _SEEN = (mark, doc if isinstance(doc, dict) else {})
    except (OSError, ValueError, Refused):
        return {}
    return _SEEN[1]


def _rows(doc: dict, root: Path, tid: str) -> list[dict]:
    from orch import config

    if not doc:
        return []
    mine = doc.get(config._perm_key(root))
    rows = mine.get(tid) if isinstance(mine, dict) else None
    keys = ("kind", "what", "question", "by", "at")
    return [
        r
        for r in (rows if isinstance(rows, list) else [])
        if isinstance(r, dict) and all(isinstance(r.get(k), str) for k in keys)
    ]


def _change(root: Path, tid: str, change) -> None:
    from orch import config

    p = _file()
    with config._writing(p.with_name(".sandbox-allow.lock"), p):
        doc = config._read_for_write(p)
        key = config._perm_key(root)
        mine = dict(doc[key]) if isinstance(doc.get(key), dict) else {}
        rows = change(_rows(doc, root, tid))
        if rows:
            mine[tid] = rows
        else:
            mine.pop(tid, None)
        if mine:
            doc[key] = mine
        else:
            doc.pop(key, None)
        config._write_private(p, doc)


def allowed(root: Path, tid: str) -> list[dict]:
    """What this ticket holds now. A ticket that is over holds nothing, also when it is opened again."""
    from orch import tickets

    rows = _rows(_doc(root), root, tid)
    if not rows:
        return []
    try:
        over = tickets.load(root, tid).get("status") in OVER
    except (Refused, OSError, ValueError):
        return []
    if over:
        ended(root, tid)
        return []
    return rows


def ended(root: Path, tid: str) -> None:
    """The ticket is Done or dropped (tickets.apply_op): what it was allowed ends for good."""
    if _rows(_doc(), root, tid):
        with contextlib.suppress(Refused, OSError):
            _change(root, tid, lambda rows: [])


def folders(root: Path, tid: str) -> list[Path]:
    """The folders an engine opens to look into. One that is gone, or became something else, stays closed."""
    rows = [r["what"] for r in allowed(root, tid) if r["kind"] == "folder"]
    return [Path(p) for p in rows if _closed(root, p)[2] == p]


def addresses(root: Path, tid: str) -> frozenset[tuple[str, int]]:
    from orch import sandbox_proxy

    out: set[tuple[str, int]] = set()
    for r in allowed(root, tid):
        if r["kind"] == "address":
            with contextlib.suppress(Refused):
                out |= sandbox_proxy._entry(address(r["what"]))
    return frozenset(out)


def prompt_line(root: Path, tid: str) -> str:
    rows = folders(root, tid)
    hosts = [r["what"] for r in allowed(root, tid) if r["kind"] == "address"]
    got = [*(f"the folder {p} (look only)" for p in rows), *(f"the address {h}" for h in hosts)]
    more = f" The person also allowed for this ticket: {', '.join(got)}." if got else ""
    return (
        f'{more} Need a closed folder or address? orch ask {tid} "<why, one line>" --folder <path> (or '
        "--address <name>), then go on with what does not need it. An address opens as soon as the person "
        "allows it, a folder when your next session starts."
    )


# ------------------------------------------------------------------ for the ticket page


def view(root: Path, ticket: dict) -> dict | None:
    """{"stopped": [...], "allowed": [...]} for the page, None when there is neither. The states are looked up
    now, outside the sandbox."""
    from orch import people

    tid, stopped, held = ticket["id"], [], []
    if ticket.get("status") not in OVER:
        for q in ticket.get("questions") or []:
            if not isinstance(q, dict) or q.get("kind") != KIND or q.get("answer") is not None:
                continue
            it = item_of(q)
            if it is None:
                stopped.append({"question": q.get("id"), "state": "changed"})
                continue
            state, why = _closed(root, it["what"])[:2] if it["kind"] == "folder" else ("ok", None)
            stopped.append({"question": q["id"], **it, "shown": _shown(it), "state": state, "note": why})
        # ORCH-6781: with the sandbox off nothing is closed, so nothing is named as open
        rows = allowed(root, tid) if sandbox.limiting(root, tid) else []
        held = [{**r, "shown": _shown(r), "by": people.show(root, r["by"])} for r in rows]
    return {"stopped": stopped, "allowed": held} if stopped or held else None


def _shown(it: dict) -> str:
    home = _account()
    if it["kind"] == "folder" and _inside(it["what"], home):
        return it["what"][len(home) :].lstrip("/\\")
    return it["what"]
