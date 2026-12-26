"""WhatsApp by chat export (ORCH-653): the person exports a chat by hand in WhatsApp (chat > Export chat) and
gives the file to Personal. There is no connection to WhatsApp: nothing is fetched and nothing is ever sent.

Reading (`parse`) is a pure function over the export's text. It knows the two line styles and the usual date
styles and languages (German, English, French, Italian, Spanish):

    iPhone    [18.11.26, 10:21:03] Lea Brunner: text        [11/18/26, 10:21:03 AM] Lea Brunner: text
    Android   18.11.26, 10:21 - Lea Brunner: text           11/18/26, 10:21 AM - Lea Brunner: text

Text only: a photo, voice note or file becomes a line "attachment not brought in" (its caption is kept). A zip
"with media" is read in memory for its one chat text; nothing from it is written to disk.

    .orch/addons/personal/messages/whatsapp/<id>.json            name, people, counts, may helpers read it
    .orch/addons/personal/messages/whatsapp/<id>.messages.json   the messages, oldest first

The export itself is not kept. The same chat given again adds the new messages and never removes or doubles one.
Every chat starts closed to helpers; the rule is checked in api.py before a helper gets anything.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import secrets
import threading
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path

from . import store
from . import ways as ways_mod
from .store import Refused

MAX_TEXT = 20 * 1024 * 1024  # the chat text, unpacked
MAX_ZIP = 50 * 1024 * 1024
MAX_ENTRIES = 2000
MAX_CHATS = 200
CHAT_ID = re.compile(r"wa_[0-9a-f]{12}")
NOT_A_CHAT = (
    "orch could not read this as a WhatsApp chat export. In WhatsApp open the chat, tap its name, "
    "then Export chat, and give orch that file."
)
MARKS = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"
_S = "[ \u202f\u00a0]"  # WhatsApp writes a narrow space before AM/PM
_DATE = r"(\d{1,4})([./-])(\d{1,2})[./-](\d{2,4})"
_TIME = rf"(\d{{1,2}})[:.](\d{{2}})(?:[:.](\d{{2}}))?(?:{_S}?([AaPp])\.?{_S}?[Mm]\.?)?"
_BETWEEN = rf",?{_S}(?:(?:à|alle|um|at|a las|a la){_S})?"
STYLES = {
    "iphone": re.compile(rf"\[{_DATE}{_BETWEEN}{_TIME}\]{_S}?(.*)"),
    "android": re.compile(rf"{_DATE}{_BETWEEN}{_TIME}{_S}-{_S}(.*)"),
}
_WHO = re.compile(r"([^:\n]{1,60}):(?: (.*)|$)", re.DOTALL)
# iPhone, export with media: <attached: 00000012-PHOTO-2026-11-18.jpg> (the word differs per language)
_ATTACHED = re.compile(r"\u200e<[^<>:\n]{3,24}: ?[^<>\n]{1,200}>")
# iPhone, without media: "image omitted", "Bild weggelassen", "image absente", "immagine omessa" ...
_OMITTED = re.compile(
    r"[^\n]{0,40}\b(omitted|weggelassen|absente?s?|omise?s?|omess[aoie]|omitid[ao]s?)\.?", re.IGNORECASE
)
# Android, without media: <Media omitted>, <Medien ausgeschlossen>, <Médias omis>, <Media omessi>
_ANGLE = re.compile(r"<[^<>\n]{3,60}>")
# Android, with media: IMG-20261118-WA0001.jpg (file attached)
_FILE = re.compile(
    r"[^\n]{1,200}\.\w{2,5} \((file attached|Datei angehängt|fichier joint|file allegato|archivo adjunto)\)"
)
_NAME_LEAD = re.compile(
    # "with" / "mit" only as a whole word: "WhatsApp Chat - Mitra Kaya" is the chat "Mitra Kaya"
    r"^(WhatsApp[ -]Chat[ -]*((with|mit)(?=[ -]|$))?|Discussion WhatsApp avec|Chat (de )?WhatsApp con|"
    r"Conversa do WhatsApp com)[ -]*",
    re.IGNORECASE,
)
_LOCK = threading.Lock()


class Unsure(Refused):
    """The export does not show whether 03/04 is the 3rd of April or March 4th: the person says which."""

    def __init__(self, sample: str, dmy: str, mdy: str):
        super().__init__(
            f"orch cannot tell whether {sample} is {dmy} or {mdy}. "
            "Say which: --dates dmy (day first) or --dates mdy (month first)."
        )
        self.sample, self.dmy, self.mdy = sample, dmy, mdy


# --- reading an export (pure) --------------------------------------------------------------------------------
def read_export(data: bytes, filename: str = "") -> tuple[str, str]:
    """The chat text and the file name that names the chat, from a .txt or from the zip WhatsApp makes."""
    hint = Path(filename.replace("\\", "/")).name
    if data[:4] == b"PK\x03\x04":
        if len(data) > MAX_ZIP:
            raise Refused("This zip is too large (over 50 MB). Export the chat without media and try again.")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                infos = zf.infolist()
                if len(infos) > MAX_ENTRIES:
                    raise Refused(
                        "This zip holds too many files. Export the chat without media and try again."
                    )
                texts = [
                    i
                    for i in infos
                    if not i.is_dir()
                    and i.filename.lower().endswith(".txt")
                    and not i.filename.startswith("__MACOSX")
                ]
                if not texts:
                    raise Refused(NOT_A_CHAT)
                if len(texts) > 1:
                    raise Refused("This zip has more than one chat. Give orch one exported chat at a time.")
                if texts[0].flag_bits & 1:
                    raise Refused(
                        "This zip is locked with a password. Give orch the export as WhatsApp made it."
                    )
                with zf.open(texts[0]) as f:
                    raw = f.read(
                        MAX_TEXT + 1
                    )  # a hard stop while unpacking, whatever the zip says about itself
                inner = Path(texts[0].filename).name
                if _name_from_file(inner):
                    hint = inner
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, ValueError):
            raise Refused(
                "This zip could not be opened. Export the chat again in WhatsApp and give orch that file."
            ) from None
    else:
        raw = data
    if len(raw) > MAX_TEXT:
        raise Refused("This chat is too long for orch (over 20 MB of text).")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16", errors="replace")
    else:
        text = raw.decode("utf-8-sig", errors="replace")
    if "\x00" in text:
        raise Refused(NOT_A_CHAT)
    return text, hint


def _name_from_file(filename: str) -> str:
    stem = re.sub(r"\.(txt|zip)$", "", Path(filename.replace("\\", "/")).name, flags=re.IGNORECASE)
    stem = re.sub(r"[ _]?\(\d+\)$", "", stem)  # "… (1).txt": a second download of the same export
    name = _NAME_LEAD.sub("", stem).strip(" -_")
    return "" if name.lower() in ("", "chat", "whatsapp chat") else _clean(name, 120)


def _clean(v: str, limit: int) -> str:
    text = "".join(c if c.isprintable() and c not in MARKS else " " for c in v)
    return " ".join(text.split())[:limit]


def _date(order: str, c: dict) -> datetime | None:
    a, b, y = c["d"]
    if order == "ymd":
        year, month, day = a, b, y
    else:
        day, month = (a, b) if order == "dmy" else (b, a)
        year = y + 2000 if y < 100 else y
    hour = c["h"]
    if c["ap"]:
        hour = hour % 12 + (12 if c["ap"] == "p" else 0)
    try:
        return datetime(year, month, day, hour, c["mi"], c["s"])
    except ValueError:
        return None


def _descents(order: str, cands: list[dict]) -> int:
    n, last = 0, None
    for c in cands:
        d = _date(order, c)
        if d is None:
            n += 1
            continue
        if last is not None and d < last:
            n += 1
        last = d
    return n


def _order(cands: list[dict], wanted: str | None) -> tuple[str, bool]:
    """Day first or month first, decided for the whole file. Returns (order, sure)."""
    if any(c["d"][0] > 31 for c in cands):
        return "ymd", True
    first = sum(1 for c in cands if c["d"][0] > 12)
    second = sum(1 for c in cands if c["d"][1] > 12)
    if first or second:
        return ("dmy" if first >= second else "mdy"), True
    if wanted in ("dmy", "mdy"):
        return wanted, True
    if all(c["sep"] == "." for c in cands) or all(c["d"][0] == c["d"][1] for c in cands):
        return "dmy", True  # 18.11.26 is never written month first; 05/05 reads the same both ways
    # a chat runs forward in time: the reading that jumps back less is the right one
    dmy, mdy = _descents("dmy", cands), _descents("mdy", cands)
    if dmy != mdy:
        return ("dmy" if dmy < mdy else "mdy"), True
    return "dmy", False


def _half_quote(who: str) -> bool:
    """A grey line with a colon inside a quoted name (Tom changed the subject to “Trip: Rome”) is no person
    speaking: the part before the colon opens a quote it does not close."""
    if who.count('"') % 2:
        return True
    if "„" in who:
        return who.count("„") > who.count("“") + who.count("”")
    return who.count("“") > who.count("”") or who.count("«") > who.count("»")


def _kind(style: str, who: str, text: str) -> tuple[str, str]:
    """(kind, text): a message, an attachment that was not brought in (its caption kept) or a small grey line."""
    first, _, rest = text.partition("\n")
    if style == "iphone":
        if m := _ATTACHED.search(text):
            return "media", (text[: m.start()] + text[m.end() :]).strip(MARKS + " \n")
        if first[:1] == "\u200e":
            if _OMITTED.fullmatch(first.strip(MARKS + " ")):
                return "media", rest.strip()
            return "system", text.strip(MARKS + " ")
        return ("text" if who else "system"), text
    if not who:
        return "system", text
    if _ANGLE.fullmatch(first.strip(MARKS + " ")) or _FILE.fullmatch(first.strip(MARKS + " ")):
        return "media", rest.strip()
    return "text", text


def parse(text: str, filename: str = "", dates: str | None = None) -> dict:
    """{"name", "people", "messages": [{"when", "who", "text", "kind"}], "dates", "style", "unsure"}.
    `when` is the time as written on the phone (2026-11-18T10:21:03, no time zone). Only the start of a line
    (date, time, name) is cleaned of invisible marks; the message text is kept as written. A line that does not
    start a message belongs to the one before. Refused when no line reads as a WhatsApp message."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    style = None
    for line in lines[:200]:
        head = line.lstrip(MARKS + " ")
        style = next((k for k, pat in STYLES.items() if pat.match(head)), None)
        if style:
            break
    if not style:
        raise Refused(NOT_A_CHAT)
    pat = STYLES[style]
    cands: list[dict] = []
    for line in lines:
        m = pat.match(line.lstrip(MARKS + " ")) if line[:1] in MARKS + "[0123456789 " else None
        if not m:
            if cands:
                cands[-1]["lines"].append(line)
            continue
        a, sep, b, y, h, mi, s, ap, rest = m.groups()
        cands.append(
            {
                "d": (int(a), int(b), int(y)),
                "sep": sep,
                "h": int(h),
                "mi": int(mi),
                "s": int(s or 0),
                "ap": (ap or "").lower(),
                "lines": [rest],
                "raw": line,
            }
        )
    order, sure = _order(cands, dates)
    messages: list[dict] = []
    for c in cands:
        d = _date(order, c)
        if d is None:  # looked like a message start, but is no real date: text of the message before
            if messages:
                messages[-1]["text"] += "\n" + "\n".join([c["raw"], *c["lines"][1:]])
            continue
        body = "\n".join(c["lines"]).rstrip("\n")
        m = _WHO.fullmatch(body)
        if m and ((style == "iphone" and body[:1] == "\u200e") or _half_quote(m.group(1))):
            m = None  # a grey line that happens to hold a colon, not a person speaking
        who = _clean(m.group(1), 80).lstrip("~ ") if m else ""
        said = (m.group(2) or "") if m else body
        kind, said = _kind(style, who, said)
        messages.append({"when": d.strftime("%Y-%m-%dT%H:%M:%S"), "who": who, "text": said, "kind": kind})
    if not messages:
        raise Refused(NOT_A_CHAT)
    counts = Counter(m["who"] for m in messages if m["kind"] != "system" and m["who"])
    people = [w for w, _ in counts.most_common(50)]
    name = _name_from_file(filename)
    if not name and style == "iphone":
        # a group's first lines are written under the group's own name
        lead = next((m["who"] for m in messages[:3] if m["kind"] == "system" and m["who"]), "")
        name = lead if lead and lead not in counts else ""
    if not name:
        name = " and ".join(people[:2]) if len(people) <= 2 else f"{people[0]}, {people[1]} and others"
    sample = cands[0]
    return {
        "name": name or "WhatsApp chat",
        "people": people,
        "messages": messages,
        "dates": order,
        "style": style,
        "unsure": not sure,
        "sample": {
            "written": "{0:02d}{3}{1:02d}{3}{2:02d}".format(*sample["d"], sample["sep"]),
            "dmy": _day_words(_date("dmy", sample)),
            "mdy": _day_words(_date("mdy", sample)),
        },
    }


