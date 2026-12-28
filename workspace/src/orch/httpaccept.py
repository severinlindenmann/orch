"""Take a burst of connections at once, for the local page servers (ORCH-3616).

Behind a proxy that speaks HTTP/2 to the browser (Caddy in front of a dashboard opened from another computer),
one page load opens ~100 connections at the same moment. The kernel keeps a limited number waiting (macOS caps
every listen queue at kern.ipc.somaxconn = 128, without admin rights it cannot be raised) and resets the rest;
the proxy turns each reset into a 502 and the page loses whole groups of its script files.

socketserver's own loop takes one connection per turn and then starts its thread, and each of those steps
waits for the GIL. With any busy thread in the process (a state build, the Tickets pages) it took far fewer
than 128 connections in the time a burst arrives: measured on macOS, 400 at once with one busy thread, 266
answered and 534 reset. `BurstAccept` moves the taking into a thread of its own that empties the kernel's
queue in one go, without handing the GIL to another thread between two connections (POSIX: libc accept()
through ctypes.PyDLL, which keeps the GIL; elsewhere the normal accept()). The serving loop then starts a
thread for each, as before.

That thread still needs the GIL once to wake up, and a busy thread gives it up only every switch interval (5
ms by default): long enough for 150 connections to arrive and 22 of them to be reset. So a serving server
shortens the process's switch interval to SWITCH_INTERVAL. Measured (150 connections at once, one busy thread,
5 rounds): socketserver's loop 128-131 answered each round at any interval; BurstAccept at 5 ms 128, at 0.5 ms
150 every round. With nothing busy socketserver's loop also lost up to 16 of 150; BurstAccept none.

`BurstAccept` goes first in the bases of a socketserver server (ThreadingHTTPServer). Handlers need no change.

`PageServer` is the plain server of an add-on's page: the browser asks it for about a dozen files at once.
"""

from __future__ import annotations

import contextlib
import errno
import os
import queue
import select
import socket
import sys
import threading
from http.server import ThreadingHTTPServer

WAITING_MAX = 1024  # connections taken and not yet started; past this the rest wait in the kernel's queue
SWITCH_INTERVAL = 0.0005  # seconds: how long a busy thread may keep the GIL from the accept thread
FILES_WANTED = 4096  # open files: a launchd job starts with 256, and each taken connection holds one


def _libc_accept():
    """libc accept() called with the GIL held (None where there is no such libc, e.g. Windows)."""
    if os.name != "posix":
        return None
    try:
        import ctypes

        fn = ctypes.PyDLL(None, use_errno=True).accept
        fn.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
        fn.restype = ctypes.c_int
        return fn, ctypes.get_errno
    except Exception:  # noqa: BLE001 - no ctypes or no symbol: the normal accept()
        return None


_ACCEPT = _libc_accept()
_AGAIN = {errno.EAGAIN, errno.EWOULDBLOCK}
_SKIP = {errno.EINTR, errno.ECONNABORTED, errno.EPROTO}


def _more_files() -> None:
    """Raise this process's soft limit of open files towards FILES_WANTED (never above the hard limit)."""
    try:
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        want = FILES_WANTED if hard == resource.RLIM_INFINITY else min(FILES_WANTED, hard)
        if soft != resource.RLIM_INFINITY and soft < want:
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))
    except (ImportError, ValueError, OSError):  # Windows has no such limit; a refused raise keeps the old one
        pass


class BurstAccept:
    """Mixin: a thread takes every waiting connection at once, serve_forever starts their threads."""

    def __init__(self, *a, **kw):
        self._burst_stop = threading.Event()
        self._burst_done = threading.Event()
        self._burst_done.set()  # as socketserver: shutdown() before any serve_forever() returns at once
        super().__init__(*a, **kw)

    def server_activate(self):
        _more_files()
        super().server_activate()

    def serve_forever(self, poll_interval=0.5):
        self._burst_done.clear()
        if sys.getswitchinterval() > SWITCH_INTERVAL:  # for the whole process: it has one GIL
            sys.setswitchinterval(SWITCH_INTERVAL)
        waiting: queue.SimpleQueue = queue.SimpleQueue()
        taker = threading.Thread(
            target=self._take_loop, args=(waiting, poll_interval), daemon=True, name="accept"
        )
        taker.start()
        try:
            while True:
                try:  # with a timeout, so Ctrl+C reaches this loop on Windows too
                    got = waiting.get(timeout=poll_interval)
                except queue.Empty:
                    continue
                if got is None:  # the accept thread has ended (shutdown or a closed socket)
                    break
                self._start(got)
        finally:
            self._burst_stop.set()
            taker.join()
            while True:  # taken but not started: closed, never left open
                try:
                    got = waiting.get_nowait()
                except queue.Empty:
                    break
                if got is not None:
                    with contextlib.suppress(OSError):
                        got.close()
            self._burst_stop.clear()
            self._burst_done.set()

    def shutdown(self):
        """Stops serve_forever and waits until it has ended (like socketserver's)."""
        self._burst_stop.set()
        self._burst_done.wait()

    def _start(self, conn: socket.socket) -> None:
        try:
            conn.setblocking(True)  # BSD hands the listener's non-blocking mode on to the connection
            addr = conn.getpeername()
        except OSError:  # gone before its turn
            with contextlib.suppress(OSError):
                conn.close()
            return
        if self.verify_request(conn, addr):
            try:
                self.process_request(conn, addr)
            except Exception:  # noqa: BLE001 - as socketserver: report, close, keep serving
                self.handle_error(conn, addr)
                self.shutdown_request(conn)
        else:
            self.shutdown_request(conn)

    def _take_loop(self, waiting: queue.SimpleQueue, poll_interval: float) -> None:
        try:
            self.socket.setblocking(False)
            while not self._burst_stop.is_set():
                if waiting.qsize() >= WAITING_MAX:
                    self._burst_stop.wait(0.01)
                    continue
                try:
                    ready, _, _ = select.select([self.socket], [], [], poll_interval)
                except (OSError, ValueError):  # the socket was closed
                    return
                if ready and not self._take_all(waiting):
                    self._burst_stop.wait(0.05)  # out of files or another hard error: no busy loop
        finally:
            waiting.put(None)

    def _take_all(self, waiting: queue.SimpleQueue) -> bool:
        """Takes every waiting connection. False on a hard error before taking any (e.g. out of files)."""
        took = 0
        while waiting.qsize() < WAITING_MAX:
            if _ACCEPT is not None:
                accept, get_errno = _ACCEPT
                fd = accept(self.socket.fileno(), None, None)
                if fd < 0:
                    e = get_errno()
                    if e in _SKIP:
                        continue
                    return took > 0 or e in _AGAIN
                try:
                    conn = socket.socket(fileno=fd)
                    conn.set_inheritable(False)  # like Python's own accept(): a started helper never holds it
                except OSError:
                    os.close(fd)
                    continue
            else:
                try:
                    conn, _ = self.socket.accept()
                except (BlockingIOError, InterruptedError):
                    return True
                except OSError:
                    return took > 0
            waiting.put(conn)
            took += 1
        return True


class PageServer(ThreadingHTTPServer):
    """An add-on's page server. The page asks for about a dozen files at once; before Python 3.15 only 5
    connections may wait, and on a busy computer the system resets the rest (ORCH-6540, ORCH-6541)."""

    request_queue_size = 128
