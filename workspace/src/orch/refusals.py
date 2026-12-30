"""Refusals that say the command that works, and how often each one happens (ORCH-4719).

A helper that is refused tries again at once, so the command line prints one more line under the refusal:
`Next: <command>`, with the ticket and the step it just used filled in (`fill`). The refusal's own text stays
as it is: the dashboard and the phone show that text to people, and a shell command helps nobody there.

`count` writes one line per refused command to `refusals.jsonl` in the orch home, which every workspace of
this computer shares; `orch diag refusals` adds them up, so the most common ones can be fixed. A line holds
only words of orch's own program: every part of the message that is not a piece of text in the code (a title,
a name, a path, a number) becomes "…" (`template`). A repeated
one is reported once where problem reports already go, with those words only (`due`, called by an add-on;
ORCH-4728). Told once, its number only counts the lines of the running version, so refusals from before a
fix cannot report it again (ORCH-6772).
`orch config set diag.enabled off` stops it, like the rest of the debug log.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shlex
import sys
import tempfile
import types
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orch import diag, statefile
from orch.errors import SecretFound, Taken

FILE = "refusals.jsonl"
BUILT = Path(__file__).with_name("built.txt")
ROTATE_BYTES = 1_000_000  # then one older file is kept beside it
TEXT_MAX = 240
TYPED_MAX = 200  # one refused command's shape
TYPED_SHOWN = 3  # the most common shapes of one refusal
DAYS = 30
TOLD = "refusals-told.json"  # in the orch home: refusal -> its number when it was reported
# so often, and twice or more on each of so many tickets: a fault of orch. One refusal per ticket is a guard
# that did its job (ORCH-6067)
DUE_TIMES, DUE_TICKETS = 5, 3

_COMMAND = re.compile(
    r"\borch (?:ask|wait|log|ref add|ticket [a-z-]+|check [a-z-]+) <(?:id|ticket)>(?: <step>)?"
)


# --- the command that works -----------------------------------------


def names(args) -> dict[str, str]:
    """The ticket and the step of the command that was typed, as typed (a key stays a key)."""
    out = {}
    if getattr(args, "cmd", None) in ("ticket", "check", "ask", "log", "wait", "ref"):
        if isinstance(tid := getattr(args, "id", None), str):
            out["ticket"] = tid
        if isinstance(step := getattr(args, "check", None), str):
            out["step"] = step
    return out


def fill(text: str, known: dict[str, str]) -> str:
    """`orch check note <ticket> <step>` -> `orch check note WEB-12 c1`: only inside an orch command."""

    def one(m: re.Match) -> str:
        s = m[0]
        if "ticket" in known:
            s = re.sub(r"<(id|ticket)>", lambda _: shlex.quote(known["ticket"]), s)
        if "step" in known:
            s = s.replace("<step>", shlex.quote(known["step"]))
        return s

    return _COMMAND.sub(one, text)


_typed: list[str] = []


def typed(argv: list[str]) -> None:
    """The command line keeps what was typed here, never on the parsed arguments: the Chat helper's allow list
    reads those, and counts everything it does not know as a forbidden option."""
    _typed[:] = argv


def again(*, add=(), drop=(), rename=None) -> str:
    """The typed command once more, corrected: options left out (`drop`: name -> takes a value), renamed or
    added. "" when nothing was typed (a call from the dashboard)."""
    argv = list(_typed)
    if not argv:
        return ""
    drop, rename = dict(drop), dict(rename or {})
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        flag, eq, value = a.partition("=")
        if flag in drop:
            skip = drop[flag] and not eq
        elif flag in rename:
            out.append(rename[flag] + eq + value)
        else:
            out.append(a)
    return "orch " + shlex.join([*out, *add])


# --- counting -------------------------------------------------------


def _path() -> Path:
    from orch import addons

    return addons.home() / FILE


def _strings(code: types.CodeType):
    for c in code.co_consts:
        if isinstance(c, str):
            yield c
        elif isinstance(c, types.CodeType):
            yield from _strings(c)


def _module_strings(g: dict):
    for k, v in list(g.items()):
        if issubclass(type(v), types.ModuleType):  # not isinstance(v, str): that alone loads a lazy module
            continue
        if isinstance(v, str):
            if k.isupper():  # a constant; any other text of a module may be a value it read (a path, a name)
                yield v
        elif isinstance(v, types.FunctionType) and v.__globals__ is g:
            yield from _strings(v.__code__)


def _pieces(e: BaseException):
    """The pieces of text the program itself holds where `e` was raised: (piece, shortest that counts). Short
    ones count only from the functions the refusal came through; the rest of a module only with whole phrases,
    so a person's word never looks like the program's."""
    seen: set[int] = set()
    exc: BaseException | None = e
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        tb = exc.__traceback__
        while tb is not None:
            f = tb.tb_frame
            for s in _strings(f.f_code):
                yield s, 4
            g = f.f_globals
            # also what the function imports itself (ORCH-6082): proofcheck built the text and has returned
            local = [sys.modules.get(f"orch.{n}") for n in f.f_code.co_names]
            for mod in (g, *(vars(m) for m in [*g.values(), *local] if _ours(m))):
                if id(mod) not in seen:
                    seen.add(id(mod))
                    for s in _module_strings(mod):
                        yield s, 9
            tb = tb.tb_next
        exc = exc.__cause__ or exc.__context__


def _ours(m) -> bool:
    # a lazy module nobody used yet has no part in the refusal; reading anything of it would load it
    if not isinstance(m, types.ModuleType) or type(m).__name__ == "_LazyModule":
        return False
    return str(getattr(m, "__name__", "")).startswith("orch.")


def template(e: BaseException) -> str:
    """The message with everything that is not the program's own text as "…"."""
    msg = str(e)
    keep = bytearray(len(msg))
    for s, least in _pieces(e):
        for piece in re.split(r"\{[^{}]*\}|%[sd]", s):  # a text filled in later with .format or %
            # one bare word ("title") proves nothing: a person's text may hold it too
            if len(piece) < least or not re.search(r"[A-Za-z]", piece) or " " not in piece:
                continue
            at = msg.find(piece)
            while at >= 0:
                keep[at : at + len(piece)] = b"\1" * len(piece)
                at = msg.find(piece, at + 1)
    out = []
    for k, c in zip(keep, msg, strict=True):
        if k or c in " .,:;()'\"“”":
            out.append(c)
        elif not out or out[-1] != "…":
            out.append("…")
    text = " ".join("".join(out).split())
    text = re.sub(r"…(?:[ .,:;]*…)+", "…", text)
    return text if len(text) <= TEXT_MAX else text[: TEXT_MAX - 1].rstrip() + "…"


