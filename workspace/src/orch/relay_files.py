"""Files over the relay: fetching, naming and saving them, and putting them on a ticket (ORCH-4927, moved out
of relay.py).

Callers keep saying relay.<name>: relay.py imports every name of this module. What another file of the relay
client owns, and what tests replace on relay, is asked here as `relay.<name>`. `relay` is imported at the
bottom: relay.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import time
from pathlib import Path

from orch import net, tickets
from orch.errors import Refused
from orch.text import clean_untrusted

# Speech to text through the relay's own service (relay-api.md: POST /v1/transcribe, workspace auth).
# The key never comes here; the relay answers {text, language, duration}. Used by the dashboard's message box
# (ORCH-696). Safari records audio/mp4, which the relay takes as audio/m4a.
TRANSCRIBE_TYPES = {
    "audio/webm": "audio/webm",
    "audio/wav": "audio/wav",
    "audio/m4a": "audio/m4a",
    "audio/mp4": "audio/m4a",
}
TRANSCRIBE_MAX = 10 * 1024 * 1024  # the relay's limit (transcribe.rs MAX_AUDIO)
TRANSCRIBE_TEXT = 4000  # characters kept: two minutes of speech (the relay's limit) is far below


def _transcribe_refused(text: str, status: int) -> Refused:
    err = Refused(text)
    err.status = status
    return err


def transcribe(root: Path, audio: bytes, mime: str, timeout: float = 100) -> dict:
    """The words of one short recording, from the connected relay. Returns {text, language, duration}; text
    is "" when nothing could be heard. Raises Refused (with .status as the relay answered: 503
    transcription_off, 429, 413, 422, 502; None when unreachable). The words are the person's own: shown in
    the box, never acted on here."""
    kind = TRANSCRIBE_TYPES.get(str(mime or "").split(";", 1)[0].strip().lower())
    if kind is None:
        raise _transcribe_refused("This kind of recording can't be turned into words.", 422)
    if not audio:
        raise _transcribe_refused("The recording is empty.", 422)
    if len(audio) > TRANSCRIBE_MAX:
        raise _transcribe_refused("The recording is too long.", 413)
    relay.scan_blob(bytes(audio), root=root)  # whatever leaves is scanned (R5.2), as every blob
    cfg = relay._cfg(root)
    headers = {**net.auth_headers(cfg), "Content-Type": kind}
    _, out = net.call_json("POST", cfg["url"] + "/v1/transcribe", headers, bytes(audio), timeout)
    out = out if isinstance(out, dict) else {}
    text = out.get("text") if isinstance(out.get("text"), str) else ""
    lang = out.get("language") if isinstance(out.get("language"), str) else ""
    dur = out.get("duration")
    return {
        "text": clean_untrusted(text, TRANSCRIBE_TEXT).strip(),
        "language": lang[:16],
        "duration": dur if isinstance(dur, (int, float)) and not isinstance(dur, bool) else None,
    }


VERDICT_FILES_MAX = 5  # message.schema.json $defs/verdict note.files
VERDICT_VOICE_MAX = 3  # note.words.voice
NOTE_WORDS_MAX, NOTE_CHANGES_MAX, NOTE_CHANGE_MAX = 2000, 20, 500  # review._note limits


def _verdict_files(root: Path, tid: str, answer_id: str, v: dict, final: bool) -> list[str]:
    """Download every recording and file of a phone verdict into the ticket's files (once per answer, see
    _save_phone_file) and return the lines the helper reads ("Photo: .orch/tickets/<tid>/files/x.jpg").
    Names come from the phone and are cleaned; nothing in a file is read here."""
    note = v.get("note") if isinstance(v.get("note"), dict) else {}
    words = note.get("words") if isinstance(note.get("words"), dict) else {}
    voice = words.get("voice") if isinstance(words.get("voice"), list) else []
    files = note.get("files") if isinstance(note.get("files"), list) else []
    atts = [
        {"blob_id": x.get("blob_id"), "kind": "voice", "name": f"voice-{i}.m4a"}
        for i, x in enumerate(voice[:VERDICT_VOICE_MAX], 1)
        if isinstance(x, dict)
    ]
    atts += [
        {k: x.get(k) for k in ("blob_id", "kind", "size")} | {"name": x.get("name") or "file"}
        for x in files[:VERDICT_FILES_MAX]
        if isinstance(x, dict)
    ]
    return [_save_phone_file(root, tid, answer_id, a, final) for a in atts]


def _note_with_files(note, saved: list[str]) -> dict:
    """The person's note with one line naming the files they added (as the dashboard's Send back does), at the
    end of their words and, when they listed changes, as one more change: the helper reads it either way.
    Their own words are kept whole: when the line with every file name does not fit the note's limits, a short
    line without the names is used (the files are in the ticket's files folder). Only a note already at the
    limits gives up its last characters for the short line."""
    n = len(saved)
    read = ". Read it first." if n == 1 else ". Read them first."
    full = f"I added {'a file' if n == 1 else f'{n} files'} to this ticket from the phone: {'; '.join(saved)}"
    full = full.rstrip(".") + read
    short = f"I added {'a file' if n == 1 else f'{n} files'} from the phone to this ticket's files{read}"

    def joined(own: str, limit: int, sep: str) -> str:
        for line in (full, short):
            if len(own) + len(sep) + len(line) <= limit or (not own and len(line) <= limit):
                return f"{own}{sep}{line}" if own else line
        return f"{own[: max(0, limit - len(short) - len(sep))].rstrip()}{sep}{short}"[:limit]

    note = dict(note) if isinstance(note, dict) else {}
    words = dict(note["words"]) if isinstance(note.get("words"), dict) else {}
    words["text"] = joined(str(words.get("text") or "").strip(), NOTE_WORDS_MAX, "\n\n")
    note["words"] = words
    changes = note.get("changes")
    if isinstance(changes, list) and changes:
        if len(changes) < NOTE_CHANGES_MAX:
            note["changes"] = [*changes, joined("", NOTE_CHANGE_MAX, "")]
        else:  # no room for one more change: the line goes with the last one
            note["changes"] = [*changes[:-1], joined(str(changes[-1]).strip(), NOTE_CHANGE_MAX, " ")]
    return note


PHONE_BLOB_MAX = 25 * 1024 * 1024
PHONE_TRIES = (
    5  # tries after a transient relay error, and at least PHONE_RETRY_SECONDS since the first failure,
)
PHONE_RETRY_SECONDS = 60  # then the last pull finishes the message without the files it could not fetch


class Transient(Refused):
    """The relay could not be reached just now: the phone message is kept and tried again on the next pull."""


def _phone_final(root: Path, mid: str) -> bool:
    """The last try of a phone message whose files could not be fetched: PHONE_TRIES tries and at least
    PHONE_RETRY_SECONDS since the first; it then goes on without those files."""
    tr = relay._v3_state(root)["tries"].get(mid)
    return (
        isinstance(tr, dict)
        and tr.get("n", 0) >= relay.PHONE_TRIES
        and time.time() - float(tr.get("first", 0)) >= relay.PHONE_RETRY_SECONDS
    )


def _phone_try_again(root: Path, mid: str) -> None:
    """Count one more try of a phone message (not marked seen, so the next pull takes it again). A state that
    cannot be read right now counts nothing: it is never saved over."""
    try:
        st = relay._v3_state(root)
    except Transient:
        return
    tr = st["tries"].get(mid)
    tr = tr if isinstance(tr, dict) else {"n": 0, "first": time.time()}
    st["tries"][mid] = {"n": int(tr.get("n", 0)) + 1, "first": tr.get("first")}
    st["tries"] = dict(list(st["tries"].items())[-relay.V3_STATE_KEEP :])
    relay._v3_save(root, st)


def _fetch_blob(root: Path, blob_id, size, sha256=None) -> bytes | None:
    """The bytes of a phone upload, or None: bad id, over 25 MB, wrong size, a clear refusal, or (when the
    message names one) wrong sha256. No answer, 5xx or 429 raises Transient: retry later."""
    if not re.fullmatch(r"b_[a-z0-9]{16}", str(blob_id)):
        return None
    if isinstance(size, int) and not isinstance(size, bool) and size > PHONE_BLOB_MAX:
        return None
    cfg = relay._cfg(root)
    try:
        _, raw = net.call(
            "GET",
            f"{cfg['url']}/v1/blobs/{blob_id}",
            net.auth_headers(cfg),
            timeout=300,
            limit=PHONE_BLOB_MAX,
        )
    except Refused as e:
        if relay._unreachable(e):
            raise Transient(str(e)) from None  # no answer or a server error: tried again, nothing is dropped
        return None  # a clear 4xx (gone, not yours) or too big: it will never work
    if not isinstance(raw, bytes):
        return None
    if isinstance(size, int) and len(raw) != size:
        return None
    if isinstance(sha256, str) and hashlib.sha256(raw).hexdigest() != sha256.lower():
        return None
    return raw


def _save_phone_file(root: Path, tid: str, mid: str, att: dict, final: bool = False) -> str:
    """Download one attachment of a phone text into .orch/tickets/<tid>/files/ and return the line the agent
    sees. Name, kind and mime come from the phone and are not trusted: only a cleaned base name is used."""
    kind = att.get("kind")
    label = {"image": "Photo", "voice": "Voice recording"}.get(kind, "File")
    shown = relay._line(att.get("name", ""), 80) or "file"
    key = f"{mid}:{att.get('blob_id')}"
    st = relay._v3_state(root)
    if (done := st.setdefault("saved", {}).get(key)) and (root / done).is_file():
        return f"{label}: {done}"  # a retry of this message: never download or save it twice
    try:
        raw = relay._fetch_blob(root, att.get("blob_id"), att.get("size"), att.get("sha256"))
    except Transient:
        if not final:
            raise
        raw = None  # last try: the ticket is finished without this file
    if raw is None:
        return f"{label} {shown}: could not be downloaded."
    try:
        name = safe_name(att.get("name", ""))
    except Refused:
        name = "file"
    from orch import adapters

    with tickets.files_dir_locked(root, tid) as fdir:
        dest = _save_into(fdir, adapters.outside_name(name), raw)
    rel = dest.relative_to(root).as_posix()
    st["saved"][key] = rel
    st["saved"] = dict(list(st["saved"].items())[-relay.V3_STATE_KEEP :])
    relay._v3_save(root, st)
    return f"{label}: {rel}"


# -- a handed-over task tells its result by itself (ORCH-2530) ------------------
# Owner 29 Nov: "hand-overs never send their result back". A ticket another workspace handed over (delegate or
# start) that reaches Review or Done sends that workspace one text marked result (title and summary) and the
# files marked as result. Each answers the hand-over message, so on their side it lands on the ticket the
# task came from and their helper goes on. Once per finish; a ticket opened again tells its next finish too.
PEER_RESULT_FILES = 3
PEER_RESULT_FILE_BYTES = 10 * 1024 * 1024
PEER_RESULT_SUMMARY = 1500


def _result_id(tid: str, hand_over: str, n: int, part: str = "") -> str:
    """The same id for the same finish: a second try (crash, two readers) is dropped by the relay."""
    raw = hashlib.sha256(f"{tid}:{hand_over}:{n}:{part}".encode()).digest()
    letters = "abcdefghijklmnopqrstuvwxyz0123456789"
    return "m_" + "".join(letters[b % len(letters)] for b in raw[:16])


def _file_evidence(t: dict) -> list[dict]:
    return [
        ev
        for step in t.get("checklist") or []
        if isinstance(step.get("evidence"), list)  # a helper writes the ticket's file
        for ev in step["evidence"]
        if isinstance(ev, dict) and ev.get("type") == "file"
    ]


def _result_evidence(t: dict, asked: bool = False) -> list[dict]:
    """The file evidence marked as the result. asked (ORCH-4711, a ticket made from a plain message): when
    none is marked, the files with no mark at all, never one marked check or support."""
    files = _file_evidence(t)
    marked = [ev for ev in files if ev.get("role") == "result"]
    return marked or ([ev for ev in files if not ev.get("role")] if asked else [])


def _result_files(root: Path, t: dict, asked: bool = False) -> list[tuple[str, bytes]]:
    """(name, bytes) of the files a helper marked as the result (`orch check done ... --file <f> --role
    result`; asked: see _result_evidence), newest last, at most PEER_RESULT_FILES; only copies inside the
    ticket's own evidence folder, read once and through safefile: a helper may write there, so a link in
    it is never followed."""
    from orch import safefile

    out: list[tuple[str, bytes]] = []
    read: dict[str, bytes | None] = {}  # one file may prove two steps: what is checked is all that goes
    for ev in reversed(_result_evidence(t, asked)):
        parts = str(ev.get("ref", "")).split("/")
        if len(parts) != 5 or parts[:4] != [".orch", "tickets", t["id"], "evidence"]:
            continue
        if parts[4] not in read:
            read[parts[4]] = None
            with contextlib.suppress(safefile.TooLarge):
                read[parts[4]] = safefile.read_ticket_file(
                    root, t["id"], "evidence", parts[4], PEER_RESULT_FILE_BYTES
                )
        if (data := read[parts[4]]) is not None:
            out.append((parts[4], data))
        if len(out) == PEER_RESULT_FILES:
            break
    return out[::-1]


TOGETHER_S = 120  # ORCH-4702: files sent this soon after a request's first message belong to it


def _sent_together(root: Path, msg: dict) -> str | None:
    """ORCH-4702: the ticket of the request this file was sent together with: one made here from a message of
    the same workspace (a new request, or a task it handed over) at most TOGETHER_S before this file. Counted
    from that ticket's FIRST message, by when they were sent, so a steady trickle never melts together and a
    computer that was off sorts the same way. The newest one when there are several; never a closed one."""
    sent = relay._epoch(msg.get("created_at"))
    best: tuple[float, str] | None = None
    if not sent:
        return None
    for t in tickets.list_all(root, ext="relay"):
        r = (t.get("ext") or {}).get("relay") or {}
        first = r.get("request_message") or r.get("message")
        if r.get("from") != msg["from"] or t.get("status") in tickets.CLOSED or not isinstance(first, str):
            continue
        if first == msg["id"]:  # a re-run after a crash: its own ticket, found again as the new request it is
            return None
        with contextlib.suppress(Refused, OSError, ValueError, KeyError):
            at = relay._epoch(relay.load_message(root, first).get("created_at"))
            if at and 0 <= sent - at <= TOGETHER_S and (best is None or at > best[0]):
                best = (at, t["id"])
    return best[1] if best else None


def _files_room(root: Path, frm: str, size) -> bool:
    """Whether one more file of this workspace fits today: the Inbox's own daily room for a workspace
    (inbox_drop.LIMITS), counted over what reached a ticket and what waits. Over it the request still gets its
    ticket; only the file stays on the relay, to fetch by hand."""
    from orch import inbox_drop, inbox_sorted

    cap_n, cap_b = inbox_drop.LIMITS["workspace"]
    day, n, total = tickets.local_day(), 0, size if isinstance(size, int) else 0
    for e in inbox_sorted.items(root):
        if e.get("from") == frm and e.get("files") and tickets.local_day(e.get("came_at")) == day:
            n += 1
            total += sum(f["size"] for f in e["files"] if isinstance(f.get("size"), int))
    return n < cap_n and total <= cap_b


def _request_file(root: Path, msg: dict) -> bytes | None:
    """The bytes of a request's file, or None (over 25 MB, over today's room, gone, not what was sent: the
    ticket says how to fetch it). No answer from the relay: OSError, so the next pull tries again."""
    body = msg["body"]
    if not _files_room(root, msg["from"], body.get("size")):
        return None
    try:
        return relay._fetch_blob(root, body.get("blob_id"), body.get("size"), body.get("sha256"))
    except Transient as e:
        raise OSError(str(e)) from None


NOT_FETCHED = "too big, too many today, or not there any more"
NOT_THIS_KIND = "a kind of file that is not put on a ticket by itself"
NOT_ITS_NAME = "empty, or not what its name says"
NOT_SAVED = "it could not be saved"
_ZIP = (b"PK\x03\x04", b"PK\x05\x06")  # a zip, an empty zip


def _other_text(data: bytes) -> bool:
    """Text or a table in another encoding than UTF-8 (an Excel export): UTF-16 with its mark, or bytes with
    no NUL in them that do not start like a document, a picture or a recording."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        with contextlib.suppress(UnicodeDecodeError):
            return "\x00" not in data.decode("utf-16")
    kinds = (tickets.ATTACH_ORIGINALS, tickets.ATTACH_IMAGES, tickets.ATTACH_AUDIO)
    known = tuple(mark for kind in kinds for marks in kind.values() for mark in marks)
    return bool(data) and b"\x00" not in data and not data.startswith(known)


