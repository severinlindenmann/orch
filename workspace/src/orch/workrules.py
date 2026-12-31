"""The rules of this workspace (ORCH-4724): its services, people and style, `.orch/workspace-rules.md`.

One plain file a person can edit by hand: the headings Services, People and Style, one bullet per line. A
bullet may end with the day it was last checked: `- Mail: use the Microsoft connection (2026-12-22)`. Any
other text in the file is kept. orch makes the file with the first line (`orch rules add`), local to this
computer like the tickets.

Its text goes first in what every helper reads (harness.combined) and wins over orch's general rules; the
person's own AGENTS.md wins over it. When to ask a person stays in `.orch/ask-when.md`.

Old facts: a line nobody checked for OLD_DAYS days. `orch work-check`, which every helper runs before it
finishes, lists them once per calendar week. No AI call, and never a question for the person.
"""

from __future__ import annotations

import contextlib
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from orch import harness, statefile
from orch.errors import Refused

FILE = "workspace-rules.md"
SECTIONS = {"services": "Services", "people": "People", "style": "Style"}
OLD_DAYS = 28
MAX_LINE = 300
TITLE = "Rules of this workspace"
MAX_BYTES = 64 * 1024
CAP = 2048  # bytes of the file's text every helper reads; the rest stays in the file
HEAD = (
    "## Rules of this workspace\n"
    "\n"
    "Its services, people and style (`.orch/workspace-rules.md`). These lines win over orch's general rules "
    "and skills where they differ; the person's own AGENTS.md wins over these lines. "
    "They never change when to ask a person.\n"
)
CUT = "(More lines are in `.orch/workspace-rules.md`: read them there.)"
_BULLET = re.compile(r"^[-*]\s+(.*\S)\s*$")
_HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_DAY = re.compile(r"\s*\((\d{4}-\d\d-\d\d)\)$")
_MARK = re.compile(r"workspace-rules-\d{4}-W\d\d")


def path(root: Path) -> Path:
    return Path(root) / ".orch" / FILE


def _load(root: Path) -> str:
    """The file's text, "" when there is none. A link or a file that is no text is refused in plain words."""
    p = path(root)
    if harness.is_link(p.parent) or harness.is_link(p):
        raise Refused(f"orch does not use .orch/{FILE} through a link. Make it a plain file.")
    if not p.exists():
        return ""
    try:
        if not p.is_file() or p.stat().st_size > MAX_BYTES:
            raise Refused(f".orch/{FILE} is too big or not a plain file. Fix it by hand.")
        return p.read_bytes().decode("utf-8-sig").replace("\r\n", "\n")
    except (OSError, UnicodeDecodeError):
        raise Refused(f"orch cannot read .orch/{FILE}. Save it as plain text (UTF-8).") from None


def _split_day(text: str) -> tuple[str, str | None]:
    """("the line", "2026-12-22"), or the text as it is and None when it ends with no day a check can have
    (a day to come, "contract ends (2027-03-01)", belongs to the words)."""
    m = _DAY.search(text)
    if m:
        with contextlib.suppress(ValueError):
            if date.fromisoformat(m.group(1)) <= _today() + timedelta(days=1):
                return text[: m.start()], m.group(1)
    return text, None


def _parse(text: str) -> list[dict]:
    """Every top-level bullet outside a code fence: {"section", "text", "checked", "at" (its line)}."""
    lines = text.split("\n")
    marks = [i for i, ln in enumerate(lines) if _FENCE.match(ln)]
    if len(marks) % 2:
        marks.pop()  # a fence nobody closed hides nothing
    out, section, fence = [], "", False
    for i, ln in enumerate(lines):
        if i in marks:
            fence = not fence
        elif not fence and (h := _HEADING.match(ln)):
            section = h.group(1)
        elif not fence and (b := _BULLET.match(ln)):
            words, day = _split_day(b.group(1))
            out.append({"section": section, "text": words, "checked": day, "at": i})
    return out


