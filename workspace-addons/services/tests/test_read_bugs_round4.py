"""Bugs found by reading (fourth round, ORCH-5134): each test fails on develop without its fix."""

import os

import pytest
from test_watch import T0, _check, _make_failing, clock, orch  # noqa: F401 - the fixtures of the check tests

from orch_services import logrotate, service


@pytest.fixture
def small_log(monkeypatch):
    monkeypatch.setattr(
        service, "rotate_log", lambda log: logrotate.rotate_log(log, limit=1000), raising=False
    )


@pytest.mark.skipif(os.name == "nt", reason="there only a start rotates it (the next test)")
def test_the_log_of_the_regular_check_is_rotated_while_it_runs(tmp_path, monkeypatch, small_log):
    """The logs of the services were rotated at 5 MB, the checker's own one grew without an end."""
    (tmp_path / ".orch").mkdir()
    monkeypatch.setattr(service, "still_on", lambda r: True)
    log = service.log_path(tmp_path)
    log.parent.mkdir(parents=True)
    log.write_text("x" * 5000, encoding="utf-8")
    service.watch(tmp_path, lambda: None, sleep=lambda s: None, rounds=1, log=lambda m: None)
    assert log.stat().st_size < 1000 and logrotate.older_log(log).stat().st_size == 5000


def test_a_start_of_the_regular_check_rotates_its_log(tmp_path, monkeypatch, small_log):
    import orch.procs

    (tmp_path / ".orch").mkdir()
    monkeypatch.setattr(service, "still_on", lambda r: True)
    log = service.log_path(tmp_path.resolve())
    log.parent.mkdir(parents=True)
    log.write_text("x" * 5000, encoding="utf-8")

    def no_start(*a, **k):
        raise orch.procs.NotStarted("no real start in tests")

    monkeypatch.setattr(orch.procs, "service_start", no_start)
    with pytest.raises(orch.procs.NotStarted):
        service.start(tmp_path)
    assert log.stat().st_size < 1000 and logrotate.older_log(log).stat().st_size == 5000


def test_an_answer_in_own_words_is_noted_as_it_was_given(cli, fake, clock, orch):  # noqa: F811
    """The ticket said "the answer was Look into it" when the person had written something else."""
    _make_failing(cli, fake, clock)
    orch.answer("DM1-12", "q1", "Move it to port 9000")
    clock["t"] = T0 + 300
    res = _check(cli)
    assert "Budget guard" in res["did"]
    (note,) = [h["text"] for h in orch.ticket()["history"]]
    assert "Move it to port 9000" in note and "Look into it" not in note
