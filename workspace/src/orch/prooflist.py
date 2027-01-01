"""What finished work must show (ORCH-4329, Part C of ORCH-3588): a workspace's own list, `.orch/proof.md`.

One heading per kind of work (`proofcheck.KINDS`), one bullet per word of a fixed list (`proofcheck.PROOFS`);
"(welcome)" after a word means shown on the card, never a reason to send work back; the one bullet "nothing"
means that kind needs nothing. A kind without a heading, and a workspace without the file, keep orch's
defaults.

Settings and `orch config proof-list` show and take one line per kind ("code: pull request, tests"). A word
or a kind orch does not know is kept and named, never silently dropped (`said`). Other text in the file stays
where it was. Only a person changes the list. Two rules are not on it and always hold: every part of Done
when has evidence, and visual work shows a picture of the result.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from orch import askwhen
from orch.errors import Refused

FILE = "proof.md"
BACKUP = "proof.md.bak"
WELCOME = "(welcome)"
NOTHING = "nothing"
MAX_LINES = 30
MAX_LINE = 200
_HEAD = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
_TITLE = "# What finished work must show"


def path(root: Path) -> Path:
    return root / ".orch" / FILE


def _norm(text: str) -> str:
    return " ".join(str(text).split()).lower()


def _kind(title: str) -> str | None:
    from orch import proofcheck

    t = _norm(title)
    return next((k for k, (label, _m, _a) in proofcheck.KINDS.items() if t in (k, label)), None)


def _sections(text: str) -> list[dict]:
    """[{title, head, body: [lines], bullets: [words]}]; the first one has no heading. Bullets in a code fence
    are text."""
    out = [{"title": "", "head": None, "body": [], "bullets": []}]
    fence = False
    for ln in text.splitlines():
        if askwhen._FENCE.match(ln):
            fence = not fence
        m = None if fence else _HEAD.match(ln)
        if m:
            out.append({"title": m.group(1), "head": ln, "body": [], "bullets": []})
            continue
        out[-1]["body"].append(ln)
        b = None if fence else askwhen._BULLET.match(ln)
        if b and out[-1]["head"] is not None:
            out[-1]["bullets"].append(b.group(1))
    return out


def _words(bullets: list[str]) -> tuple[tuple[str, ...], tuple[str, ...], list[str]]:
    """(must, welcome, not understood)."""
    from orch import proofcheck

    must, also, unknown = [], [], []
    for raw in bullets:
        w = _norm(raw)
        if w == NOTHING:
            continue
        welcome = w.endswith(WELCOME)
        w = w.removesuffix(WELCOME).strip()
        if w not in proofcheck.PROOFS:
            unknown.append(" ".join(raw.split()))
        elif w not in must and w not in also:
            (also if welcome else must).append(w)
    return tuple(must), tuple(also), unknown


def _line(title: str, bullets: list[str]) -> str:
    return f"{title}: {', '.join(' '.join(b.split()) for b in bullets) or NOTHING}"


def _default_bullets(kind: str) -> list[str]:
    from orch import proofcheck

    _label, must, also = proofcheck.KINDS[kind]
    return [*must, *(f"{a} {WELCOME}" for a in also)]


def read(root: Path) -> dict:
    """{own, words: what a line may say, lines: one per kind (as Settings shows them), kinds: {kind:
    (label, must, also)}, unknown: [plain words], said, unreadable?, by_hand?}. A file orch
    cannot read: the defaults count, and it says so."""
    from orch import proofcheck

    text, why = askwhen._load(root, FILE)
    kinds = dict(proofcheck.KINDS)
    rows = {k: _line(kinds[k][0], _default_bullets(k)) for k in kinds}
    words = [*proofcheck.PROOFS, NOTHING]
    out: dict = {"own": text is not None or bool(why), "kinds": kinds, "unknown": [], "words": words}
    extra: list[str] = []
    seen: set[str] = set()
    for s in _sections(text or ""):
        if not s["bullets"]:
            continue  # a title or a paragraph of the person: text, not a kind
        k = _kind(s["title"])
        if k is None:
            extra.append(_line(s["title"], s["bullets"]))
            out["unknown"].append(f"“{s['title']}” is not a kind of work")
            continue
        if k in seen:
            out["unknown"].append(f"“{s['title']}” is there twice, the first one counts")
            continue
        seen.add(k)
        must, also, bad = _words(s["bullets"])
        label = kinds[k][0]
        rows[k] = _line(label, s["bullets"])
        out["unknown"] += [f"“{b}” at {label}" for b in bad]
        if not bad:  # a slip never switches a check off: orch's own words count until it is corrected
            kinds[k] = (label, must, also)
    out["lines"] = [*rows.values(), *extra]
    if why:
        p = path(root)
        out |= {"unreadable": why, "by_hand": p.is_symlink() or not p.is_file()}
    out["said"] = said(out)
    return out


def said(d: dict) -> str:
    """The "understood" line under the list."""
    if d.get("unreadable"):
        return f"orch cannot read .orch/{FILE}: {d['unreadable']}. orch's default list counts until then."
    if not d["unknown"]:
        return f"orch understood all {len(d['lines'])} lines."
    return (
        f"orch did not understand: {'; '.join(d['unknown'][:5])}. Its default counts there until you correct "
        f"it. Words it knows: {', '.join(d['words'])}."
    )


def kinds(root: Path) -> dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]]:
    """The list the evidence check uses. Never raises: a broken file means orch's defaults."""
    from orch import proofcheck

    try:
        return read(root)["kinds"]
    except Exception:  # noqa: BLE001 - the check runs at every move to Review and must not stop it
        return dict(proofcheck.KINDS)


