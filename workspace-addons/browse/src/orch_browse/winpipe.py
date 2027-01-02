"""The live view's way in on Windows, where Python has no Unix sockets (ORCH-7006): a named pipe, as channel.py uses
for the walled browser.

Any program on the computer can see a pipe's name. So the pipe opens for the person's own account only and never over
the network (Windows' default rights would let any other user open it to read), and a new random key per run lies in the
browser's private folder: each side proves that it has it before one byte of the view passes, so no look-alike pipe gets
what a person types. Each end then pumps its pipe into one end of a local socket pair, so screen.py and the dashboard
read and wait as on the other systems.
"""

from __future__ import annotations

import contextlib
import json
import secrets
import select
import socket
import threading
from collections.abc import Callable
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, answer_challenge, deliver_challenge
from pathlib import Path

from . import paths

INFO = "view.json"
CHUNK = 65536
PROVE_SECONDS = 5
AT_ONCE = 16  # callers that are proving themselves; more are turned away
LOOK = 0.2


class _InTime:
    """A caller that does not answer the challenge is dropped, not waited for."""

    def __init__(self, conn):
        self.send_bytes, self.conn = conn.send_bytes, conn

    def recv_bytes(self, maxlength: int | None = None) -> bytes:
        if not self.conn.poll(PROVE_SECONDS):
            raise AuthenticationError("no answer")
        return self.conn.recv_bytes(maxlength)


def _pump(conn, sock: socket.socket) -> None:
    """Both directions until either end closes; closes both. One thread reads the pipe, one writes it."""
    done = threading.Event()

    def out() -> None:
        try:
            while not done.is_set():
                if select.select([sock], [], [], LOOK)[0]:
                    data = sock.recv(CHUNK)
                    if not data:
                        break
                    conn.send_bytes(data)
        except (OSError, ValueError):
            pass
        finally:
            done.set()

    writer = threading.Thread(target=out, daemon=True)
    writer.start()
    try:
        while not done.is_set():
            if conn.poll(LOOK):
                sock.sendall(conn.recv_bytes(CHUNK))
    except (OSError, EOFError, ValueError):
        pass
    finally:
        done.set()
        writer.join(2)
        for end in (conn, sock):
            with contextlib.suppress(OSError):
                end.close()


def _own_account() -> str:
    """The SID of the account this process runs as."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    k32.LocalFree.argtypes = (ctypes.c_void_p,)
    adv.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
    adv.GetTokenInformation.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    adv.ConvertSidToStringSidW.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))
    token = wintypes.HANDLE()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        buf, used = ctypes.create_string_buffer(512), wintypes.DWORD()
        if not adv.GetTokenInformation(token, 1, buf, len(buf), ctypes.byref(used)):  # TokenUser
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]  # TOKEN_USER starts with the SID's address
        text = wintypes.LPWSTR()
        if not adv.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise ctypes.WinError(ctypes.get_last_error())
        out = text.value
        k32.LocalFree(text)
        return out
    finally:
        k32.CloseHandle(token)


def _listener(address: str):
    """multiprocessing's pipe listener with rights of its own: it has no way to say them."""
    import ctypes
    from ctypes import wintypes
    from multiprocessing.connection import PipeListener

    class Attributes(ctypes.Structure):
        _fields_ = (("length", wintypes.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wintypes.BOOL))

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    )
    k32.CreateNamedPipeW.restype = wintypes.HANDLE
    k32.CreateNamedPipeW.argtypes = (wintypes.LPCWSTR, *[wintypes.DWORD] * 6, ctypes.POINTER(Attributes))
    descriptor = (
        ctypes.c_void_p()
    )  # this account and Windows itself, nobody else; kept as long as the process
    if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        f"D:P(A;;GA;;;{_own_account()})(A;;GA;;;SY)", 1, ctypes.byref(descriptor), None
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    attributes = Attributes(ctypes.sizeof(Attributes), descriptor, False)

    class Own(PipeListener):
        def _new_handle(self, first=False):
            # duplex and overlapped (first: no pipe of this name may exist); messages, no caller over the network
            mode = 0x00000003 | 0x40000000 | (0x00080000 if first else 0)
            handle = k32.CreateNamedPipeW(
                self._address, mode, 0x4 | 0x2 | 0x8, 255, 65536, 65536, 0, ctypes.byref(attributes)
            )
            if handle == wintypes.HANDLE(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            return handle

    return Own(address)


def _pair(conn) -> socket.socket:
    try:  # Python checks that no other program got between the two ends, and raises when one did
        mine, theirs = socket.socketpair()
    except OSError:
        conn.close()
        raise
    threading.Thread(target=_pump, args=(conn, mine), daemon=True).start()
    return theirs


class Listening:
    """The server's end. give(socket) gets one connection per caller that proved the key, on a thread of its own."""

    def __init__(self, folder: Path, give: Callable[[socket.socket], None]):
        self.give, self.closed = give, False
        self.address = r"\\.\pipe\orch-browse-view-" + secrets.token_hex(16)
        self.key = secrets.token_bytes(32)
        self.room = threading.BoundedSemaphore(AT_ONCE)
        self.info = folder / INFO
        # no key asked here: accept() would wait for one caller's answer while everybody else stands in line
        self.listener = _listener(self.address)
        paths._replace_text(self.info, json.dumps({"address": self.address, "key": self.key.hex()}))
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    def _accept(self) -> None:
        while not self.closed:
            try:
                conn = self.listener.accept()
            except (OSError, EOFError):
                threading.Event().wait(LOOK)  # a caller that left at once; never a busy loop
                continue
            if self.closed or not self.room.acquire(blocking=False):
                conn.close()
                continue
            threading.Thread(target=self._prove, args=(conn,), daemon=True).start()

    def _prove(self, conn) -> None:
        try:
            deliver_challenge(_InTime(conn), self.key)
            answer_challenge(_InTime(conn), self.key)
        except (OSError, EOFError, ValueError, AssertionError, AuthenticationError):
            conn.close()
            return
        finally:
            self.room.release()
        with contextlib.suppress(OSError):
            self.give(_pair(conn))

    def close(self) -> None:
        self.closed = True
        with contextlib.suppress(OSError):
            Client(self.address, family="AF_PIPE").close()  # wakes the waiting accept
        self.thread.join(2)
        with contextlib.suppress(OSError):
            self.listener.close()
        with contextlib.suppress(OSError):
            self.info.unlink()


def connect(folder: Path) -> socket.socket:
    """The caller's end. OSError: no process answers, or it is not the one that wrote the key."""
    try:
        info = json.loads((folder / INFO).read_text(encoding="utf-8"))
        address, key = str(info["address"]), bytes.fromhex(info["key"])
        conn = Client(address, family="AF_PIPE")
        try:
            answer_challenge(_InTime(conn), key)
            deliver_challenge(_InTime(conn), key)
        except BaseException:
            conn.close()
            raise
    except (ValueError, KeyError, TypeError, EOFError, AssertionError, AuthenticationError) as e:
        raise OSError("no view") from e
    return _pair(conn)
