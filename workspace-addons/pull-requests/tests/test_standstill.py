"""ORCH-4920: the merge queue stands still when pull requests wait and nothing was merged for 90 minutes."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from orch_pull_requests import cli, health, standstill, store

NOW = 1_800_000_000.0


def at(mins_ago):
    return datetime.fromtimestamp(NOW - mins_ago * 60, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def row(n, state=store.WAITING, added=0, ended=None, taken=None, why="waiting in line", repo="acme/app"):
    r = {"id": f"e{n}", "url": f"https://github.com/{repo}/pull/{n}", "repo": repo, "number": n, "base": "develop",
         "state": state, "why": why, "added": at(added)}  # fmt: skip
    if ended is not None:
        r["ended"] = at(ended)
    if taken is not None:
        r["taken"] = at(taken)
    return r


@pytest.fixture
def queue(ws, monkeypatch):
    def write(*rows):
        d = store.folder(ws)
        d.mkdir(parents=True, exist_ok=True)
        (d / "queue.json").write_text(json.dumps({"entries": list(rows)}), encoding="utf-8")
        return standstill.look(ws, NOW)

    monkeypatch.setattr(cli, "runner_alive", lambda root: True)
    return write


def test_it_says_how_long_how_many_and_what_was_sent_back(ws, queue):
    got = queue(
        row(1, store.MERGED, added=400, ended=190),
        *(row(10 + i, store.OUT, added=300, taken=180 - i * 30, ended=170 - i * 30, why="Checks failed") for i in range(4)),
        *(row(20 + i, added=19 * 60 - i) for i in range(57)),
    )  # fmt: skip
    (s,) = got["stands"]
    assert s["title"] == "The merge queue has merged nothing for 3 h 10 min."
    assert s["text"] == "57 pull requests wait · the longest for 19 h · the last 4 groups were sent back"
    assert standstill.label(got) == "57 waiting, last merge 3 h ago"
    assert standstill.check(ws, NOW) == (1, f"{s['title']} {s['text']}.")


def test_a_normal_day(ws, queue):
    got = queue(row(1, store.MERGED, added=60, ended=12), *(row(2 + i, added=40) for i in range(6)))
    assert got["stands"] == [] and standstill.label(got) == "6 waiting, last merge 12 min ago"
    assert standstill.check(ws, NOW) == (0, "6 waiting, last merge 12 min ago")


@pytest.mark.parametrize(
    "rows,stands",
    [
        ([], False),
        ([row(1, added=89)], False),
        ([row(1, added=90)], True),
        # a quiet day, then one joins: it waits ten minutes, not since yesterday's merge
        ([row(1, store.MERGED, added=2000, ended=1900), row(2, added=10)], False),
        # everything that comes is sent back and added again: still nothing merged
        (
            [
                row(1, store.OUT, added=200, ended=60),
                row(2, store.OUT, added=100, ended=20),
                row(3, added=30),
            ],
            True,
        ),
        # the group being checked now is in line too
        ([row(1, store.RUNNING, added=100, taken=95)], True),
        # it waits for a person's review, not for the queue
        ([row(1, added=600, why="waits for its security review (ORCH-1 is on it)")], False),
    ],
)
def test_ninety_minutes_without_a_merge_while_something_waits(queue, rows, stands):
    assert bool(queue(*rows)["stands"]) is stands


def test_one_queue_that_merges_does_not_hide_another_that_stands(queue):
    got = queue(row(1, store.MERGED, added=60, ended=5), row(2, added=6), row(3, added=300, repo="acme/kit"))
    assert [s["title"] for s in got["stands"]] == ["The merge queue of kit has merged nothing for 5 h."]
    assert got["stands"][0]["text"] == "1 pull request waits for 5 h"


def test_the_row_on_home_and_the_health_card_read_the_same(ws, queue, monkeypatch, capsys):
    from orch import needs

    monkeypatch.setattr(standstill.time, "time", lambda: NOW)
    queue(row(1, added=120))
    (r,) = cli.needs_rows(ws)
    assert needs._valid_row("pull-requests", r)  # orch needs takes it
    assert (r["kind"], r["tone"], r["since"]) == ("pull-requests:standstill", "bad", at(120))
    assert r["actions"] == [{"label": "Open Pull requests", "page": True}]
    chips = {c["label"]: c["tone"] for c in health.view(ws, NOW)["blocks"][0]["items"]}
    assert chips["Merge queue: 1 waiting"] == "bad" and chips["Helpers: none working"] == "good"
    assert cli.main(["queue", "standstill"]) == 1
    assert "merged nothing for 2 h" in capsys.readouterr().out
    queue(row(1, added=20))
    assert cli.needs_rows(ws) == [] and cli.main(["queue", "standstill"]) == 0


def test_the_helpers_chip_is_red_while_the_line_stands(ws, queue, monkeypatch):
    from orch import standstill as core

    monkeypatch.setattr(
        core, "helpers", lambda root: {"label": "Helpers: 4 working, 9 in line", "stands": {"title": "x"}}
    )
    assert {"label": "Helpers: 4 working, 9 in line", "tone": "bad"} in health.view(ws, NOW)["blocks"][0][
        "items"
    ]


def test_the_manifest_names_the_check_for_the_watchdog_and_orch_status():
    from orch import addons

    m = addons.folder_manifest(Path(health.__file__).parents[2])
    assert [w["args"] for w in m["watch"] if w.get("status")] == [["queue", "standstill"]]
