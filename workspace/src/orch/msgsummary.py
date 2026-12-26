"""The summary rule of the message standard (contracts/message-standard.md section 4.1, ORCH-2539).

Every chat message a helper sends carries a summary: what the person must know or do, 1 to 200 characters
(Unicode code points after NFC), at most one line break, no table row, no code fence, no hidden control
characters. The rest of the text opens under Details. orch checks this by length and shape only (no AI call)
and never cuts a summary: a summary that breaks the rule is refused with a message that says how to fix it.

A text that already passes the rule is its own summary ("Done, nothing for you." is a full message), so only a
helper's longer text needs a separate summary.
"""

from __future__ import annotations

import re
import unicodedata

from orch import tickets
from orch.errors import Refused

MAX = 200
# ORCH-6135: added to each line that hands a helper the answer command, so it is not refused first
HINT = (
    f"An answer longer than {MAX} characters also needs --summary "
    f'"<what the person must know or do, at most {MAX} characters>".'
)
_CTRL = re.compile("[\u0000-\u0009\u000b-\u001f\u007f-\u009f​-‏  ‪-‮⁦-⁩﻿]")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$", re.M)


def code(text: str | None) -> str:
    """The contract's verdict on one summary: ok, empty, too_long, too_many_lines, table_or_code or
    control_char (contracts/validate.py ms_summary replays the same cases)."""
    if not isinstance(text, str) or not text.strip():
        return "empty"
    t = unicodedata.normalize("NFC", text)
    if len(t) > MAX:
        return "too_long"
    if t.count("\n") > 1:
        return "too_many_lines"
    if "```" in t or _TABLE_ROW.search(t):
        return "table_or_code"
    if _CTRL.search(t):
        return "control_char"
    return "ok"


def reply_hint() -> str:
    """Said after a suggested `orch relay send` line, before a long answer is refused (ORCH-5881)."""
    return f'\nOver {MAX} characters: add --summary "<what they must know or do>".'


def problem(text: str | None) -> str | None:
    """What is wrong with a summary in plain words with the fix, or None when it passes."""
    c = code(text)
    if c == "ok":
        return None
    if c == "too_long":
        n = len(unicodedata.normalize("NFC", str(text)))
        return f"Summary is {n} characters; at most {MAX}. Move the rest to details."
    return {
        "empty": f"The summary is empty. Say what the person must know or do, in at most {MAX} characters.",
        "too_many_lines": "The summary has more than two lines. Keep one or two; move the rest to details.",
        "table_or_code": "The summary holds a table or code. Keep those in details.",
        "control_char": "The summary holds hidden control characters. Remove them.",
    }[c]


def check(text: str | None) -> str:
    """The summary itself (NFC, trimmed), or Refused with the fix. Nothing is cut."""
    if (why := problem(text)) is not None:
        raise Refused(why)
    return unicodedata.normalize("NFC", str(text)).strip()


def is_own_summary(text: str | None) -> bool:
    """A short text that already passes the rule needs no separate summary."""
    return code((text or "").strip()) == "ok"


def require(
    text: str | None, summary: str | None, what: str = "message", command: str = "orch chat reply"
) -> str | None:
    """The summary to send with `text`: the given one (checked), else None when none is needed.
    A helper (an agent) whose text is longer than a summary must give one; a person never has to. `command`:
    what sends it, for the line that says how (ORCH-4719)."""
    if summary is not None and str(summary).strip():
        return check(summary)
    if not (text or "").strip() or is_own_summary(text) or not tickets.current_actor().startswith("agent:"):
        return None
    raise Refused(
        f"A helper's {what} longer than {MAX} characters needs --summary: one or two lines with what the "
        "person must know or do (at most 200 characters). The text stays as it is and opens under Details.",
        hint=f'{command} "<the same text>" --summary "<what the person must know or do>"',
    )