_FILE_MARKER = re.compile(r"\((?=\s*(?:on this ticket as|the file is not on this ticket))")


def _no_file_marker(words: str) -> str:
    return _FILE_MARKER.sub("[", words)


def _attach_request_file(
    root: Path, tid: str, name: str, data: bytes | None, by: str = tickets.SYSTEM
) -> tuple[str | None, str]:
    """Put a request's file on its ticket, byte for byte: (its name there, "") or (None, why not). Nobody
    clicked for it, so it takes attach's short lists (ORCH-4967) and on purpose only two things more: a zip
    (nothing in it runs until someone unpacks it) and text or a table that is not UTF-8. Everything else (a
    program, a shortcut, an Office file with macros, a web page, an SVG, code, a file that is not what its
    name says) stays on the relay: the ticket says how to fetch it. A re-run after a crash finds the same
    bytes under the same name and keeps them. `by`: whom the ticket's line names (its sender)."""
    if data is None or len(data) > tickets.ATTACH_MAX:
        return None, NOT_FETCHED
    from orch import adapters

    try:
        final = tickets.attach_name(name, any_type=True)  # only the name; the kind is decided right below
    except Refused:
        return None, NOT_THIS_KIND
    ext = final.rpartition(".")[2]
    text = ext in tickets.ATTACH_TEXT
    listed = text or any(
        ext in k for k in (tickets.ATTACH_IMAGES, tickets.ATTACH_AUDIO, tickets.ATTACH_ORIGINALS)
    )
    if not listed and ext != "zip":
        return None, NOT_THIS_KIND
    if ext == "zip" and not data.startswith(_ZIP):
        return None, NOT_ITS_NAME
    final = adapters.outside_name(final)  # the name it is saved under, never the one that was sent
    try:
        if listed:
            tickets.check_attach(final, data)
        plain = False
    except Refused:
        if not (text and _other_text(data)):
            return None, NOT_ITS_NAME
        plain = True  # attach takes UTF-8 only: saved as a plain file in the same folder
    with contextlib.suppress(Refused, OSError, ValueError):
        for f in tickets.artifacts_dir(root, tid).iterdir():
            same = f.is_file() and not f.is_symlink() and f.stat().st_size == len(data)
            same = same and f.suffix == Path(final).suffix and f.stem.startswith(Path(final).stem)
            if same and f.read_bytes() == data:
                return f.name, ""
    with contextlib.suppress(Refused, OSError, ValueError):
        if plain:
            return _save_into(tickets.artifacts_dir(root, tid), final, data).name, ""
        kept = tickets.attach(
            root,
            tid,
            final,
            data,
            tickets.SYSTEM,
            originals=True,
            any_type=ext == "zip",
            outside=True,
            line_by=by,
        )
        return kept["name"], ""
    return None, NOT_SAVED


