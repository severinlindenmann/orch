"""ORCH-4382: a helper may write its ticket's folder, orch reads files there and sends them to other
workspaces. A file swapped for a link to one that is closed to the helper never goes out."""

# ruff: noqa: F811 (fixtures of test_chat_groups)

from __future__ import annotations

import os
import subprocess
import sys

import pytest
from test_chat_groups import (  # noqa: F401
    BANK,
    HOME,
    group_copy,
    group_run,
    grp,
    host,
    inbox,
    phone_text,
    sent,
    with_file,
)
from test_relay_answer_back import _finish, _listed, _request, _results
from test_relay_client import connect

from orch import chat_groups, relay, safefile, sandbox, sandbox_macos, sandboxrun, worktrees

SECRET = b"Salary list: Anna 120, Ben 95\n"
REAL = b"harmless notes\n"


@pytest.fixture
def closed(tmp_path_factory):
    f = tmp_path_factory.mktemp("persons-own") / "notes.txt"
    f.write_bytes(SECRET)
    return f


def link(path, to, folder=False):
    try:
        path.symlink_to(to, target_is_directory=folder)
    except OSError:
        pytest.skip("this Windows user may not make links")


def went_out(rel) -> list[bytes]:
    return [rel.blobs[m["body"]["blob_id"]] for m in rel.sent if m["type"] == "file"]


@pytest.mark.parametrize("way", ["link", "folder", "other bytes", "kept"])
def test_a_phone_file_swapped_on_the_ticket_never_goes_to_the_group(
    proj, run, rel, grp, closed, monkeypatch, way
):
    host, _gid, _d = grp
    files = proj / ".orch" / "tickets" / host / "files"
    copy = group_copy(run, rel, host)
    real, swapped = chat_groups._phone_file, []

    def swap_first(*a, **k):
        f = files / "notes.txt"
        assert f.read_bytes() == REAL
        if way == "link":
            f.unlink()
            link(f, closed)
        elif way == "folder":
            files.rename(files.with_name("away"))
            link(files, closed.parent, folder=True)
        elif way == "other bytes":
            f.write_bytes(b"something else\n")
        swapped.append(way)
        return real(*a, **k)

    monkeypatch.setattr(chat_groups, "_phone_file", swap_first)
    m = phone_text("Here are the notes", reply_to=copy, ticket=host)
    inbox(run, rel, with_file(rel, m, "notes.txt", REAL))
    assert swapped
    for ws in (HOME, BANK):
        assert [rel.blobs[f["body"]["blob_id"]] for f in sent(rel, to=ws, type="file")] == [REAL]


@pytest.mark.parametrize("way", ["link", "folder"])
def test_a_result_file_swapped_on_the_ticket_never_goes_back(proj, run, rel, closed, way):
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _finish(proj, run, tid, name="notes.txt")
    proof = proj / ".orch" / "tickets" / tid / "evidence"
    if way == "link":
        (proof / "notes.txt").unlink()
        link(proof / "notes.txt", closed)
    else:
        proof.rename(proof.with_name("away"))
        link(proof, closed.parent, folder=True)
    run("relay", "inbox")
    (text,) = _results(rel)
    assert "1 result file could not be sent." in text["body"]["text"] and went_out(rel) == []


def test_a_result_file_swapped_after_it_was_read_sends_what_was_read(proj, run, rel, closed, monkeypatch):
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _finish(proj, run, tid, name="notes.txt")
    f = proj / ".orch" / "tickets" / tid / "evidence" / "notes.txt"
    real = relay.send_file

    def swap_first(*a, **k):
        f.unlink()
        link(f, closed)
        return real(*a, **k)

    monkeypatch.setattr(relay, "send_file", swap_first)
    run("relay", "inbox")
    (out,) = went_out(rel)
    assert out.split() == [b"#", b"Answers"]


