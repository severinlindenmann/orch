"""The file server behind `orch services share`: one folder, read-only, on 127.0.0.1 only.

Never sits next to another server on the same port: the socket is bound without SO_REUSEADDR (on Windows with
SO_EXCLUSIVEADDRUSE), so a server that listens on every address (`*:<port>`, a dashboard) makes this bind fail
instead of quietly taking the 127.0.0.1 part of that port (report r-1118-2103-ws). Only when that bind fails
and nothing listens there, the old connections of a server that ended are still closing: then the port is
taken again with SO_REUSEADDR, so a restart does not fail until they are gone (report r-1224-1306-ws). Every answer carries the
X-Orch-Share header with this share's mark, so the link check can tell this server from any other one. A request
for one part of a file (`Range`) gets 206 and only that part: Safari and iPhone play a video only that way.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import functools
import html
import io
import ipaddress
import os
import re
import socket
import sys
import urllib.parse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HEADER = "X-Orch-Share"
HOST = "127.0.0.1"
KEY_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".kdbx")
KEY_PREFIXES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")
ONE_RANGE = re.compile(r"bytes=([0-9]{0,18})-([0-9]{0,18})", re.IGNORECASE)


def private(name: str) -> bool:
    """A file or folder name that is never served, at any depth: every dot name (.orch, .ssh, .git, .env*, .npmrc,
    ...) and files that look like keys."""
    n = name.lower()
    return n.startswith(".") or n.endswith(KEY_SUFFIXES) or n.startswith(KEY_PREFIXES)


def private_path(path: str) -> bool:
    """Any part of this absolute path is private (the shared folder itself must not lie in one)."""
    return any(private(part) for part in Path(path).parts[1:])


def exclusive(sock: socket.socket) -> None:
    """No sharing of the port with any other socket (set before bind)."""
    if sys.platform == "win32":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)


def nothing_listens(port: int) -> bool:
    """A connect to 127.0.0.1:<port> is refused. Any other outcome (a listener, a slow one) counts as taken."""
    try:
        socket.create_connection((HOST, port), timeout=1).close()
    except ConnectionRefusedError:
        return True
    except OSError:
        return False
    return False


class Server(ThreadingHTTPServer):
    allow_reuse_address = False
    allow_reuse_port = False
    daemon_threads = True
    # connections that may wait to be taken. Before Python 3.15 only 5: two browsers that load a page with many
    # files at once fill that, the system resets the next ones and the page opens without its buttons (#7000)
    request_queue_size = 128

    def server_bind(self):
        exclusive(self.socket)
        try:
            super().server_bind()
        except OSError as e:
            port = self.server_address[1]
            if sys.platform == "win32" or e.errno != errno.EADDRINUSE or not nothing_listens(port):
                raise
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            super().server_bind()

    def server_activate(self):
        super().server_activate()
        # Linux takes a port again only when the old server's connections allowed it too (macOS asks only the new
        # one), and they copy it from here. Set after listen: another server is still refused while this one listens.
        if sys.platform == "linux":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)


# names that public DNS cannot point anywhere, so no website can rebind them
LOCAL_ENDINGS = (".localhost", ".local", ".lan", ".internal", ".home.arpa")


@functools.cache
def own_names() -> set[str]:
    """This computer's own names. Looked up once: a name lookup can take seconds."""
    out = set()
    for get in (socket.gethostname, socket.getfqdn):
        with contextlib.suppress(OSError):
            name = get().lower().rstrip(".")
            out |= {name, name.split(".")[0] + ".local"}
    return out


def set_names(workspace: Path | None) -> set[str]:
    """[services] share_name and share_check: the name in the link orch prints. Read on each request that needs
    it, so a share that already runs follows a changed setting."""
    if workspace is None:
        return set()
    try:
        try:
            from orch import config

            doc = config.read(workspace)
        except ImportError:  # this server runs alone (`-I`)
            import tomllib

            doc = tomllib.loads((workspace / ".orch" / "config.toml").read_text(encoding="utf-8-sig"))
        t = doc.get("services") or {}
        return {str(t.get(k) or "").strip().lower().rstrip(".") for k in ("share_name", "share_check")} - {""}
    except Exception:  # noqa: BLE001 - settings that cannot be read name no other computer
        return set()