def _ws_mark(root: Path | None) -> str:
    return hashlib.sha256(os.path.realpath(root).encode("utf-8")).hexdigest()[:12]


def _version() -> str:
    """The orch that is running, as a line names it: its commit, as the code says it (built.txt), else as the
    last update wrote it. Read here: `updateinfo` costs a refused command three more modules."""
    from orch import addons

    with contextlib.suppress(OSError, ValueError, IndexError):
        if sha := addons._sha_or_none(BUILT.read_text(encoding="utf-8").splitlines()[0]):
            return sha[:12]
    with contextlib.suppress(OSError, ValueError, AttributeError):
        got = json.loads((addons.home() / "installed.json").read_text(encoding="utf-8"))
        return (addons._sha_or_none(got.get("sha")) or "")[:12]
    return ""


def _ticket_mark(root: Path | None, ticket: str) -> str:
    """A ticket as the log knows it: a hash, never its key or title."""
    return hashlib.sha256(f"{os.path.realpath(root)}\0{ticket}".encode()).hexdigest()[:12]


def shape(parser: argparse.ArgumentParser, argv: list[str], addon: str | None = None) -> str:
    """The typed command in orch's own words only: command words, option names and fixed choices (and the kind
    in `--on pr:…`). Every other word, which may be a name, a path or a text, is "…" (ORCH-6114). No "…"
    follows an option's name: the secret check reads `--token …` as a token and refuses the report. `addon`:
    the parser is the one of this add-on's own program."""
    out, node = ["orch", *([addon] if addon else [])], parser
    taking = None  # the option that reads the next word

    def word(value: str, action) -> str:
        if action is not None and action.choices and value in action.choices:
            return value
        kind = re.match(r"(pr|ticket|question):", value)
        return kind[0] + "…" if kind and action is not None and "--on" in action.option_strings else "…"

    for a in argv:
        flag, eq, value = a.partition("=")
        action = node._option_string_actions.get(flag) if a.startswith("-") else None
        sub = next((x for x in node._actions if isinstance(x, argparse._SubParsersAction)), None)
        if a == "--":  # all after it is another program's command line
            out += ["--", "…"]
            break
        if action is not None:
            out.append(flag)
            if eq:
                out.append(word(value, action))
            taking = action if not eq and action.nargs != 0 else None
        elif taking is not None and not a.startswith("-"):
            out.append(word(a, taking))
            if taking.nargs not in ("*", "+"):
                taking = None
        elif sub is not None and a in sub.choices:
            out.append(a)
            node = sub.choices[a]
        else:
            fixed = [x for x in node._actions if not x.option_strings and x.choices and x is not sub]
            out.append(next((a for x in fixed if a in x.choices), "…"))
    text = re.sub(r"…(?: …)+", "…", " ".join(out))
    text = re.sub(r"(?<!\S)(--?[A-Za-z][\w-]*) …(?!\S)", r"\1", text)
    return text if len(text) <= TYPED_MAX else text[: TYPED_MAX - 1].rstrip() + "…"