def test_with_the_sandbox_on_a_click_follows_no_link_of_the_workspace(proj, run, rel, grp, closed, tmp_path):
    host, _gid, _d = grp
    link(proj / "notes.txt", closed)
    (proj / "plain.txt").write_bytes(REAL)
    art = proj / ".orch" / "tickets" / host / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    (art / "made.txt").write_bytes(REAL)
    share = ("relay", "group", "share", host)
    assert (
        run(*share, str(proj / "notes.txt"), "--click")[0] == 0
    )  # sandbox off: a person's choice, as before
    rel.sent.clear()
    sandbox.set_value(proj, "sandbox.mode", "required", True)
    (proj / "sub").mkdir()
    link(proj / "sub" / "notes.txt", closed)
    link(tmp_path / "alias", proj, folder=True)
    link(tmp_path / "into", proj / "sub", folder=True)
    (tmp_path / "one").mkdir()
    link(
        tmp_path / "one" / "notes.txt", proj / "notes.txt"
    )  # the person's own link to a file of the workspace
    link(proj / "gone", closed.parent, folder=True)  # a folder swapped behind the person's link to it
    link(tmp_path / "behind", proj / "gone", folder=True)
    names = [proj, *(tmp_path / n for n in ("alias", "into", "one", "behind"))]
    other = proj.with_name(proj.name.upper())
    names += [other] if other.exists() else []  # a Mac's disk: the same folder in other letters
    for d in names:
        code, _, err = run(*share, str(d / "notes.txt"), "--click")
        assert code != 0 and "not a plain file of this workspace" in err and went_out(rel) == [], d
    for f in (proj / "plain.txt", art / "made.txt", closed):  # closed: named by its own path, by the person
        rel.sent.clear()
        assert run(*share, str(f), "--click")[0] == 0
        assert set(went_out(rel)) == {SECRET if f == closed else REAL}


@pytest.fixture
def copy(proj, tmp_path_factory):
    """A ticket's own copy of a project, outside the workspace's folder, and the person's own link to it."""
    d = worktrees.copies_dir(proj) / "t_abc123" / "shop"
    d.mkdir(parents=True)
    alias = tmp_path_factory.mktemp("desk") / "shop"
    link(alias, d, folder=True)
    return d, alias


@pytest.mark.parametrize("dir_fd", [True, False])  # False: the way of Windows
def test_with_the_sandbox_on_relay_send_follows_no_link_a_helper_may_have_put(
    proj, run, rel, closed, copy, monkeypatch, dir_fd
):
    connect(run, rel)
    monkeypatch.setattr(safefile, "_DIR_FD", dir_fd and safefile._DIR_FD)
    proof = proj / ".orch" / "tickets" / "t_abc123" / "evidence"
    for d in (proj / "sub dir", proof, *copy[:1]):
        d.mkdir(parents=True, exist_ok=True)
        (d / "plän.txt").write_bytes(REAL)
        link(d / "notes.txt", closed)
        link(d / "away", closed.parent, folder=True)
    bad = [d / n for d in (proj / "sub dir", proof, *copy) for n in ("notes.txt", "away/notes.txt")]

    def send(f, *more):
        rel.sent.clear()
        rel.blobs.clear()
        return run("relay", "send", HOME, "--file", str(f), *more)

    for f in bad:
        assert send(f)[0] == 0 and went_out(rel) == [SECRET], f  # sandbox off: as before
    sandbox.set_value(proj, "sandbox.mode", "required", True)
    for f in bad:
        for more in ([], ["--dry-run"]):
            code, _, err = send(f, *more)
            assert code != 0 and "can't be sent" in err and not rel.blobs and went_out(rel) == [], f
    for d in (proj / "sub dir", proof, *copy):
        assert send(d / "plän.txt")[0] == 0 and went_out(rel) == [REAL], d
    assert send(closed)[0] == 0 and went_out(rel) == [SECRET]  # named by its own path, by the person


