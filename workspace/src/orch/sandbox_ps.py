"""`ps` for a helper inside the macOS sandbox (sandbox_macos): macOS starts no setuid program there, and ps is
one. This reads the same process table and answers the options tools use: -A -a -x -e -f, -o, -p, -u, aux.
It runs on its own (`python -I -S sandbox_ps.py`), so it imports nothing of orch.

Other processes show their short name only: their arguments and variables stay closed."""

from __future__ import annotations

import ctypes
import os
import struct
import sys
import time

SIZE = 648  # struct kinfo_proc, 64 bit
STATES = {1: "I", 2: "R", 3: "S", 4: "T", 5: "Z"}
LEFT = {"command", "args", "comm", "ucomm", "lstart", "stat", "state", "user", "tty", "tt"}
HEADS = {"tty": "TTY", "tt": "TT", "lstart": "STARTED", "pcpu": "%CPU", "pmem": "%MEM", "args": "ARGS"}
ALIAS = {
    "%cpu": "pcpu",
    "%mem": "pmem",
    "ucomm": "comm",
    "state": "stat",
    "cmd": "command",
    "start": "lstart",
}
KNOWN = {
    "pid", "ppid", "pgid", "uid", "user", "stat", "lstart", "etime", "comm", "command", "args", "tty", "tt",
    "pcpu", "pmem", "rss", "vsz", "time",
}  # fmt: skip


def _sysctl(*mib: int) -> bytes | None:
    libc = ctypes.CDLL(None, use_errno=True)
    name = (ctypes.c_int * len(mib))(*mib)
    for _ in range(5):  # the table can grow between the two calls
        n = ctypes.c_size_t(0)
        if libc.sysctl(name, len(mib), None, ctypes.byref(n), None, 0):
            return None
        buf = ctypes.create_string_buffer(n.value + 64 * SIZE)
        n = ctypes.c_size_t(len(buf))
        if not libc.sysctl(name, len(mib), buf, ctypes.byref(n), None, 0):
            return buf.raw[: n.value]
    return None


def table() -> list[dict]:
    raw = _sysctl(1, 14, 0) or b""  # CTL_KERN, KERN_PROC, KERN_PROC_ALL
    out = []
    for at in range(0, len(raw) - SIZE + 1, SIZE):
        r = raw[at : at + SIZE]
        out.append(
            {
                "start": struct.unpack_from("q", r, 0)[0],
                "stat": STATES.get(r[36], "?"),
                "pid": struct.unpack_from("i", r, 40)[0],
                "comm": r[243:260].split(b"\0", 1)[0].decode("utf-8", "replace"),
                "uid": struct.unpack_from("I", r, 420)[0],
                "ppid": struct.unpack_from("i", r, 560)[0],
                "pgid": struct.unpack_from("i", r, 564)[0],
                "dev": struct.unpack_from("i", r, 572)[0],
            }
        )
    me = os.getpid()  # left out: a caller that looks for programs left running does not know this one as ps
    return sorted((p for p in out if p["pid"] != me), key=lambda p: p["pid"])


def _args(p: dict) -> str:
    raw = _sysctl(1, 49, p["pid"])  # KERN_PROCARGS2: refused for a process outside this sandbox
    if not raw or len(raw) < 5:
        return f"({p['comm']})"
    n = struct.unpack_from("i", raw, 0)[0]
    rest = raw[4:].split(b"\0", 1)[1].lstrip(b"\0") if b"\0" in raw[4:] else b""
    return b" ".join(rest.split(b"\0")[:n]).decode("utf-8", "replace") or f"({p['comm']})"


def _tty(dev: int) -> str:
    return "??" if dev == -1 else f"ttys{dev & 0xFFFFFF:03d}"


def _user(uid: int) -> str:
    import pwd

    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _elapsed(start: int) -> str:
    s = max(0, int(time.time()) - start)
    d, h, m = s // 86400, s // 3600 % 24, s // 60 % 60
    return (f"{d}-" if d else "") + (f"{h:02d}:" if d or h else "") + f"{m:02d}:{s % 60:02d}"


def value(p: dict, col: str) -> str:
    if col in ("command", "args"):
        return _args(p)
    if col in ("tty", "tt"):
        return _tty(p["dev"])
    if col == "user":
        return _user(p["uid"])
    if col == "lstart":
        return time.strftime("%a %b %e %H:%M:%S %Y", time.localtime(p["start"]))
    if col == "etime":
        return _elapsed(p["start"])
    if col in ("pcpu", "pmem"):
        return "0.0"  # not known in here
    if col in ("rss", "vsz"):
        return "0"
    if col == "time":
        return "0:00.00"
    return str(p[col])


def main(argv: list[str]) -> int:
    cols: list[tuple[str, str]] = []
    pids: set[int] | None = None
    every = full = False
    args = list(argv)
    if args and not args[0].startswith("-") and not args[0].isdigit():
        args[0] = "-" + args[0]  # ps aux
        full = "u" in args[0]
        args[0] = args[0].replace("u", "")
    while args:
        a = args.pop(0)
        if not a.startswith("-"):
            pids = (pids or set()) | {int(x) for x in a.split(",") if x.isdigit()}
            continue
        flags = a[1:]
        while flags:
            f, flags = flags[0], flags[1:]
            if f in "opuUtgG":
                given, flags = flags or (args.pop(0) if args else ""), ""
                if f == "o":
                    head = None
                    for c in given.split(","):
                        name, eq, head = c.strip().partition("=")
                        cols.append((ALIAS.get(name, name), head if eq else HEADS.get(name, name.upper())))
                elif f == "p":
                    pids = (pids or set()) | {int(x) for x in given.replace(",", " ").split() if x.isdigit()}
                else:
                    every = True
            elif f in "Aaex":
                every = True
            elif f in "fl":
                full = True
    if bad := [c for c, _ in cols if c not in KNOWN]:
        print(f"ps: {bad[0]}: keyword not found", file=sys.stderr)
        return 1
    if not cols:
        names = "user pid ppid stat lstart command" if full else "pid tty time command"
        cols = [(n, HEADS.get(n, n.upper())) for n in names.split()]
    rows = table()
    if pids is not None:
        rows = [p for p in rows if p["pid"] in pids]
    elif not every:
        me = os.getuid()
        rows = [p for p in rows if p["uid"] == me and p["dev"] != -1]
    lines = [[value(p, c) for c, _ in cols] for p in rows]
    if any(h for _, h in cols):
        lines.insert(0, [h for _, h in cols])
    wide = [max((len(x[i]) for x in lines), default=0) for i in range(len(cols))]
    for x in lines:
        cells = [v.ljust(w) if c in LEFT else v.rjust(w) for v, w, (c, _) in zip(x, wide, cols, strict=True)]
        print(" ".join(cells).rstrip())
    return 0 if rows else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except BrokenPipeError:
        raise SystemExit(0) from None