def clean(lines: list[str]) -> list[tuple[str, list[str]]]:
    """[(kind as written, [words])], one per line."""
    out: list[tuple[str, list[str]]] = []
    seen: set[str] = set()
    for raw in lines:
        t = re.sub(r"^[-*#]+\s+", "", " ".join(str(raw).split()))
        if not t:
            continue
        if len(t) > MAX_LINE:
            raise Refused(f"Keep each line under {MAX_LINE} characters.")
        title, colon, rest = t.partition(":")
        title = title.strip()
        if not colon or not title:
            raise Refused(f"Write each line as “code: pull request, tests”. This one is not: {t[:80]}")
        ident = _kind(title) or _norm(title)
        if ident in seen:
            raise Refused(f"“{title}” is there twice. Put it on one line.")
        seen.add(ident)
        words = [re.sub(r"^[-*]\s+", "", w.strip()) for w in rest.split(",") if w.strip()]
        out.append((title, words or [NOTHING]))
    if not out:
        raise Refused("Keep at least one line, or go back to orch's default list.")
    if len(out) > MAX_LINES:
        raise Refused(f"Use at most {MAX_LINES} lines.")
    return out


def save(root: Path, lines: list[str]) -> bool:
    """Write the list; the file's other text stays. False when nothing changed (no write). A kind left out
    goes back to orch's default."""
    new = clean(lines)
    text, why = askwhen._load(root, FILE)
    if why:
        raise Refused(f"orch cannot read .orch/{FILE}: {why}. Nothing was saved.")
    if [_norm(_line(t, w)) for t, w in new] == [_norm(ln) for ln in read(root)["lines"]]:
        return False
    todo = {(_kind(t) or _norm(t)): (t, w) for t, w in new}
    body: list[str] = []
    for s in _sections(text if text is not None else _TITLE + "\n"):
        ident = _kind(s["title"]) or _norm(s["title"])
        if s["head"] is None or (not s["bullets"] and ident not in todo):
            body += ([s["head"]] if s["head"] is not None else []) + s["body"]
            continue
        rest = _without_bullets(s["body"])
        if ident in todo:
            _t, words = todo.pop(ident)
            body += [s["head"], "", *(f"- {w}" for w in words), "", *rest]
        elif any(ln.strip() for ln in rest):
            body += [s["head"], *rest]  # the person's own words under a kind that went back to the default
    for t, words in todo.values():
        body += ["", f"## {t}", "", *(f"- {w}" for w in words)]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(body)).strip("\n") + "\n"
    askwhen._write(path(root), out)
    return True


def _without_bullets(body: list[str]) -> list[str]:
    fence, out = False, []
    for ln in body:
        if askwhen._FENCE.match(ln):
            fence = not fence
        if fence or not askwhen._BULLET.match(ln):
            out.append(ln)
    return out


def reset(root: Path) -> bool:
    """Back to orch's default list; the workspace's own one is kept as a copy. False when there was none."""
    p = path(root)
    if not p.exists() and not p.is_symlink():
        return False
    if p.is_symlink() or not p.is_file():
        raise Refused(f"orch does not change .orch/{FILE} when it is a link or a folder; remove it by hand.")
    bak = p.with_name(BACKUP)
    if bak.exists():
        bak = p.with_name(f"proof-{time.strftime('%Y%m%d-%H%M%S')}.md.bak")
    askwhen._write(bak, p.read_bytes())
    p.unlink()
    return True
