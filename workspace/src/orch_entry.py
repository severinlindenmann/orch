"""Stdlib-only console entry guard; never import orch until its reinstall finishes."""

import os
import stat
import sys
import time
from pathlib import Path

# above pagelaunch.UPDATE_TIMEOUT (1800 s): a long reinstall stays protected; a dead owner clears it sooner
MAX_AGE = 2100


def real_home() -> Path:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        a = ctypes.WinDLL("advapi32", use_last_error=True)
        u = ctypes.WinDLL("userenv", use_last_error=True)
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        a.OpenProcessToken.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
        u.GetUserProfileDirectoryW.argtypes = [
            ctypes.c_void_p,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        token = ctypes.c_void_p()
        if not a.OpenProcessToken(k.GetCurrentProcess(), 8, ctypes.byref(token)):
            raise OSError("could not locate the account profile")
        try:
            size = wintypes.DWORD()
            u.GetUserProfileDirectoryW(token, None, ctypes.byref(size))
            if not 0 < size.value <= 32768:
                raise OSError("could not locate the account profile")
            buf = ctypes.create_unicode_buffer(size.value)
            if not u.GetUserProfileDirectoryW(token, buf, ctypes.byref(size)):
                raise OSError("could not locate the account profile")
            return Path(buf.value)
        finally:
            k.CloseHandle(token)
    try:
        import pwd

        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError):
        return Path.home()


def marker_path(home: Path) -> Path:
    return home / "finish.updating"


def step_path(home: Path) -> Path:
    """The step the Windows finisher is on (JSON, written by it, removed when it ends)."""
    return home / "finish.step"


def _took(seconds: float) -> str:
    return f"{int(seconds)} s" if seconds < 90 else f"{round(seconds / 60)} min"


def still_updating(homes: list[Path]) -> str:
    """The answer while the marker is held: the finisher's step and its time, when it says so (ORCH-1794)."""
    import json

    for home in homes:
        if not updating(home):
            continue
        try:
            with step_path(home).open("rb") as f:
                data = json.loads(f.read(4096).decode("utf-8"))
            n, of, label = int(data["n"]), int(data["of"]), " ".join(str(data["label"]).split())[:120]
            since, began = float(data["since"]), float(data["began"])
        except (OSError, ValueError, TypeError, KeyError):
            continue
        now = time.time()
        if not 0 < n <= of < 100 or not 0 <= now - began < MAX_AGE:
            continue
        log = home / "finish.log"
        return (
            f"orch is still updating: step {n} of {of}, {label} ({_took(max(0, now - since))} so far, "
            f"{_took(max(0, now - began))} in all). Try again in a moment. Progress: {log}"
        )
    return "orch is still updating, try again in a moment."


def strict() -> bool:
    """ORCH_HOME_STRICT (anything but empty or 0), the same test as orch.addons.home()."""
    return os.environ.get("ORCH_HOME_STRICT", "") not in ("", "0")


def home_candidates() -> list[Path]:
    """ORCH_HOME (when a usable folder), then the account's ~/.orch-tool. With ORCH_HOME set and strict
    (tests, e2e lanes), only ORCH_HOME: the real home is never looked at (empty if ORCH_HOME is bad)."""
    homes = []
    env = os.environ.get("ORCH_HOME")
    if env:
        try:
            home = Path(env).resolve()
            info = home.stat()
            # Detect replacements independently of core's rules for choosing a home.
            if stat.S_ISDIR(info.st_mode) and (sys.platform == "win32" or info.st_uid == os.getuid()):
                homes.append(home)
        except (OSError, ValueError, RuntimeError):
            pass
    if env and strict():
        return homes
    return [*homes, (real_home() / ".orch-tool").resolve()]


def alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = ctypes.c_void_p
        k.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = k.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5  # access denied does not mean dead
        try:
            code = wintypes.DWORD()
            return not k.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
        finally:
            k.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def updating(home: Path) -> bool:
    mark = marker_path(home)
    try:
        before = mark.lstat()
        if not stat.S_ISREG(before.st_mode):
            return False
        if sys.platform != "win32" and before.st_uid != os.getuid():
            return False
        flags = os.O_RDONLY
        if sys.platform != "win32":
            flags |= os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(mark, flags)
        try:
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) or (before.st_dev, before.st_ino) != (
                opened.st_dev,
                opened.st_ino,
            ):
                return False
            if sys.platform != "win32" and opened.st_uid != os.getuid():
                return False
            # a file just written can read a few microseconds ahead of the clock on Windows: allow 2 s
            if not -2 <= time.time() - opened.st_mtime < MAX_AGE:
                return False
            data = os.read(fd, 64)
        finally:
            os.close(fd)
        if len(data) == 64 or not data.strip().isdigit():
            return False
        pid = int(data.strip())
        return 1 < pid <= 0xFFFFFFFF and alive(pid)
    except (OSError, ValueError, OverflowError):
        return False


def is_record_hook(argv: list[str]) -> bool:
    """`orch record [flags] hook ...`: a tool's hook call, which must end with exit 0 whatever happens (only
    --strict refuses). The first word after `record` that is not a flag (nor the value of `--by`) is `hook`.
    A global flag before `record` (`orch --json record hook`) or another flag that takes a value before `hook`
    is not seen here: that form goes to the parser. Stdlib only: checked before orch is imported. The same
    rule as orch.is_record_hook (a copy, never an import of orch; tests/test_record_hook.py checks they
    agree)."""
    if argv[:1] != ["record"]:
        return False
    rest = iter(argv[1:])
    for word in rest:
        if word == "--by":
            next(rest, None)
        elif not word.startswith("-"):
            return word == "hook"
    return False


def _record_hook(argv: list[str]) -> int:
    """The console script's `orch record hook`: a watchdog (exit 0 after 4 s) runs before orch is imported,
    and whatever fails (an update in progress, a broken install, an import that hangs or raises, a SystemExit)
    ends with nothing on stdout, at most one stderr line and exit 0 (2 only with --strict): a tool's hook exit
    2 would block the tool call. orch.cli replaces the watchdog with its own before it writes anything."""
    import threading

    dog = threading.Timer(4.0, lambda: os._exit(0))
    dog.daemon = True
    dog.start()
    try:
        if any(updating(home) for home in home_candidates()):
            raise RuntimeError("orch is still updating")  # never import a half-installed orch
        from orch.cli import main as cli_main

        return cli_main(argv, watchdog=dog)
    except BaseException:  # noqa: BLE001 - a tool's hook
        code = 2 if "--strict" in argv else 0
        try:
            sys.stderr.write(("Refused: " if code else "orch: ") + "nothing was recorded.\n")
        except BaseException:  # noqa: BLE001 - not even a closed stderr may change the exit code
            pass
        return code
    finally:
        dog.cancel()


def is_tool_hook(argv: list[str]) -> bool:
    """`orch work-check --hook <tool>` (the tool's prompt and stop hook) and `orch protected-check --hook
    <tool>` (its before-command hook): both end with exit 0 always. While orch updates they print nothing
    and exit 0 (ORCH-3068, ORCH-5598): exit 3 showed a hook error each turn. Copied into the stand-in."""
    return argv[:1] in (["work-check"], ["protected-check"]) and "--hook" in argv


NOT_FINISHED = "orch is still updating or its last update did not finish. Try again in a moment; "

PUT_BACK = "The last update did not finish, so orch is the version before again."


def put_back_unfinished() -> bool:
    """orch does not start and no update runs: an update was cut off (power loss, killed) before the new orch
    had shown that it starts. The version before still lies beside it, with the code that puts it back
    (orch.keepold; ORCH-6576). True: it is back. Copied into the stand-in."""
    helper = Path(sys.prefix + ".orch-backup-bin") / "keepold.py"
    if not helper.is_file():
        return False
    import runpy

    try:
        return runpy.run_path(str(helper))["put_back_unfinished"](sys.prefix) is True
    except Exception:  # noqa: BLE001 - then the caller says what to do
        return False


