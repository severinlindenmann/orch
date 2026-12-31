"""`orch relay view --json` (addon-view.schema.json): who this workspace can talk to, as contact cards with
what each side may do (ORCH-4229). The conversations themselves are in Chat (O-26): `thread` gives Chat one
workspace's.

Local files only, no network: workspaces.json, allows.json, inbox, outbox and the sent log."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import re
from pathlib import Path

from orch import net, relay, thanks, tickets
from orch.errors import LockBusy, Refused
from orch.text import at_word, clean_untrusted

SENT_LOG = ("run", "relay", "sent.jsonl")  # under .orch/, which is not tracked by git
SENT_MAX = 400  # lines kept in the sent log
# ORCH-5122: a message that never went out (the relay refused it, a secret was found) leaves the sent log,
# where everything read it as sent, and is kept here with the reason: Chat shows it as "Not sent".
NOT_SENT_LOG = ("run", "relay", "not-sent.jsonl")
NOT_SENT_MAX = 100  # lines kept there
# ORCH-2157: phone notes filled the 400 lines within a day, so a late reply from a workspace no longer found
# the ticket that asked. Lines to a workspace are kept 30 days on top (at most SENT_PEER_MAX of them).
SENT_PEER_DAYS = 30
SENT_PEER_MAX = 10000  # a size bound only: far above the messages a workspace sends to others in 30 days
# ORCH-5409: the relay tells us after 90 days that a message was never confirmed. Past the 30 days a line to
# a workspace stays as a short one (id, to, type, time, ticket) until that note can no longer come: 90 days
# and a month for a workspace that was off. Short lines are in no conversation or list (_sent skips them).
SENT_ID_DAYS = 120
SENT_ID_KEYS = ("id", "to", "type", "at", "ticket", "update")
SENT_TEXT_MAX = 20000  # a text's own limit on the wire (message.schema.json): the sent log keeps all of it
SENT_LINES_MAX = 20  # newest messages to other workspaces `orch ticket show` lists for one ticket
THREAD_MAX = 500  # newest relay items of one workspace's conversation in Chat (the stored thread's own cap)
MESSAGE_ID = re.compile(r"m_[a-z0-9]{16}")
KINDS = {
    "text": "Message",
    "file": "File",
    "delegate": "Task",
    "start": "Start request",
    "question": "Question",
}


def _idle_notice(idle: list[dict]) -> str:
    """ORCH-4022: the page notice for silent phones and workspaces: no id (the page hides ids, so it
    left empty brackets), no command, and short enough for the view's 200 characters (it was cut mid-word)."""
    first, more = idle[0], len(idle) - 1
    name = first["name"] if len(first["name"]) <= 30 else first["name"][:29].rstrip() + "\u2026"
    when = net.when(first["until"])
    if first["kind"] == "phone":
        word = "browser" if first.get("device") == "browser" else "phone"
        text = (
            f'The {word} "{name}" has had no contact: the relay removes it {when} unless it opens orch. '
            "After that it must be paired again."
        )
    else:
        text = (
            f'The workspace "{name}" has had no contact: the relay unlinks it {when} unless it connects. '
            "After that the admin must link it again."
        )
    tail = (
        (" 1 more is removed soon too." if more == 1 else f" {more} more are removed soon too.")
        if more
        else ""
    )
    return text + tail if len(text + tail) <= 200 else text


def plain(text, limit: int = 120) -> str:
    one = " ".join(clean_untrusted(str(text), limit * 2 + 1).replace("<", "").replace(">", "").split())
    return at_word(one, limit) or "-"


def _size(n) -> str:
    if not isinstance(n, int) or n < 0:
        return ""
    if n < 1024:
        return f"{n} B"
    return f"{n / 1024:.1f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


def preview(type_: str, body: dict) -> tuple[str, str]:
    """(one line, extra for the subtitle) of a message body."""
    body = body if isinstance(body, dict) else {}
    if type_ == "file":
        return plain(body.get("name") or "(unnamed file)"), _size(body.get("size"))
    if type_ == "delegate":
        return plain(body.get("title") or body.get("text") or "A task"), ""
    if type_ == "start":
        return plain(body.get("text") or body.get("key") or "Start request"), ""
    return plain(body.get("text") or "-"), ""


AUTO_TEXTS = (
    "Tasks:",
    "Status:",
    "Ticket on your workspace",
    "Seen",
)  # sent logs from before `update` was kept


def is_update(type_: str, line: str, kind) -> bool:
    """True for automatic traffic (a status note, task progress, "Seen"), false for what a person wrote."""
    if type_ != "text":
        return False
    if kind or any(line == t or (t.endswith(":") and line.startswith(t)) for t in AUTO_TEXTS):
        return True
    # the stuck alert and the "Taken back" note are the workspace's own, whatever an old log line says
    # (sent as "is stuck." before ORCH-4857: those stay recognised)
    return line.startswith("Taken back:") or re.match(r"\S+ is (?:blocked|stuck)\. ", line) is not None


SHOWN_UPDATES = ("note", "result", "failure")


def shown_update(body) -> bool:
    """ORCH-2519: a note sent to one workspace with `orch relay send --update note` is written for the person:
    it is shown in the conversation in Chat like a plain text, with its title. ORCH-2549: so is a result or a
    failure ("Finished: ...", "Not started: ..."): what became of a handed-over task is read where the task
    is. Every other update kind, a group's notes, a "Seen" and orch's own automatic lines stay automatic."""
    if not isinstance(body, dict) or {"group", "seen"} & set(body):
        return False
    upd = body.get("update")
    text = str(body.get("text") or "").strip()
    return isinstance(upd, dict) and upd.get("kind") in SHOWN_UPDATES and not is_update("text", text, None)


def note_text(body: dict, limit: int) -> str:
    """The words of a shown update note (shown_update): its title on the first line, then the text."""
    text = str(body.get("text") or "")
    upd = body.get("update") or {}
    title = upd.get("title") if upd.get("kind") == "note" else None  # a result says its task itself
    if isinstance(title, str) and title.strip() and title.strip() not in text:
        text = f"{title.strip()}\n{text}"
    return clean_untrusted(text, limit)


def wrote(body) -> str | None:
    """ORCH-2458: who wrote a text another workspace sent, as it says itself (body.via, relay-api.md "Who
    wrote a text"): "person" or "helper"; None when it does not say (an older sender). A display hint only:
    it decides whether Chat folds a long text, and whether a text for no ticket stays a chat line (ORCH-5124).
    Never a right."""
    via = body.get("via") if isinstance(body, dict) else None
    if via == "helper":
        return "helper"
    return "person" if via == tickets.PERSON_VIA else None


