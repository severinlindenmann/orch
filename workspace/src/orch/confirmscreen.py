"""The confirm prompt of a helper's tool, read from the rows of its screen: text in, answer out. Taken out of
runs_live, which looks at the screen and acts on it (check_confirm)."""

from __future__ import annotations

import hashlib
import re

_ANSI = re.compile(r"\x1b\[([0-9;:?]*)([A-Za-z])")
CONFIRM_TAIL = 60  # rows from the bottom the dialog may take (a long command wraps over many rows)
_OPTION = re.compile(r"^(?:[>❯›]\s*)?([1-9])\.\s+(\S.*?)\s*$")
_SELECTED = re.compile(r"^[>❯›]")
_SEPARATOR = re.compile(r"^[─-╿\-=_.·• ]{10,}$")
_TOOL_HEAD = re.compile(r"^([A-Z][\w ]{0,30}?) command$")  # "Bash command" (a tool's title of a shell call)
_HOOK_HEAD = re.compile(r"^Hook \S+ requires confirmation", re.IGNORECASE)
_SIDES = "│┃║|"  # a dialog drawn in a box: its side bars are not text


def _dialog_rows(pane: str) -> list[str]:
    rows = []
    for ln in _ANSI.sub("", pane).replace("\r", "").split("\n"):
        s = ln.strip()
        s = s[1:] if s[:1] and s[0] in _SIDES else s
        s = s[:-1] if s[-1:] and s[-1] in _SIDES else s
        rows.append(s.rstrip())
    while rows and not rows[-1].strip():
        rows.pop()
    return rows


def _real_top(raw: list[str], qrow: int) -> int | None:
    """The row of the dialog's own top border among the rows read, or None when it was not read (ORCH-2383).
    Text inside a dialog never starts in the first column: the tool indents every row of it (title, the
    command and its wrapped rows, a hook's words), or draws a side bar before it. So, going up from the
    question, the first filled row that is not inside is where the dialog starts, and it has to be the border
    the tool draws there. A command that imitates a border or a title stays inside, and a dialog taller than
    the rows read has no top among them. With no such column to go by (a question in the first column, no
    box), the top cannot be told from the command's own text: None."""
    q = raw[qrow]
    boxed = q.lstrip()[:1] in _SIDES
    if not boxed and not q[:1].isspace():
        return None
    for i in range(qrow - 1, -1, -1):
        r = raw[i]
        if not r.strip():
            continue
        if boxed:
            if r.lstrip()[:1] in _SIDES:
                continue
            return i if r.lstrip()[:1] in "\u256d\u250c" else None
        if r[:1].isspace():
            continue
        return i if len(r) >= 20 and " " not in r and _SEPARATOR.fullmatch(r) else None
    return None


def _unwrap(lines: list[str]) -> str:
    """Rows of a block as written: a row cut at the full width (a long word) goes on without a break, so a
    long path is copied whole; any other row ends a line as on the screen."""
    lines = [ln.strip() for ln in lines if ln.strip() and not _SEPARATOR.fullmatch(ln.strip())]
    if not lines:
        return ""
    width = max(len(ln) for ln in lines)
    out = lines[0]
    for prev, ln in zip(lines, lines[1:], strict=False):
        out += ("" if len(prev) >= width and width >= 40 and " " not in prev[-1:] else "\n") + ln
    return out


