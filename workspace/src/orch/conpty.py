"""A program on its own terminal (ORCH-2483): a Windows pseudo console (ConPTY), or a pty on a Mac and Linux.

orch's terminal host (orch.ptyhost) starts the helper through `spawn`. Windows has had the pseudo console
since Windows 10 1809; it is called straight from kernel32 with ctypes (no extra package, no admin rights).
The Mac and Linux side exists so the host's own tests run everywhere; live sessions there run in tmux.

A Pty has: pid, read() -> bytes (b"" once the program ended), write(bytes), resize(cols, rows), kill()."""

from __future__ import annotations

import os
import subprocess
import sys
import threading


def supported() -> bool:
    """This machine can give a program its own terminal without tmux."""
    if sys.platform != "win32":
        return hasattr(os, "openpty")
    try:
        import ctypes

        return hasattr(ctypes.WinDLL("kernel32"), "CreatePseudoConsole")
    except (OSError, AttributeError):
        return False


def spawn(argv: list[str], cwd: str | None, env: dict[str, str], cols: int, rows: int):
    return (_WinPty if sys.platform == "win32" else _PosixPty)(argv, cwd, env, cols, rows)


class _PosixPty:
    def __init__(self, argv, cwd, env, cols, rows):
        import pty

        self._master, slave = pty.openpty()
        self._size(slave, cols, rows)
        try:
            self._proc = subprocess.Popen(
                argv, cwd=cwd, env=env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                preexec_fn=lambda: self._own_terminal(),
            )  # fmt: skip
        finally:
            os.close(slave)
        self.pid = self._proc.pid

    @staticmethod
    def _own_terminal() -> None:
        import fcntl
        import termios

        fcntl.ioctl(0, termios.TIOCSCTTY, 0)

    @staticmethod
    def _size(fd: int, cols: int, rows: int) -> None:
        import fcntl
        import struct
        import termios

        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def read(self) -> bytes:
        try:
            return os.read(self._master, 65536)
        except OSError:  # the program ended (EIO on Linux)
            return b""

    def write(self, data: bytes) -> None:
        while data:
            data = data[os.write(self._master, data) :]

    def resize(self, cols: int, rows: int) -> None:
        self._size(self._master, cols, rows)

    def kill(self) -> None:  # posix-only: this class is the pty of a Mac and Linux (spawn picks it there)
        import signal

        for sig in (signal.SIGHUP, signal.SIGKILL):
            try:
                os.killpg(self.pid, sig)
            except (ProcessLookupError, PermissionError):
                break
            try:
                self._proc.wait(timeout=2)
                break
            except subprocess.TimeoutExpired:
                continue


