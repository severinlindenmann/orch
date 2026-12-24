"""Small Usage fixes of ORCH-3852: a broken end time, a limit of 0, the history lock, temporary files, tzdata."""

import copy
import json
import threading
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from orch_usage import computer, picker, store
from orch_usage.store import Refused

NOW = datetime(2026, 12, 10, 12, tzinfo=UTC)


def _account(ends=None, until=None):
    lim = {"value": 50, "unit": "$", "period": "until", "until": until} if until else None
    return {
        "id": "a_key001",
        "label": "Key main",
        "type": "api-key",
        "provider": "anthropic",
        "source": {"reader": "spend-log", "path": "x.jsonl", "name": "main"},
        "on": True,
        "order": 1,
        "rule": {"limits": [lim] if lim else [], "for": [], "ends": ends},
        "prev": None,
    }


@pytest.mark.parametrize("bad", ["2026-13-45T00:00:00Z", "2026-02-30T10:00:00Z", "2026-12-01T25:00:00Z"])
def test_an_end_time_that_is_no_real_date_is_not_read_and_never_crashes(ws, bad):
    """It matched the pattern, then every look, page and decide failed on it and the loop skipped forever."""
    assert not store.is_time(bad) and store.is_time("2026-12-01T10:00:00Z")
    d = store.usage_dir(ws)
    d.mkdir(parents=True)
    (d / "accounts.json").write_text(json.dumps({"schema": store.SCHEMA, "accounts": [_account(ends=bad)]}))
    got = store.load(ws)
    assert got["accounts"] == [] and got["unreadable"] == 1  # kept as it is, written back untouched
    a = _account()
    a["rule"]["ends"] = bad  # in memory too (a row that slipped through): expire leaves it alone
    rows: list = []
    store.expire([a], rows, NOW)
    assert rows == [] and a["rule"]["ends"] == bad


@pytest.mark.parametrize("value", [0, -5, 0.0])
def test_a_limit_of_0_or_less_says_why(value):
    a = _account()
    with pytest.raises(Refused, match="A limit is a number above 0"):
        store.set_limit(a, [], "human:owner", value, "$", "month", None, None)


def test_a_history_line_waits_while_the_history_is_rewritten(ws):
    d = store.usage_dir(ws)
    d.mkdir(parents=True)
    row = {"at": store.now(), "who": "usage", "what": "x", "account": None, "label": "Usage"}
    t = threading.Thread(target=store._append_history, args=(ws, [row]))
    with computer.held(d / computer.HISTORY_LOCK):  # what the take-over holds while it rewrites the file
        t.start()
        t.join(0.5)
        assert t.is_alive() and not (d / "history.jsonl").exists()
    t.join(5)
    assert [r["what"] for r in store.history(ws)] == ["x"]


def test_merging_the_history_keeps_both_files_and_holds_the_lock(tmp_path, monkeypatch):
    old, new = tmp_path / "old.jsonl", tmp_path / "new.jsonl"
    old.write_text(json.dumps({"at": "2026-12-01T10:00:00Z", "what": "old"}) + "\n")
    new.write_text(json.dumps({"at": "2026-12-02T10:00:00Z", "what": "new"}) + "\n")
    seen = []
    real = computer.held
    monkeypatch.setattr(computer, "held", lambda p, **kw: seen.append(Path(p).name) or real(p, **kw))
    computer._merge_history(old, new, "ws1")
    assert seen == [computer.HISTORY_LOCK]
    rows = [json.loads(x) for x in new.read_text().splitlines()]
    assert [r["what"] for r in rows] == ["old", "new"] and rows[0]["workspace"] == "ws1"


