"""ORCH-6228: while helpers run, a helper may stop, restart and remove only the services of its own ticket."""

import json
import tomllib
from pathlib import Path

import pytest
from conftest import jrun
from orch import service_guard

from orch_services import service

VERBS = ("stop", "restart", "remove")


@pytest.fixture
def helpers_at_work(monkeypatch):
    """The core's guard sees a running helper and a workspace that is no test copy."""
    monkeypatch.setattr(service_guard, "isolated", lambda root: False)
    monkeypatch.setattr(service_guard, "_helpers_run", lambda root: True)


@pytest.fixture
def two_tickets(ws, cli):
    (ws / ".orch" / "tickets" / "t_def456.json").write_text(
        json.dumps({"id": "t_def456", "key": "DM1-13"}), encoding="utf-8"
    )
    for sid, ticket in (("mine", "DM1-12"), ("theirs", "DM1-13"), ("nobodys", None)):
        argv = ["add", sid, "--id", sid, *(["--ticket", ticket] if ticket else []), "--start"]
        assert jrun(cli, *argv, "--", "python3", "serve.py")[0] == 0


def _as_helper(monkeypatch, ticket="t_abc123"):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ORCH_RUN", "r_test0001")
    if ticket:
        monkeypatch.setenv("ORCH_TICKET", ticket)
    else:
        monkeypatch.delenv("ORCH_TICKET", raising=False)


def _argv(verb, sid, act):
    return ("act", verb, "--", sid) if act else (verb, sid)


@pytest.mark.parametrize("act", [False, True])
@pytest.mark.parametrize("verb", VERBS)
def test_a_helper_ends_only_the_services_of_its_own_ticket(
    cli, fake, two_tickets, helpers_at_work, monkeypatch, verb, act
):
    _as_helper(monkeypatch)
    before = list(fake.calls)
    for sid in ("theirs", "nobodys"):
        code, out = jrun(cli, *_argv(verb, sid, act))
        assert code == 2 and "its own ticket" in out["error"] and "orch ask" in out["error"], (sid, out)
    assert fake.calls == before  # nothing was touched
    code, out = jrun(cli, *_argv(verb, "mine", act))
    assert code == 0, out


@pytest.mark.parametrize("verb", VERBS)
def test_a_helper_without_a_ticket_owns_no_service(cli, two_tickets, helpers_at_work, monkeypatch, verb):
    _as_helper(monkeypatch, ticket=None)
    assert jrun(cli, verb, "mine")[0] == 2


@pytest.mark.parametrize("verb", VERBS)
def test_a_person_ends_any_service(cli, two_tickets, helpers_at_work, verb):
    assert jrun(cli, verb, "theirs")[0] == 0


@pytest.mark.parametrize("verb", VERBS)
def test_an_adopted_job_is_never_a_helpers_own(ws, cli, two_tickets, helpers_at_work, monkeypatch, verb):
    """The job is the person's own: taking it over for a ticket does not hand it to that ticket's helper."""
    f = ws / ".orch/addons/services/services/mine.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["adopted"] = {"kind": "fake", "entry": "com.example.web", "path": None}
    f.write_text(json.dumps(rec), encoding="utf-8")
    _as_helper(monkeypatch)
    assert jrun(cli, verb, "mine")[0] == 2
    assert f.exists()


def test_a_helper_cannot_stop_the_regular_check_or_take_every_service_away(
    cli, fake, two_tickets, helpers_at_work, monkeypatch
):
    stopped = []
    monkeypatch.setattr(service, "stop", lambda root: stopped.append(root) or True)
    _as_helper(monkeypatch)
    before = list(fake.calls)
    for argv in (("stop",), ("leave",)):
        code, out = jrun(cli, *argv)
        assert code == 2 and "orch ask" in out["error"], (argv, out)
    assert not stopped and fake.calls == before


def test_without_helpers_at_work_nothing_is_refused(cli, two_tickets, monkeypatch):
    monkeypatch.setattr(service_guard, "isolated", lambda root: False)
    monkeypatch.setattr(service_guard, "_helpers_run", lambda root: False)
    _as_helper(monkeypatch)
    for verb in VERBS:
        assert jrun(cli, verb, "theirs")[0] == 0, verb


def test_the_core_leaves_services_stop_to_the_addon(ws, monkeypatch):
    """`checks_own_stop`: the core would refuse every `services stop`, also of the helper's own ticket."""
    from orch import addons

    manifest = Path(service.__file__).with_name("orch-addon.toml")
    declared = tomllib.loads(manifest.read_text(encoding="utf-8"))
    assert declared.get("checks_own_stop") is True
    monkeypatch.setattr(addons, "discover", lambda: {"services": declared})
    monkeypatch.setattr(service_guard, "isolated", lambda root: False)
    monkeypatch.setattr(service_guard, "_helpers_run", lambda root: True)
    monkeypatch.setattr(addons, "active", lambda root: ["services"])
    monkeypatch.setenv("CLAUDECODE", "1")
    service_guard.command(ws, "services", "stop")


def test_a_refusal_goes_to_the_count_with_its_words_and_command(cli, ws, tmp_path, monkeypatch):
    """A repeated-refusal report names the refused command (#6821)."""
    from orch import refusals

    left = tmp_path / "refusal"
    left.touch()
    monkeypatch.setenv(refusals.HAND, str(left))
    monkeypatch.setenv("ORCH_ADDON", "services")
    assert cli("remove", "no-such-one")[0] == 2
    said = json.loads(left.read_text(encoding="utf-8"))
    assert said["typed"] == "orch services remove …" and len(said["text"]) > 20
    assert "no-such-one" not in str(said)
