"""Who works here (ORCH-6954, owner 1 Jan 2027): a workspace has its owner, nobody else is added to it. With a
relay, people and their phones are managed there, and the relay says whose phone a message comes from.

One file, `.orch/local/people.json` (this machine only, never synced), written only by the owner at this
computer when a phone is cut off or let in again. A workspace without the file works the same ("off").

    {"schema": "orch.people/1", "revision": 3,
     "people": [{"id": "pr_k3f9q2m1xa", "name": "Sam", "rights": ["write", "decide", "start"], "owner": true,
                 "added_at": "...", "removed_at": null}],
     "devices": [{"id": "ph_...", "kind": "phone", "person": null, "cut_at": "...", "let_in_at": null}],
     "log": [{"at": "...", "by": "human:pr_...", "device": "machine", "what": "Cut phone ph_..."}]}

Rules:
- The owner may do everything. Other people in a file from before ORCH-6954 may do nothing here any more; they
  stay in it so old history still shows their names.
- A phone tied to such a person in an old file is let in only when the relay says whose it is (fail closed).
- A broken file is never "everyone allowed": `load` raises Broken and nothing is stamped or shown from it.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import secrets
import string
import tempfile
import time
from pathlib import Path

from orch import procs
from orch.errors import Refused

SCHEMA = "orch.people/1"
RIGHTS = ("write", "decide", "start")
MACHINE = "machine"  # the device id of the workspace's own computer (dashboard and CLI at the machine)
MAX_LOG = 200
_ID_RE = re.compile(r"pr_[a-z0-9]{10}")
_ALPHABET = string.ascii_lowercase + string.digits
NOT_HERE = (
    "Only the owner can cut off a phone or let it in again. Ask the owner to do it in Settings, People."
)
# Set by the dashboard on the orch it runs for a token-login browser (ORCH-1035): that is another person,
# signed in from anywhere, never the owner at this computer (ORCH-1486).
BROWSER_ENV = "ORCH_BROWSER_PERSON"


DAMAGED = (
    "The people list is damaged. Move the file .orch/local/people.json away, then cut off lost phones again."
)


class Broken(Refused):
    """The people file is there but can't be read or is not in the expected form (fail closed)."""


def path(root: Path) -> Path:
    return Path(root) / ".orch" / "local" / "people.json"


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def clean_name(value) -> str:
    """One short plain name: printable letters of any language, digits, spaces and . _ @ ' -; 1 to 40 long."""
    from orch import personid

    if not isinstance(value, str):
        raise Refused("Type a name.")
    try:
        return personid.clean_name(value)  # the one name rule (ORCH-3473)
    except personid.BadName as e:
        raise Refused(
            "Type a name (letters, digits and spaces)." if str(e) == "Type a name." else str(e)
        ) from None


# ------------------------------------------------------------------ read


def _valid(doc) -> bool:
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or not isinstance(doc.get("revision"), int):
        return False
    people, devices, log = doc.get("people"), doc.get("devices", []), doc.get("log", [])
    if not isinstance(people, list) or not isinstance(devices, list) or not isinstance(log, list):
        return False
    if any(not isinstance(d, dict) for d in devices) or any(not isinstance(x, dict) for x in log):
        return False
    ids = set()
    for p in people:
        if not isinstance(p, dict) or not isinstance(p.get("id"), str) or not _ID_RE.fullmatch(p["id"]):
            return False
        if p["id"] in ids or not isinstance(p.get("name"), str) or not p["name"].strip():
            return False
        if not isinstance(p.get("rights"), list) or any(r not in RIGHTS for r in p["rights"]):
            return False
        ids.add(p["id"])
    owners = [p for p in people if p.get("owner") is True and not p.get("removed_at")]
    return len(owners) >= 1


_CACHE: dict[str, tuple[tuple, dict | None]] = {}


def load(root: Path) -> dict | None:
    """The person list, or None when it is off (no file). A file that can't be read raises Broken."""
    p = path(root)
    try:
        st = p.stat()
    except FileNotFoundError:
        return None
    except OSError as e:
        raise Broken("The people list can't be read.") from e
    key = (st.st_mtime_ns, st.st_size, st.st_ino)
    hit = _CACHE.get(str(p))
    if hit and hit[0] == key:
        if hit[1] is None:
            raise Broken(DAMAGED)
        return json.loads(json.dumps(hit[1]))
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = None
    good = doc if _valid(doc) else None
    _CACHE[str(p)] = (key, good)
    if good is None:
        raise Broken(DAMAGED)
    return json.loads(json.dumps(good))