def test_a_failed_write_leaves_no_temporary_file(tmp_path, monkeypatch):
    def boom(*_a):
        raise OSError("disk full")

    monkeypatch.setattr(computer.os, "replace", boom)
    with pytest.raises(OSError):
        picker._save(tmp_path, {})
    old, new = tmp_path / "old.jsonl", store.ensure(tmp_path) / "history.jsonl"
    old.write_text(json.dumps({"at": "2026-12-01T10:00:00Z", "what": "old"}) + "\n")
    with pytest.raises(OSError):
        computer._merge_history(old, new, "ws1")
    left = [p.name for p in store.ensure(tmp_path).iterdir() if p.suffix == ".tmp"]
    assert left == []


def test_the_reset_day_of_a_new_month_limit_is_kept_by_a_new_number():
    """Unchanged behaviour next to the limit-of-0 fix: a new number keeps the credit's reset day."""
    a = _account()
    a["rule"]["limits"] = [{"value": 100, "unit": "$", "period": "month", "since": "2026-11-17T00:00:00Z"}]
    before = copy.deepcopy(a)
    store.set_limit(a, [], "human:owner", 80, "$", "month", None, None)
    assert a["rule"]["limits"][0]["since"] == before["rule"]["limits"][0]["since"]


def test_time_zone_data_comes_with_usage_on_windows():
    """Without it the workspace's zone falls back to the computer's on Windows, without a word."""
    deps = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())["project"][
        "dependencies"
    ]
    assert any(
        d.replace(" ", "").startswith("tzdata") and "sys_platform=='win32'" in d.replace(" ", "")
        for d in deps
    )


def test_ending_a_permanent_limit_says_what_it_falls_back_to(cli, fake_switcher, ws):
    """Owner on ORCH-3852 q1: keep the fall-back to the rule before; the end line says what that is."""
    from conftest import jrun

    jrun(cli, "list")
    jrun(cli, "limit", "second", "90", "--by", "human:owner")
    code, d = jrun(cli, "end", "second", "2099-01-01T10:00", "--by", "human:owner")
    assert code == 0 and "then stops at 90% (5 hours, default)" in d["next"]
    assert store.history(ws)[0]["what"].endswith(", then stops at 90% (5 hours, default)")
    jrun(cli, "limit", "second", "50", "--end", "2099-02-01", "--by", "human:owner")
    a = store.find(store.load(ws)["accounts"], "second")
    # the temporary rule keeps the same rule to go back to
    assert store.after_end(a) == "then stops at 90% (5 hours, default)"
    store.expire([a], [], datetime(2099, 3, 1, tzinfo=UTC))
    assert a["rule"]["limits"] == []
    b = {"type": "subscription", "prev": {"limits": [{"value": 90, "unit": "%", "period": "week"}]}}
    assert store.after_end(b) == "then stops at 90% (5 hours, default), 90% (week)"


def test_every_setting_is_read_past_a_byte_order_mark(tmp_path):
    """ORCH-5500: Notepad and Windows PowerShell 5 put a byte order mark first in config.toml; the core reads
    the file, so Usage must not fall back to its defaults without a word."""
    from orch_usage import cli, forecast, route, routing, switching, when

    (tmp_path / ".orch").mkdir()
    (tmp_path / ".orch" / "config.toml").write_text(
        '[workspace]\ntz = "Pacific/Auckland"\n[workflow]\nprepare_daily_limit = 7\n'
        '[usage]\nwarn_hours = 5\nroute = "{}"\nevery_seconds = 77\nonly_keys = false\n'
        'gateway_policy = "fallback"\n'.format(route.ROUTES[-1]),
        encoding="utf-8-sig",
    )
    assert forecast.warn_hours(tmp_path) == 5
    assert route.setting(tmp_path) == route.ROUTES[-1]
    assert switching.config(tmp_path)["every_seconds"] == 77
    assert cli.prepare_use(tmp_path)["limit"] == 7
    assert routing.only_keys(tmp_path) is False
    assert routing.gateway_policy(tmp_path) == "fallback"
    assert str(when.zone(tmp_path)) == "Pacific/Auckland"
