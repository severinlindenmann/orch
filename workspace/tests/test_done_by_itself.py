"""ORCH-4904: orch takes the suggested answer of its own repeat questions itself. One line under Answered
says so and holds the way back; only a person takes it, and the release still waits until they do."""

import json

import pytest

from orch import needs, review, reviewer, secreview, ticketindex, tickets
from orch import releasekeeper as rk
from orch.errors import Refused

ME = "human:tester"


@pytest.fixture
def role(proj, run):
    assert run("init")[0] == 0
    return tickets.create(proj, "Release keeper", rk.BY)["id"]


@pytest.fixture
def keeper(proj, role, tmp_path):
    """The keeper on real tickets, only its reads of GitHub are given."""
    cfg = rk.Cfg(None, keeper=role, repo="x/y", clone=str(tmp_path), run_dir=tmp_path)
    w = rk.World(proj, cfg)
    sec = {"prs": {"5": {"sha": "h5", "tid": None, "url": "https://github.com/x/y/pull/5"}}}
    verdict = {
        "sha": "h5",
        "verdict": "problems",
        "line": "High: the inbox accepts a message without sign-in",
    }

    def tick():
        e = sec["prs"]["5"]
        out = secreview._line(w, sec, role, 5, e, verdict)
        return out, secreview._effective(e, verdict)

    tick.sec, tick.w, tick.verdict = sec, w, verdict
    return tick


def _rows(root, since="2026-12-01T00:00:00Z"):
    return [r for r in reviewer.accepted(root, since) if r.get("itself")]


def test_a_problem_makes_no_card_and_the_release_waits(proj, role, keeper):
    before = tickets.load(proj, role)["status"]
    assert keeper()[1] == "problems"
    t = tickets.load(proj, role)
    assert review.stack(proj) == [] and t["status"] == before and not t.get("waiting_on")
    assert not any(n.get("ticket") == role for n in needs.core_rows(proj))
    (row,) = _rows(proj)
    assert row["why"].startswith("Releases wait: the security review of pull request #5 found a problem.")
    assert row["facts"][0] == "High: the inbox accepts a message without sign-in"
    assert row["undo"] == "itself" and row["undo_label"] == "Release anyway"
    assert keeper() == ([], "problems") and len(_rows(proj)) == 1  # it goes on waiting, with one line


def test_release_anyway_by_the_person_lets_it_go(proj, run, role, keeper):
    keeper()
    code, out, err = run("review", "undo", role, "q1", "--by", ME, "--json")
    assert code == 0, err
    assert json.loads(out)["answer"] == "Release anyway"
    assert keeper() == (["#5: the owner said release anyway"], "owner-ok")
    (row,) = _rows(proj)
    assert row["undo"] is None and row["chosen"] == "Release anyway"
    assert run("review", "undo", role, "q1", "--by", ME)[0] != 0  # once


def test_a_helper_never_releases_anyway(proj, run, role, keeper, monkeypatch):
    keeper()
    for by in ("agent:claude", rk.BY):
        assert run("review", "undo", role, "q1", "--by", by)[0] != 0
        with pytest.raises(Refused):
            tickets.take_back_itself(proj, role, "q1", by)
    assert run("answer", role, "q1", "Release anyway", "--by", ME)[0] != 0  # it is answered already
    with pytest.raises(Refused):
        review.change(proj, role, "q1", "ok", "Release anyway", by=ME, via="cli")
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")  # a helper that writes a person's name
    with pytest.raises(Refused):
        tickets.take_back_itself(proj, role, "q1", ME)
    assert keeper()[1] == "problems"


def test_a_line_that_is_over_has_no_way_back_and_says_why(proj, run, role, keeper):
    keeper()
    secreview._end_lines(keeper.w, keeper.sec, role, {"5": keeper.verdict}, {5}, set())
    assert _rows(proj)[0]["undo"] == "itself"  # still true: it stays
    secreview._end_lines(keeper.w, keeper.sec, role, {"5": keeper.verdict}, {5}, {5})  # its fix is merged
    (row,) = _rows(proj)
    assert row["undo"] is None and row["over"] == secreview.OVER_FIXED and keeper.sec["lines"] == {}
    code, _, err = run("review", "undo", role, "q1", "--by", ME)
    assert code != 0 and secreview.OVER_FIXED in err


def test_a_release_that_still_waits_is_listed_on_a_later_day(proj, role, keeper):
    keeper()
    p = proj / ".orch" / "tickets" / f"{role}.json"
    p.write_text(p.read_text(encoding="utf-8").replace(tickets.now()[:4], "2020"), encoding="utf-8")
    assert next(r for r in ticketindex.rows(proj) if r["id"] == role)["itself_stays"] is True
    assert len(_rows(proj)) == 1
    tickets.itself_over(proj, role, "q1", "fixed", rk.BY)
    assert _rows(proj) == []


def test_the_text_list_and_the_digest_name_it(proj, run, role, keeper):
    keeper()
    out = run("review", "accepted")[1]
    assert "Done by orch itself today: 1 thing" in out and "Release anyway: orch review undo" in out
    assert "Accepted for you" not in out
    assert "done by orch itself: 1" in reviewer.digest(_rows(proj))[1]


def test_only_orch_writes_such_a_line_and_never_a_secret(proj, role):
    with pytest.raises(Refused):
        tickets.did_itself(proj, role, "Done.", "Keep", "Undo", ME)
    key = "sk-ant-api03-" + "Ab3dE6gH9jK2mN5pQ8rS1tV4wX7yZ0" * 3
    with pytest.raises(Refused):
        tickets.did_itself(proj, role, f"Used {key}", "Keep", "Undo", "agent:usage")
