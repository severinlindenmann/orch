"""Local collectors: one Sample of this computer (processor, memory, load, every disk, the process table).

Standard library and the system's own read-only tools only (`ps`, `df`, `sysctl`, `vm_stat`, /proc, Windows API):
no extra package to install (R8.5), no admin rights. Pure data: nothing here writes or signals. A collector that
cannot read something leaves that number None; the rules then skip it (never a false alarm on a missing number).

Command lines of processes are read only to match patterns in memory: a Sample keeps the program name, never its
arguments or environment (concept §10: no command lines stored).
"""

from __future__ import annotations

import contextvars
import ctypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

GB = 1024**3
WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"
MIN_DISK_GB = 1.0  # smaller volumes (system helpers, mounted images) are not disks a person thinks of
FILE_EVENTS = re.compile(r"/System/Library/\S*/fseventsd$")  # the system's own, never a program of that name elsewhere
_run = subprocess.run  # tests patch this name


@dataclass
class Proc:
    pid: int
    ppid: int
    uid: int | None
    rss_mb: float
    cpu: float
    age_s: float | None
    name: str
    args: str = field(default="", repr=False)  # in memory only, never stored or sent


@dataclass
class Disk:
    id: str
    mount: str
    label: str
    external: bool
    total_gb: float
    free_gb: float
    device: str = ""

    @property
    def free_pct(self) -> float:
        return round(100.0 * self.free_gb / self.total_gb, 1) if self.total_gb else 0.0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "mount": self.mount,
            "label": self.label,
            "external": self.external,
            "total_gb": round(self.total_gb, 1),
            "free_gb": round(self.free_gb, 1),
            "free_pct": self.free_pct,
        }


@dataclass
class Sample:
    t: float
    cores: int
    cpu_pct: float | None
    load: tuple[float, float, float] | None
    memory_total_gb: float | None
    memory_available_gb: float | None
    pressure_level: str | None  # normal | warn | critical (macOS, Linux PSI); None when the OS says nothing
    swap_used_gb: float | None
    disks: list[Disk]
    procs: list[Proc]
    errors: list[str] = field(default_factory=list)  # system tools that did not answer in this look's time budget
    procs_ok: bool = True  # False: the program list could not be read (ps failed or took too long), not "none run"

    @property
    def memory_pct(self) -> float | None:
        """Memory pressure as a percent: the part of memory that is NOT available (cache and inactive pages count
        as available, like Activity Monitor's pressure and Linux MemAvailable). Never plain "used"."""
        if not self.memory_total_gb or self.memory_available_gb is None:
            return None
        return round(max(0.0, min(100.0, 100.0 * (1 - self.memory_available_gb / self.memory_total_gb))), 1)

    @property
    def file_events_gb(self) -> float | None:
        """Memory of fseventsd, the macOS service that notes file changes (ORCH-6815). None where there is none."""
        held = [p.rss_mb for p in self.procs if FILE_EVENTS.match(p.args)]
        return round(max(held) / 1024, 2) if held else None

    @property
    def load_per_core(self) -> float | None:
        return round(self.load[0] / max(1, self.cores), 2) if self.load else None


# ---------------------------------------------------------------- tools


TICK_BUDGET_S = 20.0  # all probes of one look together (a hung `df` or `ps` never stalls the loop)
_budget: contextvars.ContextVar = contextvars.ContextVar("monitor_budget", default=None)
_stuck: dict[str, threading.Thread] = {}  # a probe that did not come back: not started again while it hangs


class Budget:
    """The time one look may spend on system tools, and what went wrong with them (shown as a problem)."""

    def __init__(self, seconds: float):
        self.end = time.monotonic() + seconds
        self.errors: list[str] = []

    def left(self) -> float:
        return self.end - time.monotonic()


def _bounded(name: str, fn, timeout: float):
    """fn() in a helper thread, given up after `timeout` (+ a short grace): a tool stuck in the kernel (a dead network
    disk under `df`) can not be killed, so waiting for it would stall the loop. TimeoutExpired when it did not come
    back; the thread is remembered in _stuck so there is never more than one per tool."""
    box: dict = {}

    def work():
        try:
            box["r"] = fn()
        except BaseException as e:  # noqa: BLE001 - handed to the caller
            box["e"] = e

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(timeout + 0.5)
    if t.is_alive():
        _stuck[name] = t
        raise subprocess.TimeoutExpired(name, timeout)
    if "e" in box:
        raise box["e"]
    return box["r"]