def host_allowed(header: str | None, workspace: Path | None) -> bool:
    """ORCH-4802: the name a browser asked for. Another website can point its own name at this computer (DNS
    rebinding) and would then read the shared files; so a name must be one no website can own (an address, a
    name without a dot, a local ending), this computer's own, or the configured one."""
    if header is None:  # not a browser
        return True
    h = header.strip().lower()
    if h.startswith("["):
        h = h[1:].split("]")[0]
    elif h.count(":") == 1:
        h = h.split(":")[0]
    h = h.rstrip(".")
    if not h:
        return False
    with contextlib.suppress(ValueError):
        ipaddress.ip_address(h)
        return True
    return "." not in h or h.endswith(LOCAL_ENDINGS) or h in set_names(workspace) or h in own_names()


def byte_range(header: str, size: int) -> tuple[int, int] | None:
    """(first, last) byte of the one part a Range header asks for; first > last when the file has no such part.
    None for anything else (several parts, another unit, nonsense): the whole file is the answer then."""
    m = ONE_RANGE.fullmatch(header.strip())
    if not m or not (m[1] or m[2]):
        return None
    if not m[1]:  # "-n": the last n bytes
        return max(0, size - int(m[2])), size - 1
    first = int(m[1])
    if m[2] and int(m[2]) < first:
        return None
    return first, min(int(m[2]), size - 1) if m[2] else size - 1


class Part:
    """The next `left` bytes of an open file, read in pieces: a video is never loaded whole."""

    def __init__(self, f, left: int):
        self.f = f
        self.left = left

    def read(self, n: int = -1) -> bytes:
        data = self.f.read(self.left if n < 0 else min(n, self.left))
        self.left -= len(data)
        return data

    def close(self):
        self.f.close()