def state(root: Path) -> str:
    """off (no list), on, or broken."""
    try:
        return "on" if load(root) is not None else "off"
    except Broken:
        return "broken"


def owner(doc: dict | None) -> dict | None:
    for p in (doc or {}).get("people") or []:
        if p.get("owner") is True and not p.get("removed_at"):
            return p
    return None


def _is_owner(p: dict) -> bool:
    return p.get("owner") is True and not p.get("removed_at")


def name_of(doc: dict | None, by: str) -> str | None:
    """The name for `human:pr_...` (or a bare pr_ id): "Lea", "Lea (removed)"; None for anything else."""
    pid = by[6:] if isinstance(by, str) and by.startswith("human:") else by
    if not isinstance(pid, str) or not _ID_RE.fullmatch(pid):
        return None
    for p in (doc or {}).get("people") or []:
        if p["id"] == pid:
            return p["name"] + ("" if _is_owner(p) else " (removed)")
    return "Someone removed"


def names(root: Path) -> dict[str, str]:
    """{person id: name to show}: everyone ever on the list (removed marked; none when off or broken), and
    everyone who signed in here by password or relay (`pw.p_…`, `relay.rp_…`, orch.personid, ORCH-3473)."""
    from orch import personid

    out = personid.names(root)
    try:
        doc = load(root)
    except Broken:
        return out
    out.update({p["id"]: name_of(doc, p["id"]) for p in (doc or {}).get("people") or []})
    return out


def show(root: Path, by: str) -> str:
    """How an actor reads for a person: a person id or a sign-in id becomes the name; everything else stays as
    written (old history keeps `human:<os user>`, `human:<name>`, `human:<phone name>`, `human:ph_...`)."""
    from orch import personid

    try:
        doc = load(root)
    except Broken:
        doc = None
    return name_of(doc, by) or personid.show(root, by) or by


def line_who(names_: dict[str, str], by: str, person=None) -> str:
    """Who a history line or answer reads as in the terminal (same rule as the dashboard): a line stamped with
    a person of the list (a phone's line, `person`) is that person's name, a `human:pr_...` actor its name;
    anything else stays as written. `names_` comes from names(root), once per read; with the list off or
    damaged it is empty and every actor stays as written."""
    if isinstance(person, str) and person in names_:
        return names_[person]
    pid = by[6:] if isinstance(by, str) and by.startswith("human:") else None
    if pid is not None and pid in names_:  # a person id or a sign-in id (pw.…, relay.…) with a name
        return names_[pid]
    if names_ and pid is not None and _ID_RE.fullmatch(pid):
        return names_.get(pid, "Someone removed")
    return by


def view(root: Path) -> dict:
    """What Settings shows: {state, revision, people: [the owner], phones, refused}. The phones also show
    while there is no file: the relay lists them."""
    try:
        doc = load(root)
    except Broken:
        return {"state": "broken", "revision": None, "people": []}
    o = owner(doc)
    return {
        "state": "off" if doc is None else "on",
        "revision": doc["revision"] if doc else None,
        "people": [{"id": o["id"], "name": o["name"], "owner": True}] if o else [],
        "phones": phones_view(root, doc or {}),
        "refused": refused(root),
    }


