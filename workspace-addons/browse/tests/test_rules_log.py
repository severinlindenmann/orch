"""ORCH-4334: Browse writes site-list changes to the one rules log and answers `rules now` / `rules past`."""

import io
import json
import sys
from pathlib import Path

import pytest

from orch_browse import cli

CORE = Path(__file__).resolve().parents[3] / "workspace" / "src"


@pytest.fixture(autouse=True)
def core(monkeypatch):
    """The add-on runs inside orch's own python, so the core is importable; this folder's other tests run without
    it, so it is put on the path for these tests only and taken off again."""
    before = set(sys.modules)
    monkeypatch.syspath_prepend(str(CORE))
    yield
    for name in set(sys.modules) - before:
        if name == "orch" or name.startswith("orch."):
            del sys.modules[name]


def run(capsys, *argv):
    code = cli.main([*argv])
    return code, capsys.readouterr().out


def test_adding_and_removing_a_site_is_one_row_each(ws, capsys):
    from orch import rulelog

    assert (
        run(capsys, "sites", "--workspace", "add", "example.com", "docs.python.org", "--by", "human:Anna")[0]
        == 0
    )
    assert run(capsys, "sites", "add", "t_abc123", "sbb.ch", "--by", "human:Anna")[0] == 0
    assert run(capsys, "sites", "--workspace", "remove", "example.com", "--by", "human:Anna")[0] == 0
    rows = rulelog.read(ws, area="web")
    assert [r["what"] for r in rows] == [
        "1 site taken off the list for every ticket: example.com",
        "1 site allowed on ticket t_abc123: sbb.ch",
        "2 sites allowed for every ticket: docs.python.org, example.com",
    ]
    assert all(r["by"] == "human:Anna" and r["kind"] == "change" for r in rows)


def test_a_change_that_changes_nothing_writes_nothing(ws, capsys):
    from orch import rulelog

    run(capsys, "sites", "--workspace", "add", "example.com", "--by", "human:Anna")
    run(capsys, "sites", "--workspace", "add", "example.com", "--by", "human:Anna")
    run(capsys, "sites", "--workspace", "remove", "nothere.org", "--by", "human:Anna")
    assert len(rulelog.read(ws, area="web")) == 1


def test_a_helper_changes_nothing_and_writes_nothing(ws, capsys, monkeypatch):
    from orch import rulelog

    monkeypatch.setenv("ORCH_RUN", "r1")
    assert run(capsys, "sites", "--workspace", "add", "example.com")[0] == 2
    assert rulelog.read(ws, area="web") == []


def test_sites_can_come_on_stdin(ws, capsys, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("example.com\nsbb.ch\n"))
    assert run(capsys, "sites", "--workspace", "add", "-", "--by", "human:Anna")[0] == 0
    from orch_browse import paths

    assert paths.load_workspace_sites(ws) == ["example.com", "sbb.ch"]


def test_now_and_past_print_valid_json(ws, capsys):
    code, out = run(capsys, "rules", "now")
    assert code == 0 and "list is empty" in json.loads(out)["line"]
    run(capsys, "sites", "--workspace", "add", "example.com", "--by", "human:Anna")
    assert "1 site" in json.loads(run(capsys, "rules", "now")[1])["line"]
    code, out = run(capsys, "rules", "past")
    assert code == 0 and json.loads(out) == []
