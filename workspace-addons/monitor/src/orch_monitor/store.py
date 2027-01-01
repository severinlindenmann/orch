"""Monitor's files, all plain JSON under .orch/addons/monitor/ (gitignored, R1.3), each with a hard size cap from
day one (the hand-made guard's log grew to 140 MB, addendum point 2):

    rules/<id>.json      one rule a helper or person added (orch.monitor.rule/1)
    builtin.json         a person's changes to built-in rules: {id: {state?, when?, then?, limits?, tell?}}
    state.json           what the loop knows between ticks: rule episodes, action times, launch records, proposals
    busy.json            written every few seconds while an action (a long clean) runs: Monitor is alive
    now.json             the last sample summary (what `now`, the page and the phone read when the loop runs)
    minutes.jsonl        one line a minute for a day        (at most MINUTES_KEEP lines)
    quarters.jsonl       one line every 15 minutes, 30 days (at most QUARTERS_KEEP lines)
    actions.jsonl        the audit log: every action and try run (rotated at AUDIT_MAX bytes, one old file kept)

Writes are a new file + rename (atomic). Nothing here follows a link out of the workspace.
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from pathlib import Path

from .rules import ACTS, BUILTIN_IDS, RuleError, content_hash, validate

MINUTES_KEEP = 1440
QUARTERS_KEEP = 2880
AUDIT_MAX = 1_000_000  # bytes, then actions.jsonl -> actions.1.jsonl (one old file kept)
STATE_MAX = 2_000_000  # state.json is trimmed to this before it is saved (save_state)
STATE_READ_MAX = 8 * STATE_MAX  # ORCH-3995: a bigger one is still read whole: limits and owned records stay
RULES_MAX = 200  # rule files read; more are ignored (a helper loop that writes rules can not grow it forever)


def base(root: Path) -> Path:
    d = Path(root) / ".orch" / "addons" / "monitor"
    for p in (Path(root) / ".orch", Path(root) / ".orch" / "addons", d):
        if p.is_symlink():
            raise RuntimeError(f"{p} is a symbolic link; Monitor does not use it. Remove it and try again.")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write(p: Path, text: str) -> None:
    from orch.procs import write_text_atomic

    write_text_atomic(p, text, prefix=".tmp-", suffix=p.suffix or ".json")


def read_json(p: Path, default=None, max_bytes: int = STATE_MAX):
    try:
        if p.is_symlink() or p.stat().st_size > max_bytes:
            return default
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):  # RecursionError: nested too deep to read (ORCH-3808)
        return default


def write_json(p: Path, data) -> None:
    _write(p, json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n")


# ---------------------------------------------------------------- state


def state(root: Path) -> dict:
    s = read_json(base(root) / "state.json", {}, STATE_READ_MAX)
    s = s if isinstance(s, dict) else {}
    for k in ("rules", "owned", "proposals", "actions", "pending_stops", "lowered", "kept_up"):
        if not isinstance(s.get(k), dict if k != "actions" else list):
            s[k] = {} if k != "actions" else []
    # a key the loop reads when it is there (a file fixed by hand, R1.3): the wrong shape counts as not there
    for k, shape in (("episodes", dict), ("alerts", dict), ("holds", dict), ("machine_stops", list)):
        if k in s and not isinstance(s[k], shape):
            del s[k]
    return s


def _state_text(s: dict) -> str:
    return json.dumps(s, indent=1, ensure_ascii=False, sort_keys=True) + "\n"


def trim_state(s: dict, cap: int = STATE_MAX) -> str:
    """The state as saved, at most `cap` bytes (ORCH-3995): what grows is cut first (the kept values of
    episodes that are not firing, then the oldest of those episodes, then the oldest proposals); hour limits,
    holds, owned programs and pending stops are never cut. Changes `s` in place; returns its text."""
    text = _state_text(s)
    if len(text.encode()) <= cap:
        return text
    eps = s["episodes"] if isinstance(s.get("episodes"), dict) else {}
    props = s["proposals"] if isinstance(s.get("proposals"), dict) else {}

    def when(d: dict, k: str, *fields: str) -> float:
        e = d.get(k) if isinstance(d.get(k), dict) else {}
        return next((float(e[f]) for f in fields if isinstance(e.get(f), (int, float))), 0.0)

    quiet = sorted(
        (k for k, e in eps.items() if isinstance(e, dict) and not e.get("firing")),
        key=lambda k: when(eps, k, "cleared_at", "since", "fired_at"),
    )
    for k in quiet:
        eps[k]["vals"] = (eps[k].get("vals") or [])[-3:]
    queues = [(eps, quiet), (props, sorted(props, key=lambda k: when(props, k, "made")))]
    for d, order in queues:
        while order and len((text := _state_text(s)).encode()) > cap:
            n = max(1, len(order) // 2)  # the older half at a time: a few rewrites, never one per entry
            for k in order[:n]:
                d.pop(k, None)
            del order[:n]
    return _state_text(s)


def save_state(root: Path, s: dict) -> None:
    _write(base(root) / "state.json", trim_state(s))


@contextlib.contextmanager
def state_lock(root: Path, wait: float = 10.0):
    """One writer of state.json at a time: the loop's tick and the CLI's read-change-save (a press, a dry run, a
    stop) wait for each other instead of overwriting each other's change (ORCH-3825). Yields False when it could not
    be had within `wait` seconds."""
    from orch.procs import file_lock

    with file_lock(base(root) / "state.lock", wait) as got:
        yield got


def save_now(root: Path, doc: dict) -> None:
    write_json(base(root) / "now.json", doc)
    touch_alive(root)


def touch_alive(root: Path) -> None:
    """ORCH-3906: the core counts the Monitor as running while .orch/run/monitor/alive is fresh, also a loop that
    `orch start` did not register (started by hand)."""
    from orch import runfiles

    with contextlib.suppress(OSError, RuntimeError):
        p = runfiles.run_dir(Path(root), "monitor") / "alive"
        p.touch()
        os.utime(p)


def drop_alive(root: Path) -> None:
    """The loop ends: no longer alive at once (not after the core's wait)."""
    with contextlib.suppress(OSError):
        (Path(root) / ".orch" / "run" / "monitor" / "alive").unlink()


def now_doc(root: Path) -> dict | None:
    d = read_json(base(root) / "now.json")
    return d if isinstance(d, dict) else None


# ---------------------------------------------------------------- samples (two capped tiers)


def _append_capped(p: Path, row: dict, keep: int) -> None:
    line = json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n"
    with open(p, "a", encoding="utf-8") as f:
        f.write(line)
    try:  # errors=replace: one damaged byte (a line cut by a crash) never stops the look
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    if len(lines) > keep * 1.2:  # compact only now and then: one rewrite per ~20% growth
        _write(p, "\n".join(lines[-keep:]) + "\n")


def add_sample(root: Path, row: dict, last: dict) -> None:
    """Append to the minute tier once a minute and the quarter tier once every 15 minutes. `last` (the loop's
    memory) holds the times of the last lines."""
    t = row["t"]
    b = base(root)
    if t - last.get("minute", 0) >= 60:
        _append_capped(b / "minutes.jsonl", row, MINUTES_KEEP)
        last["minute"] = t
    if t - last.get("quarter", 0) >= 900:
        _append_capped(b / "quarters.jsonl", row, QUARTERS_KEEP)
        last["quarter"] = t


def series(root: Path, span_s: int = 86400, tier: str | None = None) -> list[dict]:
    """Sample rows of the last span_s seconds, oldest first (the minute tier for a day or less, else quarters)."""
    tier = tier or ("minutes" if span_s <= 86400 else "quarters")
    p = base(root) / f"{tier}.jsonl"
    cut = time.time() - span_s
    out = []
    try:
        if p.is_symlink():
            return []
        with open(p, encoding="utf-8", errors="replace") as f:  # a damaged byte costs its line, not the page
            for line in f:
                with contextlib.suppress(ValueError):
                    r = json.loads(line)
                    if isinstance(r, dict) and isinstance(r.get("t"), (int, float)) and r["t"] >= cut:
                        out.append(r)
    except OSError:
        return []
    return out


# ---------------------------------------------------------------- audit


def audit(root: Path, entry: dict) -> None:
    """One line per action or try run. Program names only, never command lines; the secret hider runs over the
    text first (R5.2)."""
    b = base(root)
    p = b / "actions.jsonl"
    entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **entry}
    line = json.dumps(hide(entry), ensure_ascii=False, separators=(",", ":"))
    with contextlib.suppress(OSError):
        if p.exists() and p.stat().st_size > AUDIT_MAX:
            os.replace(p, b / "actions.1.jsonl")
    # best effort: a full disk (ENOSPC) or a locked file never aborts the tick before holds, limits and
    # pending stops are saved (ORCH-3825)
    with contextlib.suppress(OSError), open(p, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    from . import rulelines

    rulelines.record(root, entry)  # the one rules log (ORCH-4334); never raises


def hide(value):
    """Every text in an entry through the phone's secret hider (anything that looks like a key, token or password
    becomes [hidden]); numbers and keys stay."""
    if isinstance(value, dict):
        return {k: hide(v) for k, v in value.items()}
    if isinstance(value, list):
        return [hide(v) for v in value]
    if isinstance(value, str):
        try:
            from orch.phone_view import redact
        except ImportError:  # no core hider: Monitor stores program names only
            return value
        return redact(value)
    return value


def actions(root: Path, limit: int = 100, rule: str | None = None, ticket: str | None = None) -> list[dict]:
    """The newest audit entries first. An entry of a rule carries the rule's name when any line says it, also after
    the rule is gone (ORCH-6729: removing it writes its name)."""
    b = base(root)
    rows: list[dict] = []
    for name in ("actions.1.jsonl", "actions.jsonl"):
        p = b / name
        try:
            if p.is_symlink():
                continue
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                with contextlib.suppress(ValueError):
                    r = json.loads(line)
                    if isinstance(r, dict):
                        rows.append(r)
        except OSError:
            continue
    names = {str(r.get("rule")): r["title"] for r in rows if isinstance(r.get("title"), str) and r["title"]}
    for r in rows:
        if str(r.get("rule")) in names:
            r.setdefault("title", names[str(r.get("rule"))])
    if rule:
        rows = [r for r in rows if r.get("rule") == rule]
    if ticket:
        rows = [r for r in rows if r.get("ticket") == ticket]
    return list(reversed(rows))[: max(1, min(limit, 1000))]


# ---------------------------------------------------------------- rules on disk


def rules_dir(root: Path) -> Path:
    d = base(root) / "rules"
    if d.is_symlink():
        raise RuntimeError(f"{d} is a symbolic link; Monitor does not use it.")
    d.mkdir(exist_ok=True)
    return d


def builtin_overrides(root: Path) -> dict:
    d = read_json(base(root) / "builtin.json", {})
    return {k: v for k, v in d.items() if k in BUILTIN_IDS and isinstance(v, dict)} if isinstance(d, dict) else {}


def set_builtin(root: Path, rid: str, change: dict) -> None:
    d = builtin_overrides(root)
    d[rid] = {**d.get(rid, {}), **change}
    write_json(base(root) / "builtin.json", d)


def own_rules(root: Path) -> tuple[list[dict], list[dict]]:
    """(the rules added here, [{file, error}] for files that could not be used)."""
    good, bad = [], []
    files = sorted(rules_dir(root).glob("r_*.json"))[:RULES_MAX]
    for f in files:
        if f.is_symlink():
            bad.append({"file": f.name, "error": "a link; Monitor does not follow it"})
            continue
        try:
            r = validate(read_json(f))
            if r["id"] != f.stem:
                raise RuleError("The file name and the rule id differ.")
            if r["state"] == "on" and r["then"]["do"] in ACTS and r.get("allowed_hash") != content_hash(r):
                r["state"] = "trying"  # changed after the yes (or never had one): back to a try run
            good.append(r)
        except RuleError as e:
            bad.append({"file": f.name, "error": str(e)})
        except Exception:  # noqa: BLE001 - a wrong type validate() did not foresee: this file only, never the tick
            bad.append({"file": f.name, "error": "a value has the wrong type; Monitor skips this rule"})
    return good, bad


def save_rule(root: Path, rule: dict) -> None:
    write_json(rules_dir(root) / f"{rule['id']}.json", rule)


def remove_rule(root: Path, rid: str) -> bool:
    p = rules_dir(root) / f"{rid}.json"
    if p.is_symlink() or not p.is_file():
        return False
    p.unlink()
    return True


def all_rules(root: Path) -> tuple[list[dict], list[dict]]:
    from .rules import builtins

    own, bad = own_rules(root)
    return builtins(builtin_overrides(root), bad) + own, bad


def find_rule(root: Path, rid: str) -> dict | None:
    rules, _ = all_rules(root)
    return next((r for r in rules if r["id"] == rid), None)


# ---------------------------------------------------------------- alive while an action runs

BUSY_EVERY_S = 10


@contextlib.contextmanager
def busy(root: Path, every: float = BUSY_EVERY_S):
    """While an action runs (a cache prune may take minutes), say every few seconds that Monitor is alive, so
    before-start does not read the loop as stopped and lift every hold (also the full-disk one)."""
    p = base(root) / "busy.json"
    done = threading.Event()

    def say():
        with contextlib.suppress(OSError, RuntimeError):
            write_json(p, {"at": time.time(), "pid": os.getpid()})

    def beat():
        while not done.wait(every):
            say()

    say()  # at once, before the action starts

    t = threading.Thread(target=beat, name="monitor-busy", daemon=True)
    t.start()
    try:
        yield
    finally:
        done.set()
        t.join(timeout=5)
        with contextlib.suppress(OSError):
            p.unlink()


def busy_at(root: Path) -> float:
    """When a running action last said Monitor is alive (0: none runs)."""
    d = read_json(base(root) / "busy.json", {})
    at = d.get("at") if isinstance(d, dict) else None
    return float(at) if isinstance(at, (int, float)) else 0.0


# ---------------------------------------------------------------- the machine-wide action lock


@contextlib.contextmanager
def action_lock(root: Path, wait: float = 5.0):
    """One action at a time on this computer, across workspaces (two workspaces never act twice on one thing).
    The lock file lives in the user's orch folder."""
    from orch import addons
    from orch.procs import file_lock

    try:
        path = addons.home(Path(root)) / "monitor-action.lock"
    except Exception:  # noqa: BLE001 - no orch home: the workspace's own folder
        path = base(root) / "action.lock"
    with file_lock(path, wait) as got:
        yield got