# --- the refusals of an add-on ----------------------------------------
HAND = "ORCH_REFUSAL_FILE"  # where an add-on's own program leaves its refusal, for the core to count


@contextlib.contextmanager
def handed(name: str):
    """While the program of add-on `name` runs: a private file it may leave its refusal in (`hand`). Yields
    the function that reads it. Only for the add-ons orch ships: the texts of any other one are not orch's
    own words."""
    from orch import addons

    path, before = None, os.environ.get(HAND)
    if name in addons.SHIPPED_ADDONS:
        with contextlib.suppress(OSError):
            fd, path = tempfile.mkstemp(prefix="orch-refusal-")
            os.close(fd)

    def said() -> dict:
        with contextlib.suppress(OSError, ValueError, TypeError):
            got = json.loads(Path(path).read_text(encoding="utf-8"))
            if isinstance(got, dict) and all(isinstance(got.get(k), str) for k in ("text", "typed")):
                return {"text": got["text"][:TEXT_MAX], "typed": got["typed"][:TYPED_MAX]}
        return {}

    try:
        if path:
            os.environ[HAND] = path
        else:
            os.environ.pop(HAND, None)
        yield said
    finally:
        if before is None:
            os.environ.pop(HAND, None)
        else:
            os.environ[HAND] = before
        if path:
            with contextlib.suppress(OSError):
                os.unlink(path)


def hand(e: BaseException, parser: argparse.ArgumentParser, argv: list[str] | None = None) -> None:
    """Called by an add-on's own program for a refusal it prints: the text and the typed command go to the
    core, which counts them like its own (#6821), in the program's own words only (`template`, `shape`).
    Never raises; nothing happens when the program was not started by `orch <add-on>`."""
    with contextlib.suppress(Exception):
        if path := os.environ.get(HAND):
            typed = shape(parser, sys.argv[1:] if argv is None else list(argv), os.environ["ORCH_ADDON"])
            data = json.dumps({"text": template(e), "typed": typed}).encode("utf-8")
            # never made here: gone means the command that asked has ended
            fd = os.open(path, os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "wb") as f:
                f.write(data)


def _addon_shape(name: str, argv: list[str]) -> str:
    """The shape of `orch <add-on> <argv>` refused before its program ran: the core does not know its parser,
    only the subcommands its manifest names and the ones every add-on has. All else is "…"."""
    from orch import addons, service_guard

    m = addons.discover().get(name) or {}
    known = {"start", "stop", "restart", "status", *m.get("acts", ())}
    known.update(r.split()[0] for r in m.get("read_commands") or () if r.split())
    lines = service_guard.addon_lines(argv)
    sub = next((line[0] for line in lines if line[0] in known), None)
    more = len(argv) > (sub is not None)
    return " ".join(["orch", name, *([sub] if sub else []), *(["…"] if more else [])])


def _command_of(typed: str) -> str:
    """`orch services stop …` -> `services stop`: the command words at the start of a shape, two at most."""
    m = re.match(r"orch((?: [a-z][\w-]*){1,2})(?!\S)", typed)
    return m[1].strip() if m else ""