_WIN_RESERVED = re.compile(
    r"^(con|prn|aux|nul|conin\$|conout\$|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])(\..*)?$", re.I
)


def safe_name(name: str) -> str:
    """Base name only; characters Windows refuses become _, reserved device names get a leading _."""
    name = clean_untrusted(str(name), 1000)  # the same cleaning as the inbox line: saved name == shown name
    base = re.split(r"[\\/]", name)[-1].strip().strip(". ")
    base = re.sub(r'[<>:"|?*\x00-\x1f]', "_", base)
    if not base:
        raise Refused("The file has no usable name (it was empty or only invisible characters). Not saved.")
    if _WIN_RESERVED.match(base):
        base = "_" + base
    if len(base.encode("utf-8")) <= 200:
        return base
    # too long: the front is cut, the ending stays (a .pdf saved without it opens with no program)
    stem, dot, ext = base.rpartition(".")
    ext = dot + ext if stem and 0 < len(ext.encode("utf-8")) <= 20 and " " not in ext else ""
    stem = (stem if ext else base).encode("utf-8")[: 200 - len(ext.encode("utf-8"))].decode("utf-8", "ignore")
    return (stem.rstrip(". ") or "_") + ext


def _save_received(root: Path, name: str, raw: bytes) -> Path:
    """received/<name>; a clash gets ' (2)', ' (3)' ... before the extension (created with O_EXCL)."""
    d = root / "received"
    if d.is_symlink():
        raise Refused("received is a link. Not saving.")
    if d.exists() and not d.is_dir():
        raise Refused(
            "There is a file called received in this folder. Move it away so downloads can go there."
        )
    d.mkdir(exist_ok=True)
    return _save_into(d, name, raw)


