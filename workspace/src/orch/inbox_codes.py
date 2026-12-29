"""ORCH-4499: which open ticket an Inbox item names by a booking code or an order number. A program, no AI.

The item's words (the whole text, its text files and its file names; of a drop: its whole group) are compared
with each ticket's own title, summary, description and note. Notes sorted onto a ticket are not read: an item
from outside must not teach a ticket a code for the next one.

- **Clear**: 6 to 20 capital letters and digits, really mixed (55H6TA). The only thing that puts an item from
  outside on a ticket by itself (owner, 22 Dec).
- **Likely**: a word followed by a number or the other way round (SHA256, RE20261234: often a product or a
  standard), a technical name (AES256GCM), a date (14JAN2027), a size, a longer name (IPHONE17PRO), every code
  of an item that lists more than CLEAR_MAX, and a number of 7 to 14 digits (customer and parcel numbers look
  the same). Proposed only.

Only a match on exactly ONE ticket counts. Quoted older mail is not read.
"""

from __future__ import annotations

import re
from pathlib import Path

CLEAR, LIKELY = 100, 70  # the guess's score
READ_MAX = 200_000  # characters read of one item
CLEAR_MAX = 10  # more different codes in one item is a list, not one booking: none of them is clear
_MIXED = re.compile(r"(?<![\w/.\-#+@])(?=[A-Z]*[0-9])(?=[0-9]*[A-Z])[A-Z0-9]{6,20}(?![\w/\-@])")
# looks like a code, is mostly something else: a word and a number, a technical name, a date, a size, a time
# stamp, and in 7 or more characters a word of 3 or more letters with a number (IPHONE17PRO; a booking code
# has 6)
_LIKELY = re.compile(
    r"[A-Z]+[0-9]+|[0-9]+[A-Z]+|(?:AES|ARM|HMAC|HTTP|ISO|MD5|RSA|SHA|TLS|USB|UTF|WIN|X86|X64)[A-Z0-9]*"
    r"|[0-9]{1,2}(?:JAN|FEB|MAR|APR|MAY|MAI|JUN|JUL|AUG|SEP|OCT|OKT|NOV|DEC|DEZ)[0-9]{1,4}"
    r"|[0-9]+X[0-9]+[A-Z]*|[0-9]{8}T[0-9]{4,6}Z?"
    r"|(?=.{7})(?:[A-Z]{3,}[0-9]+[A-Z]+|[A-Z]+[0-9]+[A-Z]{3,}|[0-9]+[A-Z]{3,}[0-9]+)"
)
# no part of a date, a phone number, an amount, an address or a longer number
_NUMBER = re.compile(r"(?<![\w/.,:'’\-+#@])(?<![0-9] )[0-9]{7,14}(?![\w/:'’\-@]|[.,][0-9]| [0-9])")
# "On 3 Jan, Anna <a@b.ch> wrote:" (a mail program may break it over two lines), "--- Original Message ---"
_QUOTE_START = re.compile(
    r"^[ \t]*(?:(?:On|Am|Le|Il)\b[^\n]{5,200}(?:\n[^\n]{0,200})?"
    r"\b(?:wrote|schrieb|écrit|scritto)\b[^\n]{0,100}:"
    r"|-{2,20}[ \t]*(?:Original Message|Ursprüngliche Nachricht)[ \t]*-{2,20})[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
# Outlook's head of the older mail: From, then Sent
_OUTLOOK = re.compile(
    r"^(?:From|Von|De|Da):[^\n]{0,300}\n(?:Sent|Gesendet|Envoyé|Inviato):", re.IGNORECASE | re.MULTILINE
)
_FORWARD = re.compile(r"\b(?:FW|FWD|WG|TR):", re.IGNORECASE)


def own_words(text: str) -> str:
    """The text without the older mail it quotes. A forwarded mail is kept: it is what the sender sends."""
    if m := _QUOTE_START.search(text):
        text = text[: m.start()]
    m = _OUTLOOK.search(text)
    if m and text[: m.start()].strip() and not _FORWARD.search(text[: m.start()]):
        text = text[: m.start()]
    return "\n".join(x for x in text.splitlines() if not x.lstrip().startswith(">"))


def codes(text: str) -> tuple[set[str], set[str]]:
    """(clear, likely) codes in a text."""
    mixed = set(_MIXED.findall(text))
    likely = {c for c in mixed if _LIKELY.fullmatch(c)}
    return mixed - likely, likely | set(_NUMBER.findall(text))


def _ticket_codes(t: dict, memo: dict) -> set[str]:
    key = ("codes", t["id"])
    if key not in memo:
        words = "\n".join(str(t.get(k) or "") for k in ("title", "summary", "description", "note"))
        clear, likely = codes(words)
        memo[key] = clear | likely
    return memo[key]


def item_text(root: Path, item: dict, rows: list[dict]) -> str:
    """Everything the item says; a drop is matched as its whole group (it is put as one group too)."""
    from orch import inbox_drop

    batch = item.get("batch")
    group = [e for e in rows if e.get("batch") == batch] if batch else [item]
    parts: list[str] = []
    for e in group:
        body = inbox_drop._message(root, e["id"]).get("body")
        text = body.get("text") if isinstance(body, dict) else None
        parts.append(own_words(str(text or e.get("summary") or "")[:READ_MAX]))
        for f in e.get("files") or []:
            parts.append(re.sub(r"[_\-]", " ", str(f.get("name") or "")))
        for _name, p in inbox_drop._saved(root, e) if inbox_drop._MID.fullmatch(e["id"]) else []:
            try:
                if p.stat().st_size <= READ_MAX:
                    parts.append(own_words(inbox_drop._text_of(p.read_bytes()) or ""))
            except OSError:
                continue  # an unreadable file only means one place less to look
    return "\n".join(parts)


def match(text: str, cands: list[dict], memo: dict) -> tuple[dict, int, str] | None:
    """(ticket, score, why) when the codes in `text` stand on exactly one of these tickets, else None. A clear
    code decides before a likely one; clear codes on two tickets decide nothing."""
    clear, likely = codes(text)
    if len(clear) > CLEAR_MAX:
        clear, likely = set(), clear | likely
    for found, score in ((clear, CLEAR), (likely, LIKELY)):
        hits = [(t, found & _ticket_codes(t, memo)) for t in cands] if found else []
        hits = [(t, both) for t, both in hits if both]
        if len(hits) == 1:
            t, both = hits[0]
            return t, score, f"has the code {min(both)}" if score == CLEAR else f"has the number {min(both)}"
        if hits:
            return None
    return None
