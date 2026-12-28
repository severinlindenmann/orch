"""ORCH-4774: what is written in a question, an answer or a ticket chat is saved with no password check (owner,
ORCH-4718). Sync never pushes such a password: the copy it commits (`view`) shows it as [hidden], and what comes
back from the other computer gets this computer's own words again (`restore`), so the text here stays as written.
Nothing pauses, asks or refuses. A text the remote already has at the same place is left as it is: hiding it
takes nothing back, and the computer that wrote it may not know the key, so both would change it for ever."""

import contextvars
import re
import shlex
import unicodedata

from orch import secretscan

from . import incoming, paths, repo, scan

HIDDEN = "[hidden]"
REMOTE = "refs/remotes/origin/orch-state"
UNREADABLE = "orch could not compare its texts with your saved keys"
# the texts of a ticket that no check read when written; of a task only its text (a card's answer that asks for
# changes becomes one), its evidence is checked when it is saved. run_attempts: what a Run card's last try printed
PARTS = ("questions", "history", "start_requires", "checklist", "run_attempts")
# fields with a fixed form (contracts/ticket.schema.json): never free words
_FIXED = {
    "questions": {"id", "kind", "via", "check", "from_ticket", "asked_by", "answered_by"}
    | {"asked_at", "answered_at", "sent_at"},
    "history": {"id", "at", "by", "via", "person", "device", "addon"},
    "start_requires": {"ticket", "question"},
    "run_attempts": {"at", "by", "reason", "state", "terminal", "started"},
}
_PATTERNS = [re.compile(p) for p in scan.PATTERNS.values()]
hider_cache = contextvars.ContextVar("sync_hider", default=None)  # one per step: {} until the first use


def _hider(root):
    from orch import phone_results

    cached = hider_cache.get()
    if cached is not None and "value" in cached:
        return cached["value"]
    found = phone_results.value_hider(root)
    if found is None:
        raise repo.Refused(UNREADABLE)
    if cached is not None:
        cached["value"] = found
    return found


def _dirty(text, hider):
    from orch import phone_view

    # a saved key is also found with invisible characters in it or in full width, as in a file for the phone
    clean = phone_view._clean_full(text)
    forms = {text, text.replace("\r", ""), clean, unicodedata.normalize("NFKC", clean)}
    return (
        bool(secretscan.find(text, None, shape=True))
        or any(hider.hide_text(f) != f for f in forms)
        or any(p.search(text.encode("utf-8", "replace")) for p in _PATTERNS)
    )


def _named(name, text):
    """Is `text` the bare value of a field named like a password ({"password": "..."} in a card's data)?"""
    return (
        isinstance(name, str)
        and not text.startswith(HIDDEN)
        and secretscan._strong_name(name)
        and bool(secretscan.find(f"{name}: {text}", None, shape=True))
    )


def _hide(text, hider):
    """`text` with each password or key as [hidden]; only the lines that hold one change. A second look at the
    result finds nothing: what still looks like one hides the whole text."""
    from orch import phone_view

    if not _dirty(text, hider):
        return text
    out = hider.hide_text(text)
    found = secretscan.find(out, None, shape=True)
    if any("\n" in m.group() for _, rx in secretscan.PATTERNS for m in rx.finditer(out)):
        return HIDDEN  # a key over several lines (a private key)
    lines = out.split("\n")
    for n in {f["line"] for f in found}:
        lines[n - 1] = phone_view.redact(lines[n - 1])
    out = "\n".join(lines)
    return HIDDEN if _dirty(out, hider) else out


def _secret_places(doc, hider):
    """The places that repeat words of a Run card's command that holds a password. The card keeps the command
    word by word too (`argv`, an add-on command's `op.args`), where `--password`, `x` are two texts and the second
    alone looks like nothing; what the command printed may repeat it as well. All of these go."""
    places = set()
    questions = doc.get("questions")
    for n, q in enumerate(questions if isinstance(questions, list) else []):
        card = q.get("card") if isinstance(q, dict) else None
        run = card.get("run") if isinstance(card, dict) else None
        if not isinstance(run, dict):
            continue
        argv = run.get("argv")
        words = [w for w in argv if isinstance(w, str)] if isinstance(argv, list) else []
        forms = (str(run.get("command") or ""), " ".join(words), shlex.join(words))
        if any(_dirty(f, hider) for f in forms):
            qid = _name(q, n)
            at = ("questions", qid, "card", "run")
            places |= {(*at, k) for k in ("argv", "op", "changes", "undo")}
            places |= {("questions", qid, "decision", "ran", "output"), ("run_attempts", qid, "output")}
    return places