def run_again(argv: list[str]):
    """The same command with the orch that is back. The words go to stderr: stdout stays the command's own."""
    print(PUT_BACK, file=sys.stderr, flush=True)
    os.execv(sys.executable, [sys.executable, "-I", "-P", "-m", "orch", *argv])


STAND_IN_MAIN = """

def main():
    argv = sys.argv[1:]
    if is_record_hook(argv):  # a tool's hook: never block the tool, the same exits as orch_entry
        if "--strict" in argv:
            sys.stderr.write("Refused: nothing was recorded.\\n")
            return 2
        sys.stderr.write("orch: nothing was recorded.\\n")
        return 0
    if is_tool_hook(argv):  # a tool's reminder or before-command hook: silent, never an error
        return 0
    text = "orch is still updating, try again in a moment."
    try:  # the same line as orch_entry while the finisher holds the marker: its step and time (ORCH-4096)
        homes = home_candidates()
        if any(updating(home) for home in homes):
            text = still_updating(homes)
        else:  # no update runs, yet orch's files are missing: put them back or say what to do (R8.4)
            if put_back_unfinished():
                run_again(argv)
            text = NOT_FINISHED + REINSTALL
    except Exception:  # noqa: BLE001 - the stand-in never shows a traceback
        pass
    sys.stderr.write(text + "\\n")
    if "--json" in argv:  # a script parses stdout: an error object, never plain text (ORCH-3398)
        import json

        # ASCII: a legacy Windows code page on stdout never fails
        sys.stdout.write(json.dumps({"error": text, "updating": True}) + "\\n")
    return 3
"""

REINSTALL_WIN = (
    "if this stays, install orch again in PowerShell: "
    "irm https://raw.githubusercontent.com/severinlindenmann/orch/main/install.ps1 | iex"
)
REINSTALL_POSIX = (
    "if this stays, install orch again: "
    "curl -fsSL https://raw.githubusercontent.com/severinlindenmann/orch/main/install.sh | sh"
)
STAND_IN_PARTS = (
    real_home,
    marker_path,
    step_path,
    _took,
    still_updating,
    strict,
    home_candidates,
    alive,
    updating,
    put_back_unfinished,
    run_again,
)


def stand_in_source() -> str:
    """orch's stand-in while a reinstall replaces orch: the marker check and step line and is_record_hook
    copied from here, and a main that says "still updating" like orch_entry. Built when written (rarely), so
    each rule has one source. Stdlib only: it runs while orch's own files are gone."""
    import inspect

    reinstall = REINSTALL_WIN if sys.platform == "win32" else REINSTALL_POSIX
    head = (
        f'"""orch\'s stand-in while a reinstall replaces orch ({STAND_IN_TAG})."""\n'
        "import os\nimport stat\nimport sys\nimport time\nfrom pathlib import Path\n\n"
        f"MAX_AGE = {MAX_AGE!r}\nREINSTALL = {reinstall!r}\n"
        f"NOT_FINISHED = {NOT_FINISHED!r}\nPUT_BACK = {PUT_BACK!r}\n\n\n"
    )
    parts = [inspect.getsource(f) for f in (*STAND_IN_PARTS, is_record_hook, is_tool_hook)]
    return head + "\n\n".join(parts) + STAND_IN_MAIN


STAND_IN_TAG = "orch_entry stand-in v7; no package owns it"
STAND_IN_PTH = "zz-orch-stand-in.pth"


def ensure_stand_in() -> None:
    """While uv replaces orch's packages, orch_entry is briefly missing and the console script failed with a
    traceback (No module named 'orch_entry'). A .pth (which no package owns, so a reinstall leaves it) puts a
    folder outside site-packages at the END of sys.path; its orch_entry is found only while the real one is
    gone and says "still updating". Written once per tool environment; best effort."""
    try:
        import sysconfig

        site = Path(sysconfig.get_paths()["purelib"])
        folder = Path(sys.prefix) / "orch-stand-in"
        pth = site / STAND_IN_PTH
        line = str(folder) + "\n"
        entry = folder / "orch_entry.py"
        if pth.is_file() and pth.read_text(encoding="utf-8") == line and entry.is_file():
            if STAND_IN_TAG in entry.read_text(encoding="utf-8")[:200]:
                return
        if not (Path(sys.prefix) / "uv-receipt.toml").is_file() or not site.is_dir():
            return  # only in orch's uv tool environment
        folder.mkdir(exist_ok=True)
        (folder / "orch_entry.py").write_text(stand_in_source(), encoding="utf-8")
        pth.write_text(line, encoding="utf-8")
    except (OSError, KeyError, ValueError):
        pass


