"""ORCH-5019: the Usage page's choice "How helpers get an account" is the same command as `orch usage route`:
the page model names the setting without writing it, the click (`orch usage act route`) changes it as the person,
and a helper is refused as on the command line."""

from pathlib import Path

import pytest
from conftest import jrun
from orch import addons, runcard
from test_route_start import _old_entry, per_start  # noqa: F401  the switcher that can run one helper alone

import orch_usage
from orch_usage import acts, page, route
from orch_usage import cli as usage_cli
from orch_usage.store import Refused


def _page(ws):
    return page.build(usage_cli.gather(ws), ws)


def test_the_page_names_the_setting(cli, per_start, ws):  # noqa: F811
    assert route.shown(ws) == "start"  # a new workspace: one account per helper
    assert jrun(cli, "route", "start", "--by", "human:owner")[0] == 0
    assert _page(ws)["route"] == "start" and _page(ws)["route_blocked"] is False
    assert jrun(cli, "route", "switch", "--by", "human:owner")[0] == 0
    assert _page(ws)["route"] == "switch"


def test_a_workspace_that_used_usage_before_shows_switch_and_a_look_writes_nothing(cli, fake_switcher, ws):
    _old_entry(ws)  # a line from before the setting; a first list alone is not that (ORCH-4910)
    assert jrun(cli, "list")[0] == 0
    assert _page(ws)["route"] == "switch"
    assert route.setting(ws) is None  # looking wrote nothing
    assert route.ensure(ws) == "switch"  # and it is what the next start will use


def test_the_click_runs_the_route_command_as_the_person(cli, per_start, ws):  # noqa: F811
    assert acts.argv_for(ws, "route", "start", "human:Some Person") == [
        "route", "start", "--by", "human:Some_Person"
    ]  # fmt: skip
    code, out = jrun(cli, "act", "route", "switch", "--by", "human:Some Person")
    assert code == 0 and out["route"] == "switch" and route.setting(ws) == "switch"
    code, out = jrun(cli, "act", "route", "start", "--by", "human:Some Person")
    assert code == 0 and out["route"] == "start" and _page(ws)["route"] == "start"


def test_the_page_says_when_one_account_per_helper_cannot_work(cli, fake_switcher, ws):
    assert (
        jrun(cli, "route", "start", "--by", "human:owner")[0] == 0
    )  # this switcher cannot run one helper alone
    assert _page(ws)["route_blocked"] is True
    assert jrun(cli, "route", "switch", "--by", "human:owner")[0] == 0
    assert _page(ws)["route_blocked"] is False


@pytest.mark.parametrize("bad", ["", "both", "start ", "--help", "switch:on"])
def test_only_the_two_choices_reach_the_command(ws, bad):
    with pytest.raises(Refused):
        acts.argv_for(ws, "route", bad, "human:o")


def test_a_helper_is_refused_on_the_click_too(cli, per_start, ws, monkeypatch):  # noqa: F811
    assert jrun(cli, "route", "switch", "--by", "human:owner")[0] == 0
    code, out, err = cli("act", "route", "start", "--by", "agent:claude")
    assert "person" in (out + err)  # the refusal says who may do it
    assert code != 0 and route.setting(ws) == "switch"
    monkeypatch.setenv("ORCH_RUN", "r_1")
    code, _, _ = cli("act", "route", "start", "--by", "human:owner")
    assert code != 0 and route.setting(ws) == "switch"


@pytest.mark.parametrize("way", ["start", "switch"])
def test_a_question_card_may_run_it_for_the_person(cli, ws, monkeypatch, way):
    """Issue 5791: the card takes the command word for word, and it runs as the card runs it."""
    m = addons.parse_manifest(Path(orch_usage.__file__).parent / "orch-addon.toml")
    monkeypatch.setattr(addons, "active_manifests", lambda root: {"usage": m})
    spec = runcard.parse(ws, f"orch usage route {way}")
    assert spec["class"] == "orch" and spec["op"]["args"] == ["route", way]
    code, out, err = cli("route", way, "--by", "human:pat")
    assert code == 0, out + err
    assert route.setting(ws) == way
