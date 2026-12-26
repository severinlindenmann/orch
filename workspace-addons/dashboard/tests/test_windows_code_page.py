"""The core writes UTF-8 (orch.cli._main). Windows reads a child's output in the computer's code page (cp1252)
unless the call names an encoding: "Zürich" came back garbled, and "Á" (a byte cp1252 does not have) stopped the
read, so the page showed nothing or an error instead of the core's answer. The stand-in decodes the way Windows
does when no encoding is named."""

import ast
import json
import subprocess
from pathlib import Path

import pytest

from orch_dashboard import actions, data

SRC = Path(actions.__file__).parent


def windows_run(said: str):
    def run(argv, **kw):
        text = said.encode("utf-8").decode(kw.get("encoding") or "cp1252", kw.get("errors") or "strict")
        return subprocess.CompletedProcess(argv, 0, text, "")

    return run


def test_a_read_of_the_core_keeps_umlauts_on_windows(tmp_path, monkeypatch):
    said = json.dumps({"title": "Zürich Ánna"}, ensure_ascii=False)
    monkeypatch.setattr(data, "_run", windows_run(said))
    assert data._run_orch("orch", ["ticket", "show", "ORCH-1", "--json"], tmp_path, 5) == {
        "title": "Zürich Ánna"
    }


def _calls_without_encoding(path: Path) -> list[int]:
    """Lines of calls that capture a child's output as text, hand it no input, and name no encoding."""
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        text = isinstance(kw.get("text"), ast.Constant) and kw["text"].value is True
        if text and "capture_output" in kw and "input" not in kw and "encoding" not in kw:
            out.append(node.lineno)
    return out


@pytest.mark.parametrize("name", ["actions.py", "data.py"])
def test_every_capture_of_the_core_names_utf8(name):
    """Every click runs the core and shows its answer: none of them may fall back to the code page. (A call that
    hands the core input is left out: what the core reads there is its own matter.)"""
    left = _calls_without_encoding(SRC / name)
    # data.py: `git rev-parse` prints commit ids only
    allowed = {"data.py": 1}.get(name, 0)
    assert len(left) == allowed, f"{name}: text=True without encoding at lines {left}"