def phones_view(root: Path, doc: dict) -> list[dict]:
    """The phones Settings shows: every phone paired on the relay now (its last snapshot) plus every phone
    cut off here: [{id, name, kind, paired, cut, relay, no_right}]. Names come from the relay (display text
    only); `kind` is "browser" for a browser signed in on the relay's own page (ORCH-1197), else "phone".
    `relay`: {name, right} of the person it belongs to. `no_right`: that person may do nothing here.
    A browser is cut and checked exactly like a phone. Nothing when the relay is not set up."""
    snap = Path(root) / ".agents" / "skills" / "orch-relay" / "workspaces.json"
    try:
        paired = json.loads(snap.read_text(encoding="utf-8")).get("phones") or []
    except (OSError, ValueError, AttributeError):
        paired = []
    out, seen = [], set()
    for ph in paired:
        if isinstance(ph, dict) and isinstance(ph.get("id"), str) and PHONE_RE.fullmatch(ph["id"]):
            seen.add(ph["id"])
            name = _phone_name(ph.get("name"), ph["id"])
            out.append({"id": ph["id"], "name": name, "kind": _kind(ph), "paired": True})
    for d in doc.get("devices") or []:
        if d.get("cut_at") and d.get("id") not in seen and PHONE_RE.fullmatch(str(d.get("id"))):
            # no longer on the relay (removed there): the name it had when it was cut, else its id
            out.append(
                {
                    "id": d["id"],
                    "name": _phone_name(d.get("name"), d["id"]),
                    "kind": _kind(d),
                    "paired": False,
                }
            )
    for ph in out:
        d = _device(doc, ph["id"]) or {}
        ph["cut"] = bool(d.get("cut_at"))
        rp = relay_person(root, ph["id"]) if ph["paired"] else None
        if rp and rp["label"] and rp["right"]:
            ph["relay"] = {"name": _phone_name(rp["name"], "Someone"), "right": rp["right"]}
        elif ph["paired"] and (rp or _old_tie(doc, ph["id"])):
            ph["no_right"] = True
    return out


def _kind(rec) -> str:
    """'browser' or 'phone' (anything else, or nothing, from an older relay: a phone)."""
    return "browser" if isinstance(rec, dict) and rec.get("kind") == "browser" else "phone"


def paired_kind(root: Path, phone: str) -> str:
    """The kind the relay's last snapshot gives this device ('phone' when it is not there)."""
    snap = Path(root) / ".agents" / "skills" / "orch-relay" / "workspaces.json"
    try:
        phones = json.loads(snap.read_text(encoding="utf-8")).get("phones") or []
    except (OSError, ValueError, AttributeError):
        phones = []
    return next((_kind(p) for p in phones if isinstance(p, dict) and p.get("id") == phone), "phone")


def _phone_name(value, fallback: str) -> str:
    name = " ".join("".join(c for c in str(value or "") if c.isprintable()).split())[:40]
    return name or fallback


# ------------------------------------------------------------------ stamping new history lines


LOCAL_VIA = ("cli", "dashboard")  # where a line made at this computer comes from (tickets.env_via)


def stamp(root: Path, line: dict) -> None:
    """A NEW history line core made in this process (tickets.write calls it before the digest is recorded):
    once the list is on, a person's action at this machine records the owner's person id and device `machine`.
    Allowlist only: a human line made at this machine's CLI or dashboard (via cli / dashboard), not from a
    helper's environment and not a phone (`human:ph_...`). A person id typed in `--by` still stamps the owner
    (whoever sits at the machine is the owner). Everything else stays unstamped: phones (step 4), relay and
    chat lines from other workspaces, helpers, system lines. A line that names a person is left alone.
    Never raises."""
    try:
        if not isinstance(line, dict) or "person" in line:
            return
        by, via = line.get("by"), line.get("via")
        acting = _ACTING.get()
        if via == "phone" and acting is not None:  # a phone the people check let in (who_sent): its person
            line["person"], line["device"] = acting
            return
        # what that phone's text made (its "Ticket created" line): the same person, for showing only
        if acting is not None and by == f"agent:relay from {acting[1]}":
            line["person"], line["device"] = acting
            return
        if not isinstance(by, str) or not by.startswith("human:") or via not in LOCAL_VIA:
            return
        if by.startswith(("human:ph_", "human:br_")):
            return
        from orch import tickets

        if tickets.agent_tool() or os.environ.get(BROWSER_ENV):  # a token-login browser is not the owner
            return
        o = owner(load(root))
        if o is None:
            return
        line["person"], line["device"] = o["id"], MACHINE
    except Exception:  # noqa: BLE001 - a broken or missing list stamps nothing
        return


def stamp_lines(root: Path, lines: list) -> None:
    """stamp() for each new line; nothing is read when there are none, or no file and no phone acts."""
    if lines and (_ACTING.get() is not None or path(root).exists()):
        for line in lines:
            stamp(root, line)


# ------------------------------------------------------------------ write


