"""Other computers (ORCH-3578, concept §6 and §11.4; owner q9 + q13): the same numbers there, read over the access
the person already has. Nothing is installed on the other computer and nothing listens there (R5.1).

    ssh:<alias>     a Linux server or VM, through the person's own ~/.ssh/config and ssh-agent: host-key check on,
                    BatchMode (never a password prompt), 10 s to connect, 256 KB output cap. One fixed read-only
                    probe (LINUX_PROBE): /proc/loadavg, /proc/stat twice, /proc/meminfo, PSI, `df -kP`, `ps` with
                    program names only (no command lines leave the other computer).
    winvm:<clone>   a Windows VM clone through `winvm run` (its own access), only while `winvm ls` says it runs:
                    Monitor never starts a VM. One fixed read-only PowerShell probe (probes/windows.ps1).

Step 3 only reads. Rules on other computers can tell and suggest (production servers: warn and suggest only, owner
q13); stopping or cleaning there comes after step 2 (ORCH-3577) proved itself and a person allows it.

Credentials: none in Monitor's files. computers.json (gitignored, .orch/addons/monitor/) keeps a name, how it is
reached, server or VM, production yes/no. Errors pass the secret hider before they are kept (R5.2).
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from . import store
from .sample import GB, MIN_DISK_GB, Disk, Proc, Sample, parse_df, parse_meminfo, parse_ps

SCHEMA = "orch.monitor.computers/1"
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
RESERVED = ("this", "others")  # rule words: this computer / every added computer
ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,99}$")  # never a leading dash: never an ssh option
REACHES = ("ssh", "winvm")
KINDS = ("server", "vm")
MAX_COMPUTERS = 20
EVERY_S = 60  # one probe a minute per computer (concept §6)
CONNECT_S = 10
TIMEOUT_S = 25  # connect + the probe's own second + slow servers; a probe never runs longer
WINVM_TIMEOUT_S = 90  # winvm run copies the script into the guest first
OUT_CAP = 256 * 1024
WORKERS = 4
STALE_S = 5 * EVERY_S  # a look older than this shows no numbers
PROBES = Path(__file__).resolve().parent / "probes"

# The one command sent over SSH. Read-only, POSIX sh, no quotes inside (it travels as sh -c '<this>').
LINUX_PROBE = (
    "export LC_ALL=C; echo @@os; uname -s; echo @@cores; getconf _NPROCESSORS_ONLN 2>/dev/null || nproc; "
    "echo @@load; cat /proc/loadavg 2>/dev/null; echo @@stat; head -n 1 /proc/stat 2>/dev/null; sleep 1; "
    "head -n 1 /proc/stat 2>/dev/null; echo @@meminfo; cat /proc/meminfo 2>/dev/null; echo @@psi; "
    "cat /proc/pressure/memory 2>/dev/null; echo @@df; df -kP 2>/dev/null; echo @@ps; "
    "ps -eo pid=,ppid=,uid=,rss=,pcpu=,etime=,comm= 2>/dev/null; echo @@end"
)

_run = subprocess.run  # tests patch these names
_popen = subprocess.Popen


class ProbeError(RuntimeError):
    """A probe that gave no usable answer; the text is plain words (it shows on the computer's card)."""


# ---------------------------------------------------------------- the list of computers


def path(root: Path) -> Path:
    return store.base(root) / "computers.json"


def clean_entry(raw: object) -> dict:
    """A clean computer entry, or ValueError in plain words (R8.4)."""
    if not isinstance(raw, dict):
        raise ValueError("A computer is a JSON object with a name and how Monitor reaches it.")  # noqa: TRY004
    name = raw.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name) or name in RESERVED:
        raise ValueError("Name the computer with lowercase letters, digits and dashes (not 'this' or 'others').")
    reach = raw.get("reach")
    how, _, where = str(reach or "").partition(":")
    if how not in REACHES or not ALIAS_RE.match(where):
        raise ValueError(
            "Say how Monitor reaches it: ssh:<host from your ssh config> or winvm:<clone name> "
            "(letters, digits, dots, dashes)."
        )
    kind = raw.get("kind") or ("vm" if how == "winvm" else "server")
    if kind not in KINDS:
        raise ValueError('kind is "server" or "vm".')
    return {"name": name, "reach": f"{how}:{where}", "kind": kind, "production": bool(raw.get("production", False))}