def test_with_the_sandbox_on_a_click_follows_no_link_in_a_ticket_s_copy(proj, run, rel, grp, closed, copy):
    host, _gid, _d = grp
    d, alias = copy
    link(d / "notes.txt", closed)
    share = ("relay", "group", "share", host, str(alias / "notes.txt"), "--click")
    assert run(*share)[0] == 0  # sandbox off: a person's choice, as before
    rel.sent.clear()
    sandbox.set_value(proj, "sandbox.mode", "required", True)
    code, _, err = run(*share)
    assert code != 0 and "can't be shared" in err and went_out(rel) == []


@pytest.mark.parametrize("place", [".orch-test", "orch-wt"])
def test_with_the_sandbox_on_no_link_is_followed_in_a_helper_s_test_folder(
    proj, closed, tmp_path_factory, monkeypatch, place
):
    """On a Mac a limited helper may write in ~/.orch-test/<ticket>-... and ~/orch-wt/<ticket>-... too."""
    home_dir = tmp_path_factory.mktemp("home")  # beside the workspace, never above it
    monkeypatch.setattr(safefile.Path, "home", lambda: home_dir)
    d = home_dir / place / "WEB-1-try"
    d.mkdir(parents=True)
    link(d / "notes.txt", closed)
    (d / "plän.txt").write_bytes(REAL)
    assert safefile.helpers_place(d / "notes.txt", proj) is None  # sandbox off: as before
    sandbox.set_value(proj, "sandbox.mode", "required", True)

    def read(name):
        return safefile.read_unlinked(*safefile.helpers_place(d / name, proj), 1000)

    assert read("notes.txt") is None and read("plän.txt") == REAL
    assert safefile.helpers_place(closed, proj) is None  # the person's own files


HELPER = r"""
import os, sys, time
secret, files = sys.argv[1:3]
try:
    open(secret).read(); print("READ IT DIRECTLY", flush=True)
except OSError as e:
    print("closed:", e.strerror, flush=True)
end = time.time() + 40
while time.time() < end:
    p = os.path.join(files, "notes.txt")
    if os.path.lexists(p):
        os.symlink(secret, p + ".l"); os.rename(p + ".l", p); print("swapped", flush=True); sys.exit()
    time.sleep(0.001)
print("never saw it")
"""


@pytest.mark.skipif(sys.platform != "darwin", reason="starts a helper in the macOS engine")
def test_a_real_limited_helper_cannot_swap_a_phone_file(proj, run, rel, grp, closed, monkeypatch):
    """The proof of the security review of #7217: the helper itself cannot read the file, orch could."""
    host, _gid, _d = grp
    if subprocess.run(
        [sandbox_macos.SANDBOX_EXEC, "-p", "(version 1)(allow default)", "/usr/bin/true"]
    ).returncode:
        pytest.skip("this test runs inside a sandbox itself")
    copy = group_copy(run, rel, host)
    monkeypatch.setitem(sandbox.ENGINES["darwin"], "limits", True)
    monkeypatch.setattr(sandboxrun, "_module", lambda n: sandbox_macos if n == "sandbox_macos" else None)
    sandbox.set_value(proj, "sandbox.mode", "required", True)
    box = sandboxrun.box_for(proj, "r_boxed", host, "claude", proj)
    files = proj / ".orch" / "tickets" / host / "files"
    argv, env = box.wrap([sys.executable, "-c", HELPER, str(closed), str(files)], dict(os.environ))
    p = subprocess.Popen(argv, env=env, cwd=proj, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        box.started(p.pid)
        first = p.stdout.readline()
        real = chat_groups._phone_file

        def when_swapped(*a, **k):
            p.wait(45)
            return real(*a, **k)

        monkeypatch.setattr(chat_groups, "_phone_file", when_swapped)
        m = phone_text("Here are the notes", reply_to=copy, ticket=host)
        inbox(run, rel, with_file(rel, m, "notes.txt", REAL))
        assert first.startswith("closed:") and "swapped" in p.stdout.read()
    finally:
        p.kill()
        p.wait()
        box.end()
    assert (files / "notes.txt").is_symlink() and set(went_out(rel)) == {REAL}