def _guard(by: str | None = None) -> None:
    """Only the owner at this computer changes the list (ORCH-1160 rights table: people and devices, owner).
    Refused: a helper's environment, a token-login browser of the dashboard, a phone's message being handled,
    and an acting --by that is a phone, a browser or a person id. A person id of the owner is checked against
    the list in _change (owner_only)."""
    from orch import tickets

    if tickets.agent_tool() or os.environ.get(BROWSER_ENV) or _ACTING.get() is not None:
        raise Refused(NOT_HERE)
    if by is None:
        return
    if not isinstance(by, str) or not by.startswith("human:") or by.startswith(("human:ph_", "human:br_")):
        raise Refused(NOT_HERE)


def _owner_only(doc: dict | None, by: str | None) -> None:
    """--by human:pr_... is allowed only for the owner's own id (fail closed without a list)."""
    pid = by[6:] if isinstance(by, str) and by.startswith("human:pr_") else None
    if pid is None:
        return
    o = owner(doc)
    if o is None or o["id"] != pid:
        raise Refused(NOT_HERE)


@contextlib.contextmanager
def _locked(root: Path):
    from orch import tickets

    with tickets.locked(Path(root), "people-list"):
        yield


def _save(root: Path, doc: dict) -> None:
    p = path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".tmp-people-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, indent=1, ensure_ascii=False)
            f.write("\n")
        procs.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _new_id(doc: dict) -> str:
    taken = {p["id"] for p in doc.get("people") or []}
    while True:
        pid = "pr_" + "".join(secrets.choice(_ALPHABET) for _ in range(10))
        if pid not in taken:
            return pid


def _change(root: Path, what, *, expect: int | None = None, by: str | None = None) -> dict:
    """Under the lock: load, check the revision the person saw (if given), apply `what(doc) -> log`, save."""
    _guard(by)
    with _locked(root):
        doc = load(root)
        _owner_only(doc, by)
        if expect is not None and doc is not None and doc["revision"] != expect:
            raise Refused("The phones changed meanwhile. Look again and try once more.")
        doc = doc or _first(root)
        text = what(doc)
        o = owner(doc)
        doc["revision"] += 1
        doc.setdefault("log", []).append(
            {"at": now(), "by": "human:" + o["id"], "device": MACHINE, "what": text}
        )
        doc["log"] = doc["log"][-MAX_LOG:]
        _save(root, doc)
        return doc


def _first(root: Path) -> dict:
    """The file's first content: the owner, under the name this computer uses ("You: ...", else its user)."""
    from orch import tickets, whoami

    name = whoami.current(root) or tickets.current_actor().split(":", 1)[1]
    doc = {"schema": SCHEMA, "revision": 0, "people": [], "devices": [], "log": []}
    me = {"id": _new_id(doc), "name": name, "rights": list(RIGHTS), "owner": True}
    doc["people"].append({**me, "added_at": now(), "removed_at": None})
    return doc


# ------------------------------------------------------------------ phones
# A phone is paired with, and belongs to a person on, the relay (never here). Here the owner only cuts one
# off, or lets it in again. Checked on the workspace when a message arrives, and again when queued work really
# starts.

PHONE_RE = re.compile(r"ph_[A-Za-z0-9_-]{1,64}")
ACTIONS = ("text", "answer", "merge", "allow", "mobile_off", "start")
_ACTING: contextvars.ContextVar = contextvars.ContextVar("orch_people_acting", default=None)


class PhoneRefused(Refused):
    """A phone may not do this (not paired, cut, or the relay gives its person no right). `why` is plain."""


def _device(doc: dict, phone: str) -> dict | None:
    for d in doc.get("devices") or []:
        if isinstance(d, dict) and d.get("id") == phone:
            return d
    return None


def relay_person(root: Path, phone: str) -> dict | None:
    """Who the relay says this phone belongs to (ORCH-6954): {label: `relay.rp_...` (None when unreadable),
    name, right: owner | member | None}. None when the relay does not say (an older relay)."""
    from orch import personid

    p = _relay_phone(root, phone)
    if p is None or "person" not in p:
        return None
    rp = p["person"] if isinstance(p["person"], dict) else {}
    right = rp.get("right")
    return {
        "label": personid.signin_label("relay", rp.get("id")),
        "name": rp.get("name"),
        "right": right if right in ("owner", "member") else None,
    }


def _relay_silent(root: Path, phone: str) -> bool:
    """The relay does not say whose `phone` is: it is listed without a person, or it is not listed and no
    listed phone has one (an older relay, or no list read yet: as before, the relay itself lets only paired
    phones in). A phone gone from a relay that names people is not silent."""
    p = _relay_phone(root, phone)
    return "person" not in p if p is not None else not any("person" in x for x in _relay_phones(root))


