"""The light check and the merge queue's local check run in a temp folder of their own (ORCH-6619)."""

from __future__ import annotations

import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def light(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("ci_light_temp", ROOT / "scripts" / "ci_light.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    (tmp_path / "tmp").mkdir()
    (tmp_path / "shared").mkdir()
    monkeypatch.setattr(mod, "TEMP", str(tmp_path / "tmp"), raising=False)
    monkeypatch.setattr(mod, "host_slot", lambda first=False: None)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(tempfile, "tempdir", None)
    for k in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(k, str(tmp_path / "shared"))
    return mod


def _step(code: str) -> str:
    cmd = f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"
    return json.dumps([{"name": "one", "cwd": ".", "cmd": cmd}])


def _where(light, tmp_path, more: str = "") -> tuple[int, Path]:
    said = tmp_path / "said"
    code = f"import tempfile; t = tempfile.gettempdir(); open({str(said)!r}, 'w').write(t); open(t + '/left', 'w')"
    got = light.main(["--steps", _step(code + more)])
    return got, Path(said.read_text(encoding="utf-8"))


@pytest.mark.parametrize("more, code", [("", 0), ("; raise SystemExit(1)", 1)])
def test_a_light_check_has_its_own_folder_and_it_is_gone_at_the_end(light, tmp_path, more, code):
    got, where = _where(light, tmp_path, more)
    assert got == code
    assert where.parent == tmp_path / "tmp" and where.name.startswith("orch-check-")
    assert not where.exists() and not list((tmp_path / "shared").iterdir())
    assert os.environ["TMPDIR"] == tempfile.gettempdir() == str(tmp_path / "shared")  # as before for this process


def test_inside_a_check_that_has_its_own_it_stays_there(light, tmp_path, monkeypatch):
    given = tmp_path / "orch-check-abc"
    given.mkdir()
    (given / "keep").write_text("x")
    monkeypatch.setenv("TMPDIR", str(given))
    code, where = _where(light, tmp_path)
    assert code == 0 and where.parent == given and not where.exists()
    assert (given / "keep").exists()  # only what it made itself goes


def test_on_github_the_job_keeps_its_folder(light, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert _where(light, tmp_path)[1] == tmp_path / "shared"


def test_a_plan_makes_no_folder(light, tmp_path):
    assert light.main(["--steps", _step("pass"), "--plan"]) == 0
    assert not list((tmp_path / "tmp").iterdir())


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS file flags and access rules (ACL)")
def test_a_locked_and_guarded_file_goes_too_and_nothing_behind_a_link_changes(light, tmp_path):
    d, out = tmp_path / "d", tmp_path / "outside"
    d.mkdir()
    for f in (d / "f", out):
        f.write_text("x")
        subprocess.run(["chmod", "+a", "group:everyone deny delete", str(f)], check=True)
        subprocess.run(["chflags", "uchg", str(f)], check=True)
    (d / "link").symlink_to(out)
    try:
        assert light.drop_folder(d) and not d.exists()
        rights = subprocess.run(["ls", "-leO", str(out)], capture_output=True, text=True).stdout
        assert "deny delete" in rights and "uchg" in rights
    finally:
        for f in (d / "f", out):
            subprocess.run(["chflags", "nouchg", str(f)], capture_output=True)
            subprocess.run(["chmod", "-N", str(f)], capture_output=True)