def _sent_path(root: Path, log: tuple = SENT_LOG) -> Path | None:
    """.orch/run/relay/sent.jsonl, or None when .orch, run or relay (or the file) is a link."""
    p = root / ".orch"
    for part in log:
        p = p / part
        if p.is_symlink():
            return None
    return p


def _logs_lock(root: Path):
    """One writer at a time for the sent and not-sent logs: each is rewritten whole (ORCH-5122)."""
    return tickets.locked(root, "relay-sent")


def _asks(text) -> bool:
    """The words hold a question mark (one inside a web address does not count)."""
    return re.search(r"[?？؟]", re.sub(r"https?://\S*[^\s?？؟.,;:!)\]>\"']", "", str(text or ""))) is not None


def _after_theirs(root: Path, msg: dict) -> bool:
    """That workspace wrote to us on this ticket already, or `msg` replies to a message of theirs."""
    return bool(msg.get("reply_to")) or any(
        p.get("from") == msg["to"] and p["ticket"] == msg["ticket"] for p in relay.pickups(root)
    )


def record_sent(root: Path, msg: dict, by: str | None = None) -> None:
    """Remember one message this workspace sent (the relay keeps no history for us). Never fails the send.
    by: who handed a task over (ORCH-6779), as the command says it."""
    if msg.get("type") not in KINDS:
        return
    line, extra = preview(msg["type"], msg.get("body"))
    entry = {"id": msg["id"], "to": msg["to"], "type": msg["type"], "at": msg["created_at"], "preview": line}
    if extra:
        entry["extra"] = extra
    if name := plain(relay._shown_name(root, msg["to"], ""), 60):
        entry["to_name"] = name  # ORCH-6617: still readable after the admin removed that workspace
    if isinstance(msg.get("ticket"), str):
        entry["ticket"] = msg["ticket"][:40]  # ORCH-62: Contacts names the ticket a message was about
    about = (msg.get("body") or {}).get("title") if msg["type"] == "question" else None
    if isinstance(about, str) and about.strip():
        entry["about"] = plain(about, 80)  # the phone's title of it: already cut and value-hidden
    upd = (msg.get("body") or {}).get("update")
    if isinstance(upd, dict) and isinstance(upd.get("kind"), str):
        entry["update"] = upd["kind"][:20]  # an automatic status note, not something a person wrote
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    if body.get("hops"):
        entry["hops"] = body["hops"]  # ORCH-6254: an answer to it counts on from here
    if (
        msg["type"] in ("text", "file")
        and str(msg["to"]).startswith("ws_")
        and "ticket" in entry
        and not {"update", "group"} & set(body)
        and not thanks.only_thanks(body.get("text"))  # ORCH-4720: nobody answers a thank-you
        and (_asks(body.get("text")) or not _after_theirs(root, msg))
    ):
        # ORCH-2348: a text or file of ours to one workspace about a ticket: an answer is looked for (and the
        # person asked when none comes). Never a group copy or a status note, and no line from before this.
        # ORCH-5079: nor a thank-you: after a message of theirs only one that asks something is watched.
        entry["watch"] = True
    if msg["type"] in ("delegate", "start") and by:
        # ORCH-6779: a result for no ticket goes to who gave the task. Not `by`: that one is shown on the page
        entry["given_by"] = "helper" if by.startswith("agent:") else "person"
    if msg["type"] == "text" and str(msg["to"]).startswith("ws_") and not {"update", "group"} & set(body):
        # O-19 step 1 (owner, 28 Nov): the words as they were written. Chat shows a short line of a long
        # message and opens all of it; before, only the first 120 characters of what a helper sent were kept.
        full = clean_untrusted(str(body.get("text") or ""), SENT_TEXT_MAX)
        if len(full) > 120 or "\n" in full.strip():
            entry["text"] = full
        with contextlib.suppress(
            Exception
        ):  # who wrote it: a helper's long text is shown short, a person's as written
            # ORCH-5124: as the text itself says (body.via); the caller's own label only when it says nothing
            said = wrote(body) or ("helper" if tickets.current_actor().startswith("agent:") else "person")
            entry["by"] = said
    if (
        msg["type"] == "text"
        and str(msg["to"]).startswith("ws_")
        and isinstance(upd, dict)
        and upd.get("kind") in SHOWN_UPDATES
        and not {"group", "seen"} & set(body)
        and not is_update("text", line, None)
    ):
        # ORCH-2519: a note sent with `orch relay send --update note` to one workspace is written for the
        # person there: the sender keeps its words too, so the conversation shows it, its title first.
        words = str(body.get("text") or "")
        title = upd.get("title") if upd["kind"] == "note" else None  # a result says its task itself
        if isinstance(title, str) and title.strip() and title.strip() not in words:
            words = f"{title.strip()}\n{words}"
        entry["text"], entry["shown"] = clean_untrusted(words, SENT_TEXT_MAX), True
        with contextlib.suppress(Exception):
            if tickets.current_actor().startswith("agent:"):
                entry["by"] = "helper"
            elif upd["kind"] == "note":  # a result or failure not from a helper is orch's own, never "You"
                entry["by"] = "person"
    if msg["to"] == "phones" and relay.no_phone(root):
        entry["no_phone"] = True  # ORCH-2550: the Relay page says nobody's phone got it
    path = _sent_path(root)
    if path is None:
        return
    try:
        with _sent_locked(root):
            have = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
            have.append(json.dumps(entry))
            net.write_atomic(path, ("\n".join(_kept(have)) + "\n").encode("utf-8"), True)
    except (OSError, Refused):
        pass
    forget_not_sent(root, entry["id"])  # the same id is tried again (a text without its view): not "Not sent"


def _lines(path: Path | None) -> list[tuple[str, dict]]:
    """A log's lines with what each says ({} for a line that does not read)."""
    try:
        raw = path.read_text(encoding="utf-8").splitlines() if path and path.is_file() else []
    except OSError:
        return []
    out = []
    for ln in raw:
        try:
            e = json.loads(ln)
        except ValueError:
            e = None
        out.append((ln, e if isinstance(e, dict) else {}))
    return out


