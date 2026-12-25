"""ORCH-3125: shipped fixes reach unchanged copies; the person's edits always win."""

import hashlib
import json
from pathlib import Path

import pytest

from orch_personal import meetings_live, ways


@pytest.mark.parametrize("name", ["companion", "outlook-calendar"])
def test_refresh_unchanged_copy_preserves_on_and_off(ws, monkeypatch, name):
    ways.add_template(ws, name)
    dest = ways.folder(ws) / name
    before = ways.fingerprint(dest)
    files = ways._template_files(name)
    files["new.py"] = b"print('updated')\n"
    original = ways._template_files
    monkeypatch.setattr(ways, "_template_files", lambda n: files if n == name else original(n))
    ways._update(ws, name, on=True, fingerprint=before)
    ways.reset_template_refresh()  # the shipped files changed "since the process started"
    row = next(r for r in ways.status(ws) if r["way"] == name)
    assert row["on"] and not row["changed"]
    assert (dest / "new.py").read_bytes() == files["new.py"]
    ways._update(ws, name, on=False)
    files["new.py"] = b"print('updated again')\n"
    ways.reset_template_refresh()
    assert not next(r for r in ways.status(ws) if r["way"] == name)["on"]
    assert (dest / "new.py").read_bytes() == files["new.py"]


@pytest.mark.parametrize("edit", ["change", "add", "remove"])
def test_own_edits_win(ws, monkeypatch, edit):
    ways.add_template(ws, "companion")
    dest = ways.folder(ws) / "companion"
    target = dest / "companion_files.py"
    if edit == "change":
        target.write_text("# my version\n")
    elif edit == "add":
        (dest / "own.txt").write_text("my notes")
    else:
        target.unlink()
    before = ways.fingerprint(dest)
    files = ways._template_files("companion")
    files["new.py"] = b"# update\n"
    original = ways._template_files
    monkeypatch.setattr(ways, "_template_files", lambda n: files if n == "companion" else original(n))
    ways.status(ws)
    assert ways.fingerprint(dest) == before
    assert not (dest / "new.py").exists()


def test_companion_install_records_baseline(ws):
    meetings_live.add_companion(ws)
    assert ways.saved(ws)["companion"]["template_fingerprint"] == ways.fingerprint(
        ways.folder(ws) / "companion"
    )


def test_legacy_known_copy_refreshes_but_unknown_copy_stays(ws, monkeypatch):
    name = "outlook-calendar"
    dest = ways.folder(ws) / name
    dest.mkdir(parents=True)
    (dest / "old.py").write_text("# old shipped copy\n")
    before = ways.fingerprint(dest)
    ways._install_template(ws, name, [before], create=False)
    assert (dest / "way.toml").is_file()
    assert not (dest / "old.py").exists()
    ways._state_file(ws).unlink()
    (dest / "own.txt").write_text("own")
    before = ways.fingerprint(dest)
    ways._install_template(ws, name, [], create=False)
    assert ways.fingerprint(dest) == before


def test_current_templates_have_known_legacy_hashes():
    package = Path(ways.__file__).parent
    known = json.loads((package / "way_template_hashes.json").read_text())
    for name in ("companion", "outlook-calendar"):
        h = hashlib.sha256()
        for fname, body in sorted(ways._template_files(name).items()):
            h.update(fname.encode() + b"\0" + body + b"\0")
        assert h.hexdigest() in known[name]


def test_refresh_runs_once_per_process_and_workspace(ws, monkeypatch):
    ways.add_template(ws, "companion")
    ways.reset_template_refresh()
    calls = []
    original = ways._install_template
    monkeypatch.setattr(ways, "_install_template", lambda *a, **k: (calls.append(a[1]), original(*a, **k))[1])
    for _ in range(4):
        ways.found(ws)
        ways.status(ws)
    first = len(calls)
    assert first >= 1 and set(calls) >= {"companion"}
    ways.found(ws)
    assert len(calls) == first  # no re-read, no re-fingerprint on later calls
    ways.reset_template_refresh()
    ways.found(ws)
    assert len(calls) > first


def test_refresh_keeps_a_way_in_on_that_an_older_orch_turned_on_beside_a_finder_file(ws, monkeypatch):
    """ORCH-5064: an older orch counted Finder's .DS_Store in the hash it kept at "on". The shipped copy is still
    recognized without that file, so the refresh must carry "on" over to the new files, not stop the way in."""
    name = "companion"
    ways.add_template(ws, name)
    dest = ways.folder(ws) / name
    (dest / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    as_kept_before = ways.fingerprint(dest, os_files=True)
    ways._update(ws, name, on=True, fingerprint=as_kept_before)
    files = ways._template_files(name)
    files["new.py"] = b"print('updated')\n"
    original = ways._template_files
    monkeypatch.setattr(ways, "_template_files", lambda n: files if n == name else original(n))
    ways.reset_template_refresh()
    row = next(r for r in ways.status(ws) if r["way"] == name)
    assert (dest / "new.py").is_file() and (dest / ".DS_Store").is_file()
    assert row["on"] and not row["changed"], row
