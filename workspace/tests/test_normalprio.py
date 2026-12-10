"""ORCH-3615: a helper started inside a tmux server that an older orch left in macOS's background band
(priority 4) lifts itself out of it before it does anything else. Add-ons and services jobs of before
ORCH-3569: test_update_text and the services add-on's tests."""

from __future__ import annotations

import os
import sys

import pytest

from orch import normalprio
from orch.errors import Refused


def test_a_wrapper_in_an_old_tmux_server_execs_itself_out_of_the_band(monkeypatch):
    monkeypatch.delenv(normalprio.ENV, raising=False)
    seen = []
    normalprio.lift_self(
        ["/py", "-m", "orch", "run", "_wrap", "r_x"],
        exec_as_app=lambda argv, env: seen.append((argv, env)),
        is_low=lambda pid: pid == os.getpid(),
    )
    assert len(seen) == 1
    argv, env = seen[0]
    assert argv == ["/py", "-m", "orch", "run", "_wrap", "r_x"]
    assert env[normalprio.ENV] == "1" and env.get("PATH") == os.environ.get("PATH")


def test_a_lifted_process_never_lifts_again_and_the_mark_goes_no_further(monkeypatch):
    monkeypatch.setenv(normalprio.ENV, "1")
    seen = []
    assert (
        normalprio.lift_self(["/py"], exec_as_app=lambda a, e: seen.append(a), is_low=lambda p: True) is False
    )
    assert seen == [] and normalprio.ENV not in os.environ  # its children (the agent) do not carry it


def test_a_process_at_normal_priority_is_left_alone(monkeypatch):
    monkeypatch.delenv(normalprio.ENV, raising=False)
    seen = []
    assert (
        normalprio.lift_self(["/py"], exec_as_app=lambda a, e: seen.append(a), is_low=lambda p: False)
        is False
    )
    assert seen == []


def test_a_failed_exec_goes_on_at_the_priority_it_has(monkeypatch):
    monkeypatch.delenv(normalprio.ENV, raising=False)

    def boom(argv, env):
        raise AttributeError("posix_spawnattr_setprocesstype_np")

    assert normalprio.lift_self(["/py"], exec_as_app=boom, is_low=lambda p: True) is False


def test_low_reads_the_band_from_ps_and_never_guesses(monkeypatch):
    monkeypatch.setattr(normalprio, "priority", lambda pid: {1: 4, 2: 31, 3: None}[pid])
    assert normalprio.low(1) is True
    assert normalprio.low(2) is False
    assert normalprio.low(3) is False  # cannot tell: treated as normal, nothing is restarted for it


@pytest.mark.skipif(sys.platform == "darwin", reason="the other systems have no band")
def test_elsewhere_there_is_no_band():
    assert normalprio.priority(os.getpid()) is None and normalprio.low(os.getpid()) is False
    assert normalprio.lift_self() is False


def test_the_wrapper_lifts_itself_before_it_reads_its_secret_environment(monkeypatch, tmp_path):
    """The lift is an exec of the same command: it must come before the env file is read and removed, or the
    lifted wrapper would find no file."""
    from orch import cli_run

    order = []
    monkeypatch.setattr(normalprio, "lift_self", lambda *a, **k: order.append("lift") or False)
    with pytest.raises(Refused):  # an unknown run is refused after the lift
        cli_run._wrap_cmd(tmp_path, ["r_aaaaaaaaaaaa", "--ticket", "t_abcdef", "--agent", "claude", "--"])
    assert order == ["lift"]