def _day_words(d: datetime | None) -> str:
    return f"{d.day} {d.strftime('%B %Y')}" if d else ""


# --- the chats kept in Personal ------------------------------------------------------------------------------
def _dir(root: Path) -> Path:
    return store.base(root) / "messages" / "whatsapp"


def _write(path: Path, data) -> None:
    store._atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    with contextlib.suppress(OSError):
        path.chmod(0o600)


def _locked(root: Path):
    return ways_mod._file_lock(root, "whatsapp.lock", _LOCK)


def _meta(path: Path) -> dict | None:
    try:
        m = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(m, dict) or not CHAT_ID.fullmatch(str(m.get("id") or "")) or m["id"] != path.stem:
        return None
    return {
        "id": m["id"],
        "name": _clean(str(m.get("name") or ""), 120) or "WhatsApp chat",
        "people": [_clean(str(p), 80) for p in (m.get("people") or [])[:50] if isinstance(p, str)],
        "count": int(m["count"]) if isinstance(m.get("count"), int) else 0,
        "first": str(m.get("first") or "")[:19],
        "last": str(m.get("last") or "")[:19],
        "imported": str(m.get("imported") or "")[:20],
        "dates": m.get("dates") if m.get("dates") in ("dmy", "mdy", "ymd") else "dmy",
        "helpers": m.get("helpers") is True,  # anything else reads as closed
    }