def count(
    root: Path | None,
    command: str,
    e: BaseException | None,
    typed: tuple[argparse.ArgumentParser, list[str]] | None = None,
    said: dict | None = None,
) -> None:
    """One refused command, written down. Never raises and never waits long: a missed line is no loss.
    `e` None: an add-on's own program refused, which says its reason itself; `said`: what it handed over."""
    with contextlib.suppress(Exception):
        queued = getattr(e, "extra", {}).get("pending")  # a start kept in line (ORCH-6241)
        # waiting one's turn and a scan that answers "yes, there is one" are no fault
        if isinstance(e, (Taken, SecretFound)) or queued or not diag.enabled(root):
            return
        path = _path()
        if not path.parent.is_dir():
            return
        row = {
            "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "ws": _ws_mark(root),
            "cmd": command[:60],
            "v": _version(),
            "text": template(e) if e is not None else None,
        }
        if typed is not None:
            with contextlib.suppress(Exception):  # without its shape the refusal still counts
                from orch import addons

                name = typed[1][0] if typed[1] else ""
                if name == command and name in addons.SHIPPED_ADDONS and name in addons.active(root):
                    row["typed"] = _addon_shape(name, typed[1][1:])
                    row["cmd"] = _command_of(row["typed"]) or row["cmd"]
                else:
                    row["typed"] = shape(*typed)
        if said:
            row.update(said, cmd=_command_of(said["typed"]) or row["cmd"])
        if ticket := os.environ.get("ORCH_TICKET"):  # a helper's run: which refusals repeat on one ticket
            row["ticket"] = _ticket_mark(root, ticket)
        data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
        with statefile.locked(path.with_name(FILE + ".lock"), wait=0.1, stale_after=30):
            # not there yet, or Windows while a reader has it open: write on, it turns over the next time
            with contextlib.suppress(OSError):
                if path.stat().st_size > ROTATE_BYTES:
                    os.replace(path, path.with_name(FILE + ".1"))
            flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
            flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            fd = os.open(path, flags, 0o600)
            try:
                os.write(fd, data)
            finally:
                os.close(fd)


# The secret check says the kind and the place it found, each in its own words: one refusal, not one a wording
_SECRET_CHECK = re.compile(  # a ticket's fields add how to keep a key (tickets.KEEP_AS_KEY), cut or not
    r"(?:The|…) .{0,120}?\bhas .+? (?:on|in) .*Remove it and (?:try|send) again\.(?: To give a helper .*)?"
)
SECRET_CHECK = "The text or file has a secret in it. Remove it and try again."


def same(text: str) -> str:
    """The words a refusal is counted and reported under: the same for every wording of it (ORCH-5892)."""
    return SECRET_CHECK if _SECRET_CHECK.fullmatch(text) else text


def _rows(days: int, version: str | None = None):
    """The readable lines of the last days, oldest first, each refusal under its one wording (`same`).
    `version`: only the lines that version wrote."""
    since = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = _path()
    for p in (path.with_name(FILE + ".1"), path):
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for ln in lines:
            try:
                r = json.loads(ln)
                at, _ = r["at"], r["cmd"]
            except (ValueError, KeyError, TypeError):
                continue  # a broken line is skipped, the rest still counts
            if isinstance(at, str) and at >= since and (version is None or r.get("v") == version):
                yield {**r, "text": same(r["text"])} if isinstance(r.get("text"), str) else r


def here(root: Path, days: int) -> int:
    """How many commands were refused in this workspace."""
    mark = _ws_mark(root)
    return sum(r.get("ws") == mark for r in _rows(days))


def twice(root: Path, ticket: str, days: int = 7) -> list[str]:
    """The refusals a helper met more than once on this ticket."""
    mark = _ticket_mark(root, ticket)
    seen = Counter(
        r["text"] for r in _rows(days) if r.get("ticket") == mark and isinstance(r.get("text"), str)
    )
    return [text for text, n in seen.items() if n > 1]