# df ends with 1 when one mount can not be read (a network disk that went away, a folder it may not look into)
# and still lists every other disk: its lines count either way
_LISTS_ON_ERROR = ("df",)


def _out(argv: list[str], timeout: float = 10) -> str:
    """stdout of a fixed system tool, '' when it is missing, fails or takes too long. C locale: stable numbers.
    Inside a look's time budget (`take`) the timeout is what is left of it, and a tool that does not answer in time
    is noted in the budget's errors."""
    exe = argv[0] if os.path.isabs(argv[0]) else shutil.which(argv[0], path="/usr/sbin:/usr/bin:/bin:/sbin")
    if not exe:
        return ""
    name = os.path.basename(exe)
    b = _budget.get()
    if b is not None:
        if b.left() <= 0:
            b.errors.append(f"{name} was skipped: this look's {TICK_BUDGET_S:g} s for system tools was used up")
            return ""
        timeout = min(timeout, b.left())
    prev = _stuck.get(name)
    if prev is not None:
        if prev.is_alive():
            if b is not None:
                b.errors.append(f"{name} has not finished since an earlier look")
            return ""
        _stuck.pop(name, None)
    try:
        r = _bounded(
            name,
            lambda: _run(
                [exe, *argv[1:]],
                capture_output=True,
                text=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                env={**os.environ, "LC_ALL": "C", "LANG": "C"},
                check=False,
            ),
            timeout,
        )
    except subprocess.TimeoutExpired:
        if b is not None:
            b.errors.append(f"{name} did not answer in {timeout:.0f} s")
        return ""
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout if r.returncode == 0 or name in _LISTS_ON_ERROR else ""


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


# ---------------------------------------------------------------- processor


ONE_SHOT_WAIT_S = 0.25


class CpuMeter:
    """Processor busy in percent between two reads (Linux /proc/stat, Windows GetSystemTimes). macOS has no cheap
    counter without a native module: there it is the sum of the process table's %CPU over the cores (what `top`
    shows), capped at 100."""

    def __init__(self):
        self._prev: tuple[float, float] | None = None

    def _times(self) -> tuple[float, float] | None:
        """(idle, total) since boot, or None."""
        if WINDOWS:
            ft = [ctypes.c_ulonglong() for _ in range(3)]
            try:
                if not ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(x) for x in ft)):
                    return None
            except (AttributeError, OSError):
                return None
            idle, kernel, user = (x.value for x in ft)
            return float(idle), float(kernel + user)  # kernel time includes idle time
        line = _read("/proc/stat").splitlines()[:1]
        if not line or not line[0].startswith("cpu "):
            return None
        nums = [float(x) for x in line[0].split()[1:]]
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)  # idle + iowait
        return idle, sum(nums[:8])

    def _from_table(self) -> bool:
        return MAC or (not WINDOWS and not os.path.exists("/proc/stat"))

    def prime(self) -> None:
        """A first read of the counters (Linux, Windows), so the next read has something to compare with."""
        if not self._from_table():
            self._prev = self._times()

    def read_now(self, procs: list[Proc], cores: int) -> float | None:
        """One look without the loop (ORCH-3995: the first read of a new meter was always None on Linux and
        Windows, so a dry run never saw a cpu_pct rule): primed before, and read once more after a short wait
        when the counters had not moved yet."""
        v = self.read(procs, cores)
        if v is None and not self._from_table() and self._prev is not None:
            time.sleep(ONE_SHOT_WAIT_S)
            v = self.read(procs, cores)
        return v

    def read(self, procs: list[Proc], cores: int) -> float | None:
        if self._from_table():
            if not procs:
                return None
            return round(min(100.0, sum(p.cpu for p in procs) / max(1, cores)), 1)
        now = self._times()
        if now is None:
            return None
        prev, self._prev = self._prev, now
        if prev is None or now[1] <= prev[1]:
            return None
        return round(max(0.0, min(100.0, 100.0 * (1 - (now[0] - prev[0]) / (now[1] - prev[1])))), 1)


def load() -> tuple[float, float, float] | None:
    try:
        a, b, c = os.getloadavg()
        return round(a, 2), round(b, 2), round(c, 2)
    except (AttributeError, OSError):  # Windows has no load average
        return None