def _save_into(d: Path, name: str, raw: bytes) -> Path:
    """<d>/<name> (d exists and is not a link); a clash gets ' (2)', ' (3)' ... (created with O_EXCL)."""
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    else:
        ext = "." + ext
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    for n in range(1, 1000):
        dest = d / (name if n == 1 else f"{stem} ({n}){ext}")
        try:
            fd = os.open(dest, flags, 0o644)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        return dest
    raise Refused("Too many files with that name in received/.")


def received_file(root: Path, mid: str) -> tuple[str, bytes]:
    """The file another workspace sent with message `mid`, fetched from the relay and checked against the
    message: (the name it is saved under, its bytes). Nothing is written. The one fetch behind `orch relay
    download` and a page's file link (ORCH-5126)."""
    msg = relay.load_message(root, mid)
    if msg.get("type") != "file":
        raise Refused(f"{mid} is not a file message.")
    b = msg["body"]
    if not re.fullmatch(r"b_[a-z0-9]{16}", str(b.get("blob_id", ""))):
        raise Refused("The message has no valid blob id.")
    cfg = relay._cfg(root)
    _, raw = net.call("GET", f"{cfg['url']}/v1/blobs/{b['blob_id']}", net.auth_headers(cfg), timeout=300)
    if len(raw) != b.get("size") or hashlib.sha256(raw).hexdigest() != b.get("sha256"):
        raise Refused("The downloaded file does not match the message (size or sha256). Not saved.")
    from orch import adapters

    return adapters.outside_name(safe_name(b["name"])), raw


def download(root: Path, mid: str) -> Path:
    name, raw = relay.received_file(root, mid)
    return _save_received(root, name, raw)


from orch import relay  # noqa: E402  (see the module text above)