def due(limit: int = 3) -> list[dict]:
    """Repeated refusals nobody was told of yet, marked as told: each once per computer, again when its number
    doubled, counted in the running version alone. Not told after all: `untold`."""
    path = _path().with_name(TOLD)
    if not path.parent.is_dir():
        return []
    with statefile.locked(path.with_name(TOLD + ".lock"), wait=2.0, stale_after=30):
        told = _told(path)
        running = _version()
        new = [r for r in summary(limit=500)["refusals"] if r["text"] not in told]
        old = [r for r in summary(limit=500, version=running)["refusals"] if r["text"] in told]
        out = [
            {**r, "before": told.get(r["text"])}
            for r in sorted(new + old, key=lambda r: (-r["times"], r["text"]))
            if not r["text"].startswith("(orch ")  # an add-on's own refusal: there are no words to report
            and r["times"] >= max(DUE_TIMES, 2 * told.get(r["text"], 0))
            and r["repeated"] >= DUE_TICKETS
        ][:limit]
        out = [{**r, "typed": _typed_of(r["text"], running if r["before"] else None)} for r in out]
        if out:
            _save_told(path, {**told, **{r["text"]: r["times"] for r in out}})
    return out


def _typed_of(text: str, version: str | None = None) -> list[str]:
    """The most common command shapes that met this refusal, each with its number and when it was last
    refused: the logs in a report may start later (#6821)."""
    seen, last = Counter(), {}
    for r in _rows(DAYS, version):
        if r.get("text") == text and isinstance(r.get("typed"), str):
            seen[r["typed"]] += 1
            last[r["typed"]] = max(r["at"], last.get(r["typed"], ""))
    return [f"{n}x {line} (last {last[line]})" for line, n in seen.most_common(TYPED_SHOWN)]


def typed_said(rows: list[dict]) -> str | None:
    """The refused commands of the refusals in a report, or None for rows written without them."""
    out = [
        f"Refused commands for: {r['text'][:100]}\n" + "\n".join(r["typed"]) for r in rows if r.get("typed")
    ]
    return "\n\n".join(out) or None


def untold(rows: list[dict]) -> None:
    path = _path().with_name(TOLD)
    with statefile.locked(path.with_name(TOLD + ".lock"), wait=2.0, stale_after=30):
        told = _told(path) | {r["text"]: r["before"] for r in rows}  # as it was before `due`
        _save_told(path, {k: v for k, v in told.items() if v})


def _told(path: Path) -> dict[str, int]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, int] = {}
    for k, v in data.items() if isinstance(data, dict) else ():
        if isinstance(v, int):  # noted under an older wording: it still counts as told
            out[same(k)] = max(v, out.get(same(k), 0))
    return out


def _save_told(path: Path, told: dict[str, int]) -> None:
    tmp = path.with_name(f".{TOLD}.{os.getpid()}")
    tmp.write_text(json.dumps(told, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def summary(days: int = DAYS, limit: int = 10, version: str | None = None) -> dict:
    """How often each refusal happened in every workspace of this computer, the most common first."""
    groups, total, spaces = {}, 0, set()
    for r in _rows(days, version):
        at, cmd, text = r["at"], str(r["cmd"]), r.get("text")
        key = str(text) if text else f"(orch {cmd} says why itself)"
        new = {"times": 0, "by_helpers": 0, "ws": set(), "tickets": Counter(), "cmds": Counter(), "last": at}
        g = groups.setdefault(key, new)
        total += 1
        g["times"] += 1
        g["cmds"][cmd] += 1
        g["last"] = max(g["last"], at)
        if r.get("ws"):
            g["ws"].add(r["ws"])
            spaces.add(r["ws"])
        if r.get("ticket"):
            g["tickets"][r["ticket"]] += 1
            g["by_helpers"] += 1
    top = sorted(groups.items(), key=lambda kv: (-kv[1]["times"], kv[0]))
    return {
        "days": days,
        "total": total,
        "workspaces": len(spaces),
        "different": len(groups),
        "refusals": [
            {
                "text": k,
                "times": g["times"],
                "workspaces": len(g["ws"]),
                "tickets": len(g["tickets"]),
                "repeated": sum(n > 1 for n in g["tickets"].values()),  # tickets that met it twice or more
                "by_helpers": g["by_helpers"],
                "commands": [c for c, _ in g["cmds"].most_common(3)],
                "last": g["last"],
            }
            for k, g in top[:limit]
        ],
    }


def text(res: dict) -> str:
    if not res["total"]:
        return f"No refused commands in the last {res['days']} days."
    out = [
        f"{res['total']} refused commands in the last {res['days']} days, "
        f"{res['workspaces']} workspace(s) on this computer"
    ]
    for r in res["refusals"]:
        out.append(f"{r['times']:>5}  {r['text']}")
        out.append(f"       orch {', orch '.join(r['commands'])}; {r['workspaces']} workspace(s)")
    return "\n".join(out)