# ---------------------------------------------------------------- memory


def memory() -> tuple[float | None, float | None, str | None, float | None]:
    """(total GB, available GB, pressure level, swap used GB)."""
    if WINDOWS:
        return _memory_windows()
    if MAC:
        return _memory_mac()
    return parse_meminfo(_read("/proc/meminfo"), _read("/proc/pressure/memory"))


def parse_meminfo(text: str, psi: str = "") -> tuple[float | None, float | None, str | None, float | None]:
    kb = {}
    for line in text.splitlines():
        k, _, v = line.partition(":")
        parts = v.split()
        if parts and parts[0].isdigit():
            kb[k.strip()] = int(parts[0])
    total = kb.get("MemTotal")
    avail = kb.get("MemAvailable")
    if avail is None and total is not None:
        avail = kb.get("MemFree", 0) + kb.get("Cached", 0) + kb.get("Buffers", 0)
    swap = (kb["SwapTotal"] - kb.get("SwapFree", 0)) if "SwapTotal" in kb else None
    level = None
    m = re.search(r"some avg10=([0-9.]+)", psi)
    if m:  # Linux PSI: share of time some task waited for memory in the last 10 s
        v = float(m.group(1))
        level = "critical" if v >= 40 else "warn" if v >= 10 else "normal"
    g = 1024**2
    return (
        total / g if total else None,
        avail / g if avail is not None else None,
        level,
        swap / g if swap is not None else None,
    )


def parse_mac_memory(sysctl: str) -> tuple[float | None, float | None, str | None, float | None]:
    """`sysctl -n hw.memsize kern.memorystatus_level kern.memorystatus_vm_pressure_level vm.swapusage`."""
    lines = sysctl.strip().splitlines()
    total = avail = swap = None
    level = None
    if lines and lines[0].strip().isdigit():
        total = int(lines[0]) / GB
    if len(lines) > 1 and lines[1].strip().isdigit() and total:
        avail = total * int(lines[1]) / 100.0  # memorystatus_level: percent of memory available
    if len(lines) > 2 and lines[2].strip().isdigit():
        level = {1: "normal", 2: "warn", 4: "critical"}.get(int(lines[2]))
    if len(lines) > 3:
        m = re.search(r"used = ([0-9.]+)([MG])", lines[3])
        if m:
            swap = float(m.group(1)) / (1024 if m.group(2) == "M" else 1)
    return total, avail, level, swap


def _memory_mac():
    return parse_mac_memory(
        _out(
            [
                "sysctl",
                "-n",
                "hw.memsize",
                "kern.memorystatus_level",
                "kern.memorystatus_vm_pressure_level",
                "vm.swapusage",
            ]
        )
    )


def _memory_windows():
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    s = MEMORYSTATUSEX()
    s.dwLength = ctypes.sizeof(s)
    try:
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
            return None, None, None, None
    except (AttributeError, OSError):
        return None, None, None, None
    swap = max(0, (s.ullTotalPageFile - s.ullAvailPageFile) - (s.ullTotalPhys - s.ullAvailPhys))
    return s.ullTotalPhys / GB, s.ullAvailPhys / GB, None, swap / GB


# ---------------------------------------------------------------- disks

_SKIP_MOUNTS = ("/System/", "/private/", "/dev", "/proc", "/sys", "/run/user", "/snap/", "/boot", "/var/lib/")
_EXTERNAL = ("/Volumes/", "/media/", "/mnt/", "/run/media/")


def parse_df(text: str) -> list[Disk]:
    """`df -kP` (POSIX): every real disk once. Mounted system helpers, images and pseudo file systems are left out;
    disks under /Volumes, /media, /mnt and /run/media count as external."""
    out: list[Disk] = []
    seen: set[str] = set()
    for line in text.splitlines()[1:]:
        m = re.match(r"^(\S+(?: \S+)*?)\s+(\d+)\s+(\d+)\s+(\d+)\s+\d+%\s+(/.*)$", line)
        if not m:
            continue
        dev, total, _used, avail, mount = m.groups()
        if not dev.startswith("/dev/") or mount in seen:
            continue
        if mount != "/" and any(mount == s.rstrip("/") or mount.startswith(s) for s in _SKIP_MOUNTS):
            continue
        if "/loop" in dev or int(total) * 1024 < MIN_DISK_GB * GB:
            continue
        seen.add(mount)
        external = any(mount.startswith(s) for s in _EXTERNAL)
        label = "Main disk" if mount == "/" else (mount.rstrip("/").rsplit("/", 1)[-1] or mount)
        out.append(
            Disk(
                id=disk_id(mount),
                mount=mount,
                label=label[:60],
                external=external,
                total_gb=int(total) * 1024 / GB,
                free_gb=int(avail) * 1024 / GB,
                device=dev,
            )
        )
    return out