def load(root: Path) -> tuple[list[dict], list[str]]:
    """(the computers, problems in plain words). A broken entry is skipped, never a crash."""
    data = store.read_json(path(root), {}) or {}
    out, bad, seen = [], [], set()
    listed = data.get("computers") if isinstance(data, dict) else None
    if listed is not None and not isinstance(listed, list):
        bad.append('computers.json: "computers" is a list of computers.')
    for raw in listed if isinstance(listed, list) else []:
        try:
            c = clean_entry(raw)
        except ValueError as e:
            bad.append(f"computers.json: {e}")
            continue
        if c["name"] in seen:
            continue
        seen.add(c["name"])
        out.append(c)
    return out[:MAX_COMPUTERS], bad


def save(root: Path, computers: list[dict]) -> None:
    store.write_json(path(root), {"schema": SCHEMA, "computers": computers})


@contextlib.contextmanager
def _editing(root: Path):
    """The file's own list as written (also entries load() skips: a person's entry with a typo is kept for them
    to fix), changed under a lock so two changes at once never lose one (ORCH-3995). Saved when the block ends."""
    from orch.procs import file_lock

    with file_lock(store.base(root) / "computers.lock", 10.0) as got:
        if not got:
            raise ValueError("Another change to the computers list is under way. Try again in a moment.")
        p = path(root)
        data = store.read_json(p, None)
        if data is None and p.exists():
            raise ValueError(f"{p.name} can't be read. Fix it by hand (or remove it), then try again.")
        if not isinstance(data, dict):
            data = {}
        entries = data.get("computers") if isinstance(data.get("computers"), list) else []
        yield entries
        store.write_json(p, {**data, "schema": SCHEMA, "computers": entries})


def add(root: Path, raw: dict) -> dict:
    c = clean_entry(raw)
    with _editing(root) as entries:
        have, _ = load(root)
        if any(x["name"] == c["name"] for x in have):
            raise ValueError(
                f"There is a computer {c['name']} already. Remove it first: orch monitor computer remove {c['name']}"
            )
        if len(have) >= MAX_COMPUTERS:
            raise ValueError(f"Monitor watches at most {MAX_COMPUTERS} other computers. Remove one first.")
        entries.append(c)
    return c


def remove(root: Path, name: str) -> bool:
    with _editing(root) as entries:
        keep = [x for x in entries if not (isinstance(x, dict) and x.get("name") == name)]
        gone = len(keep) != len(entries)
        entries[:] = keep
    return gone


# ---------------------------------------------------------------- running a fixed command with a cap


def _kill_all(p: subprocess.Popen) -> None:
    """End the command and what it started: `winvm` is a script, and its ssh keeps the output open after it."""
    if os.name != "nt":
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)  # start_new_session: the group id is the command's pid
    with contextlib.suppress(OSError):
        p.kill()


def run_capped(argv: list[str], timeout: float, cap: int = OUT_CAP) -> tuple[int, str, str]:
    """(exit code, stdout, stderr) of one fixed command: killed after `timeout` (exit -3), stdout cut at `cap` bytes
    (exit -2). stdin is closed: nothing ever waits for a typed password."""
    try:
        p = _popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=os.name != "nt",
        )
    except OSError as e:
        return -1, "", type(e).__name__
    late = threading.Event()

    def kill():
        late.set()
        _kill_all(p)

    timer = threading.Timer(timeout, kill)
    timer.start()
    err_box: list[bytes] = []
    t_err = threading.Thread(target=lambda: err_box.append(p.stderr.read(8192) if p.stderr else b""), daemon=True)
    t_err.start()
    try:
        out = p.stdout.read(cap + 1) if p.stdout else b""
        too_much = len(out) > cap
        if too_much:
            _kill_all(p)
        rc = p.wait()
    finally:
        timer.cancel()
        t_err.join(1)
        for f in (p.stdout, p.stderr):
            try:
                if f:
                    f.close()
            except OSError:
                pass
    if too_much:
        return -2, "", "The answer was too long."
    if late.is_set():
        return -3, "", "No answer in time."
    return rc, out.decode("utf-8", "replace"), (err_box[0] if err_box else b"").decode("utf-8", "replace")