def relay_phones_of(root: Path, doc: dict | None, phone: str) -> list[str] | None:
    """`phone` and the other paired, uncut phones of its relay person, `phone` first. None: the relay does
    not say whose `phone` is."""
    rp = relay_person(root, phone)
    if rp is None:
        return None
    rest = []
    for p in _relay_phones(root):
        pid = p.get("id")
        if pid != phone and isinstance(pid, str) and PHONE_RE.fullmatch(pid):
            other = relay_person(root, pid)
            if other and other["label"] == rp["label"] and not (_device(doc or {}, pid) or {}).get("cut_at"):
                rest.append(pid)
    return [phone, *(rest if rp["label"] else [])]


def _old_tie(doc: dict | None, phone: str) -> bool:
    """A file from before ORCH-6954 ties `phone` to someone other than the owner, or still lists other people
    and does not say whose it is. It never becomes the owner's by itself: the relay has to name its person."""
    if not doc:
        return False
    who = (_device(doc, phone) or {}).get("person")
    if who:
        return who != (owner(doc) or {}).get("id")
    return any(not _is_owner(p) and not p.get("removed_at") for p in doc["people"])


def _cut_off(doc: dict | None, phone: str) -> bool:
    return bool((_device(doc or {}, phone) or {}).get("cut_at"))


def owner_phone(doc: dict | None, phone: str, root: Path) -> bool:
    """ORCH-3059: the phone is the owner's own: the relay says so, or the relay does not say (an older
    one)."""
    if _cut_off(doc, phone):
        return False
    if (rp := relay_person(root, phone)) is not None:
        return rp["right"] == "owner"
    return _relay_silent(root, phone) and not _old_tie(doc, phone)


def who_sent(root: Path, phone: str, action: str, *, paired: bool = True) -> tuple[str, str] | None:
    """The person and device for a message from `phone` that wants to do `action`.

    A relay that says whose phone it is decides (ORCH-6954): the person is that sign-in (`relay.rp_...`). An
    owner of the workspace may do everything, a member everything but allow another workspace. An older relay
    that does not say: the phone is the owner's. None: that, and there is no file here to name the owner.

    Raises PhoneRefused when the phone is cut, not paired any more, without a right on the relay, or the file
    here is damaged (fail closed)."""
    try:
        doc = load(root)
    except Broken:
        raise PhoneRefused("the list of cut off phones is damaged, so no phone is let in") from None
    rp = relay_person(root, phone)
    well = isinstance(phone, str) and PHONE_RE.fullmatch(phone) is not None
    if doc is None and rp is None and (not well or _relay_silent(root, phone)):
        return None
    if not well:
        raise PhoneRefused("not a phone")
    if _cut_off(doc, phone):
        raise PhoneRefused("this phone was cut off")
    if not paired or (rp is None and not _relay_silent(root, phone)):
        raise PhoneRefused("this phone is not paired with this workspace any more")
    if action not in ACTIONS:
        raise PhoneRefused("unknown action")
    if rp is not None:
        return _relay_who(root, action, rp), phone
    if _old_tie(doc, phone):
        raise PhoneRefused("the relay does not say yet whose phone this is")
    return owner(doc)["id"], phone


def _relay_who(root: Path, action: str, rp: dict) -> str:
    from orch import personid

    if rp["label"] is None or rp["right"] is None:
        raise PhoneRefused("the person of this phone has no access to this workspace")
    if action == "allow" and rp["right"] != "owner":
        raise PhoneRefused("only an owner of this workspace may allow that")
    personid.remember(root, rp["label"], rp["name"])
    return rp["label"]


def someone_else_may(root: Path, phone: str, action: str) -> bool:
    """Another paired phone than `phone` would be let in for `action` (asking again is then of use)."""
    for other in _relay_phones(root):
        pid = other.get("id")
        if isinstance(pid, str) and pid != phone and PHONE_RE.fullmatch(pid):
            try:
                who_sent(root, pid, action)
                return True
            except PhoneRefused:
                continue
    return False


@contextlib.contextmanager
def acting(who: tuple[str, str] | None):
    """While a checked phone's message is handled: its person is the actor (phone_actor) and its new history
    lines carry person and device (stamp). None (list off): nothing changes."""
    token = _ACTING.set(who)
    try:
        yield
    finally:
        _ACTING.reset(token)


