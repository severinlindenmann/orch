"""ORCH-6688: what a held add-on value would change here, in one plain line, and the code that stands for exactly
that change. A click or a command carries the code of the line it was shown with; any other value needs a new look.

The value comes from another computer, so it is data: only what the installed add-on's own schema names is said. A
value is shown only when its setting takes a closed kind of value (a choice, yes or no, a number, a date, a short
fixed shape); any other setting says only that it changed. Sync keeps no name of the computer that wrote a copy, so
the line says "another computer"."""

import hashlib
import json
import re
import shlex

from orch import secretscan
from orch.fields import KEY_RE
from orch.refs import one_line

from .act import plain

ADDON = re.compile(r"[a-z][a-z0-9-]{0,31}")
NOT_HERE = "an add-on not installed here"
CHANGED = "This changed since you saw it. Nothing was used or ignored. Look at it and choose again."
LINE_MAX = 500  # contracts/needs.schema.json, `text`
VALUE_MAX = 40
HIDDEN = object()
_SECRET_NAME = re.compile(r"(?i)pass|secret|token|key|credential|auth|login|cookie|pin$")
_TIME = re.compile(r"\d{4}-\d\d-\d\d(T\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:\d\d)?)?")


def canonical(value):
    """The exact bytes digest() hashes."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def installed(name, manifests):
    return name in manifests and bool(ADDON.fullmatch(name))


def _settings(manifest):
    """{key: schema part} of the add-on's own ticket settings, in its order; {} without a readable schema."""
    rel = manifest.get("ticket_ext") or (manifest.get("ticket_fields") or {}).get("schema")
    try:
        props = json.loads((manifest["dir"] / rel).read_text(encoding="utf-8"))["properties"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    if not isinstance(props, dict):
        return {}
    return {k: p for k, p in props.items() if isinstance(p, dict) and KEY_RE.fullmatch(k)}


def _noted(part):
    """What the add-on writes by itself (its last run, the state of a pull request): starts nothing."""
    return part.get("x-orch-bookkeeping") is True or part.get("readOnly") is True


def key(manifest, old, new):
    """Stands for this change: the value from the other computer and what is set here now. What the add-on notes here
    by itself between the look and the click does not count."""
    if isinstance(old, dict):
        parts = _settings(manifest)
        old = {k: v for k, v in old.items() if not _noted(parts.get(k, {}))} or None
    return digest({"here": old, "new": new})[:32]


def _looks_random(text):
    return (
        len(text) >= 12
        and any(c.isalpha() for c in text)
        and len(re.findall(r"\d+", text)) >= 2
        and not _TIME.fullmatch(text)
    )


def _said(root, name, part, value):
    """The value in plain words, or HIDDEN when this setting could hold a password or free text."""
    if _SECRET_NAME.search(name) or part.get("x-hidden") is True:
        return HIDDEN
    if isinstance(part.get("enum"), list):
        if not any(type(value) is type(v) and value == v for v in part["enum"]):
            return HIDDEN
        labels = part.get("x-labels") if isinstance(part.get("x-labels"), dict) else {}
        return one_line(str(labels.get(value, value)) if isinstance(value, str) else str(value), VALUE_MAX)
    if isinstance(value, bool):
        return ("Yes" if value else "No") if part.get("type") == "boolean" else HIDDEN
    if isinstance(value, int | float):
        text = str(value)
        return text if part.get("type") in ("number", "integer") and len(text) <= VALUE_MAX else HIDDEN
    if part.get("type") != "string" or not isinstance(value, str) or not 0 < len(value) <= VALUE_MAX:
        return HIDDEN
    if part.get("format") in ("date", "date-time"):
        return value if _TIME.fullmatch(value) else HIDDEN
    try:
        if not isinstance(part.get("pattern"), str) or not re.search(part["pattern"], value):
            return HIDDEN
    except re.error:
        return HIDDEN
    # a fixed shape can still be filled with words (five "words" of a repeat's time) or with a key
    if (" " in value and re.search(r"[^\W\d_]{4}", value)) or not value.isprintable():
        return HIDDEN
    if _looks_random(value) or secretscan.find(value, root):
        return HIDDEN
    return value


def _change(root, name, part, old, new):
    """`<setting> from “a” to “b”`, one side "not set" when it is absent."""
    title = _title(name, part)
    sides = [None if v is _GONE else _said(root, name, part, v) for v in (old, new)]
    if HIDDEN in sides:
        return f"{title} (its value is not shown)"
    a, b = ("not set" if s is None else f"“{s}”" for s in sides)
    return f"{title} from {a} to {b}"


_GONE = object()


def _title(name, part):
    return one_line(str(part.get("title") or name.replace("_", " ").capitalize()), 40)


def label(name, manifests):
    m = manifests.get(name) or {}
    return one_line(
        str((m.get("dashboard") or {}).get("label") or name.replace("-", " ").capitalize()), VALUE_MAX
    )


def line(root, ticket, name, old, new, manifests):
    """`<ticket>: another computer changed <add-on>: <each setting>.` for a person. Every setting has its old and new
    value while the line has room, what starts work first; without room the last ones are named without them."""
    where = f"{ticket or 'A ticket'}: another computer changed "
    if not installed(name, manifests):
        return where + NOT_HERE + "."
    addon = label(name, manifests)
    parts = _settings(manifests[name])
    a, b = (v if isinstance(v, dict) else {} for v in (old, new))
    odd = sum(v is not None and not isinstance(v, dict) for v in (old, new))
    changed = [k for k in {**a, **b} if k not in a or k not in b or canonical(a[k]) != canonical(b[k])]
    order = list(parts)
    known = sorted(
        (k for k in changed if k in parts),
        key=lambda k: (_noted(parts[k]), parts[k].get("x-orch-recorded") is not True, order.index(k)),
    )
    unknown = len(changed) - len(known) + bool(odd)
    acting = [k for k in known if not _noted(parts[k])] or known
    tail = ""
    if unknown:
        tail = f"{unknown} setting{'' if unknown == 1 else 's'} not known here"
    full = {k: _change(root, k, parts[k], a.get(k, _GONE), b.get(k, _GONE)) for k in acting}
    names = {k: _title(k, parts[k]) for k in known}
    room = LINE_MAX - 60  # the question and "N more changes wait after this." come behind
    for values in range(len(full), -1, -1):
        shown = [full[k] for k in acting[:values]]
        rest = [names[k] for k in known if k not in acting[:values]]
        for n in range(len(rest), -1, -1) if values < 2 else [len(rest)]:
            left = len(rest) - n
            also = ", ".join(rest[:n]) + (f"{' and ' if n else ''}{left} more" if left else "")
            bits = [*shown, *([("also " if shown else "") + also] if also else []), *([tail] if tail else [])]
            text = f"{where}{addon}: {'; '.join(bits) or 'its settings'}."
            if len(text) <= room:
                return text
    return plain(text, room)


def look(root, tid, block, manifests):
    """(the line, the code) of one held change as it stands now."""
    from .needs import _doc, _ticket_name
    from .repo import safe

    try:
        ext = _doc(safe(root, f"tickets/{tid}.json").read_bytes()).get("ext")
    except (OSError, ValueError):
        ext = None
    old = ext.get(block["addon"]) if isinstance(ext, dict) else None
    m = manifests.get(block["addon"]) or {}
    text = line(root, _ticket_name(root, tid), block["addon"], old, block["value"], manifests)
    return plain(text, LINE_MAX), key(m, old, block["value"])


def command(tid, addon, code, ignore=False):
    """The command that answers exactly this change."""
    words = ["orch", "sync", "approve", tid, addon, "--value", code, *(["--ignore"] if ignore else [])]
    return " ".join(shlex.quote(w) for w in words)
