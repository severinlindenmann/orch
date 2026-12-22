"""The file server behind `orch services share`: one folder, read-only, on 127.0.0.1 only.

Never sits next to another server on the same port: the socket is bound without SO_REUSEADDR (on Windows with
SO_EXCLUSIVEADDRUSE), so a server that listens on every address (`*:<port>`, a dashboard) makes this bind fail
instead of quietly taking the 127.0.0.1 part of that port (report r-1118-2103-ws). Every answer carries the
X-Orch-Share header with this share's mark, so the link check can tell this server from any other one.

Only a request for this computer or for the share's own name is answered (ORCH-4977): a website the person visits can
make its own name lead to 127.0.0.1 and would otherwise read the folder through the browser.
"""

from __future__ import annotations

import argparse
import html
import io
import os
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


class Server(ThreadingHTTPServer):
    allow_reuse_address = False
    allow_reuse_port = False
    daemon_threads = True

    def server_bind(self):
        exclusive(self.socket)
        super().server_bind()


class Handler(SimpleHTTPRequestHandler):
    mark = ""
    root = ""
    workspace: Path | None = None

    def end_headers(self):
        self.send_header(HEADER, self.mark)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def parse_request(self):
        """Every request, whatever its method, is refused here when its Host is not one of this share's."""
        if not super().parse_request():
            return False
        if self._own_host():
            return True
        self.send_error(403, "Open the link that orch services share printed")
        return False

    def _own_host(self) -> bool:
        try:
            from orch_ui.origin import check_request
        except ImportError:  # never without the check
            return False
        port = self.server.server_address[1]
        # GET: only the Host rule; what may be done here at all is the business of do_POST and the others
        return check_request("GET", self.headers, port, extra_hosts=own_names(self.workspace)) is None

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
        return super().send_head()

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


def own_names(workspace: Path | None) -> tuple[str, ...]:
    """The names this share is reached under besides 127.0.0.1 and localhost: share_name and share_check of the
    workspace's settings, never the request. Read each time, so a share started before this rule, or before the name
    was changed, answers to the link orch prints now."""
    if workspace is None:
        return ()
    try:
        from . import share

        cfg = share.settings(workspace)
    except Exception:  # noqa: BLE001 - settings that cannot be read allow no other name
        return ()
    return cfg["name"], cfg["check"]


def workspace_of(folder: str) -> Path | None:
    """The workspace a folder lies in (a share started before `--workspace` was passed)."""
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
    # a share started before `--workspace` was passed still runs in its workspace's folder (or is told where it is)
    workspace = (
        Path(a.workspace) if a.workspace else workspace_of(os.environ.get("ORCH_SERVICE_DIR") or os.getcwd())
    )
    if not folder.is_dir():
        sys.stderr.write(f"The folder {folder} does not exist.\n")
        return 2
    try:
        srv = make(folder, a.port, a.mark, workspace)
    except ValueError as e:
        sys.stderr.write(f"{e}\n")
        return 2
    except OSError as e:
        sys.stderr.write(f"Port {a.port} is taken ({e.strerror or e}).\n")
        return 3
    sys.stderr.write(f"Sharing {folder} on http://{HOST}:{a.port}/\n")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
