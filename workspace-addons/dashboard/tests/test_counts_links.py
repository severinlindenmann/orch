"""ORCH-3569: the Review badge said 13 while `orch review list` said 2. A click's answer recounts from the page's
rows, which leave the links out (slim_row), so a ticket the merge queue holds counted as a result to review."""

import json
from pathlib import Path

from orch import mergequeue

from orch_dashboard import data

PR = "https://github.com/example/repo/pull/12"


def _review_ticket(ws: Path, tid: str) -> dict:
    t = json.loads((ws / ".orch" / "tickets" / "t_other003x.json").read_text())
    t.update(
        id=tid,
        key="P-9",
        title="Held by the queue",
        status="review",
        questions=[],
        refs=[{"url": PR, "kind": "pr", "title": "fix"}],
        history=[{"at": "2026-12-10T08:00:00Z", "by": "agent:x", "text": f"line {i}"} for i in range(60)],
    )
    (ws / ".orch" / "tickets" / f"{tid}.json").write_text(json.dumps(t))
    return t


def test_a_ticket_the_merge_queue_holds_is_left_out_from_the_rows_too(ws, monkeypatch):
    t = _review_ticket(ws, "t_queued01x")
    monkeypatch.setattr(mergequeue.Queue, "waiting", property(lambda self: {PR.lower()}))
    full = data.load_counts([t], {}, ws)
    row = data.slim_row(t)
    assert "refs" not in row  # what a click's answer counts from
    from_rows = data.load_counts([row], {}, ws)
    assert full["needs_you"]["queue"] == from_rows["needs_you"]["queue"] == ["t_queued01x"]
    assert full["needs_you"]["count"] == from_rows["needs_you"]["count"] == 0


def test_a_result_with_no_pull_request_in_the_queue_still_counts(ws, monkeypatch):
    t = _review_ticket(ws, "t_result01x")
    monkeypatch.setattr(mergequeue.Queue, "waiting", property(lambda self: set()))
    got = data.load_counts([data.slim_row(t)], {}, ws)
    assert got["needs_you"]["queue"] == [] and got["needs_you"]["count"] == 1


def test_counts_carry_the_places_the_limit_counts(monkeypatch, tmp_path):
    # ORCH-4161: Live's "n of max" reads counts.places, the very count the helper limit is checked against
    from orch import runs_live

    from orch_dashboard.data import load_counts, load_places

    monkeypatch.setattr(runs_live, "places", lambda root: {"held": 3, "max": 4})
    assert load_counts([], {}, tmp_path)["places"] == {"held": 3, "max": 4}
    assert "places" not in load_counts([], {})

    def broken(root):
        raise OSError("unreadable")

    monkeypatch.setattr(runs_live, "places", broken)
    assert load_places(tmp_path) is None


def test_a_list_row_says_which_pull_requests_are_not_merged_yet(ws):
    """ORCH-5893: a row has no links, and Mark Done on it asks first while a pull request is open."""
    url = "https://github.com/acme/app/pull/12"
    t = {
        "id": "t_aaaaaa",
        "title": "Fix",
        "status": "review",
        "refs": [{"kind": "github-pr", "url": url, "status": "ready to merge"}],
        "unmerged": {"count": 9, "text": "stored by hand"},
    }
    row = data.slim_row(data._shape_ticket(ws, None, dict(t), {}, from_file=False))
    assert "refs" not in row
    assert row["unmerged"] == {"count": 1, "text": "pull request #12 is not merged yet"}
    for change in ({"status": "done"}, {"refs": [{**t["refs"][0], "status": "merged"}]}):
        assert "unmerged" not in data._shape_ticket(ws, None, {**t, **change}, {}, from_file=False)
