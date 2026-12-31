"""ORCH-3869: the Backup add-on on Windows. These tests run everywhere and also in the add-ons Windows job
(addons.yml, sync-windows), where they meet what Linux never shows: the locale's cp1252 as the default text
encoding, Git for Windows' system core.autocrlf=true and Windows paths.

1. The Backup page builds from a real sync (view.build hides a failing status behind "Can't read the backup status").
2. A state file and a workspace folder with an accented letter ('Í') read back as written.
3. With core.autocrlf=true, ticket files keep their exact bytes (CRLF too) and a second pass finds nothing new.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest
from test_step import ART, TICKET, configure, run, save, success, ticket
from test_two_machines import machines  # noqa: F401 - the two-machine fixture, used by name below

from orch_sync import act, cli, history, repo, view

ACCENT = "Í"  # 'Í'


def page(root):
    settings = cli.DEFAULTS | cli.read(root, "settings")
    act.status(root, settings)  # raises here instead of turning into the page's "Can't read" notice
    return view.build(root, settings)


def rows(view_):
    return {r["label"]: r["value"] for r in view_["blocks"][0]["rows"]}


def head(root):
    return repo.git(root, "rev-parse", "HEAD").stdout.strip()


def test_backup_page_builds_from_a_real_sync(root):
    configure(root)
    save(root)
    success(root)
    built = page(root)
    assert "notice" not in built, built.get("notice")
    assert built["blocks"][0]["type"] == "settings"
    shown = rows(built)
    assert shown["Last backup"] != "never"
    assert shown["What"].split()[:1] == ["1"], shown["What"]  # one ticket synced
    assert shown["Status"] == view.STATE["synced"][0]
    choice = next(b for b in built["blocks"] if b["type"] == "radio")
    assert [o["label"] for o in choice["options"] if o["selected"]] == ["On this computer only"]
    json.dumps(built)  # what `orch sync view --json` prints


def test_accented_state_file_and_folder_read_back(tmp_path):
    root = tmp_path / f"{ACCENT}dea B{ACCENT}ro"
    (root / ".orch").mkdir(parents=True)
    configure(root)
    save(root, value=ticket() | {"title": f"{ACCENT}ndice de clientes"})
    success(root)
    history.note(root, "2026-12-14T09:00:00Z", f"{ACCENT}ris changed where sync sends to")
    # A file another tool wrote: UTF-8 with the letter as it is, never the locale's cp1252 or a \\u escape.
    state = root / ".orch" / history.FILE
    raw = state.read_bytes()
    assert ACCENT.encode("utf-8") in raw
    assert f"{ACCENT}ris" in raw.decode("utf-8")
    entries = json.loads(raw.decode("utf-8"))["entries"]
    entries.append({"at": "2026-12-14T09:05:00Z", "ok": True, "text": f"B{ACCENT}ro: 1 ticket"})
    state.write_bytes(json.dumps({"entries": entries}, ensure_ascii=False).encode("utf-8"))
    assert [e["text"] for e in history.read(root)[:2]] == [
        f"B{ACCENT}ro: 1 ticket",
        f"{ACCENT}ris changed where sync sends to",
    ]
    built = page(root)
    assert f"the {ACCENT}dea B{ACCENT}ro folder" in rows(built)["Where"]
    listed = next(b for b in built["blocks"] if b["title"] == "Last 5 backups")
    assert listed["items"][0]["title"].endswith(f"B{ACCENT}ro: 1 ticket")
    synced = repo.git(root, "cat-file", "blob", f"HEAD:{TICKET}").stdout
    assert json.loads(synced.decode("utf-8"))["title"] == f"{ACCENT}ndice de clientes"


def autocrlf_on(root, safecrlf):
    """core.autocrlf=true in the person's own git config (Git for Windows sets it system-wide by default)."""
    # git reads HOME (conftest's private one); Python's Path.home() ignores HOME on Windows
    gitconfig = Path(os.environ["HOME"]) / ".gitconfig"
    gitconfig.write_text(f"[core]\n\tautocrlf = true\n\tsafecrlf = {safecrlf}\n", encoding="utf-8")
    seen = repo.git(root, "config", "--global", "--get", "core.autocrlf", allowed_codes=(0, 1)).stdout.strip()
    assert seen == b"true", "sync's git must read the person's config, else this test proves nothing"


CRLF_TICKET = json.dumps(ticket(), indent=2).replace("\n", "\r\n").encode() + b"\r\n"
MIXED = b"one\r\ntwo\nthree\r\n"


@pytest.mark.parametrize("safecrlf", ["true", "false"])
def test_crlf_bytes_kept_with_autocrlf(machines, safecrlf):  # noqa: F811 - the fixture
    """Before ORCH-3869 the CRLF ticket went out as LF (safecrlf false) or every pass failed (safecrlf true)."""
    a, b, bare = machines
    save(a)
    success(a)  # the state repository exists only after the first pass
    autocrlf_on(a, safecrlf)
    save(a, value=CRLF_TICKET)
    save(a, ART, MIXED)
    success(a)
    for path, data in ((TICKET, CRLF_TICKET), (ART, MIXED)):
        assert repo.git(a, "cat-file", "blob", f"HEAD:{path}").stdout == data, path
    before = head(a)
    assert run(a)["last_error"] is None
    assert head(a) == before, "a second pass with nothing changed made a commit"
    assert history.read(a)[0]["text"] == "nothing new"
    assert (
        subprocess.run(
            ["git", "--git-dir", str(bare), "rev-parse", "orch-state"], capture_output=True, check=True
        ).stdout.strip()
        == before
    )
    success(b)
    assert (b / ".orch" / TICKET).read_bytes() == CRLF_TICKET
    assert (b / ".orch" / ART).read_bytes() == MIXED


def test_crlf_file_edited_on_the_other_machine_applies_with_autocrlf(machines):  # noqa: F811 - the fixture
    """ORCH-3837: with core.autocrlf=true a CRLF artifact was stored as LF, so when B edited it, A compared its live
    CRLF bytes with the LF blob, never matched and said "busy" on every pass. Both machines run Git for Windows."""
    a, b, _bare = machines
    save(a)
    success(a)
    autocrlf_on(a, "false")  # the shared test HOME: B's git reads the same config
    note = "tickets/t_abc123/artifacts/notes.txt"
    first = b"first line\r\nsecond line\r\n"
    save(a, note, first)
    success(a)
    success(b)
    assert (b / ".orch" / note).read_bytes() == first
    edited = b"first line\r\nsecond line, edited on B\r\n"
    save(b, note, edited)
    success(b)
    state = run(a)
    assert state["last_error"] is None, state["last_error"]
    assert (a / ".orch" / note).read_bytes() == edited
    before = head(a)
    assert run(a)["last_error"] is None
    assert head(a) == before, "a second pass with nothing changed made a commit"