def not_sent(root: Path, mid: str, reason: str) -> None:
    """ORCH-5122: message `mid` never went out (the relay refused it, a secret was found in it, its phone is
    gone). Its line leaves the sent log, so nothing reads it as sent (Chat, `orch ticket show`, the wait for
    an answer, the ticket a reply goes to), and is kept in the not-sent log with the reason, for the
    conversation to show as "Not sent". Bookkeeping: never fails the caller."""
    with contextlib.suppress(OSError, ValueError, TypeError, Refused), _logs_lock(root):
        path = _sent_path(root)
        rows = _lines(path)
        mine = [e for _, e in rows if e.get("id") == mid]
        if not mine:
            return
        net.write_atomic(
            path, "".join(ln + "\n" for ln, e in rows if e.get("id") != mid).encode("utf-8"), True
        )
        log = _sent_path(root, NOT_SENT_LOG)
        if log is None:
            return
        keep = [ln for ln, e in _lines(log) if e.get("id") != mid]
        keep.append(json.dumps({**mine[-1], "not_sent": clean_untrusted(str(reason), 300)}))
        net.write_atomic(log, ("\n".join(keep[-NOT_SENT_MAX:]) + "\n").encode("utf-8"), True)


def forget_not_sent(root: Path, mid) -> None:
    """Take message `mid` out of the not-sent log: it is sent again under the same id, or the person's own
    Chat line already says it failed and is tried again. Never fails the caller."""
    with contextlib.suppress(OSError, ValueError, TypeError, Refused), _logs_lock(root):
        log = _sent_path(root, NOT_SENT_LOG)
        rows = _lines(log)
        if any(e.get("id") == mid for _, e in rows):
            net.write_atomic(
                log, "".join(ln + "\n" for ln, e in rows if e.get("id") != mid).encode("utf-8"), True
            )


def _not_sent(root: Path) -> list[dict]:
    """The messages that never went out, each a sent-log entry with `not_sent`: the reason."""
    return [
        e
        for _, e in _lines(_sent_path(root, NOT_SENT_LOG))
        if isinstance(e.get("id"), str)
        and isinstance(e.get("to"), str)
        and e.get("type") in KINDS
        and isinstance(e.get("not_sent"), str)
    ]


@contextlib.contextmanager
def _sent_locked(root: Path):
    """_logs_lock for the line of a message that left (record_sent, link_sent): of two sends at the same
    moment one line was lost, and with it the ticket a later reply belongs to. A log that stays busy is
    written anyway: that line is worth more than the order."""
    with contextlib.ExitStack() as held:
        with contextlib.suppress(LockBusy):
            held.enter_context(_logs_lock(root))
        yield


def _kept(lines: list[str]) -> list[str]:
    """The last SENT_MAX lines, and before them the lines to a workspace from the last SENT_PEER_DAYS days;
    older ones, up to SENT_ID_DAYS, as a short line (`short`: only what a late note of the relay needs)."""
    older, recent = lines[:-SENT_MAX], lines[-SENT_MAX:]
    now = dt.datetime.now(dt.UTC)
    cut, cut_id = now - dt.timedelta(days=SENT_PEER_DAYS), now - dt.timedelta(days=SENT_ID_DAYS)
    keep = []
    for ln in older:
        try:
            e = json.loads(ln)
            at = dt.datetime.fromisoformat(str(e["at"]).replace("Z", "+00:00"))
        except (ValueError, KeyError, TypeError):
            continue
        if not str(e.get("to", "")).startswith("ws_") or at.tzinfo is None or at < cut_id:
            continue
        if at >= cut or e.get("short") is True:
            keep.append(ln)
        else:
            keep.append(json.dumps({**{k: e[k] for k in SENT_ID_KEYS if k in e}, "short": True}))
    return keep[-SENT_PEER_MAX:] + recent


def link_sent(root: Path, mid: str, ticket: str) -> dict | None:
    """ORCH-3932: give a message we sent (no ticket yet) its ticket afterwards, so an answer to it and every
    later reply find that ticket (relay._sent_ticket). Returns the entry as it is now, or None when the sent
    log has no message `mid` (gone, or never ours). The caller holds relay.lock; the log's own lock is taken
    inside it (ORCH-5793: a send at the same moment lost its line)."""
    path = _sent_path(root)
    if path is None or not path.is_file():
        return None
    with _sent_locked(root):
        lines = path.read_text(encoding="utf-8").splitlines()
        hit = None
        for i, ln in enumerate(lines):
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if (
                isinstance(e, dict)
                and e.get("id") == mid
                and isinstance(e.get("to"), str)
                and not e.get("short")
            ):
                hit = (i, e)
        if hit is None:
            return None
        i, e = hit
        if e.get("ticket") == ticket:
            return e
        e = {**e, "ticket": ticket[:40], "linked_at": tickets.now()}
        lines[i] = json.dumps(e)
        net.write_atomic(path, ("\n".join(lines) + "\n").encode("utf-8"), True)
        return e


def not_received(root: Path, t: dict) -> str | None:
    """ORCH-6418: this ticket waits on another workspace by its name, and the newest message it sent there has
    no receipt and no answer yet: when it was sent (the reader counts how long, as no file changes when a
    minute is over). That workspace may be off or out of reach. From files here, no network."""
    w = t.get("waiting_on")
    ref = str(w.get("ref") or "").strip() if isinstance(w, dict) and w.get("kind") == "external" else ""
    if t.get("status") != "waiting" or not ref:
        return None
    names: dict[str, bool] = {}
    for e in reversed(_sent(root)):
        if e.get("ticket") != t["id"] or e.get("update") or not e["to"].startswith("ws_"):
            continue
        if e["to"] not in names:
            names[e["to"]] = relay._shown_name(root, e["to"], "").casefold() == ref.casefold()
        if names[e["to"]]:
            heard = relay.receipts(root)
            if e["id"] in heard["got"] or e["id"] in heard["request"]:
                return None
            return None if relay._answered(root, e, relay.pickups(root)) else str(e.get("at") or "") or None
    return None


def _sent(root: Path, short: bool = False) -> list[dict]:
    """The messages this workspace sent. `short`: also the old ones kept only as a short line (_kept)."""
    out = []
    path = _sent_path(root)
    try:
        lines = path.read_text(encoding="utf-8").splitlines() if path else []
    except OSError:
        return out
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(e, dict) or not isinstance(e.get("to"), str) or e.get("type") not in KINDS:
            continue
        if short or not e.get("short"):
            out.append(e)
    return out


def _received(root: Path) -> list[dict]:
    out = []
    for f in (root / ".orch" / "inbox").glob("m_*.json"):
        m = net.read_json(f, None)
        if (
            isinstance(m, dict)
            and m.get("id") == f.stem
            and m.get("type") in KINDS
            and isinstance(m.get("from"), str)
        ):
            out.append(m)
    return out