def ssh_argv(alias: str) -> list[str]:
    exe = shutil.which("ssh") or "ssh"
    return [
        exe,
        "-o", "BatchMode=yes",
        "-o", f"ConnectTimeout={CONNECT_S}",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "LogLevel=ERROR",
        "-T",
        "--",
        alias,
        f"sh -c '{LINUX_PROBE}'",
    ]  # fmt: skip


def _short(err: str) -> str:
    line = next((x.strip() for x in reversed((err or "").splitlines()) if x.strip()), "")
    return str(store.hide(line))[:160]


def winvm_state(clone: str) -> str | None:
    """'running', 'stopped' (or any other word winvm gives), or None when winvm is not on this computer."""
    exe = shutil.which("winvm")
    if not exe:
        return None
    try:
        r = _run([exe, "ls"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    for line in (r.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == clone:
            return parts[1].lower()
    return "missing"


# ---------------------------------------------------------------- parsing what came back


def _sections(text: str) -> dict[str, str]:
    out: dict[str, list[str]] = {}
    cur = None
    for line in text.splitlines():
        if line.startswith("@@") and " " not in line.strip():
            cur = line.strip()[2:]
            out.setdefault(cur, [])
            continue
        if cur:
            out[cur].append(line)
    return {k: "\n".join(v) for k, v in out.items()}


def _finite(v) -> float | None:
    """A real number from a remote answer, or None: NaN, Infinity and non-numbers mean unknown (ORCH-3690)."""
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return None
    v = float(v)
    return v if math.isfinite(v) else None


def _cpu_between(stat: str) -> float | None:
    lines = [x for x in stat.splitlines() if x.startswith("cpu ")]
    if len(lines) < 2:
        return None

    def times(line):
        n = [float(x) for x in line.split()[1:]]
        return n[3] + (n[4] if len(n) > 4 else 0), sum(n[:8])

    (i0, t0), (i1, t1) = times(lines[0]), times(lines[1])
    if not all(math.isfinite(x) for x in (i0, t0, i1, t1)) or t1 <= t0:
        return None
    return round(max(0.0, min(100.0, 100.0 * (1 - (i1 - i0) / (t1 - t0)))), 1)


def parse_linux(text: str, t: float) -> Sample:
    """The answer of LINUX_PROBE -> a Sample (the same shape as this computer's). Raises ProbeError when the answer
    is cut or not the probe's."""
    s = _sections(text)
    if "end" not in s or "os" not in s:
        raise ProbeError("The computer's answer was cut off.")
    cores_txt = s.get("cores", "").strip().splitlines()
    cores = int(cores_txt[0]) if cores_txt and cores_txt[0].strip().isdigit() else 1
    ld = s.get("load", "").split()
    try:
        load = (float(ld[0]), float(ld[1]), float(ld[2])) if len(ld) >= 3 else None
    except ValueError:
        load = None
    if load is not None and not all(math.isfinite(x) for x in load):
        load = None
    total, avail, level, swap = parse_meminfo(s.get("meminfo", ""), s.get("psi", ""))
    procs = parse_ps(s.get("ps", ""))
    for p in procs:
        p.args = ""  # names only (comm): nothing else is kept
    return Sample(
        t=t,
        cores=cores,
        cpu_pct=_cpu_between(s.get("stat", "")),
        load=load,
        memory_total_gb=total,
        memory_available_gb=avail,
        pressure_level=level,
        swap_used_gb=swap,
        disks=parse_df(s.get("df", "")),
        procs=procs,
    )


def _as_list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]  # PowerShell gives one object, not a list of one


def parse_windows(text: str, t: float) -> Sample:
    """The answer of probes/windows.ps1 (one `@@json {...}` line) -> a Sample."""
    line = next((x for x in reversed(text.splitlines()) if x.startswith("@@json ")), None)
    if line is None:
        raise ProbeError("The computer's answer was cut off.")
    try:
        j = json.loads(line[7:])
    except ValueError:
        raise ProbeError("The computer's answer could not be read.") from None
    if not isinstance(j, dict) or j.get("schema") != "orch.monitor.probe.windows/1":
        raise ProbeError("The computer's answer could not be read.")

    def num(k):
        return _finite(j.get(k))

    kb = 1024**2
    total, free = num("memory_total_kb"), num("memory_free_kb")
    st, sf = num("swap_total_kb"), num("swap_free_kb")
    disks = []
    for v in _as_list(j.get("volumes")):
        if not isinstance(v, dict) or not re.fullmatch(r"[A-Za-z]", str(v.get("letter", ""))):
            continue
        size, rem = _finite(v.get("size")), _finite(v.get("free"))
        if size is None or rem is None or size < MIN_DISK_GB * GB:
            continue
        letter = str(v["letter"]).upper()
        disks.append(
            Disk(
                id="main" if letter == "C" else f"{letter.lower()}",
                mount=f"{letter}:\\",
                label=f"{letter}:",
                external=str(v.get("type", "")).lower() not in ("fixed", "3"),
                total_gb=size / GB,
                free_gb=rem / GB,
            )
        )
    procs = []
    for p in _as_list(j.get("procs")):
        if isinstance(p, dict) and isinstance(p.get("pid"), int):
            ws = _finite(p.get("ws")) or 0
            procs.append(Proc(p["pid"], 0, None, round(ws / 1024**2, 1), 0.0, None, str(p.get("name", ""))[:80]))
    cores = j.get("cores") if isinstance(j.get("cores"), int) and j["cores"] > 0 else 1
    return Sample(
        t=t,
        cores=cores,
        cpu_pct=num("cpu_pct"),
        load=None,  # Windows has no load average
        memory_total_gb=total / kb if total else None,
        memory_available_gb=free / kb if free is not None else None,
        pressure_level=None,
        swap_used_gb=(st - sf) / kb if st is not None and sf is not None else None,
        disks=disks,
        procs=procs,
    )


# ---------------------------------------------------------------- one look at one computer


def probe(c: dict, now: float | None = None) -> dict:
    """One look: {"name", "at", "state": up|down|stopped, "sample"?, "error"?}. Never raises."""
    now = time.time() if now is None else now
    how, _, where = c["reach"].partition(":")
    look: dict = {"name": c["name"], "at": now}
    try:
        if how == "winvm":
            st = winvm_state(where)
            if st is None:
                raise ProbeError("winvm is not on this computer.")
            if st != "running":
                look.update(state="stopped", error=f"The VM is {st}; Monitor never starts it.")
                return look
            exe = shutil.which("winvm") or "winvm"
            rc, out, err = run_capped([exe, "run", where, str(PROBES / "windows.ps1")], WINVM_TIMEOUT_S)
            if rc != 0 and "@@json " not in out:
                raise ProbeError(_short(err) or "The VM did not answer.")
            look.update(state="up", sample=parse_windows(out, now), os="Windows")
            return look
        if not shutil.which("ssh"):
            raise ProbeError("ssh is not on this computer.")
        rc, out, err = run_capped(ssh_argv(where), TIMEOUT_S)
        if rc != 0:
            raise ProbeError(_short(err) or "It did not answer over SSH.")
        smp = parse_linux(out, now)
        os_name = (_sections(out).get("os", "").strip().splitlines() or ["Linux"])[0][:20]
        look.update(state="up", sample=smp, os={"Darwin": "macOS"}.get(os_name, os_name))
        return look
    except ProbeError as e:
        look.update(state="down", error=str(store.hide(str(e)))[:200])
        return look
    except Exception as e:  # noqa: BLE001 - a broken answer is a down computer, never a crash of the loop
        look.update(state="down", error=f"The answer could not be read ({type(e).__name__}).")
        return look


# ---------------------------------------------------------------- the looks, kept between ticks


def look_to_dict(look: dict) -> dict:
    """What remote.json keeps: numbers and disks, never the process table (only its size)."""
    d = {k: v for k, v in look.items() if k != "sample"}
    s = look.get("sample")
    if s is not None:
        d["sample"] = {
            "t": s.t,
            "cores": s.cores,
            "cpu_pct": s.cpu_pct,
            "load": list(s.load) if s.load else None,
            "memory_total_gb": s.memory_total_gb,
            "memory_available_gb": s.memory_available_gb,
            "pressure_level": s.pressure_level,
            "swap_used_gb": s.swap_used_gb,
            "disks": [{**x.to_dict(), "total_gb": x.total_gb, "free_gb": x.free_gb} for x in s.disks],
            "processes": len(s.procs),
        }
    return d


def look_from_dict(d: dict) -> dict:
    look = {k: v for k, v in d.items() if k != "sample"}
    s = d.get("sample")
    if isinstance(s, dict):
        try:
            look["sample"] = Sample(
                t=float(s["t"]),
                cores=int(s.get("cores") or 1),
                cpu_pct=s.get("cpu_pct"),
                load=tuple(s["load"]) if s.get("load") else None,
                memory_total_gb=s.get("memory_total_gb"),
                memory_available_gb=s.get("memory_available_gb"),
                pressure_level=s.get("pressure_level"),
                swap_used_gb=s.get("swap_used_gb"),
                disks=[
                    Disk(x["id"], x["mount"], x["label"], bool(x["external"]), x["total_gb"], x["free_gb"])
                    for x in s.get("disks") or []
                ],
                procs=[],
            )
            look["processes"] = s.get("processes")
        except (KeyError, TypeError, ValueError):
            look.pop("sample", None)
    return look


def saved(root: Path) -> dict:
    data = store.read_json(store.base(root) / "remote.json", {}) or {}
    return {n: look_from_dict(d) for n, d in (data.get("looks") or {}).items() if isinstance(d, dict)}


def recent(root: Path, now: float) -> dict:
    """The saved looks that still count (not older than STALE_S)."""
    return {n: x for n, x in saved(root).items() if isinstance(x.get("at"), (int, float)) and now - x["at"] <= STALE_S}


def save_looks(root: Path, looks: dict) -> None:
    store.write_json(store.base(root) / "remote.json", {"looks": {n: look_to_dict(x) for n, x in looks.items()}})


class Board:
    """The other computers' last looks. The loop never waits for a slow computer: probes run in a few worker
    threads (each bounded by its own timeout), and a finished one is picked up by the next tick. No process is
    ever started again by itself (ORCH-2372): one probe per computer at a time, at most one a minute."""

    def __init__(self, probe_fn=None, every_s: int = EVERY_S):
        self.probe_fn = probe_fn or probe
        self.every_s = every_s
        self.looks: dict[str, dict] = {}
        self.pending: dict[str, Future] = {}
        self.next_at: dict[str, float] = {}
        self.before: dict[str, dict] = {}  # the looks saved before this loop started: last_seen and down_since go on
        self._pool: ThreadPoolExecutor | None = None

    def _collect(self, wait: bool) -> bool:
        changed = False
        for name, f in list(self.pending.items()):
            if not (wait or f.done()):
                continue
            try:
                look = f.result(timeout=WINVM_TIMEOUT_S + 5 if wait else 0)
            except Exception:  # noqa: BLE001
                look = {"name": name, "at": time.time(), "state": "down", "error": "The look failed."}
            prev = self.looks.get(name) or self.before.get(name) or {}
            if look.get("state") == "up":
                look["last_seen"] = look["at"]
            elif prev.get("last_seen"):
                look["last_seen"] = prev["last_seen"]
            if look.get("state") == "down":  # the first look without an answer, kept until it answers (ORCH-4922)
                look["down_since"] = prev.get("down_since") or look["at"]
            self.looks[name] = look
            self.pending.pop(name, None)
            changed = True
        return changed

    def refresh(self, computers: list[dict], now: float, wait: bool = False) -> bool:
        """Pick up finished looks, start the ones that are due. True when a look changed."""
        names = {c["name"] for c in computers}
        changed = self._collect(False)
        self.before = {n: x for n, x in self.before.items() if n in names}
        for n in [n for n in self.looks if n not in names]:
            self.looks.pop(n)
            changed = True
        for c in computers:
            n = c["name"]
            if n in self.pending or now < self.next_at.get(n, 0):
                continue
            if self._pool is None:
                self._pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="monitor-probe")
            self.pending[n] = self._pool.submit(self.probe_fn, c, now)
            self.next_at[n] = now + self.every_s
        if wait:
            changed = self._collect(True) or changed
        return changed

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None


def doc_entry(c: dict, look: dict | None, history: list, now: float) -> dict:
    """One computer in orch.monitor.status/1, the same shape as this computer's (+ kind, reach, production, may)."""
    from .api import iso
    from .targets import days_to_full

    look = look or {"state": "unknown"}
    if look.get("at") and now - look["at"] > STALE_S:  # an old look (the loop does not run): no numbers as if live
        look = {k: v for k, v in look.items() if k != "sample"} | {
            "state": "unknown",
            "error": "Not looked at lately: Monitor's loop does not run. Start it: orch monitor start",
        }
    s = look.get("sample") if look.get("state") == "up" else None
    entry: dict = {
        "id": c["name"],
        "name": c["name"],
        "kind": c["kind"],
        "reach": c["reach"],
        "production": c["production"],
        "may": "tell",  # step 3 reads only: rules warn and suggest on every other computer
        "os": look.get("os") or ("Windows" if c["reach"].startswith("winvm:") else None),
        "up": s is not None,
        "state": look.get("state", "unknown"),
        "last_seen": iso(look.get("last_seen")),
        "checked_at": iso(look.get("at")),
    }
    if look.get("state") == "down" and look.get("down_since"):
        entry["down_since"] = iso(look["down_since"])
    if look.get("error"):
        entry["problem"] = look["error"]
    if s is None:
        entry.update(four={"cpu_pct": None, "memory_pct": None, "disk_free_gb": None, "days_to_full": None,
                           "helpers": None}, details={}, disks=[])  # fmt: skip
        return entry
    disks = [
        {
            **d.to_dict(),
            "orch": False,
            "days_to_full": days_to_full(history, f"{c['name']}/{d.id}", d.free_gb, now, d.free_pct),
        }
        for d in s.disks
    ]
    main = next((d for d in disks if d["id"] == "main"), disks[0] if disks else None)
    entry["four"] = {
        "cpu_pct": s.cpu_pct,
        "memory_pct": s.memory_pct,
        "disk_free_gb": main["free_gb"] if main else None,
        "days_to_full": main["days_to_full"] if main else None,
        "helpers": None,
    }
    entry["details"] = {
        "cores": s.cores,
        "load": list(s.load) if s.load else None,
        "load_per_core": s.load_per_core,
        "memory_total_gb": round(s.memory_total_gb, 1) if s.memory_total_gb else None,
        "memory_available_gb": round(s.memory_available_gb, 1) if s.memory_available_gb is not None else None,
        "pressure_level": s.pressure_level,
        "swap_gb": round(s.swap_used_gb, 2) if s.swap_used_gb is not None else None,
        "processes": look["processes"] if isinstance(look.get("processes"), int) else len(s.procs),
    }
    entry["disks"] = disks
    return entry
