"""ORCH-5107: with no space left on the disk every writing command answers in one plain sentence (exit 2),
and leaves the files as they were: no traceback, no half ticket, no lock or temp file."""

from __future__ import annotations

import errno
import json
import os
import tempfile

import pytest

from orch import tickets
from orch.errors import disk_full

SENTENCE = (
    "Refused: The disk is full, so orch could not save this. Free some disk space (empty the trash, delete "
    "large files you no longer need), then try again.\n"
)


def _files(root) -> dict[str, bytes]:
    """The tickets and settings; not .orch/run and logs (locks that stay by design, best-effort lines)."""
    orch = root / ".orch"
    found = [*(orch / "tickets").rglob("*"), *orch.glob("*")]
    return {str(p.relative_to(orch)): p.read_bytes() for p in found if p.is_file()}


def _full(name) -> OSError:
    return OSError(errno.ENOSPC, "No space left on device", str(name))


@pytest.fixture
def no_new_files(monkeypatch):
    """The disk takes no new file: the ticket lock, and every temp file a write goes through."""
    real_open = os.open

    def os_open(path, flags, *a, **k):
        if flags & os.O_CREAT and "/.orch/" in os.fsdecode(path).replace("\\", "/"):
            raise _full(path)
        return real_open(path, flags, *a, **k)

    def write_text(self, *a, **k):
        raise _full(self)

    def mkstemp(*a, **k):
        raise _full(k.get("dir"))

    monkeypatch.setattr(os, "open", os_open)
    monkeypatch.setattr(tempfile, "mkstemp", mkstemp)
    monkeypatch.setattr("pathlib.Path.write_text", write_text)


@pytest.fixture
def no_room_for_text(monkeypatch):
    """The disk still takes an empty file (the lock), but not the ticket's text: the later failure."""

    def fsync(fd):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "fsync", fsync)


COMMANDS = {
    "ticket new": ("ticket", "new", "Plan the spring sale", "--by", "human:t"),
    "check add": ("check", "add", "{tid}", "Third step", "--by", "human:t"),
    "ticket status": ("ticket", "status", "{tid}", "waiting", "--by", "human:t"),
    "ask": ("ask", "{tid}", "Which one?", "--option", "A", "--option", "B", "--by", "agent:t"),
}
CONFIG_SET = ("config", "set", "workspace.description", "Spring sale")


@pytest.mark.parametrize("name", [*COMMANDS, "config set"])
def test_no_new_file_fits(proj, new_ticket, run, name, request):
    tid = new_ticket("Here")
    before = _files(proj)
    request.getfixturevalue("no_new_files")
    code, out, err = run(*(a.format(tid=tid) for a in COMMANDS.get(name, CONFIG_SET)))
    assert (code, out, err) == (2, "", SENTENCE)
    assert _files(proj) == before


@pytest.mark.parametrize("name", ["check add", "ticket status", "ask"])
def test_the_text_does_not_fit(proj, new_ticket, run, name, request):
    tid = new_ticket("Here")
    before = _files(proj)
    request.getfixturevalue("no_room_for_text")
    code, _, err = run(*(a.format(tid=tid) for a in COMMANDS[name]))
    assert (code, err) == (2, SENTENCE)
    assert _files(proj) == before
    assert tickets.load(proj, tid)["title"] == "Here"


def test_json_carries_the_sentence_too(proj, new_ticket, run, request):
    tid = new_ticket("Here")
    request.getfixturevalue("no_new_files")
    code, out, _ = run("check", "add", tid, "Third step", "--by", "human:t", "--json")
    assert code == 2 and json.loads(out)["error"].startswith("The disk is full")


def test_only_a_full_disk_counts():
    windows = OSError(errno.EINVAL, "disk full")
    windows.winerror = 112
    assert disk_full(_full("x")) and disk_full(windows)
    assert disk_full(OSError(errno.EACCES, "no")) is None and disk_full(ValueError("x")) is None


def test_no_folder_for_temporary_files_is_a_sentence_too():
    """On a full disk Python finds no temp folder and says "not found" (errno 2), as `orch run start` did."""
    e = FileNotFoundError(errno.ENOENT, "No usable temporary directory found in ['/tmp', '/x']")
    assert "The disk is probably full" in str(disk_full(e))
    assert disk_full(FileNotFoundError(errno.ENOENT, "No such file or directory", "x")) is None
