"""ORCH-4729: without the account switcher Usage shows the account the helper tool is signed in to."""

import pytest
from orch import health

from orch_usage import page, signedin, store


def _health(monkeypatch, state="works", chosen=True):
    items = [{"name": "t", "helper": "t", "label": "The tool", "chosen": chosen, "state": state}]
    monkeypatch.setattr(health, "last", lambda root: {"items": items})


@pytest.mark.parametrize(
    "state, shows", [("works", True), ("soon", True), ("renew", False), ("unreachable", False)]
)
def test_only_a_sign_in_that_works_shows(monkeypatch, tmp_path, state, shows):
    _health(monkeypatch, state)
    assert bool(signedin.row(tmp_path, [])) is shows


def test_a_known_subscription_wins(monkeypatch, tmp_path):
    _health(monkeypatch)
    assert signedin.row(tmp_path, [{"type": "subscription"}]) is None
    assert signedin.row(tmp_path, [{"type": "subscription", "removed": True}, {"type": "api-key"}])


def test_a_tool_not_chosen_here_never_shows(monkeypatch, tmp_path):
    _health(monkeypatch, chosen=False)
    assert signedin.row(tmp_path, []) is None


def test_the_page_names_it_and_stores_nothing(monkeypatch, tmp_path):
    _health(monkeypatch)
    (tmp_path / ".orch").mkdir()
    assert signedin.setup_row(tmp_path)["ok"] is True
    assert store.load(tmp_path)["accounts"] == []
    line = page.status_line([], signed_in={"label": "The tool"})
    assert line["text"] == "Helpers run on the account The tool is signed in to"


def test_no_account_at_all_says_what_to_do(monkeypatch, tmp_path):
    _health(monkeypatch, "renew")
    (tmp_path / ".orch").mkdir()
    r = signedin.setup_row(tmp_path)
    assert r["ok"] is False and r["next"]