def acting_phone() -> str | None:
    """The phone whose message is being handled (inside acting), else None."""
    who = _ACTING.get()
    return who[1] if who is not None else None


def phone_actor(phone: str) -> str | None:
    """`human:pr_...` while the people check let this phone in (inside acting), else None."""
    who = _ACTING.get()
    return f"human:{who[0]}" if who is not None and who[1] == phone else None


def note_refused(root: Path, phone: str, why: str) -> None:
    """One line per refused phone message in .orch/local/people-refused.jsonl (newest 200 kept; no message
    content). Written from any process (also a helper's inbox read), so not in people.json."""
    p = Path(root) / ".orch" / "local" / "people-refused.jsonl"
    with contextlib.suppress(OSError):
        p.parent.mkdir(parents=True, exist_ok=True)
        lines = p.read_text(encoding="utf-8").splitlines()[-199:] if p.exists() else []
        lines.append(json.dumps({"at": now(), "device": phone[:70], "why": why[:200]}, ensure_ascii=False))
        tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        procs.replace(tmp, p)


def refused(root: Path, limit: int = 20) -> list[dict]:
    p = Path(root) / ".orch" / "local" / "people-refused.jsonl"
    out = []
    with contextlib.suppress(OSError):
        for line in p.read_text(encoding="utf-8").splitlines()[-limit:]:
            with contextlib.suppress(ValueError):
                x = json.loads(line)
                if isinstance(x, dict):
                    out.append(x)
    return out


def _relay_phones(root: Path) -> list[dict]:
    """The phones of the relay's last snapshot (refresh writes it); [] without one."""
    snap = Path(root) / ".agents" / "skills" / "orch-relay" / "workspaces.json"
    try:
        phones = json.loads(snap.read_text(encoding="utf-8")).get("phones") or []
    except (OSError, ValueError, AttributeError):
        return []
    return [p for p in phones if isinstance(p, dict)] if isinstance(phones, list) else []


def _relay_phone(root: Path, phone: str) -> dict | None:
    return next((p for p in _relay_phones(root) if p.get("id") == phone), None)


def paired_now(root: Path, phone: str) -> bool:
    """The phone is in the relay's last snapshot of phones paired with this workspace."""
    return _relay_phone(root, phone) is not None


def phone_may_start(root: Path, phone: str, queued_at: str | None = None) -> bool:
    """For queued work at the moment it would start: who_sent lets the phone in now, and the work was queued
    after the phone was last let in again (that never revives what it queued before the cut). Never raises."""
    try:
        doc = load(root)
        if doc is None and _relay_silent(root, phone):
            return True  # nothing cut here and the relay names nobody
        who_sent(root, phone, "start", paired=paired_now(root, phone))
        since = _let_in_at(doc, phone)
        # no time on the queued item, or the same second: it can't be shown to come after (fail closed)
        return not since or (bool(queued_at) and str(queued_at) > since)
    except PhoneRefused:
        return False
    except Exception:  # noqa: BLE001 - anything unexpected: no start (fail closed)
        return False


def _let_in_at(doc: dict | None, phone: str) -> str | None:
    """When the owner last let this phone in again (`tied_at`: the same in a file from before ORCH-6954)."""
    d = _device(doc or {}, phone) or {}
    return max((str(d[k]) for k in ("let_in_at", "tied_at") if d.get(k)), default=None)


def phones_of_writer(root: Path, phone: str) -> list[str] | None:
    """ORCH-2551: with several people on the relay, the phones a Chat answer to `phone`'s text goes to: every
    phone of the person who wrote it, the writing phone first. None when there is nothing to narrow: the file
    here is unreadable, or every paired phone is theirs. A relay that does not say whose it is: every phone
    that is let in here as the owner's."""
    try:
        doc = load(root)
    except Broken:
        return None
    paired = [p["id"] for p in _relay_phones(root) if isinstance(p.get("id"), str)]
    mine = relay_phones_of(root, doc, phone)
    if mine is None:
        mine = [phone, *(p for p in paired if p != phone and owner_phone(doc, p, root))]
    return mine if set(paired) - set(mine) else None


