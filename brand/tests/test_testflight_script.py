"""mobile/scripts/testflight.sh says in plain words why a build stopped (ORCH-5889): Apple's tools are stand-ins."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "mobile" / "scripts" / "testflight.sh"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the script runs on a Mac only")


def _run(tmp_path, build_output):
    bin_dir, repo = tmp_path / "bin", tmp_path / "repo"
    bin_dir.mkdir()
    (repo / "mobile").mkdir(parents=True)
    (repo / "mobile" / "project.yml").write_text("name: x\n")
    out = tmp_path / "build-output.txt"
    out.write_text(build_output)
    for name, body in {
        "xcrun": "echo 27.0",
        "xcodegen": "true",
        "uv": "echo 261225.1",
        "xcodebuild": f"cat '{out}'; exit 65",
    }.items():
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_dir / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "HOME": str(tmp_path)}
    env.update(ORCH_REPO=str(repo), TF_WORKTREE=str(tmp_path / "wt"), TMPDIR=str(tmp_path), GITHUB_ACTIONS="true")
    env.update(ASC_KEY_PATH=str(out), TF_HEAVY="")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "x"]):
        subprocess.run(git + args, check=True, env=env)
    notes = tmp_path / "notes.txt"
    notes.write_text("new\n")
    return subprocess.run([shutil.which("sh"), str(SCRIPT), "HEAD", str(notes)], env=env, capture_output=True, text=True)


def test_a_part_without_a_profile_is_named(tmp_path):
    line = "x: error: No profiles for 'io.severin.orch.share' were found: Xcode couldn't find any (target 'OrchShare')\n"
    r = _run(tmp_path, line * 2)
    assert r.returncode == 1
    assert "::error::Apple has no profile for these parts of the iPhone app (App IDs): io.severin.orch.share." in r.stderr


def test_two_parts_are_both_named(tmp_path):
    r = _run(tmp_path, "error: No profiles for 'b.two' were found\nerror: No profiles for 'a.one' were found\n")
    assert "(App IDs): a.one b.two." in r.stderr


def test_another_failure_points_at_the_logs(tmp_path):
    r = _run(tmp_path, "error: something else\n")
    assert r.returncode == 1
    assert "see archive.log and export.log in" in r.stderr
    assert "no profile" not in r.stderr


def test_every_release_carries_the_feel_check_after_its_own_words(tmp_path):
    _run(tmp_path, "error: something else\n")
    (notes,) = tmp_path.glob("tf-*/what-to-test.txt")
    text = notes.read_text()
    assert text.startswith("new\n\nFeel check")
    assert "Swipe back" in text and "voice memo" in text
    assert len(text) < 4000  # App Store Connect's limit for "What to test"