def disk_id(mount: str) -> str:
    """A stable plain id for a mount: "main" for /, else the mount's words joined by dashes ("volumes-backup")."""
    if mount in ("/", "C:\\", "C:/"):
        return "main"
    s = re.sub(r"[^a-z0-9]+", "-", mount.lower()).strip("-")
    return (s or "disk")[:48]


def _disks_windows() -> list[Disk]:
    out: list[Disk] = []
    try:
        k = ctypes.windll.kernel32
        mask = k.GetLogicalDrives()
    except (AttributeError, OSError):
        return out
    system = (os.environ.get("SystemDrive") or "C:").upper()[:2]
    for i in range(26):
        if not mask & (1 << i):
            continue
        root = f"{chr(65 + i)}:\\"
        kind = k.GetDriveTypeW(root)
        if kind not in (2, 3, 4):  # removable, fixed, network
            continue
        free, total = ctypes.c_ulonglong(), ctypes.c_ulonglong()
        if not k.GetDiskFreeSpaceExW(root, ctypes.byref(free), ctypes.byref(total), None):
            continue
        if total.value < MIN_DISK_GB * GB:
            continue
        out.append(
            Disk(
                id="main" if root[:2] == system else disk_id(root),
                mount=root,
                label=root[:2],
                external=kind != 3,  # removable or network; a second fixed drive (D:) is inside
                total_gb=total.value / GB,
                free_gb=free.value / GB,
            )
        )
    return out


def disks() -> list[Disk]:
    if WINDOWS:
        return _disks_windows()
    return parse_df(_out(["df", "-kP"]))


def disk_of(path: Path, all_disks: list[Disk]) -> Disk | None:
    """The disk a folder is on: the longest mount that is a prefix of its real path; the main disk when none."""
    try:
        p = str(Path(path).resolve())
    except OSError:
        p = str(path)
    best = None
    for d in all_disks:
        m = d.mount
        if (p == m.rstrip("/\\") or p.startswith(m if m.endswith(("/", "\\")) else m + os.sep)) and (
            best is None or len(m) > len(best.mount)
        ):
            best = d
    return best or next((d for d in all_disks if d.id == "main"), None)


def orch_disk(path: Path, all_disks: list[Disk]) -> Disk | None:
    """The disk orch's workspace is on, measured directly (shutil) when no listed disk holds it."""
    d = disk_of(path, all_disks)
    if d is not None:
        return d
    try:
        u = shutil.disk_usage(path)
    except OSError:
        return None
    return Disk(
        id="main",
        mount=str(Path(path).anchor or "/"),
        label="Main disk",
        external=False,
        total_gb=u.total / GB,
        free_gb=u.free / GB,
    )


# ---------------------------------------------------------------- processes


def parse_etime(s: str) -> float | None:
    """ps etime `[[dd-]hh:]mm:ss` in seconds."""
    m = re.fullmatch(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)", s.strip())
    if not m:
        return None
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return float(((d * 24 + h) * 60 + mi) * 60 + se)


def parse_ps(text: str) -> list[Proc]:
    """`ps -axo pid=,ppid=,uid=,rss=,pcpu=,etime=,args=`."""
    out: list[Proc] = []
    for line in text.splitlines():
        parts = line.split(None, 6)
        if len(parts) < 7 or not (parts[0].isdigit() and parts[1].isdigit()):
            continue
        try:
            rss, cpu = int(parts[3]) / 1024.0, float(parts[4])
        except ValueError:
            continue
        args = parts[6].strip()
        out.append(
            Proc(
                pid=int(parts[0]),
                ppid=int(parts[1]),
                uid=int(parts[2]) if parts[2].lstrip("-").isdigit() else None,
                rss_mb=round(rss, 1),
                cpu=cpu,
                age_s=parse_etime(parts[5]),
                name=program_name(args),
                args=args,
            )
        )
    return out