def _in_secret_place(at, places):
    """The program's own name, the kind of an operation and the names of fields stay readable."""
    if at[-1] == "field name" or at[-2:] in (("argv", 0), ("op", "verb")):
        return False
    return any(at[:n] in places for n in range(3, len(at) + 1))


def _name(item, n):
    """What a list item is called on every computer: its id, a history line's time and writer, else its place."""
    if isinstance(item, dict):
        if isinstance(item.get("id"), str):
            return item["id"]
        if isinstance(item.get("at"), str):
            return f"{item['at']} {item.get('by')}"
    return n


def _walk(value, change, at, back):
    """A copy of `value` with every string s, dict keys too, as change(place, s). A place names a hidden key by
    its hidden name, in both directions (`back`: the copy is on its way back to the own words). Options come
    first, so an answer given later never changes how they are shown."""
    if isinstance(value, str):
        return change(at, value)
    if isinstance(value, list):
        return [_walk(v, change, (*at, _name(v, n)), back) for n, v in enumerate(value)]
    if not isinstance(value, dict):
        return value
    out = {}
    for k, v in sorted(value.items(), key=lambda item: (item[0] != "options", item[0])):
        top = len(at) == (1 if at[0] == "start_requires" else 2)
        if top and (k != "text" if at[0] == "checklist" else k in _FIXED[at[0]]):
            out[k] = v
            continue
        name = change((*at, "field name"), k)
        out[name] = _walk(v, change, (*at, k if back else name), back)
    return out


def _change(doc, change, back=False):
    return {k: _walk(v, change, (k,), back) if k in PARTS else v for k, v in doc.items()}


def _load(path, data):
    if not data or not paths.TICKET.fullmatch(path):
        return None
    try:
        return incoming.strict_load(data)
    except (ValueError, RecursionError):
        return None  # a broken file: the step reports it


def _sent(root, path):
    """The texts the remote has for this ticket: {(place, text)}."""
    shown = repo.git(root, "cat-file", "blob", f"{REMOTE}:{path}", allowed_codes=(0, 128))
    texts = set()
    if shown.returncode == 0 and (doc := _load(path, shown.stdout)):
        _change(doc, lambda at, s: texts.add((at, s)) or s)
    return texts


def _hidden(root, path, doc):
    """(the document as it may leave this computer, [(place, hidden text, own text)])."""
    from . import step

    if not any(doc.get(k) for k in PARTS):
        return doc, []
    hider, sent = _hider(root), None
    places = _secret_places(doc, hider)

    def shown(whole):
        own, used = [], {}

        def hide(at, s):
            nonlocal sent
            whole_text = _in_secret_place(at, places) or _named(at[-1], s)
            new = HIDDEN if whole_text else _hide(s, hider)
            if new == s:
                return s
            sent = _sent(root, path) if sent is None else sent
            if (at, s) in sent:
                return s
            if whole:
                new = "https://hidden.invalid/" if s.startswith(("http://", "https://")) else HIDDEN
            if at[0] == "questions":  # two options that differ only in the password stay two options
                names, plain, n = used.setdefault(at[1], {}), new, 2
                while names.setdefault(new, s) != s:
                    new, n = f"{plain} ({n})", n + 1
            own.append((at, new, s))
            return new

        return _change(doc, hide), own

    out, own = shown(False)
    if own:
        try:
            step.document(path, step.encoded(out))
        except repo.Refused:  # "[hidden]" made a short field too long, or a link no link
            out, own = shown(True)
    return out, own


def view(root, path, data, like=None):
    """The bytes of this ticket file as sync may commit them: `data` itself when it holds no password. `like`:
    the committed bytes, returned when they say the same, so a file with hidden words is no change each time."""
    if data == like:
        return data
    doc = _load(path, data)
    if doc is None:
        return data
    shown, own = _hidden(root, path, doc)
    if not own:
        return data
    from . import step

    return like if like and _load(path, like) == shown else step.encoded(shown)


def restore(root, path, data, live):
    """`data` (a merged ticket about to be written here) with this computer's own words from `live` back in place
    of their [hidden] copies. A pick of an option that the other computer saw hidden is that option again."""
    mine, doc = _load(path, live), _load(path, data)
    if mine is None or doc is None:
        return data
    own = _hidden(root, path, mine)[1]
    if not own:
        return data
    words = {}
    for at, new, s in own:
        words.setdefault((at, new), []).append(s)

    def back(at, s):
        found = words.get((at, s))
        if found:
            return found.pop(0) if len(found) > 1 else found[0]
        # in a question each hidden text has its own name: the pick of an option, or an option that moved
        return (
            next((o for a, new, o in own if a[:2] == at[:2] and new == s), s) if at[0] == "questions" else s
        )

    out = _change(doc, back, back=True)
    if out == doc:
        return data
    from . import step

    return step.encoded(out)
