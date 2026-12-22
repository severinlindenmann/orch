"""The spend of a live session on a model gateway (ORCH-4376), counted while it runs.

A live session prints no result line per turn, so its spend comes from the conversation file the tool keeps
(adapter session.transcript, the same files core usage.py reads): every assistant message's tokens at orch's
price list, its helpers' (subagents') files included. The live wrapper reads them every minute from the
offset it kept (only new whole lines) and writes what came in since the last look as one row of the spend
log (keystart.write_spend):

  "<run>:live"     written at the start with usd null (spend unknown, never 0), then 0 once anything was
                   counted, so the session's spend is never left unknown when it was read
  "<run>:live<n>"  the dollars (and tokens) of one look, only when something came in

Each row holds only what came in since the last look, so a limit period that starts while the session runs
counts the right part. A message that is written in several lines counts once (its last usage).
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
from pathlib import Path

from orch import adapters, keystart, usage

SECONDS = 60.0  # one look a minute
CHECK_EVERY = 10  # the account is asked at least every this many looks, also when nothing new came in
READ_MAX = 8 * 1024 * 1024  # most bytes read from one file in one look; the rest at the next look


def interval() -> float:
    """Seconds between two looks: a minute; tests set ORCH_LIVE_SPEND_SECONDS (never under 0.2)."""
    try:
        return max(0.2, float(os.environ.get("ORCH_LIVE_SPEND_SECONDS") or SECONDS))
    except ValueError:
        return SECONDS


class Meter:
    """Counts one live session's spend from its conversation files. Holds no key: the tool's home folder is
    worked out once from the agent's environment and only the paths are kept."""

    def __init__(
        self, root: Path, tid: str, run: str, name: str, credit: dict, env: dict, work: Path, sessions=()
    ):
        self.root, self.tid, self.run, self.name, self.credit = Path(root), tid, run, name, credit
        self.work = Path(work)
        # the folder the tool writes to (its home and config-folder setting), never the rest of env
        t = {}
        with contextlib.suppress(Exception):
            t = (adapters.load(name, root).get("session") or {}).get("transcript") or {}
        keep = {"HOME", t.get("dir_env") or ""}
        self._env = {k: v for k, v in env.items() if k in keep}
        self.offsets: dict[str, int] = {}
        self.begin: dict[str, int] = {}  # where each file stood when its conversation was added (never moves)
        self.msgs: dict[tuple[str, str], tuple[float, int, bool]] = {}  # (file, message id) -> last usage
        self.sessions: list[str] = []
        self.found = False  # a conversation file of this session was found
        self.written_usd = 0.0
        self.written_tokens = 0
        self.written_unpriced = 0
        self.rows = 0
        self.lock = threading.Lock()  # the minute's look and the last look at the end never overlap
        self.counted = False  # "<run>:live" says 0 (not unknown) since the first count
        for s in sessions:
            self.add_session(s, at_start=True)

    def add_session(self, sid: str | None, at_start: bool = False) -> None:
        """A conversation id of this session. Its files that are already there count only from where they
        end now: at the start that is a continued conversation; an id seen only later (the ticket's) may be
        an older conversation, never billed to this session again. at_start: the session's own id, whose
        files that appear later count from their first line."""
        if not sid or sid in self.sessions:
            return
        self.sessions.append(sid)
        for f in self._files(sid):
            with contextlib.suppress(OSError):
                self.offsets[str(f)] = self.begin[str(f)] = f.stat().st_size

    def _files(self, sid: str) -> list[Path]:
        main = adapters.transcript_path(self.name, sid, self.root, self._env, self.work)
        if main is None:
            return []
        out = [main] if main.is_file() else []
        sub = main.parent / sid / "subagents"
        if sub.is_dir():
            out.extend(sorted(p for p in sub.glob("*.jsonl") if p.is_file()))
        return out

    def _read(self, f: Path) -> None:
        key = str(f)
        start = self.offsets.get(key, 0)
        try:
            size = f.stat().st_size
            if size < start:  # written anew: read it from the start (its messages count once by id)
                start = 0
            with f.open("rb") as fh:
                fh.seek(start)
                chunk = fh.read(min(size - start, READ_MAX))
        except OSError:
            return
        whole = chunk.rfind(b"\n") + 1  # a line still being written is read at the next look
        if not whole and len(chunk) >= READ_MAX:
            whole = len(chunk)  # one line longer than a look reads (a picture): passed over, not stuck on
        self.offsets[key] = start + whole
        anon = 0
        for line in chunk[:whole].decode("utf-8", errors="replace").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("type") != "assistant":
                continue
            m = d.get("message")
            u = m.get("usage") if isinstance(m, dict) else None
            if not isinstance(u, dict):
                continue
            mid = m.get("id")
            if not isinstance(mid, str) or not mid:
                anon += 1
                mid = f"_anon{start}-{anon}"
            plain, write = usage._n(u, "input_tokens"), usage._n(u, "cache_creation_input_tokens")
            read, out = usage._n(u, "cache_read_input_tokens"), usage._n(u, "output_tokens")
            priced = usage.price(m.get("model")) is not None
            cost = usage._cost(m.get("model"), plain, write, read, out)
            self.msgs[(key, mid)] = (cost, plain + write + read + out, priced)

    def totals(self) -> tuple[float, int, int]:
        """(dollars, tokens of models with a price, tokens of models orch has no price for) so far."""
        usd = sum(c for c, _, p in self.msgs.values() if p)
        tokens = sum(t for _, t, p in self.msgs.values() if p)
        return usd, tokens, sum(t for _, t, p in self.msgs.values() if not p)

    def start(self) -> None:
        """The session's first row: spend unknown until it is read (raises OSError when it cannot be written:
        a paid session that cannot be counted never starts)."""
        keystart.write_spend(self.root, f"{self.run}:live", self.tid, self.credit, None)
        self.save()

    def save(self) -> None:
        """What `finish` needs once the wrapper is gone: names and paths, never a key."""
        from orch import net

        net.write_json(
            _state_path(self.root, self.run),
            {
                "ticket": self.tid,
                "agent": self.name,
                "account": self.credit["account"],
                "work": str(self.work),
                "env": self._env,
                "sessions": self.sessions,
                "begin": self.begin,
            },
        )

    def look(self, sessions=()) -> float:
        """Read what came in, write it as one row (tokens of a model with no price as a row of unknown
        dollars, never 0); returns the dollars of this look."""
        with self.lock:
            return self._look(sessions)

    def _look(self, sessions) -> float:
        known = len(self.sessions)
        for s in sessions:
            self.add_session(s)
        if len(self.sessions) != known:
            with contextlib.suppress(OSError):
                self.save()
        for sid in self.sessions:
            for f in self._files(sid):
                self.found = True
                self._read(f)
        usd, tokens, unpriced = self.totals()
        d_usd, d_tok = round(usd - self.written_usd, 6), tokens - self.written_tokens
        if self.found and not self.counted:
            keystart.write_spend(self.root, f"{self.run}:live", self.tid, self.credit, 0.0)
            self.counted = True
        if d_usd > 0 or d_tok > 0:
            self.rows += 1
            row = f"{self.run}:live{self.rows}"
            keystart.write_spend(self.root, row, self.tid, self.credit, max(d_usd, 0.0), d_tok or None)
            self.written_usd, self.written_tokens = max(usd, self.written_usd), tokens
        if unpriced > self.written_unpriced:
            self.rows += 1
            row = f"{self.run}:live{self.rows}"
            keystart.write_spend(
                self.root, row, self.tid, self.credit, None, unpriced - self.written_unpriced
            )
            self.written_unpriced = unpriced
        return max(d_usd, 0.0)

    def turns(self) -> list[dict]:
        """The session as keystart.end_line counts it: one step, its dollars, or unknown when no
        conversation file was found."""
        if not self.found:
            return [{"usd": None, "tokens": None}]
        usd, tokens, unpriced = self.totals()
        out = [{"usd": round(usd, 6), "tokens": tokens or None}] if tokens or not unpriced else []
        return out + ([{"usd": None, "tokens": unpriced}] if unpriced else [])

    def catch_up(self) -> None:
        """Before the last look of a session whose wrapper is gone: what the spend log holds of it already
        and every line its files got since the start, so that look writes only what is missing."""
        head = f"{self.run}:live"
        with contextlib.suppress(OSError):
            for line in keystart._log_path(self.root).read_text(encoding="utf-8").splitlines():
                if head not in line:
                    continue
                with contextlib.suppress(ValueError, TypeError, AttributeError):
                    row = json.loads(line)
                    rid, usd, tokens = str(row.get("id")), row.get("usd"), int(row.get("tokens") or 0)
                    if rid == head:
                        self.counted = usd is not None
                    elif rid.startswith(head):
                        self.rows = max(self.rows, int(rid[len(head) :]))
                        if usd is None:
                            self.written_unpriced += tokens
                        else:
                            self.written_usd += float(usd)
                            self.written_tokens += tokens
        for sid in self.sessions:
            for f in self._files(sid):
                at = None
                while at != self.offsets.get(str(f)):  # READ_MAX at a time
                    at = self.offsets.get(str(f))
                    self._read(f)


def _state_path(root: Path, run: str) -> Path:
    from orch import runs

    return runs.run_dir(root) / f"spend-{run}.json"


def forget(root: Path, run: str) -> None:
    """The session's end is counted and said: nothing is left to finish."""
    with contextlib.suppress(OSError):
        _state_path(root, run).unlink(missing_ok=True)


def finish(root: Path, run: str) -> None:
    """ORCH-4850: orch ended a live session (Stop, idle, a finished ticket): its wrapper went with the
    terminal, before its own last look. Called once its processes are gone: count what came in since that look and write
    the ticket's line. Nothing to do when the wrapper did it itself, or for a session on no key."""
    from orch import net, runs

    d = net.read_json(_state_path(root, run), None)
    if not isinstance(d, dict):
        return
    m = Meter(root, d["ticket"], run, d["agent"], {"account": d["account"]}, d["env"], Path(d["work"]))
    m.sessions, m.begin = list(d["sessions"]), dict(d["begin"])
    m.offsets = dict(m.begin)
    m.catch_up()
    runs._live_spend_end(root, d["ticket"], d["agent"], m.credit, m)
