"""Read .orch/ files of a workspace into one JSON-able state. Read only; never writes."""

from __future__ import annotations

import contextlib
import contextvars
import functools
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor as _Executor
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

from . import look, mobile, people, phone_delivery, ticketpins

_run = subprocess.run  # tests patch this name, never the global subprocess.run (other threads use that)


class ThreadPoolExecutor(_Executor):
    """A pool whose jobs run in a copy of the caller's context, so a read inside load_state shares its one look
    at the ticket files (ticketindex.reuse, ORCH-1621)."""

    def submit(self, fn, /, *args, **kwargs):
        return super().submit(contextvars.copy_context().run, fn, *args, **kwargs)


def _reuse_index():
    """ticketindex.reuse() of the core, or nothing for an older core without it."""
    try:
        from orch import ticketindex

        return ticketindex.reuse()
    except (ImportError, AttributeError):
        return contextlib.nullcontext()


def _me(root: Path | None = None) -> str:
    from .actions import actor  # actions imports this module

    return actor(root)


STATUS_ORDER = ["open", "ready", "active", "waiting", "review", "done", "dropped"]
_NAME = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
ICONS = (
    "clock",
    "calendar",
    "inbox",
    "list",
    "chart",
    "bell",
    "book",
    "globe",
    "link",
    "check",
    "star",
    "box",
    "chat",
    "folder",
    "user",
    "bolt",
    "target",
    "hammer",
    "cloud",
    "share",
    "users",
    "spark",
    "monitor",
)
FORMATS = ("text", "time", "cron-human", "chips", "yes-no", "open-page")


def find_workspace(start: Path) -> Path | None:
    """Walk up from start to the first folder that has .orch/."""
    p = start.resolve()
    for d in [p, *p.parents]:
        if (d / ".orch").is_dir():
            return d
    return None


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))  # a file saved by Notepad starts with a BOM
    except (OSError, ValueError):
        return None


def _json_files(folder: Path):
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.glob("*.json") if p.is_file() and not p.is_symlink())


# Slow-changing read-only answers (the add-on list is asked 2-3 times per page poll): kept 10 s, and dropped
# whenever the page makes a change (actions.run_op calls forget_static), so a reply never shows old settings.
STATIC_TTL = 10.0
_STATIC_CMDS = (("addon", "list"), ("agents",))
_STATIC: dict[tuple, tuple[float, object]] = {}


def forget_static() -> None:
    _STATIC.clear()


def _addon_files_mark(root: Path) -> tuple:
    """The add-on files' state: `orch addon add|remove|uninstall` in the terminal misses the kept answer at once,
    else a rebuild right after it stored the old add-on list under the new revision until the 120 s safety rebuild."""
    mark = []
    with contextlib.suppress(Exception):
        from orch import addons

        for path in (addons.activation_path(root), addons.registry_path()):
            try:
                st = os.stat(path)
                mark.append((st.st_mtime_ns, st.st_size))
            except OSError:
                mark.append(None)
    mark.append(_own_files_mark(root))
    return tuple(mark)


def _own_files_mark(root: Path) -> tuple:
    """The add-ons made in this workspace (ORCH-4321): a helper makes or changes one while the page is open, and
    the Made here row, its banner and a changed card show at the next poll, not after the 120 s rebuild."""
    top = root / ".orch" / "own-addons"
    out = []
    with contextlib.suppress(OSError):
        for d in sorted(top.iterdir())[:50]:
            if not d.is_dir() or d.is_symlink():
                continue
            seen = 0
            # stops after 200 files, never follows links
            for parent, dirs, files in os.walk(d, followlinks=False):
                dirs[:] = sorted(x for x in dirs if not os.path.islink(os.path.join(parent, x)))
                for name in sorted(files):
                    seen += 1
                    with contextlib.suppress(OSError):
                        st = os.lstat(os.path.join(parent, name))
                        out.append(
                            (os.path.relpath(os.path.join(parent, name), top), st.st_mtime_ns, st.st_size)
                        )
                if seen >= 200:
                    break
    return tuple(out)


def _argv0(orch_bin):
    try:
        from orch.pagesession import argv0
    except ImportError:
        return [orch_bin]
    return argv0(orch_bin)


def _child_env(env, orch_bin):
    try:
        from orch.pagesession import child_env
    except ImportError:
        return {**env, "ORCH_BIN": orch_bin}
    return child_env(env, orch_bin)


SELF = "orch:self"  # orch.pagesession.SELF: the real server, which runs in the core's own interpreter
_MISS = object()
READS = {"process": 0, "here": 0, "worker": 0}  # how each read was answered (the tests count the processes)


def _read_here(orch_bin: str, args: list[str], root: Path):
    """The real server only: the hot reads (ticket list, run status, review list) are answered by the core in
    this process (orch.reads), the same JSON as the command, without a new Python process each (ORCH-102: a
    dozen processes per build made one build take seconds while helpers ran). _MISS = start the command."""
    if orch_bin != SELF:
        return _MISS
    try:
        from orch import reads
        from orch.errors import Refused
    except ImportError:  # an older core without orch.reads
        return _MISS
    try:
        return reads.answer(root, args)
    except reads.NotHere:
        return _MISS
    except Refused:  # the command would refuse (exit 2): the same None as a failed command
        return None
    except Exception:  # noqa: BLE001 - anything unexpected: the command gets its chance
        return _MISS


def run_orch(orch_bin: str | None, args: list[str], root: Path, timeout: float = 5.0):
    """Run `$ORCH_BIN <args>` in the workspace and return its parsed stdout JSON, or None on any failure."""
    if not orch_bin:
        return None
    if any(tuple(args[: len(c)]) == c for c in _STATIC_CMDS):
        # the cache comes first even for a read answered here: the add-on list costs a look at every add-on
        key, mark = (orch_bin, str(root), tuple(args)), _addon_files_mark(root)
        hit = _STATIC.get(key)
        if hit and time.monotonic() - hit[0] < STATIC_TTL and hit[2] == mark:
            return hit[1]
        out = _read(orch_bin, args, root, timeout)
        if out is not None:
            _STATIC[key] = (time.monotonic(), out, mark)
        return out
    return _read(orch_bin, args, root, timeout)


def _read(orch_bin: str, args: list[str], root: Path, timeout: float):
    here = _read_here(orch_bin, args, root)
    if here is not _MISS:
        READS["here"] += 1
        return here
    return _run_orch(orch_bin, args, root, timeout)


# Reads the core allows a person only (workspace Chat). The page reads them for the person who is signed in, so they
# run without an agent tool's variables: a dashboard started from a helper's shell (a test install, a click-through)
# would otherwise read them as that helper, be refused and answer 404 (ORCH-383). Clicks do the same (actions).
_PERSON_READS = (("chat", "sync"), ("chat", "contacts"), ("chat", "thread"))


def _person_environ(environ) -> dict | None:
    """environ without the agent tools' variables (orch.adapters.human_environ); None when that list can not be read
    (fail closed: the read is not made rather than made as the agent)."""
    try:
        from orch.adapters import human_environ

        return human_environ(environ)
    except Exception:  # noqa: BLE001 - an old orch or a bad adapter file
        return None


def _by_worker(orch_bin: str, args: list[str], root: Path, timeout: float, env: dict):
    """The real server only: a read orch.reads does not answer goes to this process's read worker (ORCH-634)
    instead of a new `python -I -P -m orch` per read. _MISS = start the command (an older core, or no worker
    could answer)."""
    if orch_bin != SELF or _run is not subprocess.run:  # a test that replaced the process starter: no worker
        return _MISS
    try:
        from orch import readworker
    except ImportError:
        return _MISS
    began = time.monotonic()
    try:
        got = readworker.run(root, args, timeout=timeout, environ=env)
    except Exception:  # noqa: BLE001 - the command gets its chance
        return _MISS
    if got is None:  # over its whole time: a second try as a command only doubled the wait (ORCH-6428)
        return None if time.monotonic() - began >= timeout else _MISS
    READS["worker"] += 1
    code, out = got
    try:
        return json.loads(out) if code == 0 else None
    except ValueError:
        return None


def _run_orch(orch_bin: str, args: list[str], root: Path, timeout: float):
    env = {**os.environ, "ORCH_ROOT": str(root)}
    if tuple(args[:2]) in _PERSON_READS:
        env = _person_environ(env)
        if env is None:
            return None
        args = [*args, "--by", _me(root)]
    got = _by_worker(orch_bin, args, root, timeout, env)
    if got is not _MISS:
        return got
    READS["process"] += 1
    try:
        r = _run(
            [*_argv0(orch_bin), *args],
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",  # the core writes UTF-8; Windows would read it in its code page
            errors="replace",
            timeout=timeout,
            env=_child_env(env, orch_bin),
        )
        return json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _valid_ticket(t, stem: str | None = None) -> bool:
    return (
        isinstance(t, dict)
        and t.get("schema") == "orch.ticket/1"
        and isinstance(t.get("id"), str)
        and (stem is None or t["id"] == stem)
        and isinstance(t.get("title"), str)
        and t.get("status") in STATUS_ORDER
    )


@functools.lru_cache(maxsize=8)
def _resolved(root: str) -> Path:
    """The workspace folder with links resolved, worked out once per process (it was once per proof file)."""
    return Path(root).resolve()


def _file_here(root: Path, tid: str, ref: str) -> int | None:
    """Size of this proof file if it is on this computer, else None. Looked up under the workspace or the ticket's evidence folder, never outside."""
    base = _resolved(str(root))
    for cand in (root / ref, root / ".orch" / "tickets" / tid / "evidence" / Path(ref).name):
        try:
            p = cand.resolve()
            p.relative_to(base)
        except (OSError, ValueError, RuntimeError):
            continue
        if p.is_file():
            try:
                return p.stat().st_size
            except OSError:
                return 0
    return None


def _proof_changed(root: Path, tid: str, ev: dict) -> bool:
    """The core's answer to "does the file on disk differ from this copied proof" (ORCH-1874); no core, no hint."""
    try:
        from orch.tickets import proof_changed
    except ImportError:
        return False
    try:
        return bool(proof_changed(root, tid, ev))
    except Exception:  # noqa: BLE001 - a hint, never a reason for the page to fail
        return False


def _mark_missing_proofs(root: Path, t: dict, tail: int | None = None) -> None:
    """`missing` / `size` / `changed` on each file proof. tail=n: only the last n proofs per task (a live row
    shows no more, slim_row)."""
    for c in t.get("checklist", []):
        evs = c.get("evidence", []) if isinstance(c, dict) and isinstance(c.get("evidence"), list) else []
        for ev in evs[-tail:] if tail else evs:
            if (
                isinstance(ev, dict)
                and ev.get("type") == "file"
                and isinstance(ev.get("ref"), str)
                and "\x00" not in ev["ref"]
            ):
                size = _file_here(root, str(t["id"]), ev["ref"])
                ev["missing"] = size is None
                ev.pop("changed", None)  # only ever from the files on disk, never from the ticket file
                if size is not None:
                    ev["size"] = size
                    if ev.get("source") and _proof_changed(root, str(t["id"]), ev):
                        ev["changed"] = True


SYNC_BY = "agent:sync"  # orch.history.SYNC_BY (the dashboard needs it when the core cannot be imported)
SYNCED_UNVERIFIED = "(synced, not verified here) "


def _demote_all(t: dict) -> dict:
    """Without the core nothing can be proven: every person field is the sync role (fail closed)."""

    def agent(by) -> bool:  # orch.history.is_agent_history_author, the same rule
        if not isinstance(by, str) or not by.isascii() or by != unicodedata.normalize("NFKC", by):
            return False
        label = by.casefold()
        return bool(re.fullmatch(r"agent:[a-z0-9._-]{1,40}", label)) and not label[6:].startswith(
            mobile.NOT_PLAIN_AGENTS
        )

    out = dict(t)
    if isinstance(t.get("history"), list):
        out["history"] = [
            {**h, "by": SYNC_BY, "text": SYNCED_UNVERIFIED + str(h.get("text", ""))}
            if isinstance(h, dict) and not agent(h.get("by"))
            else h
            for h in t["history"]
        ]
    if isinstance(t.get("checklist"), list):
        out["checklist"] = [
            {
                **c,
                **{f: SYNC_BY for f in ("by", "wont_by") if f in c and not agent(c.get(f))},
                **(
                    {
                        "evidence": [
                            {**e, "by": SYNC_BY} if isinstance(e, dict) else e  # any author: none is proven
                            for e in c["evidence"]
                        ]
                    }
                    if isinstance(c.get("evidence"), list)
                    else {}
                ),
            }
            if isinstance(c, dict)
            else c
            for c in t["checklist"]
        ]
    for field, key in (("verdicts", "person"), ("questions", "answered_by"), ("refs", "by")):
        if isinstance(t.get(field), list):
            out[field] = [
                {**x, key: SYNC_BY}
                if isinstance(x, dict) and x.get(key) is not None and not agent(x[key])
                else x
                for x in t[field]
            ]
    if "description_by" in t and not agent(t.get("description_by")):
        out["description_by"] = SYNC_BY
    if isinstance(t.get("plan"), dict) and "by" in t["plan"] and not agent(t["plan"].get("by")):
        out["plan"] = {**t["plan"], "by": SYNC_BY}
    return out


def shown(root: Path, t):
    """The ticket as this machine can prove its person fields (orch.history.shown_ticket, the one rule).
    Without the core (ImportError): every person field demoted, never shown as the person (fail closed)."""
    try:
        from orch.history import shown_ticket
    except ImportError:
        return _demote_all(t) if isinstance(t, dict) else t
    return shown_ticket(root, t)


def _plain(text, cap: int = 120) -> str:
    """One untrusted fragment (a path name an agent chose) as one plain line, like the core's
    the core's card text: control and format characters and line breaks become spaces, runs of space collapse,
    double quotes become single ones (it cannot fake the quotes around it), at most `cap` characters."""
    import unicodedata

    t = "".join(
        " " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c
        for c in str(text if text is not None else "")
    )
    t = " ".join(t.split()).translate({ord(c): "'" for c in '"\u201c\u201d\u201e\u2033\u00ab\u00bb'})
    return t[:cap] + "\u2026" if len(t) > cap else t


_REVIEW_CACHE: dict = {}  # (root, ticket, project HEAD, copy tip) -> `copy review` result
_REVIEW_CACHE_MAX = 64
_REVIEW_LOCK = threading.Lock()  # builds, the watcher and requests share it (ORCH-3709)


def _review_key(root: Path, tid: str):
    """(root, ticket, HEAD sha, copy tip sha) from one `git rev-parse`, or None when either cannot be read."""
    try:
        r = _run(
            ["git", "-C", str(root), "rev-parse", "HEAD", f"refs/heads/orch/{tid}"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    shas = r.stdout.split()
    if r.returncode != 0 or len(shas) != 2 or not all(re.fullmatch(r"[0-9a-f]{40,64}", x) for x in shas):
        return None
    return (str(Path(root).resolve()), tid, shas[0], shas[1])


def _copy_review(orch_bin, root: Path, tid: str):
    """`orch copy review <tid> --json`, run again only when the project HEAD or the copy's tip moved (the
    subprocess ran on every state load). The result is only ever shown with the tip it was made for; the core
    still re-checks on approve. No cache when HEAD or the tip cannot be read."""
    args = ["copy", "review", tid, "--json"]
    key = _review_key(root, tid)
    if key is None:
        return run_orch(orch_bin, args, root)
    with _REVIEW_LOCK:
        kept = _REVIEW_CACHE.get(key)
    if kept is not None:
        return json.loads(json.dumps(kept))
    out = run_orch(orch_bin, args, root)
    if isinstance(out, dict) and out.get("tip") == key[3]:  # never keep a result for another tip than its key
        with _REVIEW_LOCK:
            while len(_REVIEW_CACHE) >= _REVIEW_CACHE_MAX:
                _REVIEW_CACHE.pop(next(iter(_REVIEW_CACHE)), None)
            _REVIEW_CACHE[key] = json.loads(json.dumps(out))
    return out


EMPTY_COPY = "The copy has no changes to add. Nothing to apply."


def _bring_back_view(back: dict, review) -> dict:
    """The waiting state for the ticket page: what the core's `copy review` says, checked and made plain
    HERE (server side), so the approval dialog shows exactly the tip, the count and the paths it binds."""
    code = back.get("reason_code")
    view = {
        "state": "waiting",
        "reason": _plain(back.get("reason") or "", 200),
        "reason_code": code if isinstance(code, str) and re.fullmatch(r"[a-z-]{1,20}", code) else "waiting",
    }
    if not isinstance(review, dict):
        return view
    tip, count, digest = review.get("tip"), review.get("control_paths", 0), review.get("paths_hash")
    paths = review.get("paths") if isinstance(review.get("paths"), list) else []
    if (
        isinstance(tip, str)
        and re.fullmatch(r"[0-9a-f]{40,64}", tip)
        and type(count) is int
        and count >= 0
        and isinstance(digest, str)
        and re.fullmatch(r"[0-9a-f]{8}", digest)
    ):
        shown = [_plain(p) for p in paths[:5]]
        for key in ("commits", "files"):  # how much the tip brings (shown next to the control paths)
            n = review.get(key)
            if type(n) is int and n >= 0:
                view[key] = n
        if view.get("commits") == 0 and view.get("files") == 0:
            # nothing to apply (ORCH-1809): no tip, so no Apply changes button that could only be refused
            view.update(empty=True, reason=EMPTY_COPY)
            return view
        view.update(
            tip=tip,
            control_paths=count,
            paths_hash=digest,
            paths=shown,
            paths_more=max(0, count - len(shown)),
            paths_summary=", ".join(shown)
            + (f" and {count - len(shown)} more" if count > len(shown) else ""),
        )
    return view


def _review_tip(root: Path, tid: str, branches: dict) -> str | None:
    """The tip recorded when the ticket entered Review (B13g): the ticket page shows it and its Done sends it
    back, so the core can tell whether new changes arrived after the person looked. None when there is none.
    `branches`: one per-load cache; the work branches are listed with ONE git call, and not at all while
    copies are off (nothing to look up then)."""
    try:
        from orch import worktrees

        if "set" not in branches:
            from orch import config

            # copies off: no branch is listed (a registered copy is still looked up by review_tip itself)
            branches["set"] = set() if config.copies_mode(root) == "off" else worktrees.work_branches(root)
        tip = worktrees.review_tip(root, tid, branches["set"])
    except Exception:  # noqa: BLE001 - no tip shown: the Done is judged as without one
        return None
    return tip if isinstance(tip, str) and re.fullmatch(r"[0-9a-f]{40,64}", tip) else None


def _add_question_digests(t: dict, root: Path | None = None) -> None:
    """Each question gets the digest of what the page shows of it: an answer sends it back and the person's
    proof binds it, so an answer to a question changed since is refused (core tickets.question_digest)."""
    try:
        from orch.tickets import question_digest
    except ImportError:  # standalone, without the core: no digest, so no answer can be sent (fail closed)
        return
    for q in t["questions"]:
        if isinstance(q, dict):
            q["digest"] = question_digest(q)
            card = q.get("card")
            if isinstance(card, dict) and card.get("kind") == "run" and q.get("answer") is None:
                # a run card's last failed try (ORCH-848), so Home and the ticket page keep its error; an older
                # core has none: the card shows without it
                with contextlib.suppress(Exception):
                    from orch.review import run_last

                    try:
                        q.update(run_last(t, q, card, root))
                    except TypeError:  # an older core: no sign-in in the terminal
                        q.update(run_last(t, q, card))
    # after the digests: a label is the page's, never part of what an answer is bound to
    if root is not None:
        with contextlib.suppress(Exception):  # an older core has no such record: the card shows without it
            from orch import arrived

            for q in t["questions"]:
                if said := arrived.words(root, str(t.get("id")), q):  # ORCH-5833
                    q["arrived"] = said
    for qid, text in mobile.settled_labels(root, str(t.get("id"))).items():
        for q in t["questions"]:
            if isinstance(q, dict) and q.get("id") == qid and q.get("answer") is None:
                q["settled_label"] = text[:120]


# The live page's state (ORCH-522): open tickets and those finished in the last RECENT_DAYS (at most RECENT_MAX);
# older finished tickets load when a page asks (GET /api/ticket/<id>, the Tickets list's own pages). Rows in the
# live state are cut short (history tail, last evidence per task): the ticket page reads the whole ticket itself.
RECENT_DAYS = 7
RECENT_MAX = 200
HISTORY_TAIL = 3
PINNED_TAIL = 60  # a pinned ticket says what happened on it on Home and in Tickets > Pinned (ORCH-6227)
EVIDENCE_TAIL = 2
FINISHED = ("done", "dropped")
ANSWERED_MAX = 200  # decided questions in the live state (Review > Answered), newest first


def _index_rows(root: Path) -> list[dict] | None:
    """Every ticket's short row from the core's ticket index (ORCH-521), hidden ones left out; None without one.
    The index keeps what it read and opens only what changed (ORCH-5741); each caller gets its own rows."""
    try:
        from orch import ticketindex

        rows = ticketindex.rows(root)
    except Exception:  # noqa: BLE001 - no core or a broken index: the full read below still answers
        return None
    if not isinstance(rows, list):
        return None
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str)]


def _when(value) -> float:
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0


def live_ids(rows: list[dict], now: float | None = None) -> list[str]:
    """The ids the live state holds: every open ticket, plus finished ones changed in the last RECENT_DAYS (the
    RECENT_MAX newest of them) and every pinned one, however long ago it was closed (ORCH-6227)."""
    cutoff = (time.time() if now is None else now) - RECENT_DAYS * 86400
    open_ = [r["id"] for r in rows if r.get("status") not in FINISHED]
    done = [r for r in rows if r.get("status") in FINISHED and _when(r.get("updated_at")) >= cutoff]
    done.sort(key=lambda r: _when(r.get("updated_at")), reverse=True)
    keep = [r["id"] for r in done[:RECENT_MAX]]
    have = set(keep)
    pinned = [
        r["id"]
        for r in rows
        if r.get("status") in FINISHED and r.get("pinned") is True and r["id"] not in have
    ]
    return open_ + keep + pinned