def _yes(given: list[dict], peer: str, kind: str) -> str | None:
    hits = [g for g in given if g.get("peer") == peer and g.get("kind") == kind]
    if not hits:
        return None
    return "always" if any(g.get("mode", "permanent") == "permanent" for g in hits) else "once"


def _here(root: Path, live: list[dict], peer: str, kind: str) -> str | None:
    """What this workspace gave `peer`, as `_yes` says it. A one-time allow that was used up counts no more
    (ORCH-5125): the next task is asked again. An Always from the Always list (grants.py) counts."""
    from orch import grants

    open_ = [g for g in live if not (g.get("mode") == "once" and g.get("used"))]
    grant = _yes(open_, peer, kind)
    if grant != "always" and grants.fits(root, peer, grants.V1_ACTION[kind]) is not None:
        return "always"
    return grant


def _always_ids(root: Path, peer: str) -> dict:
    """The live whole-workspace Always of `peer` for the card's two rights, by grant id: the card's Take back
    (ORCH-4462)."""
    from orch import grants

    mine = [g for g in grants.listing(root, peer) if g.get("scope") == {"of": "workspace"}]
    out = {}
    for right, kind in (("tasks", "delegate"), ("work", "start")):
        ids = [str(g.get("id")) for g in mine if g.get("action") == grants.V1_ACTION[kind]]
        if ids := [i for i in ids if re.fullmatch(r"g_[a-z0-9]{16}", i)][:8]:
            out[right] = ids
    return out


def _state(allowed, grant: str | None) -> str:
    """One right on a workspace card (ORCH-4229): `no` the relay does not allow it (the admin decides),
    `always` an Always is in place, `yes` allowed once, `ask` allowed but asked each time."""
    if not allowed:
        return "no"
    return {"always": "always", "once": "yes"}.get(grant or "", "ask")


def _look(icon, color) -> dict:
    from orch import look

    return {
        "icon": icon if icon in look.ICON_IDS else None,
        "color": color if color in look.COLOR_IDS else None,
    }


def _tags(v) -> list[str]:
    return (
        [t for t in v if isinstance(t, str) and re.fullmatch(r"[a-z0-9-]{1,24}", t)][:8]
        if isinstance(v, list)
        else []
    )


def _ways(out, inbound) -> str:
    return "both" if out and inbound else "out" if out else "in" if inbound else "none"


def _cards(root: Path, got: list[dict], gave: list[dict]) -> dict:
    """ORCH-4229 (owner picked draft B on ORCH-4219): the workspaces this one can talk to as contact cards:
    icon, colour, description, tags, what each side may do; the paired phones in a row below. The messages
    themselves are in Chat. Local files only: workspaces.json (from the relay), allows.json, the logs."""
    from orch import config, look

    d = relay._read_dir(root)
    a = relay.allows(root)
    live = relay.live_given(root)  # an Always taken back no longer counts
    last: dict[str, str] = {}
    for m in got:
        at = str(m.get("created_at") or "")
        if at > last.get(m["from"], ""):
            last[m["from"]] = at
    for e in gave:
        at = str(e.get("at") or "")
        if at > last.get(e["to"], ""):
            last[e["to"]] = at
    me = look.read(root)
    own_name = config.workspace_name(root) or relay._shown_name(
        root, d.get("self") or "", root.resolve().name
    )
    own: dict = {
        "name": plain(own_name, 60),
        **_look(me.get("icon"), me.get("color")),
        "tags": _tags(config.workspace_tags(root)),
    }
    if desc := config.workspace_description(root):
        own["description"] = plain(desc, 200)
    items = []
    for w in d.get("workspaces", []):
        if not isinstance(w, dict) or not isinstance(w.get("id"), str) or not _DM_PEER.fullmatch(w["id"]):
            continue
        pid = w["id"]
        cs, af = w.get("can_send") or {}, w.get("accepts_from") or {}
        texts, files = (_ways(cs.get(k), af.get(k)) for k in ("text", "files"))
        card: dict = {
            "id": pid,
            "name": plain(w.get("name") or pid, 60),
            **_look(w.get("icon"), w.get("color")),
            "online": w.get("online") is True,
            "tags": _tags(w.get("tags")),
            "messages": texts,
            "you": {
                "tasks": _state(cs.get("delegate"), _yes(a["received"], pid, "delegate")),
                "work": _state(cs.get("start"), _yes(a["received"], pid, "start")),
            },
            "they": {
                "tasks": _state(af.get("delegate"), _here(root, live, pid, "delegate")),
                "work": _state(af.get("start"), _here(root, live, pid, "start")),
            },
            "link": f"app:chat/{pid}",
        }
        if files != texts:  # ORCH-5368: texts may be allowed where files are not
            card["files"] = files
        if always := _always_ids(root, pid):
            card["always"] = always
        if w.get("description"):  # UNTRUSTED when the workspace wrote it: shown as plain text only
            card["description"] = plain(w["description"], 200)
        if not card["online"] and (seen := _stamp(w.get("last_seen"))):
            card["seen"] = plain(seen, 40)
        if pid in last and (when := _stamp(last[pid])):
            card["last"] = plain(when, 40)
        items.append(card)
    phones = []
    for p in d.get("phones", []):
        if not isinstance(p, dict) or not isinstance(p.get("id"), str):
            continue
        ph: dict = {
            "name": plain(p.get("name") or "Phone", 60),
            "kind": "browser" if p.get("kind") == "browser" else "phone",
            "online": p.get("online") is True,
        }
        if not ph["online"] and (seen := _stamp(p.get("last_seen"))):
            ph["seen"] = plain(seen, 40)
        if isinstance(p.get("days_left"), int) and p["days_left"] >= 0:
            ph["days_left"] = p["days_left"]
        phones.append(ph)
    return {
        "type": "workspaces",
        "title": "Workspaces you can talk to",
        "own": own,
        "items": items[:50],
        "phones": phones[:20],
        "empty": {
            "title": "No other workspaces yet",
            "text": "Your admin chooses who this workspace can talk to. New ones show up here by themselves.",
        },
    }


TRUST_STATES = ("new_key", "changed", "not_accepted", "not_valid", "withdrawn", "accepted")


