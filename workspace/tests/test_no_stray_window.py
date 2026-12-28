"""No empty console window on Windows (ORCH-6570). A venv's python.exe is a launcher: started with
DETACHED_PROCESS it has no console, so its real Python opens a new one that the person sees, for as long as
the program runs. Every background start of orch uses procs.background_popen_kwargs: a hidden console."""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from orch import procs

SRC = Path(procs.__file__).parent
DETACHED = 0x00000008


def _flags(tree):
    """Every whole number a file gives to `creationflags`, and every use of DETACHED_PROCESS."""
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and n.attr == "DETACHED_PROCESS":
            yield n.lineno, DETACHED
        elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):
            for side in (n.left, n.right):
                if isinstance(side, ast.Constant) and isinstance(side.value, int):
                    yield n.lineno, side.value


def test_no_background_start_goes_without_a_console():
    found = [
        f"{p.relative_to(SRC)}:{line}"
        for p in sorted(SRC.rglob("*.py"))
        if "creationflags" in (text := p.read_text(encoding="utf-8"))
        for line, value in _flags(ast.parse(text))
        if value == DETACHED
    ]
    assert found == []


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has console windows")
def test_a_background_program_has_no_window_a_person_sees():
    code = (
        "import ctypes; k = ctypes.WinDLL('kernel32'); k.GetConsoleWindow.restype = ctypes.c_void_p;"
        "u = ctypes.WinDLL('user32'); h = k.GetConsoleWindow();"
        "print(bool(h and u.IsWindowVisible(ctypes.c_void_p(h))))"
    )
    p = subprocess.Popen(
        [sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, **procs.background_popen_kwargs()
    )
    assert p.communicate(timeout=60)[0].strip() == "False"