def _relay_phone_name(root: Path, phone: str) -> str | None:
    snap = Path(root) / ".agents" / "skills" / "orch-relay" / "workspaces.json"
    try:
        for ph in json.loads(snap.read_text(encoding="utf-8")).get("phones") or []:
            if isinstance(ph, dict) and ph.get("id") == phone and ph.get("name"):
                return _phone_name(ph["name"], phone)
    except (OSError, ValueError, AttributeError):
        pass
    return None


def cut(root: Path, phone: str, *, expect: int | None = None, by: str | None = None) -> dict:
    """Cut one phone (a lost phone): every message from it is refused from now on. The caller (cli_people)
    then takes this workspace off the phone's list on the relay (drop_cut_phones), so it sees nothing more
    either; the relay admin page still lists the phone itself."""
    out = {}

    def cut_it(doc):
        d = _device(doc, phone)
        if d is None and PHONE_RE.fullmatch(phone or "") and paired_now(root, phone):
            d = {"id": phone, "kind": paired_kind(root, phone), "person": None, "cut_at": None}
            doc.setdefault("devices", []).append(d)
        if d is None:
            raise Refused("That phone is not in the list.")
        if d.get("cut_at"):
            raise Refused("That phone is already cut off.")
        if relay_name := _relay_phone_name(root, phone):  # kept for Settings once the relay forgets the phone
            d["name"] = relay_name
        d["cut_at"] = now()
        out.update(d)
        return f"Cut {_kind(d)} {phone}"

    _change(root, cut_it, expect=expect, by=by)
    return out


def let_in(root: Path, phone: str, *, expect: int | None = None, by: str | None = None) -> dict:
    """Let a cut phone in again. What it queued before never starts by this (phone_may_start)."""
    out = {}

    def let_it(doc):
        d = _device(doc, phone)
        if d is None or not d.get("cut_at"):
            raise Refused("That phone is not cut off.")
        d["cut_at"], d["let_in_at"] = None, now()
        out.update(d)
        return f"Let {_kind(d)} {phone} in again"

    _change(root, let_it, expect=expect, by=by)
    return out


def drop_cut_phones(root: Path, just_cut=()) -> list[str]:
    """Take this workspace off a cut phone's list on the relay (relay.drop_phone), so what goes to `phones`
    no longer reaches it: every cut phone the relay's last snapshot still
    lists, plus `just_cut` (the phones this command cut) even when an old snapshot does not list them. Called
    after a cut and again before every relay refresh, so a relay that could not be reached is
    tried again. The list off, damaged, or no relay: nothing. Returns the phones the relay confirmed off
    ("off" or "absent"). Never raises."""
    done: list[str] = []
    try:
        doc = load(root)
        if doc is None:
            return []
        from orch import relay

        cut_ids = [d.get("id") for d in doc.get("devices") or [] if isinstance(d, dict) and d.get("cut_at")]
        for ph in dict.fromkeys(cut_ids):
            if not isinstance(ph, str) or not PHONE_RE.fullmatch(ph):
                continue
            if ph not in just_cut and not paired_now(root, ph):
                continue
            try:
                relay.drop_phone(root, ph)
                done.append(ph)
            except Exception:  # noqa: BLE001 - no relay, offline, an old relay: the next refresh tries again
                continue
    except Exception:  # noqa: BLE001 - a damaged list or snapshot never undoes the cut or breaks a refresh
        pass
    return done


def ticket_may_start(root: Path, tid: str) -> tuple[bool, str | None]:
    """The run for a ticket a phone text made (ext.relay.origin = phone) starts only when that phone's person
    may start work now. Any other ticket, or the list off: yes."""
    from orch import tickets

    t = tickets.load(root, tid)
    relay = ((t.get("ext") or {}).get("relay")) or {}
    phone = relay.get("from") if relay.get("origin") == "phone" else None
    if not isinstance(phone, str):
        return True, None
    try:
        doc = load(root)
        if doc is None and _relay_silent(root, phone):
            return True, None
        who_sent(root, phone, "start", paired=paired_now(root, phone))
    except PhoneRefused as e:
        return False, str(e)
    except Broken:
        return False, "the list of cut off phones is damaged"
    since = _let_in_at(doc, phone)
    if since and str(t.get("created_at") or "") <= since:
        return False, "this ticket came from the phone before it was let in again"
    return True, None