def ticket_counts(rows: list[dict]) -> dict:
    """{"total": n, "by_status": {status: n}} over every ticket (finished ones too)."""
    by: dict[str, int] = {}
    for r in rows:
        st = r.get("status")
        if st in STATUS_ORDER:
            by[st] = by.get(st, 0) + 1
    return {"total": sum(by.values()), "by_status": by}


def _parts(rows: list[dict]) -> dict[str, dict]:
    """Per parent id: its children's ids and how many of them are done, from every ticket's row."""
    out: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: str(r.get("updated_at", "")), reverse=True):
        parent = r.get("parent")
        if isinstance(parent, str) and parent:
            p = out.setdefault(parent, {"children": [], "parts_done": 0, "parts_total": 0})
            p["children"].append(r["id"])
            p["parts_total"] += 1
            p["parts_done"] += int(r.get("status") == "done")
    return out


def _raw_list(root: Path, orch_bin: str | None) -> list[tuple]:
    """(ticket, file stem) of every ticket: `orch ticket list --all --json`, else the files themselves."""
    raw = run_orch(orch_bin, ["ticket", "list", "--all", "--json"], root)
    if isinstance(raw, dict):
        raw = raw.get("tickets")
    if isinstance(raw, list):
        return [(t, None) for t in raw]
    items = [(_load(f), f.stem) for f in _json_files(root / ".orch" / "tickets")]
    for t, _stem in items:  # without the core nothing can verify a verdict: a raw Done is Review (V1)
        if isinstance(t, dict) and t.get("status") == "done":
            t["status"], t["verdict_needed"] = "review", True
    return items


def _read_many(root: Path, ids: list[str]) -> list[dict]:
    """These tickets as `orch ticket show <id> --json` prints each, read in this process in one pass: the history
    proof worked out once for all of them (ORCH-522; the core keeps the active add-ons between tickets). A ticket
    that cannot be read is left out."""
    try:
        from orch import history
        from orch import tickets as core
        from orch.cli import visible
        from orch.errors import Refused
    except ImportError:
        return [t for t in (_show_here(root, tid) for tid in ids) if t is not None]
    out = []
    for tid in ids:
        try:
            t = visible(root, core.load(root, tid))
        except (Refused, OSError, ValueError, KeyError, TypeError):
            continue
        # one at a time (ORCH-5790): all of them at once were held as read, as text and as copies, three times 4,000
        # tickets, and the process kept that memory
        out.append(json.loads(json.dumps(history.shown_json(root, t), ensure_ascii=False)))
    return out


def _show_here(root: Path, tid: str):
    """One ticket as `orch ticket show <id> --json` prints it, read in this process (the real server only)."""
    try:
        from orch import reads
        from orch.errors import Refused
    except ImportError:
        return None
    try:
        return reads.answer(root, ["ticket", "show", tid, "--json"])
    except (reads.NotHere, Refused):
        return None
    except Exception:  # noqa: BLE001 - a ticket the core cannot read is left out, never an error
        return None


def load_tickets(root: Path, orch_bin: str | None = None) -> tuple[list[dict], int]:
    """Every valid-looking ticket (schema orch.ticket/1, id, title, status), finished ones too. Returns
    (tickets, skipped). Read through `$ORCH_BIN ticket list --all --json` (without --all, done and dropped tickets
    would vanish); without the orch command (standalone use) from .orch/tickets. Snapshots use this; the live page
    uses load_live_tickets."""
    tickets, skipped, rows = _shape_items(root, orch_bin, _raw_list(root, orch_bin))
    _add_parts(tickets, _parts(rows))
    return with_dead_ends(tickets), skipped


def load_live_tickets(root: Path, orch_bin: str | None = None) -> tuple[list[dict], int, dict]:
    """The live page's tickets (live_ids) and the counts of all tickets: (tickets, skipped, counts). On the real
    server the ticket index names them and only their files are read; elsewhere the full list is cut the same way."""
    rows = _index_rows(root) if orch_bin == SELF else None
    if rows is not None:
        ids = live_ids(rows)
        tickets, skipped, _ = _shape_items(root, orch_bin, [(t, None) for t in _read_many(root, ids)], True)
        counts = ticket_counts(rows)
    else:  # no index (an older core, a test's orch): the full list, cut before it is shaped
        items = _raw_list(root, orch_bin)
        rows = _rows_of(items)
        keep = set(live_ids(rows))
        keep_items = [(t, s) for t, s in items if not _valid_ticket(t, s) or t["id"] in keep]
        tickets, skipped, _ = _shape_items(root, orch_bin, keep_items, True)
        counts = ticket_counts(rows)
    _add_parts(tickets, _parts(rows))
    return with_dead_ends(tickets), skipped, counts  # every open ticket is among the live ones


def _rows_of(items: list[tuple]) -> list[dict]:
    """The short rows (id, key, status, parent, updated_at) of read tickets, the General conversation left out."""
    return [
        {k: t.get(k) for k in ("id", "key", "status", "parent", "updated_at", "pinned")}
        for t, stem in items
        if _valid_ticket(t, stem) and t.get("general") is not True
    ]


def _shape_items(
    root: Path, orch_bin: str | None, items: list[tuple], live: bool = False
) -> tuple[list[dict], int, list[dict]]:
    """Shape the read tickets as the page reads them: (tickets newest first, skipped, rows of all of them)."""
    branch_cache: dict = {}  # the work branches, listed once per load (see _review_tip)
    tickets, skipped = [], 0
    for t, stem in items:
        if isinstance(t, dict) and t.get("general") is True:  # the hidden General conversation is no ticket
            continue
        if not _valid_ticket(t, stem):
            skipped += 1
            continue
        tail = EVIDENCE_TAIL if live else None  # a live row shows the last proofs only (slim_row)
        try:  # one odd ticket file is skipped, never the whole list (ORCH-3701)
            tickets.append(_shape_ticket(root, orch_bin, t, branch_cache, stem is not None, tail))
        except (AttributeError, TypeError, KeyError, ValueError) as e:
            skipped += 1
            print(f"dashboard: ticket {t.get('id')!s:.20} skipped: {type(e).__name__}", file=sys.stderr)
    _mark_tickets(root, tickets)
    tickets.sort(key=lambda t: str(t.get("updated_at", "")), reverse=True)
    rows = [
        {"id": t["id"], "status": t["status"], "parent": t.get("parent"), "updated_at": t.get("updated_at")}
        for t in tickets
    ]
    return tickets, skipped, rows


def _add_parts(tickets: list[dict], parts: dict[str, dict]) -> None:
    for t in tickets:
        p = parts.get(t["id"]) or {}
        t.update(
            children=list(p.get("children") or []),
            parts_done=p.get("parts_done", 0),
            parts_total=p.get("parts_total", 0),
        )


def _done_entry(history: list) -> int | None:
    for i in range(len(history) - 1, -1, -1):
        e = history[i]
        if isinstance(e, dict) and (
            e.get("kind") == "done"
            or re.search(r"(?:->|to) done\b|^Done\b", str(e.get("text") or ""), re.IGNORECASE)
        ):
            return i
    return None


# only the ticket page reads these (it reads the whole ticket); a list row does without them
PAGE_ONLY = ("refs", "art")
# asked_at and answered_at place the question and its answer in a session's chat (ORCH-1658: without them the live
# layer said "No messages yet" for a session whose question was answered)
ANSWER_KEEP = {
    "id",
    "text",
    "answer",
    "answered_by",
    "via",
    "device",
    "at",
    "asked_at",
    "answered_at",
    "kind",
    "check",
}


def _answered_row(q: dict) -> dict:
    """An answered question in the live state: ANSWER_KEEP, and for a run card only how it ran (ORCH-3274: the chat's
    one line says "You ran it once · exit 0"), never its command, output or card."""
    row = {k: v for k, v in q.items() if k in ANSWER_KEEP}
    card = q.get("card") if isinstance(q.get("card"), dict) else None
    if card and card.get("kind") == "run":
        row["card"] = {"kind": "run"}
        ran = (q.get("decision") or {}).get("ran") if isinstance(q.get("decision"), dict) else None
        if isinstance(ran, dict):
            exit_ = ran.get("exit")
            row["decision"] = {
                "ran": {"exit": exit_ if type(exit_) is int else None, "once": ran.get("once") is True,
                        **({"said": True} if ran.get("said") is True else {})}
            }  # fmt: skip
    return row


def slim_row(t: dict) -> dict:
    """A ticket as a live-state row: the last HISTORY_TAIL history lines (and the line that marked it done, and
    the lines shown in Chat), the last EVIDENCE_TAIL proofs per task, answered questions without their card,
    no links (PAGE_ONLY). Marked "slim": true with what was left out
    ("history_more"), so the ticket page reads the whole ticket (GET /api/ticket/<id>). Unchanged when nothing
    was cut."""
    history = t.get("history") if isinstance(t.get("history"), list) else []
    tail = PINNED_TAIL if t.get("pinned") is True else HISTORY_TAIL
    keep = set(range(max(0, len(history) - tail), len(history)))
    done = _done_entry(history)
    if done is not None:
        keep.add(done)
    keep |= {i for i, e in enumerate(history) if isinstance(e, dict) and e.get("in_chat") is True}
    checklist = t.get("checklist") if isinstance(t.get("checklist"), list) else []
    cut_evidence = any(
        isinstance(c, dict) and isinstance(c.get("evidence"), list) and len(c["evidence"]) > EVIDENCE_TAIL
        for c in checklist
    )
    questions = t.get("questions") if isinstance(t.get("questions"), list) else []
    answered = [q for q in questions if isinstance(q, dict) and q.get("answer") is not None]
    cut_answers = any(set(q) - ANSWER_KEEP for q in answered)
    page_only = [k for k in PAGE_ONLY if t.get(k)]
    if len(keep) == len(history) and not (cut_evidence or cut_answers or page_only):
        return t
    out = dict(t)
    for k in page_only:
        out.pop(k)
    if (
        cut_answers
    ):  # an answered question: what was answered, by whom (the card and its digest are the page's)
        out["questions"] = [
            _answered_row(q) if isinstance(q, dict) and q.get("answer") is not None else q for q in questions
        ]
    out["history"] = [e for i, e in enumerate(history) if i in keep]
    out["history_more"] = len(history) - len(out["history"])
    if cut_evidence:
        out["checklist"] = [
            {
                **c,
                "evidence": c["evidence"][-EVIDENCE_TAIL:],
                "evidence_more": len(c["evidence"]) - EVIDENCE_TAIL,
            }
            if isinstance(c, dict)
            and isinstance(c.get("evidence"), list)
            and len(c["evidence"]) > EVIDENCE_TAIL
            else c
            for c in checklist
        ]
    out["slim"] = True
    return out


def ticket_rows_view(tickets: list[dict]) -> list[dict]:
    """Shaped tickets as the rows a list shows (the live state's rows; the Tickets list's pages use the same)."""
    return [slim_row(t) for t in tickets]


def _shape_ticket(
    root: Path,
    orch_bin: str | None,
    t: dict,
    branch_cache: dict,
    from_file: bool = True,
    evidence_tail: int | None = None,
) -> dict:
    """One ticket as the page reads it (a full build does this for every ticket, a click for its own).
    from_file=False: the core's answer, already shown as provable here (ORCH-522: doing it again for every
    ticket took 7 s at 10,000); a ticket read from its file is shown here."""
    if from_file:
        t = shown(root, t)
    for k in ("checklist", "refs", "questions", "history"):
        if not isinstance(t.get(k), list):
            t[k] = []
    mark_made_here(root, t)  # before any other mark: the stored line is proved
    _add_question_digests(t, root)
    t.pop("review_tip", None)  # only ever from the core's signed record (the ticket file is not)
    if t["status"] == "review":
        tip = _review_tip(root, t["id"], branch_cache)
        if tip:
            t["review_tip"] = tip
    # a hand-edited file may hold anything in `work` (ORCH-3701)
    work = t.get("work") if isinstance(t.get("work"), dict) else {}
    back = work.get("bring_back") if isinstance(work.get("bring_back"), dict) else {}
    if back.get("state") == "waiting":
        t["bring_back"] = _bring_back_view(back, _copy_review(orch_bin, root, t["id"]))
    _mark_missing_proofs(root, t, evidence_tail)
    mobile.mark_chat_history(t)
    _mark_repeat(t)
    _mark_wait_workspace(root, t)
    _mark_wait_unreceived(root, t)
    _mark_unmerged(t)
    _mark_sandbox(root, t)
    return t


def _mark_sandbox(root: Path, t: dict) -> None:
    """ORCH-4383: `sandbox` on a ticket whose helper was stopped at a folder or an address, or that a person allowed
    one: {"stopped": [...], "allowed": [...]}, looked up by the core now, never from the ticket's file."""
    t.pop("sandbox", None)
    try:
        from orch import sandbox_allow

        view = sandbox_allow.view(root, t)
    except Exception:  # noqa: BLE001 - an older orch, or a file that cannot be read: the question itself still shows
        return
    if view:  # each row with the digest of the question it shows: the click is bound to what was seen
        digests = {q.get("id"): q.get("digest") for q in t.get("questions") or [] if isinstance(q, dict)}
        t["sandbox"] = {
            **view,
            "stopped": [{**x, "digest": digests.get(x["question"])} for x in view["stopped"]],
        }


def _mark_unmerged(t: dict) -> None:
    """ORCH-5893: `unmerged` on an unfinished ticket: how many of its pull requests are not merged yet and the one
    line that says so (the core's rule and words). A list row has no links (PAGE_ONLY), and Mark Done asks first."""
    t.pop("unmerged", None)  # never a stored one
    if t.get("status") in ("done", "dropped"):
        return
    try:
        from orch import tickets as core_tickets

        pulls = core_tickets.unmerged_pulls(t)
        if pulls:
            t["unmerged"] = {"count": len(pulls), "text": core_tickets.unmerged_text(pulls)}
    except (ImportError, AttributeError):  # without the core, or with an older one: Mark Done asks nothing
        return


def mark_made_here(root: Path, t: dict) -> list:
    """`made_here: true` on a helper's chat line this computer wrote itself (orch.history.mark_made_here): only such
    a line may offer Run here on a command (ORCH-4701). A mark the file brought is taken off here first, so without
    the core, or with one that does not know the mark, no line has it (fail closed)."""
    rows = t.get("history") if isinstance(t.get("history"), list) else []
    t["history"] = [
        {k: v for k, v in h.items() if k != "made_here"} if isinstance(h, dict) else h for h in rows
    ]
    try:
        from orch import history
    except ImportError:
        return t["history"]
    mark = getattr(history, "mark_made_here", None)
    return mark(root, t) if mark is not None else t["history"]


def _mark_wait_workspace(root: Path, t: dict) -> None:
    """ORCH-5470: `wait_workspace` on a ticket that waits on a ticket of another workspace: that workspace's name
    as this workspace knows it (no network), so the page and the lists can say "MKT-7 of Marketing". Left out when
    the name is not known: the page says "another workspace"."""
    t.pop("wait_workspace", None)
    w = t.get("waiting_on") if isinstance(t.get("waiting_on"), dict) else {}
    ws = w.get("workspace")
    if w.get("kind") != "ticket" or not isinstance(ws, str) or not ws:
        return
    name = mobile.workspace_name(root, ws)
    if name:
        t["wait_workspace"] = name


def _mark_wait_unreceived(root: Path, t: dict) -> None:
    """ORCH-6418: `wait_unreceived` on a ticket that waits on a workspace which has not received its message yet:
    when that was sent (the core reads its own files, no network). The page says so once a minute is over: this
    answer is kept until a file changes, so it cannot count the minute itself."""
    t.pop("wait_unreceived", None)  # never a stored one
    w = t.get("waiting_on")
    if t.get("status") != "waiting" or not isinstance(w, dict) or w.get("kind") != "external":
        return
    try:
        from orch import relay_view

        at = relay_view.not_received(root, t)
        if at:
            t["wait_unreceived"] = at
    except Exception:  # noqa: BLE001 - an older orch core or an unreadable file: only "Waits: <name>"
        return


def _mark_repeat(t: dict) -> None:
    """ORCH-2581: `repeat` on a ticket that repeats by itself ({cron, tz, next_run, paused}), so the Tickets page puts
    it under Ongoing. The add-on that runs the repeat keeps it in its own ext block with `recurring: true` (as the
    role page reads it, rolefiles.py); this names no add-on (R1.2) and only plain strings and a bool go to the page."""
    t.pop("repeat", None)
    ext = t.get("ext") if isinstance(t.get("ext"), dict) else {}
    block = next((b for b in ext.values() if isinstance(b, dict) and b.get("recurring") is True), None)
    if block is None:
        return
    view: dict = {"paused": block.get("paused") is True}
    for k in ("cron", "tz", "next_run"):
        if isinstance(block.get(k), str) and len(block[k]) <= 100:
            view[k] = block[k]
    t["repeat"] = view


def _mark_tickets(root: Path, tickets: list[dict]) -> None:
    phone_delivery.mark(root, tickets)
    add_proof_state(tickets, root)
    add_artifact_marks(tickets)
    add_quiet(tickets)
    add_stuck(tickets)
    add_stands(tickets)
    add_keys(root, tickets)
    ticketpins.mark(root, tickets)


def add_keys(root: Path, tickets: list[dict]) -> None:
    """`keys` on a ticket that has keys kept for it (ORCH-3022, the ticket's Keys row): their names only, from the
    key profiles (one small file, read once), and `key_uses`: name -> when it was last used or None (ORCH-3417).
    No field when none; a profiles file that cannot be read adds none."""
    try:
        from orch import keepkey, keystore

        profiles = keystore.read_profiles(root)
    except Exception:  # noqa: BLE001 - the Keys row is extra: the ticket shows without it
        return
    kept: dict[str, list[str]] = {}
    for name, p in profiles.items():
        for tid in p.get("tickets") or [] if isinstance(p, dict) else []:
            kept.setdefault(tid, []).append(name)
    for t in tickets:
        names = kept.get(t.get("id"))
        if names:
            t["keys"] = sorted(names)
            # ORCH-3417: when each was last handed to the ticket's helper (None = not used yet), from the record
            try:
                t["key_uses"] = keepkey.last_uses(root, t["id"], t["keys"])
            except Exception:  # noqa: BLE001 - the used line is extra: the row shows "Not used yet"
                t.pop("key_uses", None)
        else:
            t.pop("keys", None)
            t.pop("key_uses", None)


def add_proof_state(tickets: list[dict], root: Path | None = None) -> None:
    """`proof` on each ticket: the core's proof_state (per task, what is not covered, the one-line summary).
    With `root` it also tells when files changed since a recorded check (one cached git read, a few seconds)."""
    try:
        from orch import tickets as core
    except ImportError:
        return
    for t in tickets:
        try:  # a ticket the core cannot read gets no line, never an error
            t["proof"] = core.proof_state(t, root, cache=True)
        except (KeyError, TypeError, ValueError):
            t.pop("proof", None)


def add_quiet(tickets: list[dict]) -> None:
    """`quiet_since` on a Working ticket with no news for 6 h (G2): the core's one rule, asked here for the CLI
    listing and the file fallback alike. Not stored; no field on the ticket file."""
    try:
        from orch import tickets as core
    except ImportError:
        return
    for t in tickets:
        t.pop("quiet_since", None)
        try:
            since = core.quiet_since(t)
        except (TypeError, ValueError, AttributeError):
            since = None
        if since:
            t["quiet_since"] = since


def add_stuck(tickets: list[dict]) -> None:
    """`stuck` ("question" | "quiet" | "overdue") from the core's one rule (ORCH-189); a stuck helper is added by
    the page from the run. Not stored."""
    try:
        from orch import tickets as core
    except ImportError:
        return
    for t in tickets:
        t.pop("stuck", None)
        try:
            why = core.stuck_why(t)
        except (TypeError, ValueError, AttributeError):
            why = None
        if why:
            t["stuck"] = why


def add_stands(tickets: list[dict]) -> None:
    """`stands` (ORCH-4985): built, its pull request needs work, what it waits for (orch.standing, the rule the
    Queue tab and `orch ticket list` use), and `quiet_week`. Read here, while the row still has its links."""
    try:
        from orch import standing
    except ImportError:
        return
    for t in tickets:
        t.pop("stands", None)
        t.pop("quiet_week", None)
        try:
            if facts := standing.facts(t):
                t["stands"] = facts
            if standing.quiet_week(t):
                t["quiet_week"] = True
        except (KeyError, TypeError, ValueError, AttributeError):
            continue  # odd fields in a hand-edited file: the ticket stands by its status


def with_dead_ends(tickets: list[dict]) -> list[dict]:
    """The tickets, each Waiting one that can never start by itself with `held_by`: the ticket in Backlog it
    waits for ({"id", "key", "title"}). Only a changed ticket is a new dict: a click's answer shares the rest
    with the last state."""
    try:
        from orch import standing

        held = standing.cannot_start(tickets)
    except (ImportError, TypeError, AttributeError):
        return tickets
    out = []
    for t in tickets:
        by = held.get(t["id"])
        view = {k: by.get(k) for k in ("id", "key", "title")} if by else None
        if view != t.get("held_by"):
            t = {**t, "held_by": view} if view else {k: v for k, v in t.items() if k != "held_by"}
        out.append(t)
    return out


