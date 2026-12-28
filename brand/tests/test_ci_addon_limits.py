"""The add-on test jobs leave room for a slow code download (ORCH-6591).

On 28 Dec `actions/checkout` sat 8 to 9 minutes on a `git fetch` in `addons / browse` and `addons / sync`; with a
10 minute job limit both were cancelled while their tests ran, and their queue groups failed with nothing broken.
"""

import re
from pathlib import Path

WF = (Path(__file__).resolve().parents[2] / ".github" / "workflows" / "addons.yml").read_text(encoding="utf-8")

# a 9 minute stall plus the longest of these suites (small-addons, about 6.5 minutes) and its setup
ROOM = 20
SUITES = ["dashboard", "small-addons", "factory", "sync", "browse", "py311"]


def limit(job: str) -> int:
    body = re.search(rf"^  {job}:\n(.*?)(?=^  [a-z0-9-]+:\n|\Z)", WF, re.MULTILINE | re.DOTALL).group(1)
    return int(re.search(r"^    timeout-minutes: (\d+)$", body, re.MULTILINE).group(1))


def test_the_short_add_on_suites_survive_a_slow_checkout():
    assert {job: limit(job) for job in SUITES if limit(job) < ROOM} == {}
