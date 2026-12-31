"""ORCH-6915: "Start it again" on the Pull requests page starts a stopped merge queue with one click."""

import json

import pytest
from test_queue import url

from orch_pull_requests import cli, signin, store


@pytest.fixture
def queue(ws, monkeypatch):
    """A line of one with no runner; starts counts what the click started."""
    store.add(ws, url(1), None, "agent:t", login="bot", base="develop")
    alive, starts = [False], []
    monkeypatch.setattr(cli, "runner_alive", lambda root: alive[0])
    monkeypatch.setattr(cli, "start_runner", lambda root: (starts.append(root), alive.__setitem__(0, True)))
    monkeypatch.setattr(cli, "START_WAIT", 0)
    monkeypatch.setattr(cli, "START_STAYS", 0)
    return starts


def _click(capsys):
    capsys.readouterr()
    code = cli.main(["act", "start-queue", "--by", "human:anna", "--json", "--", "q_runner"])
    return code, json.loads(capsys.readouterr().out)


def test_the_click_starts_the_runner(ws, queue, capsys):
    assert _click(capsys) == (0, {"started": True, "next": "The merge queue runs again."})
    assert len(queue) == 1
    assert [r["state"] for r in store.read(ws)] == [store.WAITING]  # the line itself is as it was


def test_a_runner_that_does_not_come_up_is_said(queue, capsys, monkeypatch):
    monkeypatch.setattr(cli, "start_runner", lambda root: None)
    code, got = _click(capsys)
    assert code == 2 and got["error"].startswith("The merge queue did not start.")


def test_a_runner_that_ends_in_its_first_moments_is_said_too(queue, capsys, monkeypatch):
    # nobody before the click, alive when first asked, gone a moment later
    seen = iter([1, 0, 0, 1])
    monkeypatch.setattr(cli, "without_runner", lambda root: next(seen))
    code, got = _click(capsys)
    assert code == 2 and got["error"].startswith("The merge queue did not start.")


def test_without_the_sign_in_it_names_it_and_starts_nothing(queue, capsys, monkeypatch):
    monkeypatch.setattr(signin, "missing", lambda root: "bot")
    code, got = _click(capsys)
    assert code == 2 and "no sign-in for bot" in got["error"] and queue == []


def test_the_act_is_a_persons_in_the_manifest():
    import tomllib
    from pathlib import Path

    m = tomllib.loads((Path(cli.__file__).parent / "orch-addon.toml").read_text(encoding="utf-8"))
    assert m["acts"]["start-queue"]["who"] == "people"