def _trust_block(root: Path) -> dict | None:
    """Message keys (ORCH-1203): this workspace's own fingerprint and every contact's fingerprint and
    state, for the Contacts page's `contacts` block. The page says the words; this gives only checked
    values. None while message keys are not on this computer (the page then looks as before)."""
    try:
        from orch import msgtrust, signkey
    except ImportError:
        return None
    try:  # an odd trust store or key file hides this block, never the whole Contacts page
        items = msgtrust.contacts(root)
        me = msgtrust.own_id(root)
    except Exception:  # noqa: BLE001
        return None
    own = None
    try:
        raw = signkey.public_key(root)
        if raw:
            from orch import config

            name = config.workspace_name(root) or relay._shown_name(root, me, root.resolve().name)
            own = {"name": plain(name, 60), "fingerprint": signkey.fingerprint(raw)}
    except Exception:  # noqa: BLE001
        own = None
    rows = []
    for c in items:
        state = str(c.get("state") or "")
        if state not in TRUST_STATES or not c.get("fingerprint"):
            continue
        row = {
            "id": c["id"],
            "name": plain(c.get("name") or "", 60),
            "kind": "phone" if c.get("kind") == "phone" else "workspace",
            "state": state,
            "fingerprint": str(c["fingerprint"]),
            "held": int(c.get("held") or 0),
        }
        if not row["name"] or row["name"] == c["id"]:  # no longer listed on the relay: never a raw id
            row["name"] = "Unlisted phone" if row["kind"] == "phone" else "Unlisted workspace"
        relay_name = plain(c.get("relay_name") or "", 60)
        if relay_name == c["id"]:
            relay_name = ""
        if relay_name and relay_name != row["name"]:
            row["relay_name"] = relay_name
        old = c.get("accepted_fingerprint")
        if old and old != row["fingerprint"]:  # any state: a swapped key is always shown (review, ORCH-1203)
            row["old_fingerprint"] = str(old)
        if state == "not_valid":
            row["refused"] = int(c.get("not_valid") or 0)
        for k in ("accepted_at", "withdrawn_at"):
            if c.get(k):
                row[k] = str(c[k])[:40]
        rows.append(row)
    if not rows and not own:
        return None
    rows.sort(key=lambda r: (TRUST_STATES.index(r["state"]), r["name"].lower()))
    out: dict = {"type": "contacts", "title": "Contacts", "items": rows[:200]}
    if own:
        out["own"] = own
    return out


def _arg(name: str) -> str:
    """A name as one shell word in a hint (quoted when it has spaces)."""
    name = plain(name, 60)
    return f'"{name}"' if any(c in name for c in " '") else name


def _stamp(iso) -> str:
    return net.when(iso) if isinstance(iso, str) else ""


def _about(root: Path, ticket, about) -> str:
    """ORCH-62: what a sent message was about, "ORCH-23 Services: ..." (the key from the local ticket, the
    title the phone was shown); "" for a message about no ticket (and for old log lines)."""
    key = ""
    if isinstance(ticket, str) and ticket:
        with contextlib.suppress(Refused, ValueError, KeyError, OSError):
            key = str(tickets.load(root, ticket).get("key") or "")
    title = plain(about, 80) if isinstance(about, str) and about.strip() else ""
    return " ".join(x for x in (key, title) if x)


def _pickup_state(root: Path, item: dict, m: dict, rec: dict | None, handled: bool) -> None:
    """#2051: a text from another workspace says where it went and which helper run took it. A file
    (ORCH-1762) keeps its name chip first."""
    keep = list(item.get("chips") or []) if m.get("type") == "file" else []
    if rec is None:
        if not handled and relay.is_peer_message(root, m):
            item["chips"] = [*keep, {"label": "Not picked up yet", "tone": "warn"}]
        return
    where = "Chat" if rec.get("general") else _about(root, rec.get("ticket"), None) or "a ticket"
    if rec.get("run"):
        run = f"Run {plain(rec['run'], 40)}, started {_stamp(rec.get('started_at')) or '-'}"
    elif rec.get("not_started"):
        run = f"No helper started: {plain(rec['not_started'], 120)}"
    elif rec.get("hold"):
        run = "Waits for your OK"
    else:
        run = "Waits for a helper"
    item["chips"] = [*keep, {"label": plain(f"Picked up · {where}", 40), "tone": "good"}]
    item["detail"] = [
        {"label": "Passed to", "value": plain(where, 120)},
        {"label": "Helper", "value": run},
    ]


NOT_SENT = "Not sent"  # ORCH-5122: the relay refused it (or a secret was found): it never went out
ANSWERED = "Answered"  # ORCH-3017: a reply of theirs names our message (reply_to)
TASK_ASKS = "Asks your helper to work on it. You decide here whether it may."


def _task_tickets(root: Path) -> dict[str, dict]:
    """Message id of a received task -> the ticket it became (ext.relay.message), else the ticket that asks
    whether it may (ext.relay.allow_message)."""
    out: dict[str, dict] = {}
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        for t in tickets.list_all(root, ext="relay"):
            r = (t.get("ext") or {}).get("relay")
            if not isinstance(r, dict):
                continue
            if isinstance(r.get("message"), str) and r.get("origin") != "phone":
                out[r["message"]] = t
            elif isinstance(r.get("allow_message"), str):
                out.setdefault(r["allow_message"], t)
    return out


def _got_task_state(root: Path, m: dict, t: dict | None, declined: dict) -> tuple[str, dict | None]:
    """ORCH-2549: what became of a task another workspace handed over, from the ticket it became here: the
    line under its title and its state, in the sender's own words (Allowed, Not started, Finished, Declined).
    While the person has not decided it stays the question it is."""
    mid = str(m["id"])
    r = (t.get("ext") or {}).get("relay") if t else None
    if not t or not isinstance(r, dict) or r.get("message") != mid:
        if mid in declined or (t and t.get("status") == "dropped"):
            return "You declined it. Nothing was started.", {"label": relay.DECLINED, "tone": "warn"}
        return TASK_ASKS, None
    key = plain(str(t.get("key") or ""), 40)
    as_ = f" as {key}" if key else ""
    if t.get("status") in ("review", "done"):
        sent = isinstance(r.get("result_sent"), str) and r["result_sent"] != "not sent"
        back = f" The result went back to {relay.name_of(root, m['from'])}." if sent else ""
        return plain(f"Your helper worked on it{as_}.{back}", 200), {"label": relay.FINISHED, "tone": "good"}
    if relay._helper_not_started(t):
        return (
            plain(f"Your helper could not start{' on ' + key if key else ''}. Start it again there.", 200),
            {"label": relay.NOT_STARTED, "tone": "warn"},
        )
    if t.get("status") == "dropped":
        return plain(f"Put aside here{as_}.", 200), None
    return plain(f"Your helper works on it{as_}.", 200), {"label": relay.ALLOWED, "tone": "good"}