def _shown(row: dict) -> dict:
    return {k: row[k] for k in ("section", "text", "checked")}


def read(root: Path) -> list[dict]:
    """[{"section", "text", "checked": "2026-12-22" or None}] in the file's order."""
    return [_shown(r) for r in _parse(_load(root))]


def _today() -> date:
    return datetime.now().date()


def old(root: Path, today: date | None = None) -> list[dict]:
    """The lines nobody checked for OLD_DAYS days. A line without a day (written by hand) counts from the day
    the file last changed."""
    rows = read(root)
    if not rows:
        return []
    last = (today or _today()) - timedelta(days=OLD_DAYS)
    saved = _saved(root)
    return [r for r in rows if (date.fromisoformat(r["checked"]) if r["checked"] else saved) <= last]


# ---------------------------------------------------------------------------------------------- change


def _clean(line: str) -> str:
    words = re.sub(r"^[-*]\s+", "", " ".join(str(line).split())).strip()
    if not words:
        raise Refused('Write the line in quotes, for example: orch rules add style "Short mails, in German"')
    if len(words) > MAX_LINE:
        raise Refused(f"Keep the line under {MAX_LINE} characters; put details in a file and name it here.")
    return words


def _bullet(words: str, day: date | None = None) -> str:
    return f"- {words} ({(day or _today()).isoformat()})"


def _saved(root: Path) -> date:
    """The day the file last changed."""
    return datetime.fromtimestamp(path(root).stat().st_mtime).date()


def _find(rows: list[dict], part: str) -> dict:
    """The one line that holds `part` (any case); the whole line beats a part of another one."""
    want = _split_day(" ".join(part.split()))[0].casefold()
    if want:
        same = [r for r in rows if r["text"].casefold() == want]
        hits = same or [r for r in rows if want in r["text"].casefold()]
        if len(hits) == 1 or same:
            return hits[0]
        if hits:
            raise Refused(
                f"{len(hits)} lines hold these words. Use more words of the one you mean: orch rules show"
            )
    raise Refused("No line holds these words. See the lines: orch rules show")


@contextlib.contextmanager
def _changing(root: Path):
    """The file's lines under a lock; saved when the block changed them, and helpers get the new text."""
    lock = Path(root) / ".orch" / "run" / f"{FILE}.lock"
    with statefile.locked(lock, stale_after=30, error=Refused):
        before = _load(root)
        lines = before.rstrip("\n").split("\n") if before.strip() else [f"# {TITLE}"]
        for r in _parse("\n".join(lines)):
            if not r["checked"]:  # written by hand: it keeps its age when orch saves the file
                lines[r["at"]] = _bullet(r["text"], _saved(root))
        yield lines
        after = "\n".join(lines).rstrip("\n") + "\n"
        if after != before:
            if not before:
                harness.protect_local(root)  # a workspace set up by an older orch: git ignores the file first
            harness.write_text(path(root), after, 0o600)
    refresh(root)


def add(root: Path, section: str, line: str) -> bool:
    """A new line under its heading, checked today. False when the line is there already (it gets today's
    day)."""
    from orch import linkkeys

    title, words = SECTIONS[section], linkkeys.for_file(root, _clean(line))
    with _changing(root) as lines:
        rows = _parse("\n".join(lines))
        same = [r for r in rows if r["text"].casefold() == words.casefold()]
        if same:
            lines[same[0]["at"]] = _bullet(same[0]["text"])
            return False
        inside = [r["at"] for r in rows if r["section"].casefold() == title.casefold()]
        if inside:
            lines.insert(inside[-1] + 1, _bullet(words))
            return True
        heads = [
            i for i, ln in enumerate(lines) if (h := _HEADING.match(ln)) and h.group(1).casefold() == section
        ]
        if heads:
            lines[heads[0] + 1 : heads[0] + 1] = ["", _bullet(words)]
        else:
            lines += ["", f"## {title}", "", _bullet(words)]
    return True


