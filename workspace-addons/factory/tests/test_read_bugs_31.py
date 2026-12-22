"""Bugs found by reading the Factory add-on (job 31-f-factory); each test failed before its fix."""

import json
import os
import subprocess
import sys

import pytest
import test_handover
from conftest import needs_links
from test_flow import core, edit, run_proposal, started
from test_handover import handed, set_status

from orch_factory import orchcli, watch

directory = test_handover.directory  # the fixture: the relay's workspace list and the files a hand-over sends


@needs_links
def test_a_file_under_a_linked_folder_is_read(ws, run, tmp_path):
    """macOS: /tmp and /var are links, so `--file /tmp/draft.md` was refused with "Factory cannot use symbolic
    links". Only the file itself must not be a link; the folders above it are the person's own."""
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real, target_is_directory=True)
    (real / "draft.md").write_bytes(b"# Draft\n")
    order = run("idea", "Booking page")["order"]
    out = run("draft", order, "--file", str(tmp_path / "link" / "draft.md"))
    assert out["draft"].endswith("v2.md")


@needs_links
def test_a_workspace_under_a_linked_folder_works(ws, tmp_path):
    link = tmp_path / "linked"
    link.symlink_to(ws.parent, target_is_directory=True)
    env = dict(os.environ, ORCH_ROOT=str(link / ws.name))
    r = subprocess.run(
        [sys.executable, "-m", "orch_factory", "idea", "Booking page", "--json"],
        cwd=link / ws.name, capture_output=True, env=env, timeout=30, check=False,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr.decode()
    assert json.loads(r.stdout)["order"]


def test_a_done_hand_over_that_cannot_be_marked_done_is_said_once(ws, run, directory, monkeypatch):
    """The other workspace reports a handed-over task done, but core refuses Done on the crew ticket (an open
    step, an open question). Every pass of the watcher (20 s) and every `next` wrote the same two history lines
    again, without end."""
    order, tid = handed(ws, run)
    watch.once(ws)
    run("crew", "start", order, "header-picture")
    set_status(ws, "done")
    real = orchcli.call

    def call(root, *args, **kw):
        if args[:2] == ("ticket", "status") and args[3] == "done":
            raise orchcli.Refused("Not done: c1 is not checked yet.", "refused")
        return real(root, *args, **kw)

    monkeypatch.setattr(orchcli, "call", call)
    for _ in range(3):
        watch.once(ws)
    texts = [h["text"] for h in core(ws, "ticket", "show", tid)["history"]]
    assert len([t for t in texts if "reports it done" in t]) == 1
    assert texts.count("Factory could not mark this task done.") == 1
    monkeypatch.setattr(
        orchcli, "call", real
    )  # the step is checked: the next pass marks it done, no new line
    watch.once(ws)
    t = core(ws, "ticket", "show", tid)
    assert t["status"] == "done"
    assert len([h for h in t["history"] if "reports it done" in h["text"]]) == 1


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_a_closed_order_is_not_counted_as_running_or_waiting(ws, run, status):
    """#2739 fixed the list; the dashboard view still counted an order a person closed under Running (with the
    subtitle "done") and one closed before Start under Waiting for your Start."""
    running, _ = started(ws, run)
    waiting = run("idea", "Price list")["order"]
    run("propose", waiting, "--file", "-", data=run_proposal())
    stats = {b["label"]: b["value"] for b in run("view")["blocks"] if b["type"] == "stat"}
    assert (stats["Running"], stats["Waiting for your Start"]) == (1, 1)
    for order in (running, waiting):
        edit(ws, order, lambda t: t.update(status=status))
    blocks = run("view")["blocks"]
    stats = {b["label"]: b["value"] for b in blocks if b["type"] == "stat"}
    assert (stats["Running"], stats["Waiting for your Start"], stats["Needs you"]) == (0, 0, 0)
    lists = {b["title"]: b["items"] for b in blocks if b["type"] == "list"}
    assert lists["Running"] == [] and lists["Proposals waiting for Start"] == []
