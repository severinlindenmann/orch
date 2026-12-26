"""Found by reading (Insights numbers).

"about $X and N min each" beside Tickets finished was the cost and helper time of every ticket in the window,
the open ones too, divided by the number of finished tickets: one small finished ticket next to nine big open
ones read as ten times its cost. It is the finished tickets' own average (`finished_use` of `orch tokens`).
"""

import shutil
import subprocess
from importlib import resources

import pytest

from orch_insights.models import build_team


def usage(**changes):
    return {"schema": "orch.usage/1", "days": 30, "team": [], **changes}


def test_each_is_the_average_of_the_finished_tickets_only():
    answer = usage(
        seconds=6000, cost=40.0, finished=2, finished_use={"tickets": 1, "cost": 4.0, "seconds": 240}
    )
    team = build_team(answer)
    assert team["each"] == "about $4.00 and 4 min each"
    assert (
        team["cost"] == "$40.00" and team["time"] == "1 h 40 min" and team["finished"] == 2
    )  # the totals stay


def test_no_each_when_no_finished_ticket_has_a_recorded_time_or_cost():
    answer = usage(
        seconds=6000, cost=40.0, finished=2, finished_use={"tickets": 0, "cost": 0.0, "seconds": 0}
    )
    assert build_team(answer)["each"] is None


def test_an_older_orch_without_the_part_keeps_its_average():
    assert build_team(usage(seconds=240, cost=6, finished=2))["each"] == "about $3.00 and 2 min each"
    bad = usage(seconds=240, cost=6, finished=2, finished_use="x")
    assert build_team(bad)["each"] == "about $3.00 and 2 min each"


@pytest.mark.skipif(not shutil.which("node"), reason="node missing")
def test_just_under_a_million_tokens_is_not_1000k_on_the_page():
    js = resources.files("orch_insights").joinpath("web", "insights.js").read_text(encoding="utf-8")
    lines = [ln for ln in js.splitlines() if ln.startswith(("const short =", "const fmt ="))]
    assert len(lines) == 2
    script = (
        "\n".join(lines)
        + "\nconsole.log([999949, 999950, 999999, 1000000, 999, 1000, 1500].map(fmt).join(' '));"
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, timeout=30, check=True
    ).stdout
    assert out.split() == ["999.9k", "1M", "1M", "1M", "999", "1k", "1.5k"]