def _peer_items(
    root: Path, received: list[dict], sent: list[dict], picked: dict, handled
) -> dict[str, list[tuple[str, dict]]]:
    """Everything said with each workspace, as (time, item) pairs: a text, a file or a handed-over task, from
    `you` or `them`. What a message says about itself comes from what this workspace already records: still in
    the outbox is "Not sent yet"; one that never went out is "Not sent" with the reason (ORCH-5122); sent is
    "Sent"; a task they must allow first is "Waiting for <Name>".
    ORCH-2348: once the other workspace's orch said so, "Delivered" or "Passed on to <ticket>"; "No answer for
    N days" when nothing came back; "Declined" when their person declined a task (ORCH-2189). `full` is the
    text as it was written (O-19); `text` its one line."""
    from orch import relayask

    waiting: dict[str, list[dict]] = {}
    for m in relay.outbox_list(root):
        waiting.setdefault(str(m.get("to")), []).append(m)
    allowed = relay.allows(root)["received"]
    receipts = relay.receipts(root)
    got, got_declined = receipts["got"], receipts["declined"]
    silent: dict[str, int] = {}
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        silent = {e["id"]: e["days"] for e in relay.no_answer(root)}
    by_peer: dict[str, list[tuple[str, dict]]] = {}
    became: dict[str, dict] | None = None  # the tickets received tasks became, read once and only when needed
    # ORCH-3017: (their workspace, our message) -> the first text or file of theirs that answers it (reply_to)
    answers: dict[tuple[str, str], tuple[str, str]] = {}

    def add(peer: str, at: str, item: dict) -> None:
        by_peer.setdefault(peer, []).append((at, item))

    for m in received:
        line, extra = preview(m["type"], m.get("body"))
        body = m.get("body") if isinstance(m.get("body"), dict) else {}
        note = shown_update(body)
        if is_update(m["type"], line, body.get("update")) and not note:
            continue
        at = str(m.get("created_at") or "")
        item: dict = {"id": str(m["id"]), "who": "them", "at": _stamp(at) or "-"}
        rto = m.get("reply_to")
        result = note and body["update"]["kind"] == "result"  # ORCH-4711: the result of what we asked
        answers_ours = m["type"] in ("text", "file") and (not note or result)
        if answers_ours and isinstance(rto, str) and MESSAGE_ID.fullmatch(rto):
            if not result:
                item["reply_to"] = rto  # what it answers (the conversation links the two)
            key = (str(m["from"]), rto)
            if key not in answers or at < answers[key][1]:
                answers[key] = (str(m["id"]), at)
        if note and body["update"]["kind"] != "note":
            item["auto"] = True  # a result or failure: in the conversation, not one more row of the log
        if m["type"] == "file":
            item["file"] = {"name": line, **({"size": extra} if extra else {})}
        elif m["type"] in ("delegate", "start"):
            if became is None:
                became = _task_tickets(root)
            words, state = _got_task_state(root, m, became.get(str(m["id"])), got_declined)
            item["task"] = {"title": line, "note": words}
            if state:
                item["state"] = state
        else:
            item["text"] = line
            if note:
                item["full"] = note_text(body, SENT_TEXT_MAX)
            else:
                item["full"] = clean_untrusted(str(body.get("text") or ""), SENT_TEXT_MAX)
                if who := wrote(body):
                    item["wrote"] = who
        if m["type"] in ("text", "file"):  # where orch passed it on (#2051)
            tmp: dict = {}
            _pickup_state(root, tmp, m, picked.get(m["id"]), m["id"] in handled)
            if tmp.get("chips"):
                item["note"] = tmp["chips"][-1]["label"]
            if tmp.get("detail"):  # passed to which ticket, taken by which helper run
                item["detail"] = tmp["detail"]
        add(m["from"], at, item)
    read_at: dict[str, str] = {}
    for e in sent:
        line = plain(e.get("preview") or "-")
        if is_update(e["type"], line, e.get("update")) and e.get("shown") is not True:  # ORCH-2519: a note
            continue
        at = str(e.get("at") or "")
        item = {"id": str(e["id"]), "who": "you", "at": _stamp(at) or "-"}
        if e.get("update") in ("result", "failure"):
            item["auto"] = True
        pid = e["to"]
        name = relay._shown_name(root, pid, "them")
        if e["type"] == "file":
            item["file"] = {"name": line, **({"size": str(e["extra"])} if e.get("extra") else {})}
        elif e["type"] in ("delegate", "start"):
            task = {"title": line}
            key = _about(root, e.get("ticket"), None)
            if key:
                task["from"] = key
            item["task"] = task
        else:
            item["text"] = line
            # a line from before the whole text was kept has only its first 120 characters
            item["full"] = e["text"] if isinstance(e.get("text"), str) else line
            if not isinstance(e.get("text"), str) and line.endswith("…"):
                item["cut"] = True
        if e.get("by") in ("helper", "person"):
            item["by"] = e["by"]
        unsent = any(w.get("id") == e["id"] for w in waiting.get(pid, []))
        words = e["type"] in ("text", "file")
        answer = answers.get((pid, str(e["id"]))) if words else None
        if pid not in read_at:
            read_at[pid] = relay.read_by(root, pid) if str(pid).startswith("ws_") else ""
        if label := relay.receipt_label(got.get(e["id"])):
            if words and (answer or (read_at[pid] and at <= read_at[pid])):
                # where it went stays, under Read or Answered
                item["detail"] = [{"label": "Delivered", "value": label}]
        if isinstance(why := e.get("not_sent"), str):  # ORCH-5122: it never went out, and why
            if "task" in item:
                item["task"]["note"] = plain(why, 300)
                item["state"] = {"label": NOT_SENT, "tone": "warn"}
            else:
                item["state"] = {"label": plain(f"{NOT_SENT}: {why}", 320), "tone": "warn"}
        elif unsent:
            item["state"] = {"label": "Not sent yet", "tone": "warn"}
        elif (got.get(e["id"]) or {}).get("state") == "declined":  # ORCH-2189: their person said no
            item["state"] = {"label": relay.DECLINED, "tone": "warn"}
        elif (st := (got.get(e["id"]) or {}).get("state")) == "allowed" and (
            asked := relayask.state_label(receipts["request"].get(e["id"]), name)
        ):  # ORCH-6913: a task they said yes to: is a helper there at work yet?
            item["state"] = {"label": plain(asked[0], 60), "tone": asked[1]}
        elif st in (
            "allowed",
            "failed",
            "result",
            "not_delivered",
        ):
            # ORCH-2530: their person allowed the task, their helper could not start, or the result came back
            item["state"] = {
                "label": relay.receipt_label(got[e["id"]]),
                "tone": "warn" if st in ("failed", "not_delivered") else "good",
            }
        elif st == "undelivered":  # ORCH-3386: it never reached the other company
            item["state"] = {"label": relay.NOT_DELIVERED, "tone": "warn"}
        elif asked := relayask.state_label(receipts["request"].get(e["id"]), name):  # ORCH-6261
            item["state"] = {"label": plain(asked[0], 60), "tone": asked[1]}
            if answer:
                item["answer"] = answer[0]
        elif answer:  # ORCH-3017: their reply names this message; the conversation links to it
            item["state"] = {"label": ANSWERED, "tone": "good"}
            item["answer"] = answer[0]
        elif words and read_at[pid] and at <= read_at[pid]:  # their person read up to here (or later)
            item["state"] = {"label": relay.READ, "tone": "good"}
        elif e["type"] in ("delegate", "start") and not _yes(allowed, pid, e["type"]):
            item["state"] = {"label": plain(f"Waiting for {name}", 40), "tone": "warn"}
        elif e["id"] in silent:  # ORCH-2348: the person was asked about it on the ticket
            item["state"] = {"label": f"No answer for {silent[e['id']]} days", "tone": "warn"}
        elif label := relay.receipt_label(got.get(e["id"])):
            item["state"] = {"label": label, "tone": "good"}  # what the other workspace's orch said
        else:
            item["state"] = {"label": "Sent", "tone": "good"}
        add(pid, at, item)
    return by_peer