def _with_links(root: Path, tickets: list[dict]) -> list[dict]:
    """The tickets with the links of each ticket in Review that a live-state row left out (slim_row drops
    "refs"): a click's answer counts from the page's rows, and without its pull request a ticket the merge
    queue holds counted as a result to review (ORCH-3569: the badge said 13, `orch review list` 2, until the
    next full build). Only the few tickets in Review are read again."""
    from orch import tickets as core_tickets

    out = []
    for t in tickets:
        if isinstance(t, dict) and t.get("status") == "review" and "refs" not in t and t.get("id"):
            with contextlib.suppress(Exception):  # gone or broken: counted as it is
                t = {**t, "refs": core_tickets.load(root, t["id"]).get("refs") or []}
        out.append(t)
    return out


def load_counts(
    tickets: list[dict],
    runs: dict,
    root: Path | None = None,
    needs: list | None = None,
    logins: dict | None = None,
    services: list | None = None,
    line: dict | None = None,
    signins: list | None = None,
) -> dict | None:
    """ORCH-476: the core's one count of everything a page shows (needs you, working, stuck, step x of y,
    won't do), over the same tickets and runs the page draws. None with an older core: the page counts as before.
    ORCH-1741: with root, a ticket the merge queue holds and a Check card that gives way to the ticket's other
    card are left out, as the Review page's cards are. #2385: needs = the needs rows the page draws (`orch
    needs`); its rows of work that stopped count in the number, so Home adds nothing of its own.
    ORCH-4920: line = the page's start_line; a line that stands still is one more Blocked item."""
    try:
        from orch import counts as core
    except ImportError:
        return None
    hidden = None
    if root is not None and hasattr(core, "quiet"):
        try:
            hidden = core.quiet(root, _with_links(root, tickets))
        except Exception:  # noqa: BLE001 - counted as before
            hidden = None
    kw: dict = {"hidden": hidden} if hidden else {}
    if isinstance(needs, list) and hasattr(core, "stopped_rows"):
        kw["stopped"] = needs
    if hasattr(core, "blocked"):  # ORCH-3401: what Home draws as blocked rows (a snapshot has no logins)
        kw["logins"], kw["services"], kw["signins"] = logins, services, signins
    if (line or {}).get("stands"):
        kw["line"] = line["stands"]
    try:
        out = core.summary(tickets, runs, **kw)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if root is not None and isinstance(out, dict):
        out["places"] = load_places(root)  # ORCH-4161: Live's "n of max", from the limit's own count
    return out


def load_spaces(root: Path) -> list[dict]:
    """ORCH-4223: the spaces as the Tickets page needs them (id, name, icon): its Show menu hides the tickets of the
    open ones and each such ticket carries a small chip with the space's name. A finished space comes with
    `finished: true` (ORCH-4412: its open questions still wait in its own Review); the Tickets page and the menu leave
    it out, so its open tickets show as every other ticket. [] with an older core or no spaces."""
    try:
        from orch import spaces
    except ImportError:
        return []
    try:
        rows = spaces.list_all(root, include_finished=True)
    except Exception:  # noqa: BLE001 - an unreadable folder: no chips, nothing hidden
        return []
    return [
        {
            "id": s["id"],
            "name": s.get("name") or "",
            "icon": s.get("icon") or "",
            **({"finished": True} if s.get("finished_at") else {}),
        }
        for s in rows
    ]


def load_spaces_page(root: Path) -> dict | None:
    """ORCH-4224: the Spaces page: every space (finished ones too) with its counts and the ids of its tickets, so the
    page can say which need the person and which have a helper at work (from the live state). One read of the
    tickets for all spaces. None with an older core."""
    try:
        from orch import spaces
        from orch import tickets as core
    except ImportError:
        return None
    try:
        rows = spaces.list_all(root, include_finished=True)
        everyone = core.list_all(root)
    except Exception:  # noqa: BLE001 - an unreadable folder: the page says it could not read them
        return None
    by: dict[str, list[dict]] = {}
    for t in everyone:
        if isinstance(t, dict) and isinstance(t.get("space"), str):
            by.setdefault(t["space"], []).append(t)
    out = []
    for sp in rows:
        # the top tickets only, as the Space page counts its rows (a sub-ticket stands with its parent)
        mine = by.get(sp["id"], [])
        ids = {t["id"] for t in mine}
        members = [t for t in mine if t.get("parent") not in ids]
        closed = sum(1 for t in members if t.get("status") in core.CLOSED)
        todos = sp.get("todos") or []
        out.append(
            {
                **{
                    k: sp.get(k)
                    for k in ("id", "name", "icon", "goal", "ends", "created_at", "updated_at", "finished_at")
                },
                "tickets": [t["id"] for t in mine],
                "counts": {
                    "tickets": len(members),
                    "tickets_open": len(members) - closed,
                    "todos": len(todos),
                    "todos_open": sum(1 for d in todos if not d.get("done")),
                },
            }
        )
    return {"spaces": out}


