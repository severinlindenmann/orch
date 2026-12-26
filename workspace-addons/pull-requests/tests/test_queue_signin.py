"""ORCH-6159 (issue 6755): after a restart a login script starts orch, gh uses its default account, and the
queue still runs as the set login with the sign-in gh keeps for it."""

import os
import sys

import pytest
from orch import launchenv

from orch_pull_requests import cli, precheck, signin, store

REAL_TOKEN = signin.stored_token  # conftest keeps every other test away from a real gh
URL = "https://github.com/acme/app/pull/1"


class EnvGitHub:
    """Signs in as gh does: GH_TOKEN when set, else the default account."""

    def login(self):
        return {"tok-bot": "bot", None: "owner"}.get(os.environ.get("GH_TOKEN"))


@pytest.fixture
def restarted(ws, monkeypatch):
    for k in ("GH_TOKEN", "GITHUB_TOKEN", launchenv.HANDED):
        monkeypatch.setenv(k, "x")  # so monkeypatch puts the environment back after the test
        monkeypatch.delenv(k)
    (ws / ".orch" / "config.toml").write_text('[pull_requests]\nlogin = "bot"\n', encoding="utf-8")
    monkeypatch.setattr(signin, "stored_token", lambda login: "tok-bot" if login == "bot" else None)
    return ws


def runner(ws, log):
    from orch_pull_requests.runner import Runner

    return Runner(ws, EnvGitHub(), lambda repo: None, log=log.append)


def test_runner_signs_in_as_the_set_login(restarted):
    log = []
    r = runner(restarted, log)
    assert r.sign_in() is True and r.me == "bot"
    assert "tok-bot" not in "".join(log)
    # a helper the queue wakes does not get the queue's sign-in
    assert "GH_TOKEN" not in launchenv.without_handed(dict(os.environ))
    # nor does a check that runs a pull request's code
    assert "GH_TOKEN" not in precheck.env(restarted / "home")


def test_watcher_signs_in_as_the_set_login(restarted, monkeypatch):
    monkeypatch.setattr(cli, "_github", EnvGitHub)
    seen = []
    monkeypatch.setattr(cli, "_watch_round", lambda root: seen.append(EnvGitHub().login()))
    monkeypatch.setattr("orch_pull_requests.poll.once", lambda root: {"refreshed": [], "errors": {}})
    cli._round(restarted)
    assert seen == ["bot"]


def test_no_set_login_changes_nothing(restarted):
    (restarted / ".orch" / "config.toml").write_text("", encoding="utf-8")
    signin.use(restarted, EnvGitHub)
    assert "GH_TOKEN" not in os.environ


def test_without_a_sign_in_the_login_is_named(restarted, monkeypatch, capsys):
    monkeypatch.setattr(signin, "stored_token", lambda login: None)
    log = []
    assert runner(restarted, log).sign_in() is False
    assert "no sign-in for bot" in log[-1]
    assert cli.needs_rows(restarted) == []  # nothing waits: nothing to do
    store.add(restarted, URL, None, "agent:t", login="bot")
    assert cli.main(["queue", "check"]) == 1
    assert "no sign-in for bot" in capsys.readouterr().out
    (row,) = cli.needs_rows(restarted)
    assert row["kind"] == "pull-requests:signin" and "bot" in row["title"]


@pytest.mark.skipif(sys.platform == "win32", reason="the fake gh is a shell script")
def test_stored_token_asks_gh_for_that_login_only(tmp_path, monkeypatch):
    gh = tmp_path / "gh"
    gh.write_text(
        '#!/bin/sh\n[ -z "$GH_TOKEN" ] && [ "$6" = bot ] && echo tok-bot && exit 0\nexit 1\n',
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("GH_TOKEN", "someone-else")  # gh's own store is read, not this
    assert REAL_TOKEN("bot") == "tok-bot"
    assert REAL_TOKEN("other") is None