def start_allowed(root: Path, tid: str, by: str) -> tuple[bool, str | None]:
    """runs.start, the one place every helper start goes through (also a start that waited for a slot, and
    the helper resuming after an answer): a person of an old file who is not the owner starts nothing; a relay
    person needs a right on the relay now; a start by orch itself (automation, a slot opening) of a ticket a
    phone text made needs that phone to be let in, now. The person at this computer: always."""
    try:
        off = load(root) is None
    except Broken:
        return False, "the people list is damaged"
    if isinstance(by, str) and by.startswith("human:"):
        if off and _relay_id(by) is None:
            return True, None
        if person_may(root, by, "start"):
            return True, None
        return False, f"{show(root, by)} may not start work here"
    return ticket_may_start(root, tid)


def _relay_id(by) -> str | None:
    """The `rp_...` of a `human:relay.rp_...` actor, else None."""
    return by[12:] if isinstance(by, str) and by.startswith("human:relay.") else None


def person_may(root: Path, by: str, *rights: str) -> bool:
    """For work checked again when it takes effect: True unless `by` is a person id of this file
    (human:pr_...) other than the owner's, or a relay person (human:relay.rp_...) without a right on the relay
    now (a member has everything but what needs decide and start together: that is an owner's). A damaged
    file: False for a person id (fail closed). `rights` names what it is for."""
    if (rp := _relay_id(by)) is not None:
        from orch import signin_relay

        right = signin_relay.current_right(root, rp)
        return right == "owner" if {"decide", "start"} <= set(rights) else right is not None
    pid = by[6:] if isinstance(by, str) and by.startswith("human:") else None
    if pid is None or not _ID_RE.fullmatch(pid):
        return True
    try:
        doc = load(root)
    except Broken:
        return False
    return doc is None or owner(doc)["id"] == pid


def password_owner(root: Path, by: str) -> bool:
    """`by` is a password sign-in (human:pw.p_...) of this workspace's owner, who can still sign in."""
    from orch import signin

    p = signin.person(root, by.removeprefix("human:pw.")) if by.startswith("human:pw.") else None
    return bool(p and p.get("owner") is True)


def _answers_path(root: Path) -> Path:
    return Path(root) / ".orch" / "local" / "people-answers.json"


def remember_answer(root: Path, tid: str, qid: str, phone: str) -> None:
    """A question whose answer takes effect later (a workspace allow): which phone answered it, so the check
    when it takes effect also covers that phone (cut, let in again, unpaired, someone else's since)."""
    p = _answers_path(root)
    with contextlib.suppress(OSError, ValueError):
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        d = d if isinstance(d, dict) else {}
        d[f"{tid}/{qid}"] = {"phone": phone, "at": now()}
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")  # never trimmed: a lost record would allow
        procs.replace(tmp, p)


def answer_still_ok(root: Path, tid: str, qid: str, by: str, *rights: str, via: str | None = None) -> bool:
    """person_may, plus: when a phone answered it, that phone is still paired, the same person's and
    not cut. A phone answer whose phone is not known (record missing) is refused (fail closed)."""
    if not person_may(root, by, *rights):
        return False
    pid = by[6:] if isinstance(by, str) and by.startswith("human:") else None
    relay_id = pid is not None and pid.startswith("relay.rp_")
    if pid is None or not (relay_id or _ID_RE.fullmatch(pid)):
        return True
    try:
        got = json.loads(_answers_path(root).read_text(encoding="utf-8")).get(f"{tid}/{qid}")
    except (OSError, ValueError, AttributeError):
        got = None
    phone, at = (got.get("phone"), got.get("at")) if isinstance(got, dict) else (got, None)
    if not phone:
        return via != "phone"  # answered at this computer: person_may decided; a phone we can't name: no
    if relay_id:
        if via != "phone":
            return True  # a relay sign-in on the dashboard
    try:
        doc = load(root)
    except Broken:
        return False
    since = (_device(doc or {}, phone) or {}).get("let_in_at")
    if since and str(at or "") <= str(since):
        return False  # answered before the owner cut the phone off: letting it in again never revives that
    if relay_id:
        rp = relay_person(root, phone)
        if not rp or rp["label"] != pid or _cut_off(doc, phone):
            return False
        # an allow (decide and start) is an owner's, also at the moment it takes effect
        return rp["right"] == "owner" if {"decide", "start"} <= set(rights) else bool(rp["right"])
    return not _cut_off(doc, phone) and not _old_tie(doc, phone) and paired_now(root, phone)
