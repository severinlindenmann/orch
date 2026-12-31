"""Three small jobs inside the namespaces of one reach sandbox (box_linux starts this file as its own process).

    net     open the sockets of the named addresses in the sandbox's network, and one that sees every other try
    put     unpack the ticket's work folder into the sandbox's /work
    get     pack /work, and read the files a command wants to send back

It runs outside the command's reach: `net` and `put` while the sandbox still waits to start, `get` when everything in it
has ended. It is orch's own code, never the command's. Only the standard library, loaded before a namespace is entered:
afterwards the computer's files are not there any more."""

import ctypes
import json
import os
import socket
import stat
import struct
import sys
import tarfile

NS_GET_USERNS = 0xB701
WORK = "/work"
BLOCK = 1 << 20


def _enter(ns: int) -> None:
    """The namespace behind this handle, by way of the user namespace that owns it."""
    import fcntl

    libc = ctypes.CDLL(None, use_errno=True)
    owner = fcntl.ioctl(ns, NS_GET_USERNS)
    for fd in (owner, ns):
        if libc.setns(fd, 0):
            raise OSError(ctypes.get_errno(), "the sandbox could not be entered")


# ------------------------------------------------------------------ net


def _route(family: int) -> None:
    """Every address counts as this sandbox's own: a try to connect stays inside and is seen."""
    lo = socket.if_nametoindex("lo")
    # rtmsg: family, dst_len 0, table local, protocol static, scope host, type local; then RTA_OIF
    body = struct.pack("=BBBBBBBBI", family, 0, 0, 0, 255, 4, 254, 2, 0) + struct.pack("=HHI", 8, 4, lo)
    head = struct.pack("=IHHII", 16 + len(body), 24, 0x1 | 0x4 | 0x400 | 0x100, 1, 0)
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 0) as s:
        s.bind((0, 0))
        s.send(head + body)
        answer = s.recv(4096)
    code = struct.unpack_from("=i", answer, 16)[0]
    if code:
        raise OSError(-code, "the sandbox's network could not be set up")


def net(ask: dict) -> None:
    _route(socket.AF_INET)
    try:
        _route(socket.AF_INET6)
    except OSError:
        if any(":" in ip for ip, _ in ask["listen"]):
            raise
    out = []
    for ip, port in ask["listen"]:
        s = socket.socket(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if ":" in ip:
            s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            s.setsockopt(
                socket.IPPROTO_IPV6, 78, 1
            )  # IPV6_FREEBIND: the route above makes it this sandbox's own
        s.bind((ip, port))
        s.listen(64)
        out.append(s)
    eth_all = 3
    out.append(socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM, socket.htons(eth_all)))
    with socket.socket(fileno=os.dup(1)) as back:
        socket.send_fds(back, [b"ok"], [s.fileno() for s in out])


# ------------------------------------------------------------------ put and get


def put() -> None:
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as t:
        for m in t:
            if m.isfile() or m.isdir() or m.issym() or m.islnk():
                t.extract(m, WORK, set_attrs=not m.issym(), filter="tar")


def _wanted(name: str) -> int | None:
    """A handle on this file of the work folder; None when it is not there, no plain file, or a link out."""
    p = os.path.realpath(os.path.join(WORK, name))
    if not p.startswith(WORK + "/"):
        return None
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    return fd


def _keepable(limit: int) -> bool:
    """A file with holes says it is larger than the memory it takes: then the folder is not kept."""
    total = 0
    for d, dirs, files in os.walk(WORK):
        for n in (*dirs, *files):
            total += 512 + os.lstat(os.path.join(d, n)).st_size
            if total > limit:
                return False
    return True


def _pack(to) -> None:
    def plain(m: tarfile.TarInfo) -> tarfile.TarInfo | None:
        m.uid = m.gid = 0
        m.uname = m.gname = ""
        return m if m.isfile() or m.isdir() or m.issym() or m.islnk() else None

    with tarfile.open(fileobj=to, mode="w|") as t:
        for name in sorted(os.listdir(WORK)):
            t.add(os.path.join(WORK, name), arcname=name, filter=plain)


def get(ask: dict, keep) -> None:
    """On standard output: one line of JSON (names and sizes, `kept`), then the files' bytes."""
    found, left, too_big = [], ask["most"], False
    for name in ask["files"]:
        if (fd := _wanted(name)) is None:
            continue
        size = os.fstat(fd).st_size
        if size > left:
            too_big = True
            break
        left -= size
        found.append((name, fd, size))
    kept = _keepable(ask["work"])
    if kept:
        _pack(keep)
        keep.flush()
    head = {"files": [[n, s] for n, _, s in found], "too_big": too_big, "kept": kept}
    out = sys.stdout.buffer
    out.write(json.dumps(head).encode() + b"\n")
    for _, fd, size in found:
        with open(fd, "rb") as f:
            while size and (data := f.read(min(BLOCK, size))):
                out.write(data)
                size -= len(data)
    out.flush()


def main() -> int:
    job, ns = sys.argv[1], int(sys.argv[2])
    ask = json.loads(sys.argv[3])
    "".encode("idna")  # loads what tarfile and the names need, while the computer's files are still there
    keep = os.fdopen(int(sys.argv[4]), "wb") if job == "get" else None
    _enter(ns)
    if job == "net":
        net(ask)
    elif job == "put":
        put()
    else:
        get(ask, keep)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