def confirm_prompt(pane: str) -> dict | None:
    """The confirm prompt at the bottom of a pane, or None. {question, options: [labels], yes: "<digit>", no:
    "<digit>", command: <the call as shown, or None>, reason: <the hook's words, or None>, unclear: <True when
    the dialog could not be read with certainty: show no command and offer no answer>, digest}. yes is
    the plain "Yes" (once, never "Yes, and don't ask again"), no the first option that starts with "No"."""
    whole = _dialog_rows(pane)
    rows = whole[-CONFIRM_TAIL:]
    # the same rows with their first column kept (what is inside the dialog is indented or behind a side bar)
    raw = [ln.rstrip() for ln in _ANSI.sub("", pane).replace("\r", "").split("\n")][: len(whole)][
        -CONFIRM_TAIL:
    ]
    filled = [i for i, r in enumerate(rows) if r.strip()]
    opts: list[tuple[int, str, str, bool]] = []  # (row, digit, label, selected)
    for i in reversed(filled[-12:]):
        m = _OPTION.match(rows[i].strip())
        if m:
            opts.insert(0, (i, m.group(1), m.group(2), bool(_SELECTED.match(rows[i].strip()))))
        elif opts:
            break
    if len(opts) < 2 or [o[1] for o in opts] != [str(n) for n in range(1, len(opts) + 1)]:
        return None
    if [o[0] for o in opts] != list(range(opts[0][0], opts[0][0] + len(opts))):
        return None  # the options are one block of rows
    if sum(o[3] for o in opts) != 1 or len([i for i in filled if i > opts[-1][0]]) > 3:
        return None  # one select cursor, and at most a short footer under the options
    above = [i for i in filled if i < opts[0][0]]
    if not above or not rows[above[-1]].strip().endswith("?"):
        return None
    qrow = above[-1]
    question = rows[qrow].strip()
    labels = [o[2] for o in opts]
    yes = next((o[1] for o in opts if o[2].strip().lower().rstrip(".") == "yes"), None)
    no = next((o[1] for o in opts if re.match(r"no\b", o[2].strip(), re.IGNORECASE)), None)
    if yes is None or no is None:
        return None
    # The command is the helper's own text and could imitate the dialog's rows (a "Bash command" line, a line
    # of dashes, a "Hook ... requires confirmation" line). An answer is offered only when the whole dialog was
    # read from its real top border (_real_top: never a row of the command, ORCH-2383) and it holds at most
    # one title, at most one hook line and 0 or 2 separators. Anything else is unclear: no command is shown
    # and no answer is offered (the card sends the person to the terminal). So a command that wraps over more
    # rows than are read (ORCH-2352), with or without a title of its own near its end, is never answered blind
    top = _real_top(raw, qrow)
    inside = [i for i in above if top is not None and i > top]
    tops = [] if top is None else [top]
    heads = [i for i in inside if _TOOL_HEAD.match(rows[i].strip())]
    hooks = [i for i in inside if _HOOK_HEAD.match(rows[i].strip())]
    command = reason = None
    # with no title there is no command to show: a hook's confirm is then never answered blind
    unclear = top is None or len(heads) > 1 or len(hooks) > 1 or (not heads and bool(hooks))
    if heads and not unclear:
        head = heads[0]
        hook = hooks[0] if hooks and hooks[0] > head else None
        body = rows[head + 1 : hook if hook is not None else qrow]
        seps = [k for k, r in enumerate(body) if _SEPARATOR.fullmatch(r.strip())]
        filled_body = [k for k, r in enumerate(body) if r.strip()]
        top = rows[max(t for t in tops if t < head)].strip()
        if top[:1] in (
            "\u256d",
            "\u250c",
        ):  # a boxed dialog has no inner lines: any line is the command's own
            unclear = bool(seps)
        elif len(seps) == 2 and seps[0] <= 2 and seps[1] == filled_body[-1]:
            body = body[seps[0] + 1 : seps[1]]  # a newer look: the words, a line, the command, a line
        elif seps:
            unclear = True
        command = None if unclear else (_unwrap(body) or None)
        if hook is not None and not unclear:
            said = []
            for r in rows[hook + 1 : qrow]:
                if not r.strip():
                    break
                said.append(r.strip())
            said = [r for r in said if not re.search(r"to update hooks$", r)]  # the tool's own hint
            reason = " ".join(" ".join(said).split()) or None
    digest = hashlib.sha256(
        "\x00".join([question, *labels, command or "", reason or ""]).encode("utf-8")
    ).hexdigest()[:16]
    return {
        "question": question,
        "options": labels,
        "yes": yes,
        "no": no,
        "command": command,
        "reason": reason,
        "unclear": unclear,
        "digest": digest,
    }
