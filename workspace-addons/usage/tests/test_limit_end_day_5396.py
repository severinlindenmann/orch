"""ORCH-5396: the last day of a limit that counts until a date, on the page and in the rules log.

An end typed as a day is stored as the midnight after it, in the workspace's zone. The Usage tile wrote that stored
time ('ends 16 Jan' for 15 Jan), Change rules filled its date field with the first ten letters of the UTC time (one
day late at or west of UTC, and one more day with every Save of a new amount), and the rules log read the day on
this computer's clock, not the workspace's.

The day is 2031-01-15, not a near one: the kit writes a day within a week as 'Friday', and a passed day is refused.
"""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from conftest import jrun

from orch_usage import cli as usage_cli
from orch_usage import page, rulelines, store

ZONES = ["Europe/Zurich", "UTC", "America/New_York"]
USAGE = Path(page.__file__).parent
KIT_DATE = Path(__file__).resolve().parents[3] / "workspace" / "src" / "orch_ui" / "static" / "date.js"


@pytest.fixture
def zone(monkeypatch):
    """This computer's zone, for the test."""
    if not hasattr(time, "tzset"):
        pytest.skip("this computer's zone cannot be set in a test here")

    def go(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield go
    monkeypatch.undo()
    time.tzset()


def _key(i, label, order):
    return {
        "id": f"a_key00{i}",
        "label": label,
        "type": "api-key",
        "provider": "openai",
        "source": {"reader": "none", "name": f"name{i}"},
        "on": True,
        "order": order,
        "rule": {"limits": [], "for": [], "ends": None},
        "prev": None,
    }


def _workspace(ws, tz, accounts):
    (ws / ".orch" / "config.toml").write_text(f'[workspace]\ntz = "{tz}"\n', encoding="utf-8")
    d = store.usage_dir(ws)
    d.mkdir(parents=True, exist_ok=True)
    (d / "accounts.json").write_text(
        json.dumps({"schema": store.SCHEMA, "accounts": accounts}), encoding="utf-8"
    )


def _between(js, start, end):
    i = js.index(start)
    return js[i : js.index(end, i)]


def _on_the_page(account, browser_tz):
    """What the page's own code (usage.js baseOf and barLines, the kit's date.js) makes of one account of the page's
    answer, in a browser in `browser_tz`: the day in the Change rules date field and the words on the tile."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    js = (USAGE / "web" / "usage.js").read_text(encoding="utf-8")
    code = "\n".join(
        [
            "globalThis.window = {UI: {}};",
            KIT_DATE.read_text(encoding="utf-8"),
            "const h = (tag, props, ...kids) => ((props && props.text) || '') + kids.flat().filter(Boolean).join('');",
            _between(js, "  const SHORT = ", "\n"),
            _between(js, "  const KINDS = ", "\n"),
            _between(js, "  // ---- words for times", "  // ---- talking to the dashboard ----"),
            _between(js, "  const kindSort = ", "\n"),
            _between(js, "  function baseOf(a) {", "  const curOf = "),
            _between(js, "  function barLines(b) {", "\n  }\n") + "\n  }",
            "const a = JSON.parse(process.argv[1]);",
            "const bar = a.bars.find(b => b.period === 'until');",
            "console.log(JSON.stringify({field: baseOf(a).limits[0].until, tile: barLines(bar).filter(Boolean)}));",
        ]
    )
    out = subprocess.run(
        [node, "-e", code, json.dumps(account)],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "TZ": browser_tz},
    )
    return json.loads(out.stdout)


def _account(ws):
    return page.build(usage_cli.gather(ws), ws)["accounts"][0]


@pytest.mark.parametrize("tz", ZONES)
def test_the_tile_and_the_date_field_say_the_day_the_person_typed(ws, cli, no_switcher, zone, tz):
    zone(tz)
    _workspace(ws, tz, [_key(1, "Key main", 1)])
    code, out, err = cli("limit", "Key main", "$50", "--period", "until", "--until", "2031-01-15")
    assert code == 0, out + err
    a = _account(ws)
    assert a["limits"][0]["until_local"] == "2031-01-15"
    assert a["bars"][0]["until_local"] == "2031-01-15"
    for browser in ZONES:  # the day is the workspace's, wherever the browser is
        seen = _on_the_page(a, browser)
        assert seen["field"] == "2031-01-15", (tz, browser, seen)
        assert seen["tile"][-1] == "ends 15 Jan 2031", (tz, browser, seen)


@pytest.mark.parametrize("tz", ZONES)
def test_saving_only_a_new_amount_three_times_keeps_the_end(ws, cli, no_switcher, zone, tz):
    """Change rules sends the date field's day back with every new amount (usage.js accChanges: the target's tail)."""
    zone(tz)
    _workspace(ws, tz, [_key(1, "Key main", 1)])
    code, out, err = cli("limit", "Key main", "$50", "--period", "until", "--until", "2031-01-15")
    assert code == 0, out + err
    stored = store.load(ws)["accounts"][0]["rule"]["limits"][0]["until"]
    for amount in (60, 70, 80):
        field = _on_the_page(_account(ws), tz)["field"]
        code, d = jrun(cli, "act", "limit", f"a_key001:until:{amount}$:{field}", "--by", "human:Some Person")
        assert code == 0, d
        lim = store.load(ws)["accounts"][0]["rule"]["limits"][0]
        assert (lim["value"], lim["until"]) == (amount, stored), (tz, amount)


def test_the_history_and_the_rules_log_name_the_day_of_the_list_in_the_workspaces_zone(
    ws, cli, no_switcher, zone
):
    """Workspace in London on a computer in Zurich: `orch usage list` said 2031-01-15, the rules log and the
    history said 2031-01-16 (the end of the 15th in London is 01:00 on the 16th in Zurich)."""
    from orch import rulelog

    zone("Europe/Zurich")
    _workspace(ws, "Europe/London", [_key(1, "Key main", 1), _key(2, "Key spare", 2)])
    code, out, err = cli("limit", "Key main", "$50", "--period", "until", "--until", "2031-01-15")
    assert code == 0, out + err
    code, listed, _ = cli("list")
    assert "$50 until 2031-01-15" in listed
    # the rules log, as written and as read back from the history
    assert rulelog.read(ws, area="spending")[-1]["after"] == "$50 until 2031-01-15"
    assert rulelines.past(ws)[-1]["after"] == "$50 until 2031-01-15"
    # a temporary rule on top: the answer says what it falls back to
    code, out, err = cli("limit", "Key main", "$20", "--period", "month", "--end", "2031-01-10")
    assert code == 0, out + err
    assert "$50 until 2031-01-15" in out and "2031-01-16" not in out
    # a place until a date: the history line names the day
    code, out, err = cli("order", "Key spare", "1", "--end", "2031-01-15")
    assert code == 0, out + err
    assert store.history(ws, limit=1)[0]["what"] == "order 2 to 1 until 2031-01-15"