def sent_lines(root: Path, tid: str) -> list[str]:
    """ORCH-4711: where each message sent to another workspace for ticket `tid` is now (`orch ticket show`):
    "Reports: On their ticket RPT-12 - Can you check the numbers?". The state is the conversation's own
    (_peer_items), so both say the same. Empty, and no other file read, when none was sent."""
    mine = [
        e
        for e in sorted(_sent(root) + _not_sent(root), key=lambda e: str(e.get("at") or ""))
        if e.get("ticket") == tid and str(e.get("to", "")).startswith("ws_")
    ]
    mine = [e for e in mine if not e.get("update")][-SENT_LINES_MAX:]
    if not mine:
        return []
    picked = {r["id"]: r for r in relay.pickups(root)}
    handled = relay.seen(root, strict=False)
    states = {
        it["id"]: it
        for rows in _peer_items(root, _received(root), mine, picked, handled).values()
        for _, it in rows
        if it["who"] == "you"
    }
    out = []
    for e in mine:
        it = states.get(str(e["id"]))
        if it is None:
            continue
        label = it["state"]["label"]
        where = next((d["value"] for d in it.get("detail") or [] if d.get("label") == "Delivered"), "")
        if where and where != "Delivered":
            label += f", {where[0].lower()}{where[1:]}"
        if label == NOT_SENT and (why := (it.get("task") or {}).get("note")):
            label += f": {why}"  # a task that never went out says why here too
        who = relay._shown_name(root, e["to"], str(e.get("to_name") or e["to"]))
        out.append(f"{plain(who, 60)}: {label} - {plain(e.get('preview') or '-', 80)}")
    return out


def thread(root: Path, ws: str) -> list[dict]:
    """O-26 (owner, 28 Nov): what was said with one workspace over the relay, oldest first, for its
    conversation in Chat (chat.dm_conversation): texts, files and handed-over tasks, each {id, at, by,
    text | file | task, status?, note?, detail?, wrote?}. `by` is the workspace's id for theirs (`wrote`:
    "person" or "helper" when their text says who wrote it, ORCH-2458); for ours "helper" or "person" when the
    sent log says who wrote it, else "workspace". `text` is all of it, `cut: true` when only
    its start was kept. Local files only, nothing is written."""
    picked = {r["id"]: r for r in relay.pickups(root)}
    handled = relay.seen(root, strict=False)
    pairs = _peer_items(root, _received(root), _sent(root) + _not_sent(root), picked, handled).get(ws, [])
    out = []
    for at, it in sorted(pairs, key=lambda x: x[0])[-THREAD_MAX:]:
        row: dict = {
            "id": it["id"],
            "at": at,
            "by": ws if it["who"] == "them" else it.get("by") or "workspace",
        }
        if "full" in it:
            row["text"] = it["full"]
            if it.get("cut"):
                row["cut"] = True
        for k in ("file", "task", "note", "detail", "wrote", "answer", "reply_to"):
            if k in it:
                row[k] = it[k]
        if "state" in it:
            row["status"] = it["state"]
        out.append(row)
    return out


_DM_PEER = re.compile(r"ws_[a-z0-9]{10}")


def view(root: Path) -> dict:
    now = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    out: dict = {"schema": "orch.addon-view/1", "generated_at": now, "blocks": []}
    try:
        net.load_service(root, "relay")
    except Refused:
        # D5 (26 Nov): what happened and what to do, one button to the place that connects it (the dashboard
        # draws the header link as the notice's button); RP8: the page says Relay.
        out["notice"] = "Relay is not connected yet. Paste the text from your admin to connect it."
        out["notice_tone"] = "warn"
        out["header"] = {"link": {"label": "Connect Relay", "to": "app:settings/phone"}}
        out["blocks"].append(
            {
                "type": "workspaces",
                "title": "Workspaces you can talk to",
                "items": [],
                "empty": {
                    "title": "No workspaces yet",
                    "text": "The workspaces your admin connects to you show here once Relay is connected.",
                },
            }
        )
        return out
    down = relay.away(root)  # ORCH-5125: never "Connected" while the relay gives no answer
    if not down:
        with contextlib.suppress(Exception):  # the admin's settings changed: pick them up now
            relay.auto_refresh(root)
        relay.send_waiting(root)  # ORCH-2312: the open page sends what waits; no `orch relay` command needed
    got, gave = _received(root), _sent(root)
    cards = _cards(root, got, gave)
    peers = cards["items"] or cards["phones"]
    waiting = len(relay.outbox_list(root))
    if waiting:
        s = "s" if waiting != 1 else ""
        problem = relay.outbox_problem(root) or relay.key_refused(root)
        out["notice"] = (
            f"{waiting} message{s} {'waits' if waiting == 1 else 'wait'} to be sent: {problem}"
            if problem
            else f"The relay can't be reached. You can keep writing. {waiting} message{s} "
            + (
                "waits here and goes out by itself."
                if waiting == 1
                else "wait here and go out by themselves."
            )
            + " Nothing is lost."
        )
        out["notice_tone"] = "warn"
        out["header"] = {"status": {"label": "Waiting to send", "tone": "warn"}}
        out["button"] = {"label": "Try now", "action": {"op": "addon.refresh"}}
    elif why := relay.key_refused(root):  # ORCH-5605: unlinked for silence, or the access key was replaced
        out["notice"] = why
        out["notice_tone"] = "warn"
        out["header"] = {
            "status": {"label": "Not connected", "tone": "warn"},
            "link": {"label": "Connect Relay", "to": "app:settings/phone"},
        }
    elif down:
        out["notice"] = (
            "The relay can't be reached. You can keep writing. Messages wait here and go out by themselves."
            " Nothing is lost."
        )
        out["notice_tone"] = "warn"
        out["header"] = {"status": {"label": "Not reachable", "tone": "warn"}}
    elif idle := relay.idle_notices(root):  # ORCH-2798: a phone or workspace is removed soon for silence
        out["notice"] = _idle_notice(idle)
        out["notice_tone"] = "warn"
        out["header"] = {"status": {"label": "Connected", "tone": "good"}}
    else:
        out["notice"] = "Connected. Write to the workspaces your admin connected."
        out["notice_tone"] = "good"  # the page shows the pill instead of a banner for this one
        out["header"] = {"status": {"label": "Connected", "tone": "good"}}
    trust = _trust_block(root)
    if trust:
        out["blocks"].append(trust)
    if peers and "link" not in out["header"]:
        out["header"]["link"] = {"label": "Open Chat", "to": "app:chat"}  # where the conversations are
    if down or relay.key_refused(root):
        cards["unreachable"] = True  # nobody is shown as online: it cannot be known
    out["blocks"].append(cards)
    return out