class _WinPty:
    """CreatePseudoConsole + CreateProcessW. The program's output ends (read gives b"") once it has ended:
    the pseudo console is closed then, which is what ends its output pipe."""

    def __init__(self, argv, cwd, env, cols, rows):
        import ctypes
        from ctypes import wintypes as w

        self._ct = ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k = k

        class COORD(ctypes.Structure):
            _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

        class STARTUPINFOW(ctypes.Structure):
            _fields_ = [
                ("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
                ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
                ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE),
                ("hStdError", w.HANDLE),
            ]  # fmt: skip

        class STARTUPINFOEXW(ctypes.Structure):
            _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

        class PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("hProcess", w.HANDLE), ("hThread", w.HANDLE),
                ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD),
            ]  # fmt: skip

        self._COORD = COORD
        vp, sz = ctypes.c_void_p, ctypes.c_size_t
        ph = ctypes.POINTER(w.HANDLE)
        k.CreatePipe.argtypes, k.CreatePipe.restype = [ph, ph, vp, w.DWORD], w.BOOL
        k.CreatePseudoConsole.argtypes = [COORD, w.HANDLE, w.HANDLE, w.DWORD, ctypes.POINTER(vp)]
        k.CreatePseudoConsole.restype = ctypes.c_long
        k.ResizePseudoConsole.argtypes, k.ResizePseudoConsole.restype = [vp, COORD], ctypes.c_long
        k.ClosePseudoConsole.argtypes, k.ClosePseudoConsole.restype = [vp], None
        k.InitializeProcThreadAttributeList.argtypes = [vp, w.DWORD, w.DWORD, ctypes.POINTER(sz)]
        k.InitializeProcThreadAttributeList.restype = w.BOOL
        k.UpdateProcThreadAttribute.argtypes = [vp, w.DWORD, sz, vp, sz, vp, vp]
        k.UpdateProcThreadAttribute.restype = w.BOOL
        k.DeleteProcThreadAttributeList.argtypes, k.DeleteProcThreadAttributeList.restype = [vp], None
        k.CreateProcessW.argtypes = [
            w.LPCWSTR, w.LPWSTR, vp, vp, w.BOOL, w.DWORD, vp, w.LPCWSTR,
            ctypes.POINTER(STARTUPINFOEXW), ctypes.POINTER(PROCESS_INFORMATION),
        ]  # fmt: skip
        k.CreateProcessW.restype = w.BOOL
        dp = ctypes.POINTER(w.DWORD)
        k.ReadFile.argtypes, k.ReadFile.restype = [w.HANDLE, vp, w.DWORD, dp, vp], w.BOOL
        k.WriteFile.argtypes, k.WriteFile.restype = [w.HANDLE, vp, w.DWORD, dp, vp], w.BOOL
        k.CloseHandle.argtypes, k.CloseHandle.restype = [w.HANDLE], w.BOOL
        k.WaitForSingleObject.argtypes, k.WaitForSingleObject.restype = [w.HANDLE, w.DWORD], w.DWORD
        k.TerminateProcess.argtypes, k.TerminateProcess.restype = [w.HANDLE, w.UINT], w.BOOL

        def fail(what: str):
            raise OSError(f"{what} failed (Windows error {ctypes.get_last_error()})")

        in_r, in_w, out_r, out_w = w.HANDLE(), w.HANDLE(), w.HANDLE(), w.HANDLE()
        if not k.CreatePipe(ctypes.byref(in_r), ctypes.byref(in_w), None, 0):
            fail("CreatePipe")
        if not k.CreatePipe(ctypes.byref(out_r), ctypes.byref(out_w), None, 0):
            fail("CreatePipe")
        hpc = vp()
        hr = k.CreatePseudoConsole(COORD(cols, rows), in_r, out_w, 0, ctypes.byref(hpc))
        k.CloseHandle(in_r)  # the pseudo console holds its own copies
        k.CloseHandle(out_w)
        if hr != 0:
            k.CloseHandle(in_w)
            k.CloseHandle(out_r)
            raise OSError(f"CreatePseudoConsole failed (0x{hr & 0xFFFFFFFF:08x})")
        self._hpc, self._in, self._out = hpc, in_w, out_r
        self._lock = threading.Lock()
        self._closed = False

        size = sz()
        k.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        self._attrs = ctypes.create_string_buffer(size.value)
        if not k.InitializeProcThreadAttributeList(self._attrs, 1, 0, ctypes.byref(size)):
            fail("InitializeProcThreadAttributeList")
        # PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE: the value is the pseudo console's handle itself
        if not k.UpdateProcThreadAttribute(self._attrs, 0, 0x00020016, hpc, ctypes.sizeof(vp), None, None):
            fail("UpdateProcThreadAttribute")
        si = STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        # STARTF_USESTDHANDLES with no handles: the program takes the pseudo console, never this host's own
        # (redirected) streams
        si.StartupInfo.dwFlags = 0x00000100
        si.lpAttributeList = ctypes.addressof(self._attrs)
        pi = PROCESS_INFORMATION()
        block = "".join(f"{k_}={v}\0" for k_, v in sorted(env.items(), key=lambda kv: kv[0].upper())) + "\0"
        cmd = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
        # EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT
        ok = k.CreateProcessW(
            None, cmd, None, None, False, 0x00080000 | 0x00000400, ctypes.create_unicode_buffer(block),
            cwd or None, ctypes.byref(si), ctypes.byref(pi),
        )  # fmt: skip
        if not ok:
            err = ctypes.get_last_error()
            self._close_console()
            raise OSError(f"The program could not be started (Windows error {err}): {argv[0]}")
        k.CloseHandle(pi.hThread)
        self._proc, self.pid = pi.hProcess, int(pi.dwProcessId)
        threading.Thread(target=self._when_ended, daemon=True).start()

    def _when_ended(self) -> None:
        import time

        self._k.WaitForSingleObject(self._proc, 0xFFFFFFFF)
        time.sleep(0.3)  # what it wrote last is still on its way through the pseudo console
        self._close_console()

    def _close_console(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._k.ClosePseudoConsole(self._hpc)  # ends the output pipe; read() keeps draining meanwhile
        self._k.DeleteProcThreadAttributeList(self._attrs)
        self._k.CloseHandle(self._in)

    def read(self) -> bytes:
        ct = self._ct
        buf = ct.create_string_buffer(65536)
        n = ct.c_ulong(0)
        if not self._k.ReadFile(self._out, buf, len(buf), ct.byref(n), None) or n.value == 0:
            return b""
        return buf.raw[: n.value]

    def write(self, data: bytes) -> None:
        ct = self._ct
        n = ct.c_ulong(0)
        while data and not self._closed:
            if not self._k.WriteFile(self._in, data, len(data), ct.byref(n), None):
                raise OSError("The terminal no longer takes input.")
            data = data[n.value :]

    def resize(self, cols: int, rows: int) -> None:
        if not self._closed:
            self._k.ResizePseudoConsole(self._hpc, self._COORD(cols, rows))

    def kill(self) -> None:
        """End the program: its console closes (as a closed terminal window), then the process is ended."""
        threading.Thread(target=self._close_console, daemon=True).start()
        if self._k.WaitForSingleObject(self._proc, 2000) != 0:
            self._k.TerminateProcess(self._proc, 1)