class Handler(SimpleHTTPRequestHandler):
    mark = ""
    root = ""
    workspace: Path | None = None
    a_file = False  # this answer is about one file, which can be asked for in parts

    def end_headers(self):
        if self.a_file:
            self.send_header("Accept-Ranges", "bytes")
        self.send_header(HEADER, self.mark)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def _allowed(self, path: str) -> bool:
        """The file's real place lies inside the shared folder and on no private folder (.orch, .ssh, ...), and
        the name it is asked by is not private either (a link called .env to an allowed file is not served)."""
        try:
            asked = os.path.relpath(os.path.abspath(path), self.root)
            real = os.path.realpath(path)
            if os.path.commonpath([real, self.root]) != self.root:
                return False
        except ValueError:  # another drive on Windows
            return False
        if any(private(part) for part in Path(asked).parts if part not in (".", "..")):
            return False
        rel = os.path.relpath(real, self.root)
        return rel == "." or not any(private(part) for part in Path(rel).parts)

    def translate_path(self, path: str) -> str:
        """The real place of the file (links followed), the same path _allowed checked: what is opened is
        what was checked."""
        return os.path.realpath(super().translate_path(path))

    def send_head(self):
        """Only files that really lie inside the shared folder: a link that leads out of it (to the home folder,
        say), a private folder or name, or an index page that is such a link is answered as not found."""
        if not host_allowed(self.headers.get("Host"), self.workspace):
            self.send_error(421, "Unknown name: use the link orch gave you, or set [services] share_name")
            return None
        asked = super().translate_path(self.path)
        path = os.path.realpath(asked)
        bad = not self._allowed(asked)
        served = [path]
        if not bad and os.path.isdir(path):
            # every index page there, not only the first: which one is sent is decided below, by Python's server
            pages = [os.path.join(path, index) for index in self.index_pages]
            pages = [page for page in pages if os.path.lexists(page)]
            bad = not all(self._allowed(page) for page in pages)
            served = [os.path.realpath(page) for page in pages]
        if not bad:  # mac.md §2.1: a file from the person's Mac is not shared
            bad = any(from_mac(self.workspace, Path(p)) for p in served if os.path.isfile(p))
        if bad:
            self.send_error(404)
            return None
        url = self.path.split("?", 1)[0].split("#", 1)[0]
        self.a_file = os.path.isfile(path) and not url.endswith("/")
        if self.a_file and self.command == "GET" and self.headers.get("Range"):
            return self.send_part(path)
        return super().send_head()

    def send_part(self, path: str):
        """206 with the asked part of a file that send_head allowed, 416 when the file ends before it."""
        try:
            f = open(path, "rb")  # noqa: SIM115 - the caller closes what is returned
        except OSError:
            self.a_file = False
            self.send_error(404)
            return None
        try:
            st = os.fstat(f.fileno())
            changed = self.date_time_string(st.st_mtime)
            part = byte_range(self.headers["Range"], st.st_size)
            # If-Range: the player has a part of another version of the file, so it gets the whole new one
            if part is None or self.headers.get("If-Range", changed) != changed:
                f.close()
                return super().send_head()
            first, last = part
            if first > last:
                f.close()
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{st.st_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None
            f.seek(first)
            self.send_response(206)
            self.send_header("Content-Type", self.guess_type(path))
            self.send_header("Content-Range", f"bytes {first}-{last}/{st.st_size}")
            self.send_header("Content-Length", str(last - first + 1))
            self.send_header("Last-Modified", changed)
            self.end_headers()
            return Part(f, last - first + 1)
        except BaseException:
            f.close()
            raise

    def handle(self):
        # a video player hangs up when it has enough, at any moment
        with contextlib.suppress(ConnectionError):
            super().handle()

    def list_directory(self, path):
        """The folder's own list, without private folders and without links that lead out of the folder."""
        try:
            names = sorted(os.listdir(path), key=str.lower)
        except OSError:
            self.send_error(404)
            return None
        rows = []
        for name in names:
            full = os.path.join(path, name)
            if not self._allowed(full):
                continue
            shown = name + ("/" if os.path.isdir(full) else "")
            rows.append(f'<li><a href="{urllib.parse.quote(shown)}">{html.escape(shown)}</a></li>')
        title = html.escape(urllib.parse.unquote(self.path.split("?", 1)[0]))
        body = f"<!doctype html><meta charset=utf-8><title>{title}</title><h1>{title}</h1><ul>{''.join(rows)}</ul>"
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        return io.BytesIO(data)

    def do_POST(self):  # read-only
        self.send_error(405)

    do_PUT = do_DELETE = do_PATCH = do_POST

    def log_message(self, format, *args):
        sys.stderr.write(f"{self.address_string()} {format % args}\n")


def from_mac(workspace: Path | None, path: Path) -> bool:
    """A file from the person's Mac (mac.md §2.1). This server runs alone (`-I`): where the core cannot be
    asked, nothing is served once the workspace has a list of such files."""
    try:
        from orch import macheld
    except ImportError:
        return workspace is not None and os.path.lexists(workspace / ".orch" / "local" / "mac-held.json")
    return macheld.file_held(workspace, path)


def workspace_of(folder: str) -> Path | None:
    """The workspace a shared folder lies in (a share started before `--workspace` was passed)."""
    return next((p for p in (Path(folder), *Path(folder).parents) if (p / ".orch").is_dir()), None)


def make(folder: Path, port: int, mark: str, workspace: Path | None = None) -> Server:
    root = os.path.realpath(folder)
    if private_path(root):
        raise ValueError(f"{folder} lies in a private folder and is never shared.")
    handler = type(
        "ShareHandler", (Handler,), {"mark": mark, "root": root, "workspace": workspace or workspace_of(root)}
    )
    return Server((HOST, port), partial(handler, directory=root))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="orch_services.share_server")
    ap.add_argument("--dir", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--mark", required=True)
    ap.add_argument("--workspace")
    a = ap.parse_args(argv)
    folder = Path(a.dir)
    if not folder.is_dir():
        sys.stderr.write(f"The folder {folder} does not exist.\n")
        return 2
    try:
        srv = make(folder, a.port, a.mark, Path(a.workspace) if a.workspace else None)
    except ValueError as e:
        sys.stderr.write(f"{e}\n")
        return 2
    except OSError as e:
        sys.stderr.write(f"Port {a.port} is taken ({e.strerror or e}).\n")
        return 3
    sys.stderr.write(f"Sharing {folder} on http://{HOST}:{a.port}/\n")
    try:
        own_names()  # at the start, so no request waits for the lookup
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