def load_space(root: Path, sid: str) -> dict | None:
    """ORCH-4224: one Space page: the core's view of the space (rows by stage and order, counts) and every file of
    it: the to-dos' own files and each of its tickets' files, linked by where they belong (never copied). Ticket
    rows carry their note, parent and done time for the task panel and the Done group. None: no such space."""
    try:
        from orch import spaces
        from orch import tickets as core
        from orch.errors import Refused
    except ImportError:
        return None
    if not re.fullmatch(r"s_[a-z0-9]{6,16}", sid or ""):
        return None
    try:
        sp = spaces.load(root, sid)
        view = spaces.view(root, sp)
        members = spaces.tickets_of(root, sid)
    except (Refused, OSError):
        return None
    files = []
    fdir = spaces.files_dir(root, sid)
    for d in sp.get("todos") or []:
        for name in d.get("files") or []:
            p = fdir / name
            try:
                st = p.stat() if p.is_file() and not p.is_symlink() else None
            except OSError:
                st = None
            files.append(
                {
                    "name": name,
                    "size": st.st_size if st else 0,
                    "mtime": datetime.fromtimestamp(st.st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                    if st
                    else "",
                    "here": st is not None,
                    "todo": d["id"],
                }
            )
    tickets_out = []
    for t in members:
        try:
            arts = core.artifacts_list(root, t["id"])
        except OSError:
            arts = []
        for a in arts[:200]:
            files.append(
                {"name": a["name"], "size": a["size"], "mtime": a["mtime"], "here": True, "ticket": t["id"]}
            )
        tickets_out.append(
            {
                "id": t["id"],
                "key": t.get("key"),
                "title": t.get("title"),
                "status": t.get("status"),
                "parent": t.get("parent"),
                "note": t.get("note") or "",
                "done_at": t.get("done_at") or t.get("updated_at")
                if t.get("status") in core.CLOSED
                else None,
                "files": len(arts),
            }
        )
    places = None
    try:  # ORCH-4502: the space's own helper limit and the places taken (the Run now box's forecast)
        from orch import config, spaces_work

        places = {
            "max": config.space_max_helpers(root),
            "held": spaces_work.helpers(root, sid)["count"],
        }
    except Exception:  # noqa: BLE001 - an older core: the page counts as before
        places = None
    todo_notes = [(d["id"], str(d.get("note") or "")) for d in sp.get("todos") or [] if d.get("id")]
    return {
        **view,
        "tickets": tickets_out,
        "files": files,
        "places": places,
        "links": space_links(members, todo_notes, root),
        "lead": _space_lead(root, sp),
    }


# ORCH-4511: a Space's Links tab: every web address of its tickets, one row per address
_URL_RE = re.compile(r"https?://[^\s<>\"'`\]]+")
_DOC_HOSTS = (
    "docs.google.com",
    "drive.google.com",
    "sheets.google.com",
    "onedrive.live.com",
    "sharepoint.com",
    "notion.so",
    "dropbox.com",
    "box.com",
)
SPACE_LINKS_MAX = 500


def _link_kind(url: str, ref_kind: str = "") -> str:
    """pr, document, published or page: the icon and the words the page shows for a link."""
    try:
        parts = urlsplit(url)
        host, path = (parts.hostname or "").lower(), parts.path
    except ValueError:  # "http://[x" in a note: a page, never a broken Space
        return "page"
    if ref_kind in ("github-pr", "pr") or re.search(r"/(pull|merge_requests)/\d+", path):
        return "pr"
    if host.startswith("publish.") or "/published/" in path:
        return "published"
    if any(host == h or host.endswith("." + h) for h in _DOC_HOSTS) or re.search(
        r"\.(pdf|docx?|xlsx?|pptx?)$", path
    ):
        return "document"
    return "page"


def _link_by(who) -> str:
    """'helper', a person's name, or '' when nobody is named."""
    w = str(who or "")
    if w.startswith("agent:"):
        return "helper"
    return w.split(":", 1)[1] if w.startswith("human:") and ":" in w else ""


def space_links(
    members: list[dict], todo_notes: list[tuple[str, str]] = (), root: Path | None = None
) -> list[dict]:
    """Every link of the space's tickets, newest first: links on a ticket (refs), evidence links on a step (evidence of
    type url or pr) and web addresses written in a ticket's note or description or in a to-do's note. One row per
    address: the first place it was seen keeps where it came from, the other tickets go to `also`. With `root`, each
    ticket is read through shown(...) first, so a `by` this machine cannot prove is never shown as that person."""
    try:
        from orch import history
    except ImportError:  # no core: nothing can be proven, every person field demoted (fail closed)
        history = None
    if root is not None:
        members = [history.shown_ticket(root, t) if history else _demote_all(t) for t in members]

    def step_by(t, c, e) -> str:
        """'helper' for a helper's evidence; '' for a person's (history.evidence_author names no one)."""
        if history is None:
            return ""
        return "helper" if history.evidence_author(t, c, e) == "agent" else ""

    by_url: dict[str, dict] = {}

    def add(url, tid, came, at, by="", title="", status="", step="", ref_kind=""):
        url = str(url or "").strip().rstrip(".,;:*_")
        if url.endswith(")") and url.count("(") < url.count(")"):
            url = url[:-1]  # "(see https://x.ch/a)": the bracket is the sentence's
        if not re.match(r"https?://", url, re.IGNORECASE) or len(url) > 2000:
            return
        same = re.sub(r"^(https?://[^/?#]+)", lambda m: m.group(1).lower(), url).rstrip(
            "/"
        )  # one row per address
        row = by_url.get(same)
        if row is None:
            by_url[same] = {
                "url": url,
                "kind": _link_kind(url, ref_kind),
                "title": str(title or ""),
                "status": str(status or ""),
                "from": came,
                "step": step,
                "by": by,
                "at": at or "",
                "ticket": tid,
                "also": [],
            }
            return
        if tid != row["ticket"] and tid not in row["also"]:
            row["also"].append(tid)
        if title and not row["title"]:
            row["title"] = str(title)
        if status and not row["status"]:
            row["status"] = str(status)
        if at and str(at) > str(row["at"]):
            row["at"] = at

    for t in members:
        tid, born = t["id"], t.get("created_at") or ""
        for r in t.get("refs") or []:
            if isinstance(r, dict) and r.get("kind") != "ticket":
                add(
                    r.get("url"),
                    tid,
                    "ticket",
                    r.get("at") or born,
                    _link_by(r.get("by")),
                    r.get("title"),
                    r.get("status"),
                    ref_kind=str(r.get("kind") or ""),
                )
        for c in t.get("checklist") or []:
            for e in (c.get("evidence") or []) if isinstance(c, dict) else []:
                if isinstance(e, dict) and e.get("type") in ("url", "pr"):
                    add(
                        e.get("ref"),
                        tid,
                        "step",
                        e.get("at") or born,
                        step_by(t, c, e),
                        step=str(c.get("text") or ""),
                        ref_kind=str(e.get("type")),
                    )
        for text in (t.get("note"), t.get("description")):
            for u in _URL_RE.findall(str(text or "")):
                add(u, tid, "note", born)
    for item, note in todo_notes:
        for u in _URL_RE.findall(note):
            add(u, item, "todo", "")
    out = sorted(by_url.values(), key=lambda x: str(x["at"]), reverse=True)
    return out[:SPACE_LINKS_MAX]


SPACE_LEAD_LINES = (
    200  # the newest lines of the lead's chat the Chat tab gets (talk adds its real conversation)
)


def _space_lead(root: Path, sp: dict) -> dict | None:
    """ORCH-4227: the Chat tab's lead helper: its state (orch.spacelead.state), its report cards with the question
    read from each ticket now, and its hidden ticket in the shape the Live chat reads (chat lines and report lines
    only: the hidden ticket shows nowhere else). None with a core before the lead (ORCH-4225)."""
    try:
        from orch import history, runs, spacelead
        from orch import tickets as core
    except ImportError:
        return None
    try:
        st = spacelead.state(root, sp)
        cards = spacelead.reports(root, sp["id"])["cards"] if st.get("id") else []
    except Exception:  # noqa: BLE001 - an unreadable lead: the tab offers to start it
        return {
            "state": {"id": None, "running": False, "agent": None, "model": None, "waiting": 0},
            "cards": [],
            "ticket": None,
        }
    ticket = None
    if st.get("id"):
        try:
            t = core.load(root, st["id"])
            keep = ("at", "by", "via", "text", "chat_message", "summary", "report", "made_here")
            lines = [
                {k: x[k] for k in keep if k in x}
                for x in mark_made_here(root, {"id": t["id"], "history": history.lines(root, t)})
                if isinstance(x, dict)
                and (x.get("chat_message") is True or isinstance(x.get("report"), dict))
            ]
            ticket = {
                "id": t["id"],
                "key": "",
                "title": t.get("title") or "",
                "status": t.get("status"),
                "space": sp["id"],
                "lead": True,
                "checklist": [],
                "questions": [],
                "refs": [],
                "history": lines[-SPACE_LEAD_LINES:],
            }
            # the person's own messages to the lead, read or not: the chat shows them after a reload
            ticket["run"] = {
                "sent_input": [
                    {
                        "id": i.get("id"),
                        "text": str(i.get("text") or "")[:2000],
                        "at": i.get("at"),
                        "by": i.get("by"),
                    }
                    for i in runs.human_sent(root, t["id"])
                ][-20:]
            }
        except Exception:  # noqa: BLE001 - no chat lines yet
            ticket = None
    return {"state": st, "cards": cards, "ticket": ticket}


def load_places(root: Path) -> dict | None:
    """{held, max}: the helpers holding a place against Settings > Limits > Never more than, as the core checks the
    limit (runs_live.places). None with an older core or an unreadable run folder: the page counts as before."""
    try:
        from orch import runs_live

        p = runs_live.places(root)
    except Exception:  # noqa: BLE001 - an older core or unreadable run records
        return None
    return p if isinstance(p, dict) else None


def read_spend(root: Path, tickets: list[dict]) -> dict | None:
    """{ticket id: {cost, seconds}}: helper time and money at list price, read from the helpers' conversation files
    by the core (cached per file). Changes no ticket: a build may go on without it (parts.py)."""
    try:
        from orch import usage

        return usage.spend(root, tickets)
    except (ImportError, OSError, TypeError, ValueError):
        return None


def put_spend(tickets: list[dict], got: dict | None) -> None:
    """`spend` on the tickets a helper worked on. Left out of snapshots (ORCH-189)."""
    if got is None:
        return
    for t in tickets:
        t.pop("spend", None)
        if t.get("id") in got:
            t["spend"] = got[t["id"]]


def add_spend(root: Path, tickets: list[dict], background: bool = False) -> None:
    got = read_spend(root, tickets)
    put_spend(tickets, got)
    if got is not None:
        add_range(root, tickets, background)


def _range_now(root: Path) -> str:
    try:
        from orch import usage

        return usage.range_words(usage.estimate_range(root))
    except (ImportError, AttributeError, OSError, TypeError, ValueError):
        return ""


RANGE_TTL = 600.0  # the range moves only when tickets finish: the live page works it out again this often
_RANGES: dict[str, list] = {}  # workspace -> [worked out at (monotonic), words, a thread is working it out]
_RANGES_LOCK = threading.Lock()


def _range_later(root: Path) -> str:
    """The live page's range: the last one worked out (at most RANGE_TTL old), worked out again in a thread of
    its own. It reads every finished ticket (seconds at 10,000), so the state build never waits for it
    (ORCH-522); until the first one is ready the tickets show none."""
    key = str(root)
    with _RANGES_LOCK:
        at, words, busy = _RANGES.get(key) or [None, "", False]
        if not busy and (at is None or time.monotonic() - at > RANGE_TTL):
            _RANGES[key] = [at, words, True]

            def work():
                got = _range_now(root)
                with _RANGES_LOCK:
                    _RANGES[key] = [time.monotonic(), got, False]

            threading.Thread(target=work, name="orch-range", daemon=True).start()
    return words


def add_range(root: Path, tickets: list[dict], background: bool = False) -> None:
    """`range` ("about 20-40 min · $2.00-$4.00") on tickets nobody has worked on yet: the time and cost range
    before Start, from this workspace's own finished tickets (the core's usage.estimate_range; ORCH-297).
    background=True (the live page): the last range worked out, never waiting for a new one."""
    words = _range_later(root) if background else _range_now(root)
    for t in tickets:
        t.pop("range", None)
        if words and t.get("status") in ("open", "ready") and not t.get("sessions") and "spend" not in t:
            t["range"] = words


def add_artifact_marks(tickets: list[dict]) -> None:
    """`art` on each ticket: {address: {id, rev, kind}} for its links and its pr/commit/url proof, with the same id, rev
    and kind (html, pr, commit, link) the phone gets (the core's phone_view); nothing is uploaded."""
    try:
        from orch import phone_view
    except ImportError:
        return
    for t in tickets:
        art: dict[str, dict] = {}
        links = t.get("refs") if isinstance(t.get("refs"), list) else []
        pairs = [("link", ln.get("url")) for ln in links if isinstance(ln, dict)]
        for c in t.get("checklist") if isinstance(t.get("checklist"), list) else []:
            evs = c.get("evidence") if isinstance(c, dict) and isinstance(c.get("evidence"), list) else []
            pairs += [
                (ev["type"], ev.get("ref"))
                for ev in evs
                if isinstance(ev, dict) and ev.get("type") in ("url", "pr", "commit")
            ]
        for source, ref in pairs[:100]:
            if not isinstance(ref, str) or not ref.startswith(("http://", "https://")):
                continue
            try:  # one bad entry never hides the others
                kind, rev = phone_view._url_art(source, ref)
                art[ref] = {"id": phone_view.artifact_id(source, ref), "rev": rev, "kind": kind}
            except ValueError:
                continue
        t["art"] = art


def _hidden_files(root: Path) -> list[Path]:
    """The ticket files that can hold a conversation (Chat, Manager, sessions without a ticket): only those the
    ticket index marks hidden when there is one (ORCH-522: every file was read twice per build, 1.5 s at
    10,000), else every file."""
    folder = root / ".orch" / "tickets"
    try:
        from orch import ticketindex

        hidden, _unknown = ticketindex.hidden_or_unknown(root)  # copies no row (ORCH-5790)
    except Exception:  # noqa: BLE001 - no index (or a broken one): every file, as before
        return _json_files(folder)
    names = sorted(f"{tid}.json" for tid in hidden)
    return [p for p in (folder / n for n in names) if p.is_file() and not p.is_symlink()]


def load_general(root: Path) -> dict | None:
    """The General conversation of the phone (the hidden ticket with `general: true`): {id, history}, oldest first."""
    for f in _hidden_files(root):
        t = _load(f)
        if (
            isinstance(t, dict)
            and t.get("general") is True
            and isinstance(t.get("id"), str)
            and t["id"] == f.stem
        ):
            t = shown(root, t)
            raw = t.get("history") if isinstance(t.get("history"), list) else []
            hist = [h for h in raw if isinstance(h, dict) and isinstance(h.get("text"), str)]
            hist = [h for h in hist if mobile.is_chat_entry(h)]  # messages only
            return {"id": t["id"], "history": hist[-200:]}
    return None


# Sessions without a ticket (ORCH-364, core sessions.py): the hidden tickets that hold one, in the New menu's order.
SESSION_TITLES = {
    "empty": "Empty helper",
    "chat": "Chat helper",
    "terminal": "Plain terminal",
    "manager": "Manager",
}


def _session_kind(t: dict) -> str | None:
    if t.get("general") is True:
        return "chat"
    if t.get("manager") is True:
        return "manager"
    return t["session"] if t.get("session") in ("empty", "terminal") else None


def _session_number(t: dict) -> int:
    n = t.get("number")
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 1 else 1


def load_sessions(root: Path) -> list[dict]:
    """[{id, kind, number, title, closed, bound?}]: every session without a ticket this workspace made (read from
    the ticket files, no orch call), several empty helpers and plain terminals by number (ORCH-3976). Whether a
    helper's is on comes from its run; the plain terminal is open until closed. bound: {id, key, title} of the
    ticket an open one is bound to (core sessions.bound)."""
    found: dict[tuple[str, int], dict] = {}
    for f in _hidden_files(root):
        t = _load(f)
        if not (isinstance(t, dict) and isinstance(t.get("id"), str) and t["id"] == f.stem):
            continue
        kind = _session_kind(t)
        num = _session_number(t) if kind in ("empty", "terminal") else 1
        if kind and (kind, num) not in found:
            row = {
                "id": t["id"],
                "kind": kind,
                "number": num,
                "title": SESSION_TITLES[kind] + (f" {num}" if num > 1 else ""),
                "closed": _terminal_closed(root, t),
            }
            if t.get("one_command") and not row["closed"]:  # a card's or chat's own terminal (ORCH-7015)
                row.update(title="Command", command=True)
            if kind == "empty":
                row["model"] = _next_model(t)
            if kind == "terminal" and not t.get("closed_at") and _signin_shown(root, t["id"]):
                row.update(title="Sign-in", signin=True)  # a sign-in card's window in front (ORCH-865)
            if isinstance(t.get("bound_to"), str) and not row["closed"] and (b := _bound(root, t["id"])):
                row["bound"] = b
            if kind != "terminal" and (qs := _open_questions(root, t)):
                row["questions"] = qs
            found[(kind, num)] = row
    order = list(SESSION_TITLES)
    return [found[k] for k in sorted(found, key=lambda k: (order.index(k[0]), k[1]))]


def _open_questions(root: Path, t: dict) -> list[dict]:
    """The open questions of a session without a ticket (ORCH-4704): its ticket is hidden, so the live page reads
    them here, each with its digest, as a ticket's own questions."""
    raw = t.get("questions") if isinstance(t.get("questions"), list) else []
    if not any(isinstance(q, dict) and q.get("answer") is None for q in raw):
        return []
    t = {**shown(root, t)}
    t["questions"] = [q for q in t.get("questions") or [] if isinstance(q, dict) and q.get("answer") is None]
    _add_question_digests(t, root)
    return t["questions"]


def _bound(root: Path, tid: str) -> dict | None:
    """The ticket this session is bound to (core sessions.bound, ORCH-3976); None without the core."""
    try:
        from orch import sessions as core_sessions

        return core_sessions.bound(root, tid)
    except Exception:  # noqa: BLE001 - an older core: no binding
        return None


def _terminal_closed(root: Path, t: dict) -> bool:
    """The plain terminal of this ticket is closed (core sessions.closed: one of a single command is open only while
    it is there)."""
    if t.get("one_command") and not t.get("closed_at"):
        with contextlib.suppress(Exception):
            from orch import sessions as core_sessions

            return core_sessions.closed(root, t)
    return bool(t.get("closed_at"))


def _signin_shown(root: Path, tid: str) -> bool:
    """The plain terminal shows a sign-in card's window now (core sessions._signin_shown); False without the core."""
    try:
        from orch import sessions as core_sessions

        return core_sessions.shell_on(root, tid) and core_sessions._signin_shown(root, tid)
    except Exception:  # noqa: BLE001 - an older core or no tmux: the plain terminal as usual
        return False


def load_session_modes(root: Path, sessions: list[dict]) -> dict | None:
    """ORCH-818: {kind: {current, label, choices: [{mode, label, allowed}], full_warned, running, running_label,
    sessions}} for the Manager, Empty helper and Chat helper: the Start choice's permission row and the pane
    header's mode in words (core sessionmode.py). sessions: {id: {running, running_label}} of each one that is
    on, so every Empty helper's pane shows its own mode (ORCH-5536); running is that of the kind's first one,
    the one a start without a session reaches. None when this orch has no such modes or no tool (the row is
    left out)."""
    try:
        from orch import adapters, sessionmode
        from orch import runs as core_runs
    except ImportError:
        return None
    try:
        name = adapters.chosen(root)
    except Exception:  # noqa: BLE001 - no tool here: nothing to choose
        return None
    ids: dict[str, list[str]] = {}
    for s in sorted(sessions, key=lambda s: s.get("number", 1)):
        ids.setdefault(s["kind"], []).append(s["id"])
    out = {}
    for kind in sessionmode.KINDS:
        try:
            row = sessionmode.offer(root, kind, name)
            each = {}
            for tid in ids.get(kind, []):
                if not core_runs.snapshot(root, tid).held:
                    continue
                v = (core_runs.read(root, tid) or {}).get("permissions")
                if v in sessionmode.RANK:
                    each[tid] = {"running": v, "running_label": sessionmode.label(name, v, root)}
            first = each.get(ids[kind][0], {}) if kind in ids else {}
            row["running"] = first.get("running")
            row["running_label"] = first.get("running_label")
            row["sessions"] = each
        except Exception:  # noqa: BLE001, S112 - one kind that cannot be read shows no row
            continue
        out[kind] = row
    return out


def _next_model(t: dict) -> str | None:
    """The model the Empty helper starts on (or runs on): the New menu shows and preselects it (ORCH-710)."""
    try:
        from orch import tickets as core

        return core.next_model(t)
    except Exception:  # noqa: BLE001 - an older core: the page shows no model
        return None


def shape_sessions(sessions: list[dict], runs: dict) -> list[dict]:
    """[{id, kind, number, title, open, model?, bound?}] for the bar and the wall: a helper is open while its
    session runs; the Empty helper says the model it starts on; bound: the ticket it works on (ORCH-3976);
    questions: what an open one asks the person (ORCH-4704)."""
    out = []
    for s in sessions:
        on = (runs.get(s["id"]) or {}).get("running") is True
        out.append(
            {
                "id": s["id"],
                "kind": s["kind"],
                "number": s.get("number", 1),
                "title": s["title"],
                "open": not s["closed"] if s["kind"] == "terminal" else on,
                **({"signin": True} if s.get("signin") else {}),
                **({"command": True} if s.get("command") else {}),
                **({"bound": s["bound"]} if s.get("bound") else {}),
                **({"model": s["model"]} if s.get("model") else {}),
                **({"questions": s["questions"]} if on and s.get("questions") else {}),
            }
        )
    return out


def load_chat(root: Path, orch_bin: str | None) -> dict | None:
    """`orch chat status --json`: {helper, ticket, day, messages, activity, days, running}. None = not readable."""
    d = run_orch(
        orch_bin, ["chat", "status", "--by", _me(root), "--json"], root
    )  # by: whose tickets (ORCH-4588)
    return d if isinstance(d, dict) else None


DASHBOARD_READER = "dashboard"  # one read mark for this computer's dashboard until sign-in (team chat step 3)


def load_ticket_chats(root: Path, orch_bin: str | None) -> list | None:
    """`orch chat list --json`: the ticket chats for the Chats page, newest first, with the dashboard's unread
    counts. None = not readable (an older core without the list)."""
    d = run_orch(orch_bin, ["chat", "list", "--reader", DASHBOARD_READER, "--json"], root)
    return d if isinstance(d, list) else None


def load_chat_days(root: Path, orch_bin: str | None) -> list | None:
    d = run_orch(orch_bin, ["chat", "days", "--json"], root)
    return d if isinstance(d, list) else None


def _dm_mark(root: Path) -> str:
    """ORCH-5724: changes whenever a conversation with another workspace does (a line came, was sent or was read).
    A line there makes no ticket and no card (ORCH-5124), so without it the state stays the same and no open page
    looks at the contacts for its Chat number. Names, times and sizes only, no file is read; "" = no conversation."""
    rows = []
    with contextlib.suppress(OSError), os.scandir(root / ".orch" / "chat" / "dm") as it:
        for e in it:
            if e.name.endswith(".json"):
                with contextlib.suppress(OSError):
                    st = e.stat(follow_symlinks=False)
                    rows.append((e.name, st.st_mtime_ns, st.st_size))
    return hashlib.sha256(repr(sorted(rows)).encode()).hexdigest()[:16] if rows else ""


def _inbox_state(root: Path) -> dict:
    return {"waiting": _inbox_waiting(root)}


def _inbox_waiting(root: Path) -> int:
    try:
        from orch import inbox_drop
    except ImportError:
        return 0
    return inbox_drop.waiting_count(root)


def load_inbox(root: Path, orch_bin: str | None, view: str = "waiting") -> dict | None:
    """ORCH-4001: the Inbox (`orch inbox list --json`), one view: waiting, put, bin, came or all. Read as the
    person (ORCH-6223): a helper's list leaves out what the Gatekeeper holds, and the person decides on that."""
    flag = {"waiting": [], "put": ["--put"], "bin": ["--bin"], "came": ["--came"], "all": ["--all"]}.get(view)
    if flag is None:
        return None
    from .actions import actor

    d = run_orch(orch_bin, ["inbox", "list", *flag, "--by", actor(root), "--json"], root)
    return d if isinstance(d, dict) else None


RULES_PAGE_LIMIT = 200
_RULES_KEPT: dict[tuple, dict] = {}  # (orch, workspace) -> the last answer of the first page


def load_rule_changes(
    root: Path, orch_bin: str | None, before: str | None = None, kept: bool = False
) -> dict | None:
    """ORCH-4334: the Rules page (`orch config changes --json --did`): who changed what helpers may do, newest first,
    with what the rules did by themselves (the page filters those in the browser). `before` = the next page of older
    rows. None with an older core or when the read failed. The read runs each area's "rule now" line, so it may take
    a few seconds. `kept`: the last answer at once when there is one, marked `kept: true` (ORCH-5904); the page then
    reads a fresh one."""
    key = (orch_bin, str(root))
    if kept and not before and key in _RULES_KEPT:
        return {**_RULES_KEPT[key], "kept": True}
    args = ["config", "changes", "--json", "--did", "--limit", str(RULES_PAGE_LIMIT)]
    if before:
        if not re.fullmatch(r"[0-9TZ:+.\-]{10,40}", before):
            return None
        args += ["--before", before]
    d = run_orch(orch_bin, args, root, timeout=20.0)
    if not (isinstance(d, dict) and isinstance(d.get("changes"), list) and isinstance(d.get("areas"), list)):
        return None
    if not before:
        _RULES_KEPT[key] = d
    return d


def load_chat_day(root: Path, orch_bin: str | None, day: str) -> dict | None:
    """One day of History, read only (`orch chat day <day> --json`)."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return None
    d = run_orch(orch_bin, ["chat", "day", day, "--json"], root)
    return d if isinstance(d, dict) else None


def load_chat_pick(root: Path, orch_bin: str | None, q: str, purpose: str) -> dict | None:
    """ORCH-4588: `orch chat pick`: the @ list (purpose at) or the tickets and spaces to work on (work)."""
    if purpose not in ("at", "work"):
        return None
    q = " ".join(str(q or "").split())[:60]
    d = run_orch(orch_bin, ["chat", "pick", "--for", purpose, "--by", _me(root), "--json", "--", q], root)
    return d if isinstance(d, dict) else None


def load_chat_one(root: Path, orch_bin: str | None, cid: str) -> dict | None:
    """One chat of the list, read only (`orch chat show <chat> --json`, ORCH-4585)."""
    if not re.fullmatch(r"m_[a-z0-9]{10,64}", cid):
        return None
    d = run_orch(orch_bin, ["chat", "show", cid, "--by", _me(root), "--json"], root)
    return d if isinstance(d, dict) else None


# The native cards the page knows how to draw (addons.py checks the same set); browser = the Browser page, ORCH-1494
PANELS = ("repeats", "links", "phone", "browser")


def load_addons(root: Path, orch_bin: str | None, raw=None) -> list[dict]:
    """Active add-ons that have a dashboard tab and/or ticket rows, from `orch addon list --json`, by `order`."""
    raw = run_orch(orch_bin, ["addon", "list", "--json"], root) if raw is None else raw
    out = []
    for a in raw if isinstance(raw, list) else []:
        if not (
            isinstance(a, dict)
            and a.get("active") is True
            and isinstance(a.get("name"), str)
            and _NAME.match(a["name"])
        ):
            continue
        d = a.get("dashboard") if isinstance(a.get("dashboard"), dict) else None
        if d and not (isinstance(d.get("label"), str) and d.get("icon") in ICONS):
            d = None
        tv = [
            r
            for r in a.get("ticket_view") or []
            if isinstance(r, dict)
            and isinstance(r.get("field"), str)
            and isinstance(r.get("label"), str)
            and r.get("format") in FORMATS
        ]
        pg = a.get("page") if isinstance(a.get("page"), dict) else None
        if pg and not (
            isinstance(pg.get("path"), str)
            and re.fullmatch(r"/[A-Za-z0-9_./-]*", pg["path"])
            and ".." not in pg["path"]
        ):
            pg = None
        tf = _ticket_fields(a.get("ticket_fields"))
        acts = [
            v for v in a.get("acts") or [] if isinstance(v, str) and re.fullmatch(r"[a-z][a-z-]{0,20}", v)
        ]
        kinds = [
            k.get("kind")
            for k in a.get("ticket_links") or []
            if isinstance(k, dict) and isinstance(k.get("kind"), str)
        ]
        cards, panels = _home_cards(a.get("home_card")), _ticket_panels(a.get("ticket_panel"))
        if d or tv or tf or acts or kinds or cards or panels:
            out.append(
                {
                    "name": a["name"],
                    "dashboard": d
                    and {
                        "label": d["label"][:24],
                        "icon": d["icon"],
                        "order": d.get("order", 50),
                        "panel": d.get("panel") if d.get("panel") in PANELS else None,
                        "place": "settings" if d.get("place") == "settings" else "nav",
                        "stage": "preview" if d.get("stage") == "preview" else None,
                        "title": str(d["title"])[:40] if isinstance(d.get("title"), str) else None,
                        "subtitle": str(d["subtitle"])[:120] if isinstance(d.get("subtitle"), str) else None,
                    },
                    "ticket_view": tv,
                    # live_session: this add-on's page shows a ticket's live session; the ticket's
                    # "Watch live" button looks for it, so it must reach the page (ORCH-15)
                    "page": pg
                    and {
                        "path": pg["path"],
                        "label": str(pg.get("label") or "")[:40],
                        **({"live_session": True} if pg.get("live_session") is True else {}),
                    },
                    "ticket_fields": tf,
                    "acts": acts,
                    "link_kinds": kinds,
                    "home_card": cards,  # ORCH-4320: new places, drawn from blocks (views.pull_place)
                    "ticket_panel": panels,
                    # orch-shipped (an installed package) vs a local folder someone added: the page of the
                    # latter runs sandboxed, with no way to use the person's session (H1)
                    "shipped": a.get("source") == "built-in",
                }
            )
    out.sort(key=lambda a: (a["dashboard"] or {}).get("order", 50))
    return out


_PLACE_ARG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}|--[a-z][a-z0-9-]{0,30}")
_WHEN = re.compile(r"[a-z0-9][a-z0-9 _-]{0,39}")


def _place_args(v, slot: bool) -> list | None:
    """The command after `orch <name>` of a Home card or a ticket panel (core checked it; checked again here)."""
    if not (isinstance(v, list) and 1 <= len(v) <= 6 and all(isinstance(x, str) for x in v)):
        return None
    if slot and v.count("{ticket}") != 1:
        return None
    ok = all(_PLACE_ARG.fullmatch(x) or (slot and x == "{ticket}") for x in v)
    return list(v) if ok else None


def _place_title(v) -> str | None:
    return v.strip()[:40] if isinstance(v, str) and v.strip() and not re.search(r"[<>\x00-\x1f]", v) else None


def _home_cards(v) -> list:
    """`home_card` of `orch addon list --json`: [{title, args, size, refresh, optional}], at most 3 (ORCH-4320)."""
    out = []
    for c in v[:3] if isinstance(v, list) else []:
        if not isinstance(c, dict):
            continue
        title, args, r = (
            _place_title(c.get("title")),
            _place_args(c.get("args"), False),
            c.get("refresh", 300),
        )
        if title and args:
            ok_r = isinstance(r, int) and not isinstance(r, bool) and 30 <= r <= 86400
            out.append(
                {
                    "title": title,
                    "args": args,
                    "size": "wide" if c.get("size") == "wide" else "small",
                    "refresh": r if ok_r else 300,
                    **({"optional": True} if c.get("optional") is True else {}),
                }
            )
    return out


def _ticket_panels(v) -> list:
    """`ticket_panel` of `orch addon list --json`: [{title, args, when}], at most 2 (ORCH-4320)."""
    out = []
    for p in v[:2] if isinstance(v, list) else []:
        if not isinstance(p, dict):
            continue
        title, args, w = _place_title(p.get("title")), _place_args(p.get("args"), True), p.get("when", "ext")
        if not (
            isinstance(w, list)
            and 1 <= len(w) <= 8
            and all(isinstance(x, str) and _WHEN.fullmatch(x) for x in w)
        ):
            w = "ext"
        if title and args:
            out.append({"title": title, "args": args, "when": w})
    return out


FIELD_TYPES = ("text", "number", "date", "choice", "url")


def _ticket_fields(tf) -> dict | None:
    """`ticket_fields` of `orch addon list --json` (core already typed the schema): section, show_on_card, fields."""
    if not (
        isinstance(tf, dict) and isinstance(tf.get("section"), str) and isinstance(tf.get("fields"), list)
    ):
        return None
    fields = []
    for f in tf["fields"]:
        if not (
            isinstance(f, dict)
            and isinstance(f.get("key"), str)
            and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", f["key"])
            and f.get("type") in FIELD_TYPES
            and isinstance(f.get("title"), str)
        ):
            continue
        out = {
            "key": f["key"],
            "title": f["title"][:40],
            "type": f["type"],
            "read_only": f.get("read_only") is True,
            "hidden": f.get("hidden") is True,
        }
        if f["type"] == "choice":
            out["options"] = [
                {"value": o["value"], "label": str(o.get("label") or o["value"])[:40]}
                for o in f.get("options") or []
                if isinstance(o, dict) and isinstance(o.get("value"), str)
            ]
        fields.append(out)
    card = [k for k in tf.get("show_on_card") or [] if isinstance(k, str)][:3]
    return {"section": tf["section"][:24], "show_on_card": card, "fields": fields}


def link_kinds(raw) -> list[dict]:
    """The link types of the active add-ons (`orch addon list --json` rows), for orch.refs.describe."""
    out, seen = [], set()
    for a in sorted(
        (a for a in raw if isinstance(a, dict) and a.get("active") is True) if isinstance(raw, list) else [],
        key=lambda a: str(a.get("name")),
    ):
        for k in a.get("ticket_links") or []:
            if (
                isinstance(k, dict)
                and isinstance(k.get("kind"), str)
                and k["kind"] not in seen
                and isinstance(k.get("label"), str)
                and isinstance(k.get("icon"), str)
                and isinstance(k.get("match"), list)
            ):
                seen.add(k["kind"])
                out.append({**k, "addon": a["name"]})
    return out


def add_link_views(tickets: list[dict], kinds: list[dict]) -> None:
    """Each ticket link gets `view` (label, icon, mono, title, status, group) from the core's one link module."""
    try:
        from orch import refs
    except ImportError:  # standalone use without orch: no view, so the page shows no Links card
        return
    for t in tickets:
        for ln in t.get("refs") or []:
            if isinstance(ln, dict) and isinstance(ln.get("url"), str):
                ln["view"] = refs.describe(ln, kinds)
                ln["view"].update(
                    shown_type=shown_type(ln["view"].get("label"), ln["url"], refs),
                    known=refs.site(ln["url"]) is not None,  # the own site of a tool orch knows (#6853)
                    **dict(zip(("host_head", "domain"), host_parts(ln["url"]))),
                )


# What a link row says it is: one rule (the phone app has the same one, LinkFace in ChatParts.swift).
# Type: an allowlist. Each " · " part is a known site's name, kept only on that site's own address, or a plain
# label of ASCII letters, digits, spaces and "-", at most 24, naming no site even with spaces and "-" taken out; else
# dropped, and with nothing left the type is "Link". Host: the registrable domain (never cut) and the rest before it.
_PLAIN = re.compile(r"[A-Za-z0-9 -]{1,24}")
TWO_PART_SUFFIXES = frozenset(
    {
        "co.uk",
        "org.uk",
        "ac.uk",
        "gov.uk",
        "com.au",
        "net.au",
        "org.au",
        "co.nz",
        "co.jp",
        "ne.jp",
        "or.jp",
        "com.br",
        "com.cn",
        "com.mx",
        "co.in",
        "co.za",
        "com.tr",
        "com.sg",
        "com.hk",
        "co.kr",
        "github.io",
        "gitlab.io",
    }
)


def _squeeze(s: str) -> str:
    return s.lower().replace(" ", "").replace("-", "")


def shown_type(label, url: str, refs) -> str:
    names = {h["name"].lower() for h in refs.known_sites()["hosts"]}
    on = (refs.site(url) or {}).get("name", "").lower()
    parts = []
    for p in (label if isinstance(label, str) else "").split(" · "):
        if p.lower() in names:
            if p.lower() == on:
                parts.append(p)
        elif _PLAIN.fullmatch(p) and not any(_squeeze(n) in _squeeze(p) for n in names):
            parts.append(p)  # a free label that names no site, even squeezed ("G i t-Hub PR" is just "Link")
    return " · ".join(parts) or "Link"


def domain(host: str) -> str:
    """The registrable part of a host (eTLD+1): github.com.evil.example -> evil.example. An IP stays whole."""
    parts = host.split(".")
    if len(parts) <= 2 or all(x.isdigit() for x in parts) or ":" in host:
        return host
    return ".".join(parts[-3:] if ".".join(parts[-2:]) in TWO_PART_SUFFIXES else parts[-2:])


def host_parts(url: str) -> tuple[str, str]:
    """(the host before the domain, e.g. "gist.", the domain)."""
    try:
        host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        host = ""
    d = domain(host)
    return host[: len(host) - len(d)], d


def _consent(r: dict) -> str:
    """What turning an add-on on does, in the same words as `orch addon add` asks (built from `orch addon list`)."""
    name, d = r["name"], r.get("dashboard") if isinstance(r.get("dashboard"), dict) else None
    desc = str(r.get("description") or "").strip()
    head = f"{name} {r.get('version', '')}".replace("  ", " ").strip()
    lines = [desc, head] if desc else [head]
    if r.get("source") == "local":
        lines.append("Source: local folder (not checked by orch). It runs code on this computer.")
    lines.append(f"Lets helpers and you use it from the terminal: orch {name}")
    lines.append("Teaches your helpers how to use it.")
    if r.get("ticket_view"):
        lines.append("Keeps some extra information on your tickets.")
    if d and isinstance(d.get("label"), str):
        lines.append(f"Adds a dashboard tab: {d['label']}")
    if r.get("background"):
        lines.append("Keeps running in the background while it is on.")
    return "\n".join(lines)[:1200]


def _host(url) -> str:
    m = re.match(r"^https?://[^/\s]+", str(url or ""))
    return m.group(0)[:120] if m and "@" not in m.group(0) else ""


def _addon_detail(root: Path, name: str) -> dict | None:
    """Connection facts for an add-on that has a saved server link (.orch/secrets/<name>.json) and, if it keeps
    one, a list of other workspaces (.agents/skills/orch-<name>/workspaces.json). Never the token."""
    link = _load(root / ".orch" / "secrets" / f"{name}.json")
    if not isinstance(link, dict) or "url" not in link:
        return None
    url = _host(link.get("url"))
    out = {"connected": bool(url), "address": url, "workspaces": []}
    d = _load(root / ".agents" / "skills" / f"orch-{name}" / "workspaces.json")
    for w in (
        d.get("workspaces") if url and isinstance(d, dict) and isinstance(d.get("workspaces"), list) else []
    )[:50]:
        if isinstance(w, dict) and isinstance(w.get("name"), str):
            row = {"name": w["name"][:60], "online": w.get("online") is True}
            out["workspaces"].append(row | mobile.start_rule(root, name, w))
    refused = mobile.relay_refused(root, name) if url else ""
    if refused:  # ORCH-5547: saved, but the server takes it no more: every page reads "not connected"
        out["connected"], out["refused"] = False, refused
    web_app = mobile.web_app_detail(root, name) if url and not refused else None
    if web_app:
        out["web_app"] = web_app
    return out


_DISK: dict = {}  # root -> {"at": monotonic, "val": dict | None, "busy": bool}
_DISK_LOCK = threading.Lock()
DISK_TTL = 20.0


def _disk_count(root: Path, key: str) -> None:
    try:
        from orch import worktrees

        val = worktrees.usage(root, seconds=3.0)
    except Exception:  # noqa: BLE001 - nothing could be measured: show an honest "none", never a stuck "..."
        val = {"copies": 0, "bytes": 0, "partial": False, "orphaned": [], "changed": 0, "stuck": []}
    with _DISK_LOCK:
        _DISK[key] = {"at": time.monotonic(), "val": val, "busy": False}


def _diag_stats(root: Path) -> dict:
    """Reports (count, newest) and saved notes (bytes, since): numbers only, read from the folder."""
    try:
        from orch import diag

        return diag.stats(root)
    except Exception:  # noqa: BLE001 - the card then says nothing; never an error in the settings
        return {"notes": {"bytes": 0, "files": 0, "since": None}, "reports": {"count": 0, "last": None}}


_POSSIBLE: dict[str, tuple[float, bool]] = {}  # root -> (monotonic, copies possible)
POSSIBLE_TTL = 60.0


def _copies_possible(root: Path) -> bool:
    """Settings > Working copies: can a helper get its own copy in this folder (git, or git projects one folder
    down)? A failed look counts as yes, so the card keeps its usual words. The look starts git, so it is kept
    60 s: a page poll starts no process (ORCH-634), and a folder rarely gains or loses git."""
    key = str(root)
    hit = _POSSIBLE.get(key)
    if hit and time.monotonic() - hit[0] < POSSIBLE_TTL:
        return hit[1]
    try:
        from orch.worktrees import copies_possible

        val = copies_possible(root)
    except Exception:  # noqa: BLE001 - an older orch core or git trouble: keep the usual card
        val = True
    _POSSIBLE[key] = (time.monotonic(), val)
    return val


def copies_disk(root: Path) -> dict | None:
    """{copies, bytes, partial} for the settings line "Copies on this computer", or None only while the first
    count runs (the page shows "Counting…"); a count that fails reads as none. The walk runs on a thread
    (capped by core), never on the request."""
    from orch import worktrees

    def current(val):
        if val is None:
            return None
        try:
            return {**val, "copies": worktrees.count(root)}
        except Exception:  # noqa: BLE001 - keep the last measured count
            return val

    key = str(root)
    with _DISK_LOCK:
        e = _DISK.get(key)
        fresh = e is not None and time.monotonic() - e["at"] < DISK_TTL
        if e is not None and (fresh or e["busy"]):
            return current(e["val"])
        _DISK[key] = {"at": e["at"] if e else 0.0, "val": e["val"] if e else None, "busy": True}
        old = e["val"] if e else None
    threading.Thread(target=_disk_count, args=(root, key), daemon=True).start()
    return current(old)


def copies_disk_forget(root: Path) -> None:
    with _DISK_LOCK:
        _DISK.pop(str(root), None)


def _setting_rules(root) -> list[dict]:
    """Each setting of orch.settingrules with its rule, the page words and its value (ORCH-4150). An older core
    without the table: an empty list, and the page shows nothing new."""
    try:
        from orch import settingrules
    except ImportError:  # pragma: no cover
        return []
    try:
        return settingrules.table(root)
    except Exception:  # noqa: BLE001  never let one setting break the Settings page
        return []


# The size of the kept details needs a look at every record file (hundreds of thousands on a busy workspace), so
# no build waits for it (ORCH-6427): a thread of its own measures, the build shows the last known number.
_DETAIL_FRESH = 3600.0  # seconds until the size is measured again
_DETAIL_WAIT = 30.0  # the measuring starts this much later: the first build after a start has the processor
_detail_mb: dict[str, tuple[float, int | None]] = {}
_detail_measuring: set[str] = set()
_detail_lock = threading.Lock()  # one measuring thread per workspace


def _measure_detail(root, key: str) -> None:
    size = _detail_mb.get(key, (0.0, None))[1]  # a failed measure keeps the last number
    try:
        time.sleep(_DETAIL_WAIT)
        from orch import record

        got = record.record_sizes(root)
        if got.status == "ok":
            size = -(-got.value["detail"] // (1024 * 1024))
    except Exception:  # noqa: BLE001, S110 - no number is shown, tried again after _DETAIL_FRESH
        pass
    finally:
        _detail_mb[key] = (time.monotonic(), size)
        _detail_measuring.discard(key)


def _detail_size(root) -> int | None:
    """The last measured size of the kept details in MB (None: not measured yet); starts a measure when due."""
    key = str(root)
    at, size = _detail_mb.get(key, (float("-inf"), None))
    with _detail_lock:
        if time.monotonic() - at > _DETAIL_FRESH and key not in _detail_measuring:
            threading.Thread(
                target=_measure_detail, args=(root, key), daemon=True, name="record-size"
            ).start()
            _detail_measuring.add(key)
    return size


def _recorded(root) -> dict | None:
    """This workspace > What helpers did (ORCH-4795): how long and how much is kept, what is shared, and why sharing
    cannot be turned on here. None when the core cannot say."""
    try:
        from orch import config

        return {
            "keep_days": config.record_keep_days(root),
            "max_mb": config.record_max_mb(root),
            "share_counts": config.insights_share_counts(root),
            "share_names": config.insights_share_names(root),
            "share_blocked": config.share_counts_blocked(root),
            "detail_mb": _detail_size(root),
        }
    except Exception:  # noqa: BLE001  never let the record break the Settings page
        return None


def _ask_when(root) -> dict | None:
    """When helpers ask you (ORCH-4150): the list helpers read before they ask, and whether it is the workspace's
    own. None with an older core."""
    try:
        from orch import askwhen
    except ImportError:  # pragma: no cover
        return None
    try:
        return askwhen.read(root)
    except Exception:  # noqa: BLE001  never let the file break the Settings page
        return None


def _proof_list(root) -> dict | None:
    """What finished work must show (ORCH-4329): one line per kind of work, and what orch understood of it. None
    with an older core."""
    try:
        from orch import prooflist

        return {k: v for k, v in prooflist.read(root).items() if k != "kinds"}
    except Exception:  # noqa: BLE001  never let the file break the Settings page
        return None


def _budget(root) -> dict | None:
    """Budget for this workspace (ORCH-4150): the week as the dispatcher paces it; None when nothing reports."""
    try:
        from orch import dispatcher

        return dispatcher.budget_summary(root)
    except Exception:  # noqa: BLE001  an older core or a broken budget file: no line
        return None


def _helpers_now(root) -> dict | None:
    """Settings > Limits > Helpers working at once (ORCH-4530): the line under it, "Now: 2 of 3 working, ..."."""
    try:
        from orch import dispatcher

        return dispatcher.helpers_now(root)
    except Exception:  # noqa: BLE001  an older core: no line
        return None


def _has_merge_queue(root: Path) -> bool:
    """The workspace has a merge queue (as the Queue tab asks it): what is built is merged without a person."""
    with contextlib.suppress(Exception):  # an older core, or two queues at once
        from orch import mergequeue

        return mergequeue.Queue(root).provider is not None
    return False


def _not_here(root) -> list[str]:
    """ORCH-5821: switches that are on only because they came with the files: they start nothing on this computer
    until a person turns them on here. An older core has none."""
    try:
        from orch import ownpasses

        return ownpasses.not_here(root)
    except Exception:  # noqa: BLE001  never let it break the Settings page
        return []


def _passes_run(root) -> bool | None:
    """ORCH-5761: something here runs what "Start waiting tickets" and the Reviewer promise (core ownpasses: the
    background service asked lately and is up). None with an older core: the page then says nothing."""
    try:
        from orch import ownpasses

        return ownpasses.runs_here(root)
    except Exception:  # noqa: BLE001  never let it break the Settings page
        return None


def _ws_tags(root: Path) -> list[str]:
    """The workspace's own tags; [] with an older core that has none."""
    from orch import config

    get = getattr(config, "workspace_tags", None)
    return list(get(root))[:4] if get else []


def person_list(root: Path) -> dict:
    """The workspace's person list for Settings, People (core orch.people); an older core has none: off."""
    try:
        from orch import people as orch_people
    except ImportError:
        return {"state": "off", "revision": None, "people": []}
    return orch_people.view(root)


def people_waiting(root: Path) -> list[dict]:
    """Home (ORCH-6737): the paired phones and browsers that wrote and were not accepted because the owner has
    not said whose they are: [{id, name, kind}]."""
    view = person_list(root)
    wrote = {r.get("device") for r in view.get("refused") or []}
    return [
        {"id": p["id"], "name": p["name"], "kind": p["kind"]}
        for p in view.get("phones") or []
        if p["paired"] and not p["person"] and not p["cut"] and p["id"] in wrote
    ]


def person_names(root: Path) -> dict:
    """{person id: name} so history lines by `human:pr_...` read as the person's name ("Lea (removed)")."""
    try:
        from orch import people as orch_people
    except ImportError:
        return {}
    return orch_people.names(root)


def machine_person(root: Path) -> str | None:
    """The name of the person at this computer while the people list is on (its owner), else None. History lines
    under the computer's login are theirs, also in the browser of another signed-in person."""
    rows = person_list(root).get("people") or []
    return next((p["name"] for p in rows if p.get("owner") and not p.get("removed")), None)


def _prepare_cost(root: Path) -> str:
    """What one preparation costs in words ("about $0.50"); "" with an older orch core that cannot say."""
    try:
        from orch import prepare

        return prepare.cost_words(root)
    except Exception:  # noqa: BLE001 - the switch still shows without the cost
        return ""


def _setup_check(root: Path) -> dict | None:
    """ORCH-4729: the last setup check (`orch doctor workspace`), for Settings > Your helper. A page load never
    waits for it: an old one is looked at again in the background."""
    try:
        from orch import setupcheck

        setupcheck.soon(root)
        return setupcheck.last(root)
    except Exception:  # noqa: BLE001 - an older orch: no card
        return None


def _addon_lists(root: Path, rows, manifests) -> dict:
    """The Settings rows of every add-on, from `orch addon list --catalog --json`."""
    return {
        "addons": [
            {
                "name": r["name"],
                "label": _label(r),  # the menu name from the add-on toml, same as the sidebar
                "icon": _icon(r),  # its menu icon, for the All add-ons page (ORCH-3903)
                "description": str(r.get("description") or "")[:200],
                # how the Settings home shows it (ORCH-4149): group, can, until, turn_on; its native card
                # (phone, links, ...) is how the page finds it without its name
                "about": _about(r),
                "panel": _panel(r),
                "active": r.get("active") is True,
                "consent": _consent(r),
                **_requires(r, manifests),
                "detail": _addon_detail(root, r["name"]),
                **_tier(r),
                **_link(r),
                **_own(r),
                # core says: part of orch, only turned off; so does the Built in tier of the marketplace index
                "removable": r["name"] not in _core_addons() and r.get("tier") != "built-in",
                # the add-on page of a live-session add-on carries the Typing switch
                **(
                    {"page": {"live_session": True}}
                    if isinstance(r.get("page"), dict) and r["page"].get("live_session") is True
                    else {}
                ),
            }
            for r in _addon_rows(rows)
            if r.get("installed") is not False
        ],
        # shipped with orch but not installed yet (`installed: false`): the catalogue lists them, Add turns one on
        "available": [
            {
                "name": r["name"],
                "label": _label(r),
                "icon": _icon(r),
                "description": str(r.get("description") or "")[:200],
                "version": str(r.get("version") or "")[:20],
                "about": _about(r),
                "panel": _panel(r),
                "recommended": r.get("recommended") is True,
                **_tier(r),
                "background": r.get("background") is True,
                "consent": _consent(r),
                **_requires(r, manifests),
            }
            for r in _addon_rows(rows)
            if r.get("installed") is False
        ],
    }


def corrected_addons(root: Path, orch_bin: str | None, state: dict) -> dict | None:
    """A kept copy with the add-on tabs and Settings rows as they are now (ORCH-6427: after `orch addon add` the
    first page shows the last copy at once instead of waiting for a whole build). None when they cannot be read."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_raw = pool.submit(run_orch, orch_bin, ["addon", "list", "--json"], root)
        f_rows = pool.submit(run_orch, orch_bin, ["addon", "list", "--catalog", "--json"], root)
    raw, rows = f_raw.result(), f_rows.result()
    if not isinstance(raw, list) or not isinstance(rows, list):
        return None
    out = {**state, "addons": load_addons(root, orch_bin, raw)}
    if isinstance(state.get("settings"), dict):
        out["settings"] = {**state["settings"], **_addon_lists(root, rows, _manifests(rows))}
    return out


def load_settings(root: Path, orch_bin: str | None) -> dict:
    """What the Settings page shows: agents and the full add-on installation catalog."""
    # the four `orch ... --json` reads side by side (one after the other they took seconds with helpers running)
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_agents = pool.submit(run_orch, orch_bin, ["agents", "--json"], root)
        f_rows = pool.submit(run_orch, orch_bin, ["addon", "list", "--catalog", "--json"], root)
        f_private = pool.submit(run_orch, orch_bin, ["private", "--json"], root)
        f_perm = pool.submit(run_orch, orch_bin, ["config", "get", "workspace.permissions", "--json"], root)
    agents, rows, private = f_agents.result(), f_rows.result(), f_private.result()
    manifests = _manifests(rows)  # ORCH-1739: what each add-on that is off needs
    private = private if isinstance(private, dict) else {}
    private_lines = private.get("lines")
    git_private = {
        "count": private.get("count") if type(private.get("count")) is int else 0,
        "lines": [line[:300] for line in private_lines if isinstance(line, str)][:4]
        if isinstance(private_lines, list)
        else [],
        "agent_command_ignored": private.get("agent_command_ignored") is True,
        "pending": [
            {
                "name": str(x.get("name")),
                "key": str(x.get("key")),
                "showable": x.get("showable") is True,
                **{
                    k: x[k]
                    for k in ("adapter", "command", "interactive", "prompt")
                    if isinstance(x.get(k), str)
                },
            }
            for x in (
                private.get("pending_agents") if isinstance(private.get("pending_agents"), list) else []
            )[:5]
            if isinstance(x, dict)
            and re.fullmatch(r"[a-z][a-z0-9-]{0,31}", str(x.get("name")))
            and re.fullmatch(r"[0-9a-f]{64}", str(x.get("key")))
        ],
    }
    keep = (
        "name",
        "label",
        "adapter",
        "found",
        "version",
        "can",
        "status",
        "chosen",
        "models",
        "install_url",
    )
    perm = f_perm.result()
    perm = perm.get("workspace.permissions") if isinstance(perm, dict) else None
    from orch.config import (
        agents_may_finish,
        auto_reviewer_on,
        away_on,
        copies_max,
        copies_mode,
        copy_setup,
        decision_first_on,
        diag_enabled,
        focus_session_typing,
        focus_terminal_typing,
        live_max,
        manager_on,
        prepare_daily_limit,
        prepare_on_save_on,
        release_merge_on,
        reviewer_kinds,
        reviewer_mode,
        reviewer_on,
        workspace_description,
        workspace_name,
    )
    from orch.settingsfile import problem as file_problem

    try:  # read-only look: the entry `orch share on` writes (a link is never followed)
        f = root / "AGENTS.md"
        share = (
            f.is_file()
            and not f.is_symlink()
            and "<!-- orch:begin share -->" in f.read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        share = False
    return {
        "file_problem": file_problem(root),  # ORCH-5110: config.toml cannot be read: no helper list, no saves
        "people_list": person_list(root),  # Settings, People: the workspace's person list (orch people)
        "agents_may_finish": agents_may_finish(root),
        "release_merge_on": release_merge_on(root),  # Settings: "Merge releases without my click"
        "prepare_on_save": prepare_on_save_on(
            root
        ),  # Settings > Limits: "Prepare new tickets when I save" (ORCH-741)
        "prepare_daily_limit": prepare_daily_limit(root),
        "prepare_cost": _prepare_cost(root),  # ORCH-3411: "about $0.50", next to the switch and on New ticket
        "auto_reviewer_on": auto_reviewer_on(root),  # ORCH-424: new tickets start without human review
        "reviewer_kinds": reviewer_kinds(root),  # ORCH-645: the kinds it accepts by itself
        "away_on": away_on(root),  # ORCH-425: Away mode, the Review page's second switch
        "manager_on": manager_on(root),  # ORCH-4697: the Manager looks after its tasks here
        "reviewer_propose_on": reviewer_mode(root) == "propose",  # owner 25 Nov: nothing closes by itself
        "decision_first_on": decision_first_on(root),  # ORCH-2182: Review cards lead with the decision
        "reviewer_on": reviewer_on(root),  # Settings: "Accept small finished work for me" (workflow.reviewer)
        # ORCH-971: the two pull-request switches above show only where the workspace has pull requests
        "pull_requests": _has_pull_requests(root, rows),
        "merge_queue_choices": _merge_queue(
            root, rows
        ),  # ORCH-5019: the Merge queue card on its add-on's Settings page
        "copies": copies_mode(root),
        "copies_max": copies_max(root),
        "live_max": live_max(root),  # Settings > Limits > Never more than: None = no limit (the default)
        "setting_rules": _setting_rules(root),  # ORCH-4150: who may change each setting, and its value
        "recorded": _recorded(root),  # ORCH-4795: What helpers did
        "ask_when": _ask_when(root),  # ORCH-4150: When helpers ask you
        "proof_list": _proof_list(root),  # ORCH-4329: What finished work must show
        "merge_queue": _has_merge_queue(
            root
        ),  # ORCH-4985: who merges what is built (the Tickets list's words)
        "helpers_now": _helpers_now(root),  # ORCH-4530: Now: 2 of 3 working, 1 in line: why
        "not_here": _not_here(root),  # ORCH-5821: on in the files, not turned on on this computer
        "passes_run": _passes_run(root),  # ORCH-5761: a switch that is on really works here
        "budget": _budget(root),  # ORCH-4150: Budget for this workspace (read only; set in Usage)
        "setup_check": _setup_check(root),  # ORCH-4729: Your helper, Setup check
        "copy_setup": copy_setup(root) or "",
        "ws_name": workspace_name(root) or "",
        "ws_description": workspace_description(root) or "",
        "ws_tags": _ws_tags(root),  # the workspace's own tags (Settings > Workspace profile)
        "typing_on": focus_session_typing(root),  # Settings > Add-ons: "Let me type into the helper's screen"
        "terminal_typing_on": focus_terminal_typing(root),  # "Let me type into the plain terminal" (ORCH-261)
        "diag_enabled": diag_enabled(root),  # the debug log switch (Settings > Report a problem)
        "diag": _diag_stats(root),
        "copies_disk": copies_disk(root),
        "copies_possible": _copies_possible(root),  # ORCH-3405: no git = helpers work in the folder
        "folder": str(root),
        "share": share,
        "git_private": git_private,
        "permissions": perm if perm in ("ask", "auto", "full") else "auto",  # core's default is Auto
        "agents": [
            {k: a.get(k) for k in keep}
            for a in (agents if isinstance(agents, list) else [])
            if isinstance(a, dict) and isinstance(a.get("name"), str)
        ],
        **_addon_lists(root, rows, manifests),
    }


def _tier(r: dict) -> dict:
    """Where an add-on comes from (ORCH-4319, orch's marketplace index): tier built-in | orch (None: from a folder),
    the reason, and whether it is suggested. An older orch without the index gives none of them."""
    tier = r.get("tier") if r.get("tier") in ("built-in", "orch") else None
    dash = r.get("dashboard") if isinstance(r.get("dashboard"), dict) else {}
    return {
        "tier": tier,
        "tier_why": str(r.get("tier_why") or "")[:160],
        "suggested": r.get("suggested") is True,
        "preview": dash.get("stage") == "preview",  # not finished yet: the list says Preview
    }


def _link(r: dict) -> dict:
    """An add-on added from a git link (ORCH-4320): where from (host/path), its version (commit), what its author
    says it uses, and whether the version before its last update is still here (Go back)."""
    if r.get("source") != "git":
        return {}
    perms = r.get("permissions") if isinstance(r.get("permissions"), dict) else {}
    return {
        "link": {
            "from": str(r.get("from") or "")[:200],
            "commit": str(r.get("commit") or "")[:12],
            "version": str(r.get("version") or "")[:20],
            "permissions": {
                k: [str(x)[:120] for x in perms.get(k, []) if isinstance(x, str)][:20]
                for k in ("network", "reads", "programs", "secrets")
            },
            "can_go_back": r.get("can_go_back") is True,
        }
    }


def _own(r: dict) -> dict:
    """An add-on made in this workspace (ORCH-4321): its state here (on, off, new = ready to turn on, changed =
    needs a new yes, broken), who made or last changed it, the content hash the Turn on click binds to."""
    if r.get("source") != "own" or not isinstance(r.get("own"), dict):
        return {}
    o, made = r["own"], r["own"].get("made") if isinstance(r["own"].get("made"), dict) else {}
    st = o.get("state") if o.get("state") in ("on", "off", "new", "changed", "broken") else "broken"
    perms = r.get("permissions") if isinstance(r.get("permissions"), dict) else {}
    h = o.get("hash")
    return {
        "own": {
            "state": st,
            "version": str(r.get("version") or "")[:20],
            "hash": h if isinstance(h, str) and re.fullmatch(r"[0-9a-f]{64}", h) else None,
            "problem": str(o.get("problem") or "")[:300],
            "made": {k: str(made.get(k) or "")[:120] for k in ("by", "commit", "when", "subject")}
            | {"saved": made.get("saved") is True, "git": made.get("git") is True},
            "permissions": {
                k: [str(x)[:120] for x in perms.get(k, []) if isinstance(x, str)][:20]
                for k in ("network", "reads", "programs", "secrets")
            },
            "home_card": [
                str(c.get("title") or "")[:40] for c in r.get("home_card") or [] if isinstance(c, dict)
            ][:3],
            "tab": str((r.get("dashboard") or {}).get("label") or "")[:24]
            if isinstance(r.get("dashboard"), dict)
            else "",
        }
    }


def _core_addons() -> tuple[str, ...]:
    """The add-ons that are part of orch (core refuses `orch addon uninstall` for them)."""
    try:
        from orch.addons import CORE_ADDONS

        return tuple(CORE_ADDONS)
    except Exception:  # noqa: BLE001 - without the core list the CLI still refuses, in plain words
        return ()


def _merge_queue(root: Path, rows) -> dict | None:
    """The merge queue's two everyday settings as they count now (ORCH-5019), for the card on the pull-requests
    add-on's Settings page; None while that add-on is off. Read from `[pull_requests]` in .orch/config.toml with
    the add-on's own rules (its settings.py: a value outside the choices means the default; main and master are
    never a base), because the dashboard never imports add-on code. The card's clicks go through the add-on."""
    if not any(r["name"] == "pull-requests" and r.get("active") is True for r in _addon_rows(rows)):
        return None
    try:
        from orch import config

        t = config.read(root).get("pull_requests")
    except Exception:  # noqa: BLE001 - an unreadable file means the defaults, as in the add-on
        t = None
    t = t if isinstance(t, dict) else {}
    size, check, bases = t.get("max_group"), t.get("group_check"), t.get("bases")
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= 20:
        size = 5
    check = check.strip().lower() if isinstance(check, str) else ""
    if not isinstance(bases, list) or not bases or not all(isinstance(b, str) and b.strip() for b in bases):
        bases = ["develop"]
    return {
        "max_group": size,
        "group_check": check if check in ("github", "shadow", "local") else "github",
        "bases": [b.strip()[:80] for b in bases if b.strip().lower() not in ("main", "master")][:10],
    }


def _has_pull_requests(root: Path, rows) -> bool:
    """True when the workspace has pull requests: a github.com remote on its folder, or the pull-requests
    add-on is on (a workspace of several repos, like orch's own, has no remote of its own)."""
    if any(r["name"] == "pull-requests" and r.get("active") is True for r in _addon_rows(rows)):
        return True
    try:
        from orch.skillrender import has_github_remote

        return has_github_remote(root)
    except (ImportError, OSError, ValueError):
        return False


def _addon_rows(rows) -> list[dict]:
    return [
        r
        for r in (rows if isinstance(rows, list) else [])
        if isinstance(r, dict) and isinstance(r.get("name"), str) and _NAME.match(r["name"])
    ]


def _requires(r: dict, manifests: dict | None = None) -> dict:
    """The add-ons this one needs (manifest `requires`): the pick list adds a needed add-on to the picks (ORCH-1739;
    the core refuses a run that misses one). From the listing row when it says, else from the manifests read once
    per settings build (`_manifests`). Only for add-ons that are off; nothing when none are needed."""
    if r.get("active") is True:
        return {}
    rq = r.get("requires")
    if not isinstance(rq, list):
        m = (manifests or {}).get(r["name"])
        rq = m.get("requires") if isinstance(m, dict) else None
    if not isinstance(rq, list):
        return {}
    names = [x for x in rq if isinstance(x, str) and _NAME.match(x)][:8]
    return {"requires": names} if names else {}


def _manifests(rows) -> dict:
    """The manifests of the add-ons that are off (their `requires`), read once; empty without the core."""
    if not any(r.get("active") is not True for r in _addon_rows(rows)):
        return {}
    try:
        from orch import addons

        return {**addons.bundled_manifests(), **addons.discover()}
    except Exception:  # noqa: BLE001  without the manifests the core still names a missing add-on plainly
        return {}


def _about(r: dict) -> dict:
    """The manifest's [about] (ORCH-4149) as the Settings home reads it: only its known keys, short plain text."""
    a = r.get("about") if isinstance(r.get("about"), dict) else {}
    out = {k: a[k][:90] for k in ("can", "until") if isinstance(a.get(k), str) and a[k].strip()}
    if a.get("group") in ("helper", "tickets", "share", "safe", "computer"):
        out["group"] = a["group"]
    if a.get("turn_on") == "person":
        out["turn_on"] = "person"
    return out


def _panel(r: dict) -> str:
    """The manifest's dashboard.panel (a fixed set: repeats, links, phone, browser), "" when it has none."""
    d = r.get("dashboard") if isinstance(r.get("dashboard"), dict) else {}
    return d.get("panel") if d.get("panel") in ("repeats", "links", "phone", "browser") else ""


def _label(r: dict) -> str:
    d = r.get("dashboard") if isinstance(r.get("dashboard"), dict) else None
    lab = d.get("label") if d else None
    return lab[:40] if isinstance(lab, str) and lab.strip() else r["name"].capitalize()


def _icon(r: dict) -> str:
    """The add-on's menu icon name (manifest dashboard.icon, else icon); "" when it has none or an odd one."""
    d = r.get("dashboard") if isinstance(r.get("dashboard"), dict) else {}
    ic = d.get("icon") or r.get("icon")
    return ic if isinstance(ic, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,23}", ic) else ""


def load_services(root: Path, orch_bin: str | None) -> list[dict]:
    """Background add-ons of this workspace, running or not. Source: `orch status --json` only (rows: addon, running, url)."""
    raw = run_orch(orch_bin, ["status", "--json"], root)
    here = str(root.resolve())
    for w in raw if isinstance(raw, list) else []:
        if isinstance(w, dict) and w.get("workspace") == here and isinstance(w.get("addons"), list):
            return [r for r in w["addons"] if isinstance(r, dict) and isinstance(r.get("addon"), str)]
    return []


_RUNS: dict[tuple[str, str], tuple[float, dict | None]] = {}
_RUN_SIGNATURES = {}
RUNS_TTL = 30.0  # as the state cache's safety refresh: changes of the run files force a fresh read anyway
RUNS_MAX = 30


def load_runs(
    root: Path,
    orch_bin: str | None,
    tickets: list[dict],
    fresh: bool = False,
    some: bool = False,
    extra: list[str] | None = None,
) -> dict[str, dict]:
    """Run status for tickets that can have a run (not done or dropped, or with a claim file), from `orch run status <id> --json`.
    Cached for a few seconds so the 3 s page poll costs nothing; an action's reply passes fresh=True.
    some=True: only these tickets (a click's answer); the next full build still sees the files as changed."""
    if not orch_bin:
        return {}
    from .events import Revisions

    if not some:
        signature = Revisions(root).fingerprint()
        if _RUN_SIGNATURES.get(str(root)) != signature:
            fresh = True
            _RUN_SIGNATURES[str(root)] = signature
    claims = root / ".orch" / "run" / "tickets"  # a done ticket can still have its live session open
    ids = [t["id"] for t in tickets if t["status"] not in ("done", "dropped")][:RUNS_MAX]
    first = set(ids)  # every ticket with a run claim too: a live session past the first RUNS_MAX (ORCH-359)
    ids += [t["id"] for t in tickets if t["id"] not in first and (claims / f"{t['id']}.json").exists()]
    ids += [i for i in extra or [] if i not in ids]  # sessions without a ticket (their tickets are hidden)
    now = time.monotonic()
    todo = [
        i for i in ids if fresh or (str(root), i) not in _RUNS or now - _RUNS[(str(root), i)][0] > RUNS_TTL
    ]
    if todo:
        # one process for all tickets (a process per ticket was most of the idle cost of an open page)
        batch = run_orch(orch_bin, ["run", "status", *todo, "--json"], root, timeout=5.0 + 0.5 * len(todo))
        rows = batch.get("runs") if isinstance(batch, dict) else None
        if rows is None and len(todo) == 1 and isinstance(batch, dict) and batch:
            rows = {
                todo[0]: batch
            }  # one ticket: the core answers its run itself, not {runs: {...}} (ORCH-884)
        if not isinstance(batch, dict):  # the call failed or timed out: keep what was known (ORCH-3709)
            return {i: r for i in ids if (r := (_RUNS.get((str(root), i)) or (0, None))[1])}
        rows = rows if isinstance(rows, dict) else {}
        got = [
            rows.get(i) if isinstance(rows.get(i), dict) and "error" not in rows[i] else None for i in todo
        ]
        for i, r in zip(todo, got, strict=True):
            if isinstance(r, dict) and "hold" in r:  # the core's one-line reason a live run waits: text only
                r["hold"] = " ".join(r["hold"].split())[:200] if isinstance(r["hold"], str) else None
                if not r["hold"]:
                    r.pop("hold")
            _RUNS[(str(root), i)] = (now, r if isinstance(r, dict) else None)
    return {i: r for i in ids if (r := (_RUNS.get((str(root), i)) or (0, None))[1])}


def add_warmth(root: Path, tickets: list[dict], statuses: dict) -> None:
    """Count down from live.since, as idle cleanup does; heartbeats do not reset it."""
    try:
        from orch.config import live_idle_minutes
    except ImportError:
        return
    limit, now = live_idle_minutes(root) * 60, time.time()
    for t in tickets:
        t.pop("warmth", None)
        status = statuses.get(t["id"]) or {}
        rec = status.get("claim") or {}
        if status.get("running") is not True or rec.get("mode") != "live":
            continue
        try:
            since = datetime.fromisoformat(rec["live"]["since"]).timestamp()
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            continue
        t["warmth"] = {"seconds_left": max(0, int(limit - (now - since)))}


def _answered_newest(root: Path, orch_bin: str | None):
    """`orch review list --answered --json`; on the real server the core's own walk that stops after the newest
    ANSWERED_MAX (ORCH-522: the command reads every ticket)."""
    if orch_bin == SELF:
        try:
            from orch.cli_review import _answered

            return json.loads(json.dumps(_answered(root, limit=ANSWERED_MAX), ensure_ascii=False))
        except Exception:  # noqa: BLE001, S110 - an older core without the limit: the command gets its chance
            pass
    return run_orch(orch_bin, ["review", "list", "--answered", "--json"], root)


def load_paused(root: Path) -> dict | None:
    """W-043: {"reason": str} while the workspace is paused (`orch pause`, core's brake), else
    None. The Review page says it in one line on top with Turn on. A plain file read, never an error."""
    try:
        from orch import brake

        rec = brake.paused(root)
    except Exception:  # noqa: BLE001 - an older core, or a file that cannot be read: nothing to say
        return None
    if rec is None:
        return None
    why = brake.clean_reason(rec.get("reason") if isinstance(rec.get("reason"), str) else None)
    return {"reason": why or ""}


def whole_links(root: Path, obj):
    """`obj` with the key back on every shared link the person reads (ORCH-2765, ORCH-3339, ORCH-3593): the
    ticket keeps `#k=…` and `?token=…`. For the live page only, never a snapshot. One form for every place
    since ORCH-6867: the Review cards had their own, which left a link inside a sentence cut."""
    try:
        from orch import phone_view

        return _to_save_as_it_was(obj, phone_view.whole_links(root, obj))
    except Exception:  # noqa: BLE001 - an older core or an unreadable key file: as it is, the page still loads
        return obj


def _to_save_as_it_was(was, now):
    """`now` with the parts a page sends back to be saved as they were: the settings and what a button sends
    (`args`). A key shown there would land in a file of the workspace."""
    if was is now:
        return now
    if isinstance(was, dict):
        return {k: v if k in ("args", "settings") else _to_save_as_it_was(v, now[k]) for k, v in was.items()}
    if isinstance(was, list):
        return [_to_save_as_it_was(a, b) for a, b in zip(was, now, strict=True)]
    return now


# a kept link in an answer's JSON (`…` as itself or escaped); without one the answer is never parsed again
_CUT_LINK = re.compile(rb"(?:#k=[A-Za-z0-9_-]*|[?&]token=)(?:\\u2026|\xe2\x80\xa6|%E2%80%A6|\.\.\.)")


def whole_answer(root: Path, body: bytes) -> bytes:
    """The bytes of a JSON answer with whole links (server._send: every answer of the dashboard's own)."""
    if not _CUT_LINK.search(body):
        return body
    try:
        doc = json.loads(body)
    except ValueError:
        return body
    got = whole_links(root, doc)
    return body if got == doc else json.dumps(got, ensure_ascii=False).encode()


def load_review(root: Path, orch_bin: str | None) -> dict:
    """The Review page's data: what waits (`orch review list --json`) and what was decided
    (`orch review list --answered --json`). Empty lists when orch cannot say; then `failed` is true (ORCH-4161: a
    busy computer can time the list out, and the page must not read that as "nothing waits")."""
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_cards = pool.submit(run_orch, orch_bin, ["review", "list", "--json"], root)
        f_done = pool.submit(_answered_newest, root, orch_bin)
        f_acc = pool.submit(run_orch, orch_bin, ["review", "accepted", "--json"], root)
    cards, done, acc = f_cards.result(), f_done.result(), f_acc.result()
    acc = acc.get("accepted") if isinstance(acc, dict) else None
    if isinstance(cards, dict):  # {workspace, cards}
        cards = cards.get("cards")
    if isinstance(done, dict):
        done = done.get("answered", done.get("entries"))
    failed = not isinstance(cards, list)
    cards, done = whole_links(root, cards), whole_links(root, done)
    return {
        **({"failed": True} if failed else {}),
        "cards": [c for c in cards if isinstance(c, dict)] if isinstance(cards, list) else [],
        # newest first; the live state carries the newest ANSWERED_MAX only (ORCH-522: thousands at 10,000 tickets)
        "answered": [c for c in done if isinstance(c, dict)][:ANSWERED_MAX] if isinstance(done, list) else [],
        # Tickets the Reviewer accepted for the owner today (`orch review accepted --json`); [] when off or none.
        "accepted": [c for c in acc if isinstance(c, dict)] if isinstance(acc, list) else [],
    }


def _review_again(root: Path, orch_bin: str | None, held, tid: str) -> dict:
    """The Review data after a click on one ticket: the held lists with only that ticket read again (ORCH-5740: every
    click read the whole pile, one click after the other). The whole lists when nothing good is held or the core
    cannot read one ticket (an older one, another `orch`)."""
    if orch_bin == SELF and isinstance(held, dict) and not held.get("failed"):
        try:
            from orch import reads

            got = reads.review_again(root, held, tid)
        except Exception:  # noqa: BLE001, S110 - an older core: the whole lists, as before
            pass
        else:
            got["answered"] = got["answered"][:ANSWERED_MAX]
            for key in ("cards", "answered"):  # the other tickets' rows have their whole links already
                own = iter(whole_links(root, [r for r in got[key] if r.get("ticket") == tid]))
                got[key] = [next(own) if r.get("ticket") == tid else r for r in got[key]]
            return got
    return load_review(root, orch_bin)


def _needs_again(root: Path, orch_bin: str, held, tid: str) -> list | None:
    """The needs list after a click on one ticket: the held one with that ticket's rows read again (ORCH-5740), else
    the whole list. An add-on's own rows follow with the next full build."""
    if orch_bin == SELF and isinstance(held, list):
        try:
            from orch import reads

            return reads.needs_again(root, held, tid)
        except Exception:  # noqa: BLE001, S110 - an older core: the whole list, as before
            pass
    needs = run_orch(orch_bin, ["needs", "--json"], root)
    return needs if isinstance(needs, list) else None


_KINDS: dict[str, list] = {}  # the link kinds of the last full build, per workspace


def _drop_addon_names(tickets: list[dict]) -> None:
    for t in tickets:
        for h in t.get("history") or []:
            if isinstance(h, dict):
                h.pop("addon", None)  # ORCH-1946 add-on lines: a snapshot does not name the add-on


def _shape_refs(root: Path, tickets: list[dict], with_settings: bool) -> None:
    try:
        from orch.refs import local_refs
    except ImportError:  # the core is not importable here: no local references
        local_refs = None
    for t in tickets:
        stored = t.get("refs", [])
        for n, r in enumerate(stored, 1):  # the stored number: what `orch ref list` and `orch ref rm` use
            if isinstance(r, dict):
                r["n"] = n
        t["refs"] = [r for r in stored if not (isinstance(r, dict) and r.get("local"))]
        if (
            with_settings and local_refs
        ):  # only the live local server: a snapshot is shared and must not carry local paths
            try:
                more = local_refs(root, t["id"])
            except (ValueError, TypeError, OSError):
                more = []
            more = [r for r in more if isinstance(r, dict)] if isinstance(more, list) else []
            t["refs"] += [{**r, "n": len(stored) + i} for i, r in enumerate(more, 1)]


def state_rev(state: dict) -> str:
    return hashlib.sha1(
        json.dumps({k: v for k, v in state.items() if k != "now"}, sort_keys=True).encode()
    ).hexdigest()[:12]


def ticket_id(root: Path, orch_bin: str | None, ref: str) -> str | None:
    """The ticket id for an id or a key (any case) the page names; None when no ticket has it."""
    if re.fullmatch(r"t_[a-z0-9]{6,16}", ref):
        return ref
    rows = _index_rows(root) if orch_bin == SELF else None
    if rows is None:
        got = run_orch(orch_bin, ["ticket", "show", ref, "--json"], root) if orch_bin else None
        return got["id"] if isinstance(got, dict) and isinstance(got.get("id"), str) else None
    up = ref.upper()
    return next((r["id"] for r in rows if str(r.get("key") or "").upper() == up), None)


def read_ticket(root: Path, orch_bin: str | None, tid: str, live: dict | None = None) -> dict | None:
    """One whole ticket as the page reads it (GET /api/ticket/<id>, ORCH-522): the ticket page asks for it when its
    live row is cut short or a finished ticket is not in the live state. None when there is no such ticket."""
    raw = (
        _show_here(root, tid)
        if orch_bin == SELF
        else run_orch(orch_bin, ["ticket", "show", tid, "--json"], root)
    )
    if not orch_bin:  # standalone: the file itself
        raw = (
            _load(root / ".orch" / "tickets" / f"{tid}.json")
            if re.fullmatch(r"t_[a-z0-9]{6,16}", tid)
            else None
        )
        if isinstance(raw, dict) and raw.get("status") == "done":
            raw["status"], raw["verdict_needed"] = "review", True
    if not (isinstance(raw, dict) and raw.get("general") is not True and _valid_ticket(raw)):
        return None
    t = _shape_ticket(root, orch_bin, raw, {}, from_file=not orch_bin)
    _mark_tickets(root, [t])
    add_spend(root, [t], background=True)
    _shape_refs(root, [t], True)
    add_link_views([t], _KINDS.get(str(root), []))
    if isinstance(live, dict) and live.get("id") == t["id"] and isinstance(live.get("children"), list):
        # its row in the live state already counts every part (from all rows at the last build): no scan of every
        # ticket file per page (with other requests running, that scan alone took half a second at 10,000)
        _add_parts([t], {t["id"]: live})
        return whole_links(root, t)  # ORCH-3339: the live ticket page reads whole links
    rows = _index_rows(root) if orch_bin == SELF else None
    if rows is not None:
        _add_parts([t], _parts(rows))
    elif orch_bin:  # without the index: every ticket's row from the full list (slow, as before ORCH-521)
        _add_parts([t], _parts(_rows_of(_raw_list(root, orch_bin))))
    return whole_links(root, t)


def load_broken_files(root: Path) -> list[dict]:
    """ORCH-5108: [{file, text}] of the ticket files that hold no valid JSON, with the core's own sentence (what
    is broken and how to fix it). Empty with an older core."""
    try:
        from orch import tickets

        return tickets.broken_files(root)
    except Exception:  # noqa: BLE001 - an older core or an unreadable folder: the page never fails on this
        return []


def broken_ticket(root: Path, ref: str) -> dict | None:
    """ORCH-5108: {text, sure} when a broken ticket file is why this id or key was not found, else None."""
    try:
        from orch import tickets

        return tickets.broken_ticket(root, ref)
    except Exception:  # noqa: BLE001 - as above
        return None


def load_parked(root: Path, orch_bin: str | None) -> list[dict]:
    """ORCH-2431: what is parked (`orch needs --parked --json`): the tickets that ask nothing until they come
    back, with the reason. Empty with an older core."""
    got = run_orch(orch_bin, ["needs", "--parked", "--json"], root) if orch_bin else None
    return (
        [r for r in got if isinstance(r, dict) and isinstance(r.get("ticket"), str)]
        if isinstance(got, list)
        else []
    )


def _patched_counts(root: Path, orch_bin: str | None, held: dict, moves: list[tuple[dict, dict]]) -> dict:
    """ticket_counts after some tickets changed (`moves`: each one before and after): from the ticket index when
    the core has one (exact, a new ticket too), else the held totals with each ticket moved from its old status to
    its new one."""
    rows = _index_rows(root) if orch_bin == SELF else None
    if rows is not None:
        return ticket_counts(rows)
    for before, t in moves:
        held = _moved_count(held, before, t)
    return held


CATCH_UP = 3  # tickets that changed beside the clicked ones and are read into its quick copy; more wait for the build


def _behind(rows: list[dict], state: dict, first: set) -> list[str]:
    """The tickets this copy shows older than their files are, or not at all though the page lists them; `first` leads
    (the parents of a clicked ticket: a click that moves it writes them too), then the newest."""
    held = {t["id"]: t.get("revision") for t in state.get("tickets") or []}
    late = [r for r in rows if r["id"] in held and r.get("revision") != held[r["id"]]]
    new = set(live_ids(rows)) - set(held)
    late += [r for r in rows if r["id"] in new]
    late.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    return [r["id"] for r in sorted(late, key=lambda r: r["id"] not in first)]


def _parts_again(tickets: list[dict], parts: dict[str, dict]) -> list[dict]:
    """The rows with the parts each ticket has now: a ticket taken off its parent left that one's list only with the
    next full build, so "Part of" still showed it. Rows that did not change stay the same objects."""
    out = []
    for t in tickets:
        p = parts.get(t["id"]) or {}
        now = {
            "children": list(p.get("children") or []),
            "parts_done": p.get("parts_done", 0),
            "parts_total": p.get("parts_total", 0),
        }
        out.append(t if all(t.get(k) == v for k, v in now.items()) else {**t, **now})
    return out


def _moved_count(held: dict, before: dict, t: dict) -> dict:
    """The held totals with one ticket moved. A ticket the held state did not show keeps the totals (it may be a
    finished one, already counted)."""
    old_st, new_st = before.get("status"), t.get("status")
    by = dict(held.get("by_status") or {}) if isinstance(held.get("by_status"), dict) else {}
    if not before or old_st == new_st or old_st not in by:
        return held
    by[old_st] = max(0, by[old_st] - 1)
    if new_st in STATUS_ORDER:
        by[new_st] = by.get(new_st, 0) + 1
    by = {k: v for k, v in by.items() if v}
    return {**held, "total": sum(by.values()), "by_status": by}


def patch_ticket(root: Path, orch_bin: str | None, state: dict, tid: str) -> dict | None:
    """A click's answer (ORCH-102): the last full state with the clicked ticket read again, its run and the
    review cards fresh; everything else stays as it was until the background build replaces it. Before, every
    click waited for a full build (seconds with helpers running). None when the ticket cannot be read (the
    caller builds in full)."""
    out, unread = patch_tickets(root, orch_bin, state, [tid])
    return None if unread else out


def patch_tickets(
    root: Path, orch_bin: str | None, state: dict, tids: list[str], beside: int | None = None
) -> tuple[dict, set[str]]:
    """patch_ticket for clicks that wait at the same moment: (the copy, the tickets that cannot be read). What
    costs the same for one ticket as for ten (the look at the ticket files, the totals, the revision) is done once
    (ORCH-5740: on a slow computer it took longer than the time between two clicks, so each click waited longer
    than the one before). `beside`: how many other changed tickets are read in too (CATCH_UP)."""
    beside = CATCH_UP if beside is None else beside
    out, unread, moves = state, set(), []
    with _reuse_index():  # begun after these clicks wrote their tickets, so the one look holds them all
        for tid in dict.fromkeys(tids):
            got = _patch_one(root, orch_bin, out, tid)
            if got is None:
                unread.add(tid)
                continue
            out, move = got
            if move is not None:
                moves.append(move)
        rows = _index_rows(root) if orch_bin == SELF else None
        if rows is not None:
            # what else changed: a full build no longer follows at once, so this copy is what a reload shows
            near = {t.get("parent") for move in moves for t in move}
            for tid in [i for i in _behind(rows, out, near) if i not in tids][:CATCH_UP]:
                if beside < 1:
                    break
                got = _patch_one(root, orch_bin, out, tid)
                if got is not None:  # one that cannot be read never holds up the next
                    out, beside = got[0], beside - 1
        if out is state:
            return state, unread
        if rows is not None:
            out["tickets"] = _parts_again(out["tickets"], _parts(rows))
            out["sessions"] = shape_sessions(load_sessions(root), out["runs"])  # a terminal this click opened
        out["counts"] = load_counts(
            out["tickets"],
            out["runs"],
            root,
            out["needs"],
            logins=state.get("logins"),
            services=state.get("services"),
            line=state.get("start_line"),
            signins=state.get("signins"),
        )  # the clicked ticket changes the numbers at once too (ORCH-3401: the Blocked count keeps its logins)
        if isinstance(state.get("ticket_counts"), dict) and moves:  # the per-status totals too (ORCH-3709)
            out["ticket_counts"] = _patched_counts(root, orch_bin, state["ticket_counts"], moves)
    out["now"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    out["rev"] = state_rev(out)
    return out, unread


def _patch_one(root: Path, orch_bin: str | None, state: dict, tid: str) -> tuple[dict, tuple | None] | None:
    """A new copy with one ticket read again, still without the totals and the revision (patch_tickets), and the
    ticket before and after (None for a hidden one, which no total counts). None when it cannot be read."""
    raw = run_orch(orch_bin, ["ticket", "show", tid, "--json"], root)
    if not orch_bin:  # standalone: the file itself
        path = root / ".orch" / "tickets" / f"{tid}.json"
        raw = None if path.is_symlink() else _load(path)
        if isinstance(raw, dict) and raw.get("status") == "done":
            raw["status"], raw["verdict_needed"] = "review", True
    if not (isinstance(raw, dict) and raw.get("general") is not True and _valid_ticket(raw, tid)):
        return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        # in a copy of this context: it shares the one look at the ticket files (_reuse_index)
        f_review = pool.submit(
            contextvars.copy_context().run, _review_again, root, orch_bin, state.get("review"), tid
        )
        t = _shape_ticket(root, orch_bin, raw, {}, from_file=not orch_bin)
        _mark_tickets(root, [t])
        _shape_refs(root, [t], True)
        add_link_views([t], _KINDS.get(str(root), []))
        # ORCH-3339: whole links in what the person reads, as the full build and the ticket page give them (the
        # clicked ticket showed the cut `#k=…` link of a shared file until the next full build)
        t = whole_links(root, t)
        runs = load_runs(root, orch_bin, [t], fresh=True, some=True)
        review = f_review.result()
    out = dict(state)
    old = {x["id"]: x for x in state.get("tickets") or []}
    before = old.get(tid) or {}
    t.update(
        children=list(before.get("children") or []),
        parts_done=before.get("parts_done", 0),
        parts_total=before.get("parts_total", 0),
    )
    tickets = [t if x["id"] == tid else x for x in state.get("tickets") or []]
    hidden = _session_kind(raw) is not None  # ORCH-4773: the Manager's own ticket is never one of the list
    if tid not in old and not hidden:
        tickets.insert(0, t)
    parent = t.get("parent")
    # taken off its parent, or moved: the old one no longer holds it
    if before and before.get("parent") != parent:
        was = int(before.get("status") == "done")
        tickets = [
            {
                **x,
                "children": [c for c in x["children"] if c != tid],
                "parts_done": max(0, x.get("parts_done", 0) - was),
                "parts_total": max(0, x.get("parts_total", 0) - 1),
            }
            if x["id"] != parent and tid in (x.get("children") or [])
            else x
            for x in tickets
        ]
    # its parent counts its parts: a part made by this click too, not only the done ones
    if isinstance(parent, str) and parent in old:
        rows = _index_rows(root) if orch_bin == SELF else None
        if rows is not None:  # every part, finished ones too (the live rows hold only recent ones)
            p = _parts(rows).get(parent) or {}
            kids, done, total = list(p.get("children") or []), p.get("parts_done", 0), p.get("parts_total", 0)
        else:
            held = old[parent]
            kids = list(held.get("children") or [])
            known = tid in kids  # counted at the last build: only its Done can have changed
            was = int(known and before.get("status") == "done")
            done = held.get("parts_done", 0) - was + int(t["status"] == "done")
            total = held.get("parts_total", 0) + int(not known)
            kids = kids if known else [tid, *kids]  # newest first, as _parts lists them
        part = {"children": kids, "parts_done": max(0, done), "parts_total": max(0, total)}
        tickets = [{**x, **part} if x["id"] == parent else x for x in tickets]
    out["tickets"] = with_dead_ends(tickets)  # what waits for the clicked ticket may start now, or no longer
    # ORCH-1047: a question of this ticket that is no longer open (answered, taken back) leaves the needs list at
    # once; the cached list would bring an answered question back on Home until the background build runs, and a
    # click on it is refused ("q1 is already answered.").
    open_qs = {
        q.get("id") for q in raw.get("questions") or [] if isinstance(q, dict) and q.get("answer") is None
    }
    mine = f"core:q:{tid}:"
    out["needs"] = [
        n
        for n in state.get("needs") or []
        if not (
            isinstance(n, dict)
            and str(n.get("id", "")).startswith(mine)
            and n["id"][len(mine) :] not in open_qs
        )
    ]
    # ORCH-2431: parked or brought back by this click (its status or its wait changed): its rows leave or
    # return at once, and the parked list follows
    moved = (before.get("status"), before.get("waiting_on")) != (t.get("status"), t.get("waiting_on"))
    if orch_bin and (
        moved
        or any(
            q not in (before.get("questions") or [])
            for q in t.get("questions") or []
            if isinstance(q, dict) and q.get("answer") is None
        )
    ):
        # A new or edited question must also reach Home's needs list, not just the open ticket.
        needs = _needs_again(root, orch_bin, state.get("needs"), tid)
        if needs is not None:
            out["needs"] = whole_links(root, needs)  # as the full build gives them
    if orch_bin and moved:
        out["parked"] = load_parked(root, orch_bin)
    out["runs"] = {k: v for k, v in (state.get("runs") or {}).items() if k != tid}
    if runs.get(tid):
        out["runs"][tid] = runs[tid]
    if hidden:  # its questions are read from its session row: the answered one leaves at once
        out["sessions"] = shape_sessions(load_sessions(root), out["runs"])
    add_warmth(root, [t], out["runs"])
    out["review"] = review
    return out, (None if hidden else (before, t))


REVIEW_CARD = re.compile(r"core:(?:q:(t_[a-z0-9]{6,16}):(q[0-9]{1,4})|review:(t_[a-z0-9]{6,16}))")


def _open_cards(state: dict) -> dict[str, set[str]]:
    """{ticket: {question id or "review"}}: what this copy says waits for the person (its Review cards and its count)."""
    out: dict[str, set[str]] = {}
    for c in (state.get("review") or {}).get("cards") or []:
        m = REVIEW_CARD.fullmatch(str(c.get("id") or "")) if isinstance(c, dict) else None
        if m:
            out.setdefault(m[1] or m[3], set()).add(m[2] or "review")
    needs = (state.get("counts") or {}).get("needs_you")
    for i in (needs.get("items") if isinstance(needs, dict) else None) or []:
        if isinstance(i, dict) and isinstance(i.get("ticket"), str) and isinstance(i.get("question"), str):
            out.setdefault(i["ticket"], set()).add(i["question"])
    return out


def card_tickets(state: dict | None) -> list[str]:
    """The tickets with a card on Review in this copy."""
    return list(_open_cards(state)) if state else []


def card_closed(root: Path, tid: str, key: str) -> bool:
    """Is this card decided already, by its ticket file: the question answered or taken back, the result out of
    Review? False when the file cannot say (a build says then)."""
    return bool(_closed_keys(root, tid, {key}))


def _closed_keys(root: Path, tid: str, keys: set[str]) -> set[str]:
    path = root / ".orch" / "tickets" / f"{tid}.json"
    t = None if path.is_symlink() else _load(path)
    if not isinstance(t, dict) or not isinstance(t.get("status"), str):
        return set()
    done = {
        q.get("id")
        for q in t.get("questions") or []
        if isinstance(q, dict) and (q.get("answer") is not None or q.get("taken_back"))
    }
    if t["status"] != "review":
        done.add("review")
    return keys & done


def closed_cards(root: Path, state: dict, only: list[str] | None = None) -> list[str]:
    """The tickets whose card this copy still shows although it is decided (ORCH-6431: a copy built from files read
    minutes ago brought answered cards back). Reads only the few tickets that have a card; `only`: of these."""
    cards = _open_cards(state)
    return [t for t, keys in cards.items() if (only is None or t in only) and _closed_keys(root, t, keys)]


def without_cards(state: dict, tids: list[str]) -> dict:
    """The copy without the Review cards of these tickets, reading nothing. Its numbers follow with the next build."""
    if not tids:
        return state
    review = state.get("review") or {}
    ids = [(c, REVIEW_CARD.fullmatch(str(c.get("id") or ""))) for c in review.get("cards") or []]
    cards = [c for c, m in ids if not (m and (m[1] or m[3]) in tids)]
    out = {**state, "review": {**review, "cards": cards}}
    return {**out, "rev": state_rev(out)}


def rows_read(before: dict, after: dict) -> list[str]:
    """The tickets a quick copy (`after`) shows otherwise than the copy it was made from."""
    held = {t["id"]: t for t in before.get("tickets") or []}
    return [
        t["id"]
        for t in after.get("tickets") or []
        if (old := held.get(t["id"])) is not t and old != t  # an unchanged row is the same object
    ]


def _starts_waits(root: Path) -> bool | None:
    """The core's answer: does an add-on that is on here start waiting tickets? None with an older core."""
    try:
        from orch.startwhen import starts_waits
    except ImportError:
        return None
    return starts_waits(root)


def patch_settings(root: Path, orch_bin: str | None, state: dict, op: str) -> dict:
    """A Settings click's answer (ORCH-227): the last full state with the Settings values read again; everything
    else stays until the background build replaces it. Before, every choice
    waited for a full build and the page showed the old choice for 4 to 12 s."""
    out = dict(state)
    out["settings"] = load_settings(root, orch_bin)
    out["starts_waits"] = _starts_waits(root)
    out["now"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    out["rev"] = state_rev(out)
    return out


def load_state(
    root: Path,
    orch_bin: str | None = None,
    with_addons: bool = True,
    fresh: bool = False,
    with_settings: bool = False,
    parts=None,
) -> dict:
    """parts (the running dashboard): a parts.Build, each part with a time limit and its last known value
    (ORCH-6428); without it every part is waited for.
    with_addons=False (snapshots by default): no add-on tabs, no ticket rows, `ext` dropped from tickets.
    One look at the ticket files serves every read of this build (ORCH-1621)."""
    with _reuse_index():
        if parts is not None:
            return _load_state(root, orch_bin, with_addons, fresh, with_settings, parts)
        with ThreadPoolExecutor(max_workers=6) as pool:
            return _load_state(root, orch_bin, with_addons, fresh, with_settings, _AllParts(pool))


class _AllParts:
    """The parts of a build that waits for every one of them (a snapshot): side by side, no limit."""

    held = None

    def __init__(self, pool):
        self.pool = pool

    def start(self, name, fn, *args, default=None, beside=False):
        return self.pool.submit(fn, *args)

    def now(self, name, fn, *args, default=None):
        return fn(*args)

    def late(self) -> list:
        return []


def _index_first(root: Path, orch_bin) -> None:
    """The real server: this build's one look at the ticket files is taken before the parallel reads start
    (ORCH-3569). Inside reuse() the readers in this process share it anyway, but the reads answered by the read
    worker are other processes: at a start without an index file each of them parsed every ticket file itself,
    side by side with this build. The look writes the index file, so they find it."""
    if orch_bin != SELF:
        return
    with contextlib.suppress(Exception):  # a speed step only: every reader still looks for itself
        from orch import ticketindex

        ticketindex.broken(root)


def _load_state(root: Path, orch_bin, with_addons: bool, fresh: bool, with_settings: bool, parts) -> dict:
    from .actions import actor_name, computer_user, computer_user_before
    from .parts import Late

    go, now = parts.start, parts.now
    now("index", _index_first, root, orch_bin)
    # The independent reads run side by side; .result() waits for each, at most its limit (parts.py).
    # the live page holds open and recent tickets only (ORCH-522); a snapshot keeps every ticket
    f_tickets = go(
        "tickets", load_live_tickets if with_settings else load_tickets, root, orch_bin, default=([], 0, {})
    )
    f_raw = go("addon_rows", run_orch, orch_bin, ["addon", "list", "--json"], root)
    f_needs = go("needs", run_orch, orch_bin, ["needs", "--json"], root) if with_addons else None
    f_parked = go("parked", load_parked, root, orch_bin, default=[]) if with_settings else None
    # the cards and decisions are for the live page only (a snapshot is shared and carries none)
    no_review = {"failed": True, "cards": [], "answered": [], "accepted": []}
    f_review = go("review", load_review, root, orch_bin, default=no_review) if with_settings else None
    f_general = go("general", load_general, root) if with_addons else None
    f_sessions = go("session_rows", load_sessions, root, default=[]) if with_settings else None
    f_chat = go("chat", load_chat, root, orch_bin) if with_addons else None
    f_ticket_chats = go("ticket_chats", load_ticket_chats, root, orch_bin) if with_addons else None
    f_services = go("services", load_services, root, orch_bin, default=[]) if with_addons else None
    f_groups = go("groups", mobile.load_groups, root, orch_bin) if with_addons else None
    # beside the build: it asks the connected servers, and the other workspaces for their numbers
    f_look = go("look", look.load_look, root, orch_bin, fresh, beside=True) if with_settings else None
    f_settings = go("settings", load_settings, root, orch_bin) if with_settings else None
    try:
        got = f_tickets.result()
    except Late:  # the copy the page shows stays as it is until they are read
        parts.settle()
        state = {**parts.held, "late": parts.late()}
        return {**state, "rev": state_rev(state)}
    tickets, skipped = got[0], got[1]
    counts = got[2] if len(got) > 2 else ticket_counts(tickets)
    raw = f_raw.result()
    addons = load_addons(root, orch_bin, raw or []) if with_addons else []
    if raw is None and parts.held:  # not read in time: the tabs stay, they do not go and come back
        addons = parts.held.get("addons") or []
    if not with_addons:
        for t in tickets:
            t.pop("ext", None)
            t.pop("repeat", None)  # read from an add-on's ext block (_mark_repeat): add-on content
        _drop_addon_names(tickets)
    else:
        put_spend(tickets, now("spend", read_spend, root, tickets))
        add_range(root, tickets, background=with_settings)
    _shape_refs(root, tickets, with_settings)
    if (
        not with_settings
    ):  # a shared copy names no connected workspace (ORCH-5470); the page says "another workspace"
        for t in tickets:
            t.pop("wait_workspace", None)
            t.pop("wait_unreceived", None)
            t.pop("sandbox", None)  # folders of this computer
    kinds = link_kinds(raw) if with_addons else []
    if with_settings:
        _KINDS[str(root)] = kinds  # a click's answer shapes its ticket's links the same way
    add_link_views(tickets, kinds)  # snapshots: known sites only, no add-on names
    needs = f_needs.result() if f_needs else None
    general = f_general.result() if f_general else None
    chat = f_chat.result() if f_chat else None
    ticket_chats = f_ticket_chats.result() if f_ticket_chats else None
    services = f_services.result() if f_services else []
    sessions = f_sessions.result() if f_sessions else []
    ids = [x["id"] for x in sessions]
    runs = (
        now("runs", load_runs, root, orch_bin, tickets, fresh, False, ids, default={}) if with_addons else {}
    )
    groups = f_groups.result() if f_groups else None
    settings = f_settings.result() if f_settings else None
    logins = now("logins", load_logins, root) if with_settings else None
    line = now("start_line", start_line, root) if with_settings else None
    signins = now("signins", load_signins, root, default=[]) if with_settings else []
    rows = needs if isinstance(needs, list) else None
    counted = now("counts", load_counts, tickets, runs, root, rows, logins, services, line, signins)
    look_ = _with_own_needs(f_look.result() if f_look else None, counted)
    state = {
        "workspace": root.name,
        "who": actor_name(root),
        "login": computer_user(),  # the computer's login name: old lines recorded under it are the person's own
        # ORCH-5509: the login as the dashboard spelled it before (jürg was j_rg): those lines stay the person's own
        **({"login_before": before} if (before := computer_user_before()) else {}),
        "now": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "me": _me(root) if with_settings else None,
        "people": people.load(root)
        if with_settings
        else None,  # the "You: ..." switch (live page only)  # who "You" is in a history line (the live page only)
        # human:pr_... -> the person's name (people list, ORCH-1161); live page only, never in a shared copy
        "person_names": person_names(root) if with_settings else None,
        **({"machine_person": machine} if with_settings and (machine := machine_person(root)) else {}),
        "tickets": ticket_rows_view(tickets) if with_settings else tickets,
        # every ticket's count per status, finished ones too (the live rows above are open and recent only)
        "ticket_counts": counts,
        "spaces": now(
            "spaces", load_spaces, root, default=[]
        ),  # ORCH-4223: Show menu and Space chips on the Tickets page
        "skipped": skipped,
        # ORCH-5108: the ticket files no list can show, for the banner on Home and Tickets; live page only
        "broken_files": now("broken_files", load_broken_files, root, default=[]) if with_settings else [],
        "addons": addons,
        "general": general,  # snapshots carry no phone chat
        # Chat (former General): helper name, today's texts with cards, the strip counts, the History list.
        "chat": chat,
        # Chats page (team chat step 1): tickets with chat lines or an open question, newest first, unread counts
        "ticket_chats": ticket_chats,
        # ORCH-4002: the number beside Inbox in the menu (live page only; a shared copy has no Inbox)
        "inbox": now("inbox", _inbox_state, root) if with_settings else None,
        # the page looks at the contacts for its Chat number when this changes; live page only
        "dm_mark": _dm_mark(root) if with_settings else None,
        "needs": needs if isinstance(needs, list) else [],
        "parked": f_parked.result() if f_parked else [],  # ORCH-2431: live page only
        "paused": load_paused(root) if with_settings else None,  # W-043: live page only
        "review": f_review.result() if f_review else {"cards": [], "answered": [], "accepted": []},
        "services": services,  # snapshots name no add-on
        "runs": runs,
        # ORCH-476: the one source of every number the pages show; ORCH-3401: with the stopped logins and add-ons
        # Home draws, so its Blocked now card and "N blocked" are the core's one Blocked count
        "counts": counted,
        # Sessions without a ticket (ORCH-364): empty helper, chat helper, plain terminal, Manager; live page only
        "sessions": shape_sessions(sessions, runs),
        # ORCH-818: the permission row of the Start choice and the pane header's mode; live page only
        "session_modes": now("session_modes", load_session_modes, root, sessions) if with_settings else None,
        "groups": groups,  # group chats; snapshots carry none
        "look": look_,  # the live page only, never a snapshot
        # ORCH-5105: false = nothing here starts a waiting ticket, so the pages say how to start it
        "starts_waits": _starts_waits(root) if with_settings else None,
        "settings": settings,  # only the live local server: it holds the folder path
        # Home: the note after an automatic update (new version and what changed, or why it failed); live page only
        "auto_update_note": _auto_update_note() if with_settings else None,
        "update_check": _update_check() if with_settings else None,
        # Where this orch came from ('release' / 'development'): the top bar marks a development build; live page only
        "build": _build() if with_settings else None,
        # Settings > About & updates: when this run of the dashboard started (Restart dashboard, ORCH-3781)
        "dashboard_started": int(_STARTED) if with_settings else None,
        # Home and Settings > Helper: what helpers need (tool logins, connections, keys); live page only
        "logins": logins,
        # ORCH-4619: services whose sign-in ran out while a helper used them, and who waits; live page only
        "signins": signins,
        # Home: tickets waiting in line for a helper and why none starts now (ORCH-266); live page only
        "start_line": line,
        # Home: the computer's record of the add-ons that are on is damaged (ORCH-5696); live page only
        "addon_record": addon_record(root) if with_settings else None,
        # Home: who wrote and waits for the owner to match them to a person (ORCH-6737); live page only
        "people_waiting": people_waiting(root) if with_settings else None,
    }
    if with_settings:
        state["late"] = parts.late()  # ORCH-6428: the parts that still load; the page shows their last value
        if parts.held and any(x["part"] == "session_rows" and not x["since"] for x in state["late"]):
            state["sessions"] = parts.held.get("sessions") or []
    add_warmth(root, tickets, state["runs"])
    if (
        with_settings
    ):  # ORCH-3339: the live page only (never a snapshot): whole links in what the person reads
        state = whole_links(root, state)
    state["rev"] = state_rev(state)
    return state


def _with_own_needs(look_: dict | None, counts) -> dict | None:
    """The workspace list of the look with this workspace's number from the state's own counts, the one Home shows
    (ORCH-5469): nothing is counted again for the list (ORCH-1621). A copy: the look is kept between builds."""
    from .look import home_needs

    n = home_needs(counts)
    if not isinstance(look_, dict) or not isinstance(look_.get("workspaces"), list) or n is None:
        return look_
    rows = [{**w, "needs": n} if isinstance(w, dict) and w.get("here") else w for w in look_["workspaces"]]
    return {**look_, "workspaces": rows}


def load_signins(root: Path) -> list[dict]:
    """The services whose sign-in ran out while a helper used them (mcpwaits.rows): names, tickets and times."""
    try:
        from orch import mcpwaits

        return mcpwaits.rows(root)
    except Exception:  # noqa: BLE001 - an older orch, or a broken list: nothing to show
        return []


def load_logins(root: Path) -> dict | None:
    """The last check of every tool login, connection and key a helper needs here (orch.health, ORCH-45): states,
    end times and the tickets they stop, never a secret. Live page only; None when never checked."""
    try:
        from orch import health
    except ImportError:  # an older orch without the check: nothing to show
        return None
    try:
        doc = health.last(root)
    except Exception:  # noqa: BLE001  a broken result never breaks the page
        return None
    if not doc:
        return None
    keep = ("name", "label", "kind", "state", "ends_at", "helper", "chosen")
    items = []
    for r in doc["items"]:
        if not isinstance(r, dict) or r.get("state") not in health.STATES:
            continue
        row = {k: r.get(k) for k in keep}
        row["kind"] = row["kind"] if row["kind"] in ("login", "connection", "key", "tool") else "login"
        # the renew step (ORCH-46) adds these two: orch can start the tool's own sign-in / the key's name to replace
        if r.get("renew") is True:
            row["renew"] = True
        # ORCH-3402: whether a login ever passed its check here (false: "Not signed in yet", never "stopped working")
        if isinstance(r.get("worked"), bool):
            row["worked"] = r["worked"]
        if isinstance(r.get("key"), str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", r["key"]):
            row["key"] = r["key"]
        # ORCH-48: what the person does to renew when orch cannot start the sign-in (plain text, one line)
        if isinstance(r.get("how"), str) and re.fullmatch(r"[^\x00-\x1f\x7f<>]{1,160}", r["how"]):
            row["how"] = r["how"]
        # ORCH-218: the terminal command that signs in again, shown with a Copy button (never run)
        sign_in = r.get("sign_in")
        if isinstance(sign_in, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._:=/@,'\"+-]{0,119}", sign_in):
            row["sign_in"] = sign_in
        # #1549: a workspace check file that waits for the person: what it runs and the content hash Allow sends
        if r.get("approve") in ("new", "changed", "broken"):
            row["approve"] = r["approve"]
            runs, short = r.get("runs"), r.get("hash")
            if (
                r["approve"] != "broken"
                and isinstance(runs, str)
                and re.fullmatch(r"[^\x00-\x1f\x7f]{1,400}", runs)
                and isinstance(short, str)
                and re.fullmatch(r"[0-9a-f]{32}", short)
            ):
                row["runs"], row["hash"] = runs, short
        row["stops"] = [
            {"id": t.get("id"), "key": t.get("key"), "title": t.get("title")}
            for t in (r.get("stops") or [])
            if isinstance(t, dict)
        ]
        items.append(row)
    return {"checked_at": doc.get("checked_at"), "items": items}


def _build() -> str | None:
    from . import update

    return update.build()


def start_line(root: Path) -> dict | None:
    """{"waiting": [ticket ids], "why": plain reason or None, "limit": n or None, "stands": the line stands still
    (orch.standstill) or None, "by_hand": [the ids a person asked for], only when there are any}, or None when
    nothing waits."""
    try:
        from orch import runs_live

        line = runs_live.line_status(root)
        # ORCH-4985: a built ticket a person sent back is not "built"
        ids = line["waiting"] if line and hasattr(runs_live, "by_hand") else []
        if mine := [i for i in ids if runs_live.by_hand(root, i)]:
            line = {**line, "by_hand": mine}
        return line
    except Exception:  # noqa: BLE001 - an older orch or an unreadable line: Home simply shows no line
        return None


def addon_record(root: Path) -> dict | None:
    """{"kind": closed | damaged | repaired, "off": [add-ons that went off here]}, or None when all is well."""
    try:
        from orch import addons

        bad = addons.consent_problem(root)
    except Exception:  # noqa: BLE001 - an older orch: Home simply shows no line
        return None
    return {"kind": bad["kind"], "off": bad["off"]} if bad else None


_STARTED = time.time()  # this process: the live server imports data.py when it starts


def _auto_update_note() -> dict | None:
    from . import update

    return update.auto_note()


def _update_check() -> dict | None:
    from . import update

    return update.check_card()


def publish_connected(root: Path, orch_bin: str | None) -> bool:
    rows = run_orch(orch_bin, ["addon", "list", "--json"], root)
    if not isinstance(rows, list) or not any(
        isinstance(r, dict) and r.get("name") == "publish" and r.get("active") is True for r in rows
    ):
        return False
    who = run_orch(orch_bin, ["publish", "whoami", "--json"], root)
    return isinstance(who, dict) and isinstance(who.get("id"), str) and bool(who["id"]) and "error" not in who


def publish_limit_mb(root: Path) -> int | None:
    """The biggest file the sharing server takes, as it said when it was last asked (publish_connected asks it)."""
    saved = _load(root / ".orch" / "secrets" / "publish.json")
    mb = saved.get("max_file_mb") if isinstance(saved, dict) else None
    return mb if type(mb) is int and mb > 0 else None


def load_app_env(root: Path, orch_bin: str | None, name) -> dict:
    """The names of a published app's own variables and when each was set (ORCH-2590). The server never gives a
    value back, and only names and times pass here. `unreachable` when Publish gave no answer."""
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9-]{2,40}", name):
        return {"vars": [], "error": "That is not an app name."}
    if not publish_connected(root, orch_bin):
        return {"vars": [], "unreachable": True}
    raw = run_orch(orch_bin, ["publish", "env", "list", name, "--json"], root, timeout=20.0)
    rows = raw.get("vars") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return {"vars": [], "unreachable": True}
    out = []
    for v in rows:
        n = v.get("name") if isinstance(v, dict) else None
        if isinstance(n, str) and re.fullmatch(r"[A-Z_][A-Z0-9_]{0,63}", n):
            at = v.get("set_at")
            out.append({"name": n, "set_at": at if isinstance(at, str) and len(at) <= 40 else None})
    return {"vars": out}


_HOST = re.compile(r"(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}")
_RECORD_TYPES = ("TXT", "A", "AAAA", "CNAME")


def _app_domain(d) -> dict | None:
    """An app's own domain as the page shows it (ORCH-3269): only a plain host name, its https address, the state,
    one sentence of what to do and the DNS entries to make; anything else from the server is dropped."""
    if not isinstance(d, dict) or not isinstance(d.get("host"), str) or not _HOST.fullmatch(d["host"]):
        return None
    host = d["host"]
    records = []
    for r in d.get("records") if isinstance(d.get("records"), list) else []:
        if not isinstance(r, dict) or r.get("type") not in _RECORD_TYPES:
            continue
        name, value = r.get("name"), r.get("value")
        if (
            isinstance(name, str)
            and isinstance(value, str)
            and 0 < len(name) <= 260
            and 0 < len(value) <= 260
        ):
            records.append({"type": r["type"], "name": name, "value": value})
    problem = d.get("problem")
    return {
        "host": host,
        "url": "https://" + host,
        "status": "ready" if d.get("status") == "ready" else "waiting",
        "problem": problem[:500] if isinstance(problem, str) and problem.strip() else None,
        "records": records[:8],
        "checked_at": d.get("checked_at") if isinstance(d.get("checked_at"), str) else None,
    }


# The last list `orch publish list` gave, per workspace folder (ORCH-3641). One read that gets no answer in time
# (a busy computer: the command was cut off) shows this list, marked unreachable, instead of an empty page.
_LINKS_LAST: dict[str, dict] = {}
LINKS_TIMEOUT = 10.0  # two short calls to publish plus a Python start; 5 s was cut off under load


def load_links(root: Path, orch_bin: str | None) -> dict:
    # The quick list first (ORCH-5704): it answers at once also while publish is down. publish_connected asks the
    # server with every retry, so it is only asked when the list gave nothing: publish off or not connected, or cut off.
    raw = run_orch(orch_bin, ["publish", "list", "--quick", "--json"], root, timeout=LINKS_TIMEOUT)
    if not isinstance(raw, dict):
        if not publish_connected(root, orch_bin):
            _LINKS_LAST.pop(str(root), None)
            return {"links": [], "apps": []}
        # the CLI gave nothing at all: say so, never "no links"
        last = _LINKS_LAST.get(str(root))
        return {**last, "unreachable": True} if last else {"links": [], "apps": [], "unreachable": True}
    out = _links_from(root, raw)
    if mb := publish_limit_mb(root):  # for the Share a file window
        out["max_file_mb"] = mb
    _LINKS_LAST[str(root)] = {"links": out["links"], "apps": out["apps"]}
    return out


def _own_host_link(link, auth: bool, url) -> bool:
    """ORCH-4019: an app the publish server gives a host of its own (travel.example.com) has that host as its
    address, with no /a/<name> path. It is the app's link: only https, a plain host name and nothing after it but the
    server's own view token when the app needs one (the server made that token, as it made the host). The same for
    a private-network app on its own host (ORCH-4443, ORCH-5665): as with its /a/<name> address, the server names it."""
    if not isinstance(link, str):
        return False
    m = re.fullmatch(r"https://([a-z0-9.-]{1,253})(/\?token=[A-Za-z0-9_-]{16,128})?", link)
    # the host the server named as this app's address, never another one
    return bool(
        m and _HOST.fullmatch(m.group(1)) and url == f"https://{m.group(1)}" and bool(m.group(2)) == auth
    )


def _links_from(root: Path, raw: dict) -> dict:
    files = raw.get("files", [])
    # The server's file list carries no link: rebuild it here from the saved publish address, the file id and
    # the key saved on this computer (publish list merges it in). The key is never sent to the server.
    # Never an address the server supplies: a compromised server could steer copied links (with the key) to itself.
    saved = _load(root / ".orch" / "secrets" / "publish.json")
    base = str(saved.get("url") or "").rstrip("/") if isinstance(saved, dict) else ""
    if not re.fullmatch(r"https?://[A-Za-z0-9.:\[\]-]+(/[A-Za-z0-9._~-]+)*", base):
        base = ""
    links = []
    for f in files if isinstance(files, list) else []:
        if (
            not isinstance(f, dict)
            or not isinstance(f.get("id"), str)
            or not re.fullmatch(r"f_[a-z0-9]+", f["id"])
        ):
            continue
        expires = f.get("expires_at")
        try:
            when = datetime.fromisoformat(expires)
            expired = (when if when.tzinfo else when.replace(tzinfo=UTC)) <= datetime.now(UTC)
        except (ValueError, TypeError, AttributeError):
            expired = False
        key, url = f.get("key"), f"{base}/f/{f['id']}" if base else None
        ok = (
            isinstance(key, str)
            and re.fullmatch(r"[A-Za-z0-9_-]{16,128}", key)
            and isinstance(url, str)
            and re.fullmatch(r"https?://[A-Za-z0-9.:\[\]-]+/[!-~]*", url.split("#", 1)[0])
        )
        link = url.split("#", 1)[0] + "#k=" + key if ok else None
        name = f.get("name")
        if f.get("raw") is True and base and isinstance(name, str) and name:  # no key (ORCH-5069)
            link = f"{base}/d/{f['id']}/{quote(name, safe='')}"
        links.append(
            {
                "id": f["id"],
                "name": f.get("name"),
                "size": f.get("size"),
                "expires_at": expires,
                "expired": expired,
                "link": link,
                "copy": link is not None,
            }
        )
    apps = []
    for a in raw.get("apps", []) if isinstance(raw.get("apps"), list) else []:
        name = a.get("name") if isinstance(a, dict) else None
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9-]{2,40}", name):
            continue
        # the app's own address (publish list adds the view token saved on this computer when the app needs it).
        # Unlike a file key, the view token is the server's own (it made it), so the server's address is fine here;
        # only an address that ends in /a/<this app>, so a copied link points at this app and nothing else
        # (no /a/ segment before it: /a/other/a/<name> would open the other app). An app that needs its private
        # link and has no saved key here gets no Copy link: the plain address would not open it.
        auth = bool(a["auth"]) if "auth" in a else not a.get("public", False)
        link = a.get("link") if auth else a.get("url")
        # a public app lives under the saved publish address (as files do); the private address is not saved here
        public = a.get("reach") != "private"
        ok = (
            (not public or (bool(base) and isinstance(link, str) and link.startswith(f"{base}/a/{name}")))
            and isinstance(link, str)
            and re.fullmatch(
                r"https?://[A-Za-z0-9.:\[\]-]+(/(?!a/)[A-Za-z0-9._~-]+)*/a/"
                + re.escape(name)
                + (r"/\?token=[A-Za-z0-9_-]{16,128}" if auth else ""),
                link,
            )
        ) or _own_host_link(link, auth, a.get("url"))
        stable = a.get("stable_url")
        # ORCH-2638: an open private-network app's stable address (phones and scripts need it: the plain one only
        # redirects a page visit); only this app's checked address plus its ~<cap>/ part
        if (
            ok
            and not auth
            and not public
            and isinstance(stable, str)
            and re.fullmatch(re.escape(link) + r"/~[0-9a-f]{32}/", stable)
        ):
            link = stable
        apps.append(
            {
                "name": name,
                "status": a.get("status") if isinstance(a.get("status"), str) else None,
                "awake": a.get("awake") if isinstance(a.get("awake"), bool) else None,
                "reach": "private" if a.get("reach") == "private" else "public",
                "auth": auth,
                "expires_at": a.get("expires_at") if isinstance(a.get("expires_at"), str) else None,
                "link": link if ok else None,
                "copy": bool(ok),
                # ORCH-3269: the app's default address (no key) and its own domain, both shown under Addresses
                "url": link.split("?", 1)[0] if ok and public else None,
                "domain": _app_domain(a.get("domain")),
                "domains": "domain" in a,  # the server knows own domains (an older one leaves the key out)
            }
        )
    # publish gave no answer: these rows are this computer's own record (the page greys out share and stop)
    return {"links": links, "apps": apps, **({"unreachable": True} if raw.get("unreachable") is True else {})}


# Workspace DM reads use the same CLI boundary as Chat History.
# The open Chat page asks every 2 s. A poll must not start an `orch` process each time (B1): the answer is kept while
# nothing a message arrives in has changed (the inbox, the stored threads) and for CHAT_TTL seconds at most.
CHAT_TTL = 30.0
_CHAT: dict[tuple, tuple[float, tuple, object]] = {}
_CHAT_LOCK = threading.Lock()


def _chat_fingerprint(root: Path) -> tuple:
    rows = []
    for folder in (root / ".orch" / "inbox", root / ".orch" / "chat" / "dm"):
        try:
            with os.scandir(folder) as it:
                for e in it:
                    if e.name.endswith(".json"):
                        st = e.stat(follow_symlinks=False)
                        rows.append((e.path, st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    # where each item went (Sorted for you, ORCH-3471): a Move changes only this list, and the thread shows its line
    try:
        with os.scandir(root / ".orch" / "inbox" / "sorted") as it:
            for e in it:
                if e.name.endswith(".jsonl"):
                    st = e.stat(follow_symlinks=False)
                    rows.append((e.path, st.st_mtime_ns, st.st_size))
    except OSError:
        pass
    # who can be messaged changes when an add-on is turned on or off or a connection is made: the add-on list and
    # the connection files in .orch/secrets (time and size only, never read). Without them a contacts list read
    # before the connection stayed for CHAT_TTL and a ticket chat showed no + Add (ORCH-1652).
    # A removed connection shows in an add-on's own list in its skill folder (ORCH-5123).
    paths = [root / ".orch" / "addons.json", *root.glob(".agents/skills/*/workspaces.json")]
    try:
        with os.scandir(root / ".orch" / "secrets") as it:
            paths += [Path(e.path) for e in it if e.name.endswith(".json")]
    except OSError:
        pass
    for path in paths:
        try:
            st = path.stat()
            rows.append((str(path), st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    return tuple(sorted(rows))


def _chat_cached(key: tuple, root: Path, build):
    fp = _chat_fingerprint(root)
    with _CHAT_LOCK:
        hit = _CHAT.get(key)
    if hit and hit[1] == fp and time.monotonic() - hit[0] < CHAT_TTL:
        return hit[2]
    data = build()
    # the fingerprint is taken before the read, so a message that lands meanwhile is picked up by the next poll
    if data is not None:
        with _CHAT_LOCK:
            _CHAT[key] = (time.monotonic(), fp, data)
            while len(_CHAT) > 64:
                _CHAT.pop(next(iter(_CHAT)))
    return data


def load_chat_contacts(root: Path, orch_bin: str | None) -> list | None:
    def build():
        # `chat sync` imports new workspace texts first and prints the contacts; if that cannot run (busy lock), read as is.
        data = run_orch(orch_bin, ["chat", "sync", "--json"], root)
        if not isinstance(data, list):
            data = run_orch(orch_bin, ["chat", "contacts", "--json"], root)
        return data if isinstance(data, list) else None

    return _chat_cached(("contacts", orch_bin, str(root)), root, build)


def load_chat_thread(root: Path, orch_bin: str | None, ws: str) -> dict | None:
    if not re.fullmatch(r"ws_[a-z0-9]{10}", ws):
        return None

    def build():
        data = run_orch(orch_bin, ["chat", "thread", ws, "--sync", "--json"], root)
        if not isinstance(data, dict):
            data = run_orch(orch_bin, ["chat", "thread", ws, "--json"], root)
        return data if isinstance(data, dict) else None

    return _chat_cached(("thread", orch_bin, str(root), ws), root, build)