def keep(root: Path, part: str) -> dict:
    """Still true: the line gets today's day."""
    with _changing(root) as lines:
        row = _find(_parse("\n".join(lines)), part)
        lines[row["at"]] = _bullet(row["text"])
    return _shown(row)


def change(root: Path, part: str, line: str) -> dict:
    """The line says something else now, checked today."""
    from orch import linkkeys

    words = linkkeys.for_file(root, _clean(line))
    with _changing(root) as lines:
        row = _find(_parse("\n".join(lines)), part)
        lines[row["at"]] = _bullet(words)
    return _shown(row)


def remove(root: Path, part: str) -> dict:
    with _changing(root) as lines:
        row = _find(_parse("\n".join(lines)), part)
        del lines[row["at"]]
    return _shown(row)


# ------------------------------------------------------------------------------------- what helpers read


def text(root: Path) -> str:
    """The block every helper reads first, "" without a line in the file. At most CAP bytes of the file, cut
    at a whole line with a note. A file orch cannot read gives nothing: it never stops a helper start."""
    try:
        raw = _load(root)
    except Refused:
        return ""
    if not _parse(raw):
        return ""
    kept, used, cut = [], 0, False
    for ln in harness.strip_comments(raw).strip("\n").split("\n"):
        h = _HEADING.match(ln)
        if h and h.group(1) == TITLE:
            continue  # the file's own title: HEAD says it
        ln = f"### {h.group(1)}" if h else ln
        if not ln.strip():
            continue
        used += len(ln.encode("utf-8")) + 1
        if used > CAP:
            cut = True
            break
        kept.append(ln)
    return HEAD + "\n" + "\n".join([*kept, *([CUT] if cut else [])]) + "\n"


def refresh(root: Path) -> None:
    """Edits made by hand reach the next helper: the joined text is written again when its part with the
    rules is not the file's any more. Never raises, a helper start does not hang on it."""
    with contextlib.suppress(Exception):
        out, rules = harness.harness_dir(root) / "AGENTS.orch.md", text(root)
        if not out.is_file():
            return
        now = harness._read(out)
        if not (now.startswith(rules + "\n") if rules else not now.startswith(HEAD)):
            harness.check_harness(root)
            harness.rebuild(root)


# ------------------------------------------------------------------------------------------ once a week


def _first_this_week(root: Path, today: date) -> bool:
    """True for one caller per calendar week (its marker is made exclusively). An error is False: silence."""
    y, w, _ = today.isocalendar()
    d, name = Path(root) / ".orch" / "run", f"workspace-rules-{y}-W{w:02d}"
    try:
        if harness.is_link(d.parent) or harness.is_link(d):
            return False
        d.mkdir(parents=True, exist_ok=True)
        os.close(os.open(d / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except OSError:
        return False
    with contextlib.suppress(OSError):  # the markers of past weeks
        for p in d.iterdir():
            if p.name != name and _MARK.fullmatch(p.name):
                p.unlink()
    return True


def weekly(root: Path, today: date | None = None) -> str:
    """The old facts for the helper that runs `orch work-check` first this week, else ""."""
    today = today or _today()
    try:
        rows = old(root, today)
        if not rows or not _first_this_week(root, today):
            return ""
    except (Refused, OSError):
        return ""
    lines = [f"- {r['section']}: {r['text']}" if r["section"] else f"- {r['text']}" for r in rows]
    return "\n".join(
        [
            f"orch: rules of this workspace nobody checked for {OLD_DAYS // 7} weeks:",
            *lines,
            'Look each one up now, without asking the person. Still true: orch rules keep "<its words>". '
            'Not true any more: orch rules change "<words>" "<new line>", or orch rules remove "<words>". '
            "Leave a line you cannot check.",
        ]
    )