NEW_CONTACT_DAYS = 3


def _set_aside_rows(root: Path, now: dt.datetime) -> list[dict]:
    """ORCH-4802: a message orch could not handle and set aside, for relay.SET_ASIDE_DAYS: who sent it and
    why. Not its words (they may be what was refused)."""
    rows = []
    for mid, rec in relay.set_aside(root).items():
        try:
            at = dt.datetime.fromisoformat(str(rec.get("at")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if (
            not re.fullmatch(r"m_[a-z0-9]{16}", mid)
            or at.tzinfo is None
            or now - at > dt.timedelta(days=relay.SET_ASIDE_DAYS)
        ):
            continue
        who = plain(relay._shown_name(root, str(rec.get("from")), "another workspace"), 60)
        why = plain(str(rec.get("why") or ""), 300)
        rows.append(
            {
                "id": f"relay:set-aside:{mid}",
                "source": "relay",
                "kind": "relay:set-aside",
                "ticket": None,
                "title": f"A message from {who} was not handled",
                "text": plain(f"{why} It was set aside so the next messages still arrive.", 480),
                "tone": "warn",
                "since": at.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "cli": f"orch relay done {mid}",
                "actions": [{"label": "OK", "verb": "done", "target": mid}],
            }
        )
    return rows


def needs(root: Path, now: dt.datetime | None = None) -> list[dict]:
    """Home rows (contracts/needs.schema.json) for a workspace the admin paired and this one took in on its
    first message (RP3 A): one quiet line each, for three days; OK puts it off for the day. No network."""
    from orch import msgtrust

    now = now or dt.datetime.now(dt.UTC)
    rows = _set_aside_rows(root, now)
    try:
        known = msgtrust.contacts(root)
    except Refused:  # turned on but not connected to a relay yet: nobody new, and nothing wrong to say
        return rows
    # ORCH-5547: another computer took this workspace over with a connect code, or the relay unlinked it
    if why := relay.key_refused(root):
        moved = "" if why == relay.UNLINKED else "It may have moved to another computer. "
        rows.append(
            {
                "id": "relay:key-refused",
                "source": "relay",
                "kind": "relay:key-refused",
                "ticket": None,
                "title": "This workspace is not connected to Relay any more",
                "text": f"{why} {moved}To use it here, open Settings, Relay.",
                "tone": "warn",
                "since": relay.key_refused_since(root) or now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "actions": [{"label": "Later", "later": True}],
            }
        )
    have = relay._read_dir(root).get("workspaces")  # None: no list fetched yet, so nobody is known to be gone
    listed = {w.get("id") for w in have if isinstance(w, dict)} if isinstance(have, list) else None
    for c in known:
        if c.get("kind") == "workspace" and c.get("state") == "changed" and int(c.get("held") or 0) > 0:
            # ORCH-5547: it moved to another computer: its messages wait until a person accepts the new key
            name, n = plain(c.get("name") or "Another workspace", 60), int(c["held"])
            wait = f"1 message from {name} waits" if n == 1 else f"{n} messages from {name} wait"
            rows.append(
                {
                    "id": f"relay:workspace-key:{c['id']}",
                    "source": "relay",
                    "kind": "relay:workspace-key",
                    "ticket": None,
                    "title": f"Check {name} in Contacts",
                    "text": f"{wait}: its key changed. "
                    "If it moved to another computer, open Relay, Contacts to accept it.",
                    "tone": "warn",
                    "since": c.get("accepted_at") or now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "actions": [{"label": "Later", "later": True}],
                }
            )
            continue
        if c.get("kind") == "phone" and c.get("state") == "changed":
            name = plain(c.get("name") or "Your device", 60)
            rows.append(
                {
                    "id": f"relay:device-key:{c['id']}",
                    "source": "relay",
                    "kind": "relay:device-key",
                    "ticket": None,
                    "title": f"Check {name} on the Relay page",
                    "text": f"{name} paired again and cannot answer yet. Open Relay to accept it.",
                    "tone": "warn",
                    "since": c.get("accepted_at") or now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "actions": [{"label": "Later", "later": True}],
                }
            )
            continue
        if (
            c.get("kind") != "workspace"
            or c.get("accepted_by") != "relay-pairing"
            or c.get("state") != "accepted"
        ):
            continue
        try:
            since = dt.datetime.fromisoformat(str(c.get("accepted_at")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if since.tzinfo is None or not dt.timedelta(0) <= now - since <= dt.timedelta(days=NEW_CONTACT_DAYS):
            continue
        if listed is not None and c["id"] not in listed:
            continue  # the admin removed it since: its name is gone, and nobody can write to it
        name = plain(c.get("name") or "Another workspace", 60)
        rows.append(
            {
                "id": f"relay:new-contact:{c['id']}",
                "source": "relay",
                "kind": "relay:new-contact",
                "ticket": None,
                "title": f"New contact: {name}",
                "text": f"New contact: {name}, connected by your admin. Their messages are in Chat.",
                "tone": "warn",
                "since": since.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "actions": [{"label": "OK", "later": True}],
            }
        )
    return rows