def chats(root: Path) -> list[dict]:
    """Every chat brought in, the one with the newest message first."""
    rows = [
        m
        for f in sorted(_dir(root).glob("wa_*.json"))
        if not f.name.endswith(".messages.json") and (m := _meta(f))
    ]
    rows.sort(key=lambda m: m["last"], reverse=True)
    return rows


def chat(root: Path, cid: str) -> dict:
    m = _meta(_dir(root) / f"{cid}.json") if CHAT_ID.fullmatch(cid or "") else None
    if not m:
        raise Refused("That chat is not in Personal. See them: orch personal messages chats")
    return m


def messages(root: Path, cid: str) -> list[dict]:
    chat(root, cid)
    try:
        rows = json.loads((_dir(root) / f"{cid}.messages.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        raise Refused(
            "This chat's file could not be read. Delete the chat and bring the export in again."
        ) from None
    return [
        {
            "when": str(r.get("when") or "")[:19],
            "who": str(r.get("who") or ""),
            "text": str(r.get("text") or ""),
            "kind": r.get("kind") if r.get("kind") in ("text", "media", "system") else "text",
        }
        for r in (rows if isinstance(rows, list) else [])
        if isinstance(r, dict)
    ]


def _key(m: dict) -> tuple:
    return (m["when"], m["who"], m["kind"], m["text"])


def merge(old: list[dict], new: list[dict]) -> tuple[list[dict], int]:
    """The stored messages plus those of the new export that are not there yet. Nothing stored is ever removed.
    The same line sent twice in one minute stays twice: a message counts as there only as often as it is stored."""
    have = Counter(_key(m) for m in old)
    extra = []
    for m in new:
        k = _key(m)
        if have[k] > 0:
            have[k] -= 1
        else:
            extra.append(m)
    return sorted([*old, *extra], key=lambda m: m["when"]), len(extra)


def bring_in(
    root: Path,
    data: bytes,
    filename: str = "",
    into: str | None = None,
    new: bool = False,
    dates: str | None = None,
) -> dict:
    """Read an export and keep it. The same chat again (same name, messages in common) is updated; `into` names
    the chat to update, `new` keeps it as its own chat. Raises Unsure when the day/month order must be asked."""
    text, hint = read_export(data, filename)
    got = parse(text, hint, dates)
    with _locked(root):
        target = chat(root, into) if into else None
        same = (
            []
            if new or target
            else [c for c in chats(root) if c["name"].casefold() == got["name"].casefold()]
        )
        if got["unsure"] and (target or same):
            # this chat is known: its dates are read the way the person (or an earlier export) settled
            got = parse(text, hint, (target or same[0])["dates"])
        if got["unsure"]:
            raise Unsure(got["sample"]["written"], got["sample"]["dmy"], got["sample"]["mdy"])
        if not target:
            keys = {_key(m) for m in got["messages"]}
            target = next((c for c in same if any(_key(m) in keys for m in messages(root, c["id"]))), None)
        if target:
            rows, added = merge(messages(root, target["id"]), got["messages"])
            cid, name, helpers = target["id"], target["name"], target["helpers"]
        else:
            if len(chats(root)) >= MAX_CHATS:
                raise Refused(f"Personal keeps at most {MAX_CHATS} WhatsApp chats. Delete one first.")
            rows, added = sorted(got["messages"], key=lambda m: m["when"]), len(got["messages"])
            cid, name, helpers = "wa_" + secrets.token_hex(6), got["name"], False
        people = [
            w
            for w, _ in Counter(m["who"] for m in rows if m["kind"] != "system" and m["who"]).most_common(50)
        ]
        meta = {
            "schema": "orch.personal.whatsapp/1",
            "id": cid,
            "name": name,
            "people": people,
            "count": len(rows),
            "first": rows[0]["when"],
            "last": rows[-1]["when"],
            "imported": store.now(),
            "dates": got["dates"],
            "helpers": helpers,
        }
        _write(
            _dir(root) / f"{cid}.messages.json", rows
        )  # the messages first: the small file is what lists it
        _write(_dir(root) / f"{cid}.json", meta)
    return {**_meta(_dir(root) / f"{cid}.json"), "added": added, "updated": target is not None}


def set_helpers(root: Path, cid: str, on: bool) -> dict:
    with _locked(root):
        m = chat(root, cid)
        raw = json.loads((_dir(root) / f"{cid}.json").read_text(encoding="utf-8"))
        _write(_dir(root) / f"{cid}.json", {**raw, "helpers": bool(on)})
        return {**m, "helpers": bool(on)}


def delete(root: Path, cid: str) -> dict:
    with _locked(root):
        m = chat(root, cid)
        (_dir(root) / f"{cid}.json").unlink(missing_ok=True)  # the listing first: a half-deleted chat is gone
        (_dir(root) / f"{cid}.messages.json").unlink(missing_ok=True)
        return m