def program_name(args: str) -> str:
    """The program's file name without folder (the first word of its command line); never its arguments."""
    first = args.split(" ", 1)[0] if not args.startswith('"') else args[1:].split('"', 1)[0]
    if "/Applications/" in args or ".app/Contents/" in args:  # a Mac app: its bundle name reads better
        m = re.search(r"/([^/]+)\.app/Contents/", args)
        if m:
            return m.group(1)[:80]
    return (re.split(r"[\\/]", first)[-1] or first)[:80]


def _win_started(pid: int) -> float | None:
    """Windows: when a process started (epoch seconds, GetProcessTimes), else None (gone, or not ours to open).
    Without it no program would have an age: Monitor could not tell orch's programs and stop rules skipped all."""
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)  # own handle: never change the shared windll's types
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k.GetProcessTimes.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        c, e, kt, ut = (wintypes.FILETIME() for _ in range(4))
        if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in (c, e, kt, ut))):
            return None
        ticks = (c.dwHighDateTime << 32) | c.dwLowDateTime
        return ticks / 1e7 - 11644473600 if ticks else None
    finally:
        k.CloseHandle(h)


def _win_table() -> list[tuple[int, int, str]]:
    from orch.procs import _win_processes  # (pid, ppid, exe name) from the system snapshot

    return _win_processes()


def processes_windows(now: float | None = None) -> list[Proc]:
    """Every process with its age, so launch records and the start-time check before a stop work on Windows."""
    now = time.time() if now is None else now
    try:
        table = _win_table()
    except (ImportError, OSError, ValueError, AttributeError):
        return []
    starts: dict[int, float | None] = {}
    for pid, _ppid, _name in table:
        try:
            st = _win_started(pid) if pid > 4 else None  # 0 idle, 4 System: never opened
        except (OSError, ValueError, AttributeError):
            st = None
        if st is not None and st > now + 1:  # started after the snapshot: the pid was reused in between
            st = None
        starts[pid] = st
    out = []
    for pid, ppid, name in table:
        st, pst = starts[pid], starts.get(ppid)
        # Windows keeps a child's parent pid after the parent ended, and that pid may be reused: a link counts only
        # when the parent's start is known and not after the child's, else a stranger could look like orch's child.
        if pst is None or st is None or pst > st + 1:
            ppid = 0
        age = max(0.0, now - st) if st is not None else None
        out.append(Proc(pid, ppid, None, 0.0, 0.0, age, name[:80], name))
    return out


def processes() -> list[Proc]:
    return read_processes() or []


def read_processes() -> list[Proc] | None:
    """The program list, or None when it could not be read. A real list is never empty (it holds this program
    itself), so an empty one means the tool failed or took too long: unknown, not "nothing runs"."""
    if WINDOWS:
        return processes_windows() or None
    # -ww: Linux ps cuts args at 80 columns when piped, so a pattern late in a long line was never seen
    exe = next((p for p in ("/bin/ps", "/usr/bin/ps") if os.path.exists(p)), "ps")
    return parse_ps(_out([exe, "-ww", "-axo", "pid=,ppid=,uid=,rss=,pcpu=,etime=,args="], timeout=15)) or None


# ---------------------------------------------------------------- one sample


def cores() -> int:
    return os.cpu_count() or 1


def take(meter: CpuMeter | None = None, with_procs: bool = True) -> Sample:
    """One look. The system tools share one time budget (TICK_BUDGET_S): a tool that hangs or is out of time leaves
    its numbers empty and is named in `errors`; the rest of the look goes on."""
    one_shot = meter is None  # a dry run or `orch monitor` without the loop: no earlier read to compare with
    meter = meter or CpuMeter()
    b = Budget(TICK_BUDGET_S)
    token = _budget.set(b)
    try:
        if one_shot:
            meter.prime()
        procs = read_processes() if with_procs else []
        n = cores()
        total, avail, level, swap = memory()
        return Sample(
            t=time.time(),
            cores=n,
            cpu_pct=meter.read_now(procs, n) if one_shot else meter.read(procs, n),
            load=load(),
            memory_total_gb=total,
            memory_available_gb=avail,
            pressure_level=level,
            swap_used_gb=swap,
            disks=disks(),
            procs=procs or [],
            procs_ok=procs is not None,
            errors=b.errors,
        )
    finally:
        _budget.reset(token)