# How long a command waits for an update to end before it says "still updating" (ORCH-3398). The package swap
# itself takes seconds; the download happens before the marker is taken. ORCH_UPDATE_WAIT sets it (0 = none).
WAIT_S = 90.0


def default_wait() -> float:
    """On Windows a waiting orch runs from the very tool folder the finisher must replace: it held the folder,
    uv failed "Access is denied" halfway and orch was broken for the retry (ORCH-4096). There it answers at
    once; elsewhere it waits out the short in-place swap."""
    return 0.0 if sys.platform == "win32" else WAIT_S


def wait_limit() -> float:
    try:
        return max(0.0, min(float(os.environ.get("ORCH_UPDATE_WAIT", default_wait())), 600.0))
    except ValueError:
        return default_wait()


def wait_out(homes: list[Path], limit: float, tell: bool) -> bool:
    """True once no update holds a marker, polling for at most `limit` seconds. `tell`: one stderr line that
    it waits (only when a person sees stderr, so a script's output stays as it was)."""
    deadline = time.monotonic() + limit
    told = False
    while any(updating(home) for home in homes):
        if time.monotonic() >= deadline:
            return False
        if tell and not told:
            print(f"orch is updating, waiting up to {int(limit)} s ...", file=sys.stderr)
            told = True
        time.sleep(0.25)
    return True


def refuse_updating(argv: list[str], text: str) -> int:
    """The answer while orch updates: the words on stderr and, with --json, an error object on stdout (the
    shape orch.cli prints for a refusal), so a script never reads plain text where it parses JSON."""
    print(text, file=sys.stderr)
    if "--json" in argv:
        import json

        print(json.dumps({"error": text, "updating": True}, ensure_ascii=False))
    return 3


def half_installed(e: Exception) -> bool:
    """orch's own files do not fit together: an update was stopped while uv replaced them, and uv may still
    be at work although the marker's process is gone (ORCH-4916). Only an error about orch's own modules and
    files, and only in orch's uv tool folder: a source checkout keeps its traceback."""
    if not (Path(sys.prefix) / "uv-receipt.toml").is_file():
        return False

    def own(name) -> bool:
        return isinstance(name, str) and name.split(".")[0] in ("orch", "orch_ui")

    if isinstance(e, ImportError):
        return own(e.name)
    if isinstance(e, AttributeError):  # a new module next to an old one
        return isinstance(e.obj, type(sys)) and own(e.obj.__name__)
    if isinstance(e, FileNotFoundError) and isinstance(e.filename, (str, os.PathLike)):
        return (Path(__file__).resolve().parent / "orch") in Path(e.filename).resolve().parents
    return False


def main():
    ensure_stand_in()
    argv = sys.argv[1:]
    if is_record_hook(argv):
        return _record_hook(argv)
    homes = home_candidates()
    if any(updating(home) for home in homes):
        if is_tool_hook(argv):
            return 0
        # a tool's hook never waits (the tool call would hang); everything else waits out the short swap
        limit = 0.0 if "--hook" in argv else wait_limit()
        tell = "--json" not in argv and sys.stderr.isatty()
        if not wait_out(homes, limit, tell):
            return refuse_updating(argv, still_updating(homes))
    cli_main = None
    try:
        from orch.cli import main as cli_main

        return cli_main()
    except Exception as e:
        half = half_installed(e)
        if not half and (cli_main is not None or is_tool_hook(argv)):
            raise
        if is_tool_hook(argv):
            return 0
        if put_back_unfinished():
            run_again(argv)
        if not half:
            raise
        again = REINSTALL_WIN if sys.platform == "win32" else REINSTALL_POSIX
        return refuse_updating(argv, NOT_FINISHED + again)
