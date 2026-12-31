"""The Usage page: its model (GET /api/page), the clicks (`orch usage act`) and the page server's fence."""

import json
import re
import socket
import threading
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import jrun, switcher_data

from orch_usage import cli as usage_cli
from orch_usage import page, server, store, switching


def _seed(cli):
    assert jrun(cli, "list")[0] == 0
    for args in (
        ("limit", "first", "95%", "--period", "5h"),
        ("limit", "first", "100%", "--period", "week"),
        ("limit", "TEAMCO", "70", "--period", "week"),
        ("order", "TEAMCO", "2"),
    ):
        assert jrun(cli, *args, "--by", "human:owner")[0] == 0


def _ids(ws):
    return {a["label"]: a["id"] for a in store.load(ws)["accounts"]}


def _act(cli, verb, target, by="human:Some Person"):
    return jrun(cli, "act", verb, target, "--by", by)


def test_page_model_shows_use_limits_resets_and_who_is_in_use(cli, fake_switcher, ws):
    _seed(cli)
    m = page.build(usage_cli.gather(ws), ws)
    assert m["switcher"] is True and m["switching"] is False and m["one_account"] is False
    first = m["accounts"][0]
    assert (first["label"], first["state"], first["unit"], first["periods"]) == (
        "first",
        "limit",  # the account in use, over its own limit: Today skips it, so the pill says so too (ORCH-1837)
        "%",
        ["5h", "week"],
    )
    assert [(b["period"], b["used"], b.get("limit")) for b in first["bars"]] == [
        ("5h", 97.0, 95),
        ("week", 80.0, 100),
    ]
    assert first["bars"][0]["resets_at"].startswith("2026-11-16T19:29")
    assert [a["label"] for a in m["accounts"]] == ["first", "TEAMCO", "second"]
    assert m["accounts"][1]["state"] == "ready"
    assert "@" not in json.dumps(m) and "example.test" not in json.dumps(m)  # never an address
    assert (
        "source" not in m["accounts"][0] and "key" not in m["accounts"][0]
    )  # never the reader's key or path


def test_an_account_over_its_own_limit_says_so_where_today_skips_it(cli, fake_switcher, ws):
    """ORCH-1468: Subscriptions said 'Ready' while Today said 'Skipped' for the same account over its own limit."""
    _seed(cli)
    m = page.build(usage_cli.gather(ws), ws)
    teamco = next(a for a in m["accounts"] if a["label"] == "TEAMCO")
    week = next(b for b in teamco["bars"] if b["period"] == "week")
    assert teamco["state"] == "ready" and week["used"] < 70
    assert (
        jrun(
            cli,
            "limit",
            "TEAMCO",
            f"{max(int(week['used']) - 1, 1)}",
            "--period",
            "week",
            "--by",
            "human:owner",
        )[0]
        == 0
    )
    m = page.build(usage_cli.gather(ws), ws)
    teamco = next(a for a in m["accounts"] if a["label"] == "TEAMCO")
    tile = next(s for s in m["spread"]["sources"] if s["label"] == "TEAMCO")
    assert teamco["state"] == "limit" and tile["skipped"].startswith("It stops at")


def test_the_account_in_use_over_its_own_limit_says_so_too(cli, fake_switcher, ws):
    """ORCH-1837: Today said 'Skipped' for ALTYCA while Subscriptions said 'In use now' (56 % of its 45 %)."""
    _seed(cli)
    m = page.build(usage_cli.gather(ws), ws)
    first = m["accounts"][0]  # the account in use, seeded over its own limit
    tile = next(s for s in m["spread"]["sources"] if s["id"] == first["id"])
    assert first["state"] == "limit" and tile["skipped"].startswith("It stops at")


def test_every_click_is_a_cli_command_with_a_history_line(cli, fake_switcher, ws):
    _seed(cli)
    ids = _ids(ws)
    second = ids["second"]
    code, d = _act(cli, "limit", f"{second}:week:85%")
    assert (
        code == 0
        and d["changed"] is True
        and d["account"]["rule"]["limits"] == [{"value": 85, "unit": "%", "period": "week"}]
    )
    assert _act(cli, "limit", f"{second}:5h:92")[0] == 0
    assert _act(cli, "limit", f"{second}:5h:none")[0] == 0
    assert _act(cli, "order", f"{second}:up")[1]["account"]["order"] == 2
    assert _act(cli, "order", f"{second}:3")[1]["account"]["order"] == 3
    assert _act(cli, "off", second)[1]["account"]["on"] is False
    assert _act(cli, "on", second)[1]["account"]["on"] is True
    assert _act(cli, "end", f"{second}:2099-01-31")[1]["account"]["rule"]["ends"].startswith("2099-0")
    assert _act(cli, "end", f"{second}:none")[1]["account"]["rule"]["ends"] is None
    assert _act(cli, "switching", "on")[1]["switching"] is True
    rows = page.history_rows(ws)
    at = rows[0]["at"]
    assert rows[0] == {"at": at, "who": "You", "text": "Switching turned on", "count": 1, "since": at}
    assert any(r["text"] == "second: stops at 85% (week)" for r in rows)
    whos = {r["who"] for r in store.history(ws)}
    assert "human:Some_Person" in whos  # a name with spaces is one word in the history


def test_period_change_and_a_credit_limit_until_a_date(cli, fake_switcher, ws):
    _seed(cli)
    ids = _ids(ws)
    p = store.usage_dir(ws) / "accounts.json"
    data = json.loads(p.read_text())
    data["accounts"].append(
        {
            "id": "a_api001",
            "label": "API key 1",
            "type": "api-key",
            "provider": "anthropic-api",
            "source": {"reader": "none"},
            "on": True,
            "order": 4,
            "rule": {"limits": [], "for": [], "ends": None},
            "prev": None,
        }
    )
    p.write_text(json.dumps(data))
    code, d = _act(cli, "limit", "a_api001:month:100$")
    assert code == 0 and d["account"]["rule"]["limits"] == [{"value": 100, "unit": "$", "period": "month"}]
    code, d = _act(cli, "period", "a_api001:month:until:2099-02-01")
    assert code == 0 and d["account"]["rule"]["limits"][0]["period"] == "until"
    code, d = _act(cli, "period", f"{ids['TEAMCO']}:week:5h")
    assert code == 0 and d["account"]["rule"]["limits"][0]["period"] == "5h"
    m = page.build(usage_cli.gather(ws), ws)
    api = next(a for a in m["accounts"] if a["id"] == "a_api001")
    assert api["unit"] == "$" and api["periods"] == ["week", "month", "until"]
    assert api["bars"][0]["unit"] == "$" and api["bars"][0]["until"].startswith("2099-02-0")


@pytest.mark.parametrize(
    "verb,target",
    [
        ("limit", "a_zzzzzz:week:90"),  # no such account
        ("limit", "first:week:90"),  # a label, not an id
        ("limit", "ID:week:--by=agent:x"),
        ("limit", "ID:year:90"),
        ("limit", "ID:week:-5"),
        ("limit", "ID:week:101%"),
        ("order", "ID:sideways"),
        ("end", "ID:tomorrow"),
        ("end", "ID:2000-01-01"),
        ("switching", "maybe"),
        ("rm", "ID"),
        ("on", "ID extra"),
    ],
)
def test_bad_clicks_are_refused_and_change_nothing(cli, fake_switcher, ws, verb, target):
    _seed(cli)
    before = (store.usage_dir(ws) / "accounts.json").read_text()
    target = target.replace("ID", _ids(ws)["first"])
    code, d = _act(cli, verb, target)
    assert code == 2 and d["error"]
    assert (store.usage_dir(ws) / "accounts.json").read_text() == before


def test_accounts_gone_from_the_switcher_still_count(cli, fake_switcher, ws):
    _seed(cli)
    data = switcher_data()
    data["accounts"] = data["accounts"][:1]
    fake_switcher.answer(data)
    m = page.build(usage_cli.gather(ws), ws)
    # the two others stay known (missing), so a second account is still there
    assert m["one_account"] is False and {a["state"] for a in m["accounts"][1:]} == {"missing"}


def test_gone_from_the_switcher_says_so_while_off(cli, fake_switcher, ws):
    """The owner's case (ORCH-343): a subscription removed from the switcher and turned off shows Off and still says
    it is gone, not "No use read yet"."""
    _seed(cli)
    data = switcher_data()
    data["accounts"] = data["accounts"][:1]
    fake_switcher.answer(data)
    gone = page.build(usage_cli.gather(ws), ws)["accounts"][1]
    assert _act(cli, "off", gone["id"])[0] == 0
    row = next(a for a in page.build(usage_cli.gather(ws), ws)["accounts"] if a["id"] == gone["id"])
    assert row["state"] == "off" and row["missing"] is True
    shown = page.build(usage_cli.gather(ws), ws)["accounts"][0]
    assert shown["missing"] is False


def test_one_account_only(cli, fake_switcher, ws):
    data = switcher_data()
    data["accounts"] = data["accounts"][:1]
    fake_switcher.answer(data)
    m = page.build(usage_cli.gather(ws), ws)
    assert m["one_account"] is True and len(m["accounts"]) == 1


def test_history_is_thirty_days_and_plain(ws):
    store.usage_dir(ws).mkdir(parents=True, exist_ok=True)
    rows = [
        {"at": "2000-01-01T00:00:00Z", "who": "human:x", "what": "old", "label": "A"},
        {"at": store.now(), "who": "usage", "what": "switched to B", "label": "A", "why": "week 97% of 98%"},
        {"at": store.now(), "who": "agent:helper", "what": "turned off", "label": "B"},
        {"at": "not a time", "who": "usage", "what": "bad", "label": "A"},
    ]
    (store.usage_dir(ws) / "history.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    out = page.history_rows(ws)
    assert [(r["who"], r["text"]) for r in out] == [
        ("A helper", "B: turned off"),
        ("Usage", "Switched to B (week 97% of 98%)"),
    ]


def _hist(ws, rows):
    store.usage_dir(ws).mkdir(parents=True, exist_ok=True)
    (store.usage_dir(ws) / "history.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def _at(minutes_ago):
    return (datetime.now(UTC) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_history_folds_back_and_forth_switches_into_one_line(ws):
    flip = [("P1", "P2"), ("P2", "P1"), ("P1", "P2"), ("P2", "P1")]  # oldest first, as the file is written
    rows = [{"at": _at(40), "who": "human:x", "what": "turned off", "label": "Team"}]
    rows += [
        {
            "at": _at(30 - i),
            "who": "usage",
            "what": f"switched to {b}",
            "label": b,
            "before": a,
            "after": b,
            "why": f"week {90 + i}%",
        }
        for i, (a, b) in enumerate(flip)
    ]
    _hist(ws, rows)
    out = page.history_rows(ws)
    assert [(r["text"], r["count"]) for r in out] == [
        ("Switched back and forth between P1 and P2", 4),
        ("Team: turned off", 1),
    ]
    assert (
        out[0]["at"] == rows[-1]["at"] and out[0]["since"] == rows[1]["at"]
    )  # newest time, and since the first


def test_history_folds_only_neighbours_with_the_same_line(ws):
    rows = [
        {
            "at": _at(5),
            "who": "usage",
            "what": "switched to P2",
            "label": "P2",
            "before": "P1",
            "after": "P2",
        },
        {
            "at": _at(4),
            "who": "usage",
            "what": "switched to P3",
            "label": "P3",
            "before": "P2",
            "after": "P3",
        },
        {"at": _at(3), "who": "human:x", "what": "limit 50%", "label": "P3", "why": "a"},
        {"at": _at(2), "who": "human:x", "what": "limit 50%", "label": "P3", "why": "b"},
        {"at": _at(1), "who": "agent:h", "what": "limit 50%", "label": "P3"},  # someone else: its own line
    ]
    _hist(ws, rows)
    out = page.history_rows(ws)
    assert [(r["who"], r["text"], r["count"]) for r in out] == [
        ("A helper", "P3: limit 50%", 1),
        ("You", "P3: limit 50% (b)", 2),  # only the reason differs: one line, the newest reason
        ("Usage", "Switched to P3", 1),
        ("Usage", "Switched to P2", 1),  # another pair of accounts: not folded
    ]


def _acc(label, active=False, bars=(), state=None, on=True, kind="subscription"):
    return {
        "label": label,
        "type": kind,
        "on": on,
        "active": active,
        "bars": list(bars),
        "state": state or ("in-use" if active else "ready"),
    }


def test_status_line_names_the_account_in_use_what_is_left_and_when_it_resets():
    bars = [
        {
            "period": "5h",
            "label": "Last 5 hours",
            "unit": "%",
            "used": 40.0,
            "resets_at": "2026-11-24T18:00:00Z",
        },
        {
            "period": "week",
            "label": "This week",
            "unit": "%",
            "used": 75.5,
            "resets_at": "2026-11-27T08:00:00Z",
        },
    ]
    line = page.status_line([_acc("Personal 1", True, bars), _acc("Team")])
    assert line == {
        "tone": "ok",
        "account": "Personal 1",
        "text": "Personal 1 in use · 24% left this week",
        "resets_at": "2026-11-27T08:00:00Z",
    }
    bars[1]["used"] = 95.0  # little left: the line asks for attention
    assert page.status_line([_acc("Personal 1", True, bars)])["tone"] == "attn"


def test_status_line_states_without_numbers_or_without_an_account_in_use():
    # ORCH-3740: the page always opens with one plain line, also with no account
    assert page.status_line([])["text"] == page.NO_ACCOUNT
    assert page.status_line([])["tone"] == "none"
    assert page.status_line([_acc("Key", kind="api-key")])["text"] == page.NO_SUBSCRIPTION
    assert page.status_line([_acc("P1", True)])["text"] == "P1 in use"
    assert page.status_line([_acc("P1"), _acc("P2")]) == {
        "tone": "none",
        "account": None,
        "text": "No account in use right now",
        "resets_at": None,
    }


def test_page_model_carries_the_status_line(cli, fake_switcher, ws):
    _seed(cli)
    m = page.build(usage_cli.gather(ws), ws)
    assert m["status"]["account"] == "first" and m["status"]["tone"] == "attn"  # over its own 5-hour limit
    assert (
        m["status"]["text"] == "first in use · 0% left in this 5-hour window"
    )  # of its own limit, not of 100
    assert m["status"]["resets_at"].startswith("2026-11-16T19:29")


def test_left_counts_against_the_own_limit_the_card_shows():
    """ORCH-2522: the card says 51% of 98%, so the top line says 47% left (not 49%)."""
    bars = [
        {"period": "week", "label": "This week", "unit": "%", "used": 51.0, "limit": 98.0, "limit_unit": "%"}
    ]
    line = page.status_line([_acc("P1", active=True, bars=bars)])
    assert line["text"] == "P1 in use · 47% left this week"


# ---------------------------------------------------------------- the page server


@pytest.fixture(autouse=True)
def _vouch_key(monkeypatch):
    """The workspace's private vouch key, without a real key folder (its own tests: test_vouched_for in core)."""
    from orch import pagesession

    monkeypatch.setattr(
        pagesession, "vouch_key", lambda root, create=False: "workspace-vouch-key-" + "k" * 30
    )


def _reader(ws):
    """What the dashboard sends for a signed-in person who only reads."""
    from orch import pagesession

    return {pagesession.READ_VOUCH_HEADER: pagesession.read_vouch_key(ws)}


@pytest.fixture
def served(ws):
    model = {"accounts": [], "switcher": False, "warnings": ["The account switcher is not installed."]}
    srv = server.make_server(ws, 0, gather=lambda root: model, nonce="ab" * 16)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def _get(port, path, headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def test_reads_need_the_dashboards_word_on_this_computer_too(served, ws):
    """ORCH-4975: a program on this computer sets Host and Sec-Fetch-Site freely; only the vouch opens /api/."""
    for path in ("/api/page", "/api/page?fresh=1", "/api/whatif?verb=x&target=y"):
        code, body, _ = _get(served, path)
        assert code == 403 and body.startswith(b"Sign in to "), path
        assert _get(served, path, {"X-Orch-Reader": "guess", "X-Orch-Person": "guess"})[0] == 403, path
        assert _get(served, path, _reader(ws))[0] != 403, path


def test_server_serves_page_model_and_kit_only(served, ws):
    code, body, hdr = _get(served, "/api/page", _reader(ws))
    assert code == 200 and json.loads(body)["schema"] == "orch.usage-page/1"
    assert "default-src 'self'" in hdr["Content-Security-Policy"]
    code, body, _ = _get(served, "/", {"X-Forwarded-Prefix": "/addon/usage"})
    assert code == 200 and b'href="/addon/usage/kit/tokens.css"' in body and b"__P__" not in body
    code, body, _ = _get(served, "/", {"X-Forwarded-Prefix": "https://elsewhere"})
    assert code == 200 and b'href="/kit/tokens.css"' in body
    assert _get(served, "/web/usage.js")[0] == 200
    assert _get(served, "/web/../server.py")[0] == 404
    assert _get(served, "/kit/gallery.html")[0] == 404


def test_page_loads_the_frame_code_first(served):
    # The dashboard shows this page in a sandboxed frame (origin "null"): without kit/frame.js first, its fetch of
    # api/page carries no frame pass and the browser blocks it ("Failed to fetch", ORCH-381 / ORCH-397).
    code, body, _ = _get(served, "/", {"X-Forwarded-Prefix": "/addon/usage"})
    scripts = re.findall(rb'<script src="([^"]+)"([^>]*)>', body)
    assert code == 200 and scripts[0] == (b"/addon/usage/kit/frame.js", b"")  # first, and not deferred
    code, body, _ = _get(served, "/kit/frame.js")
    assert code == 200 and b"X-Orch-Frame" in body


def test_server_only_reads_and_proves_its_start(served, ws):
    req = urllib.request.Request(f"http://127.0.0.1:{served}/api/page", data=b"{}", method="POST")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=5)
    assert e.value.code == 405
    code, body, _ = _get(served, "/ready?c=" + "0" * 32)
    assert code == 200 and set(json.loads(body)) == {"pid", "mac"}
    assert _get(served, "/ready?c=xyz")[0] == 404
    code, _, _ = _get(served, "/api/page", {**_reader(ws), "Host": "evil.test"})
    assert code == 403
    code, _, _ = _get(served, "/api/page", {**_reader(ws), "Sec-Fetch-Site": "cross-site"})
    assert code == 403


def test_the_dashboards_exact_command_shape(cli, fake_switcher, ws):
    """The dashboard sends `act <verb> --by <person> --json -- <target>` (addon-manifest.md, Act)."""
    _seed(cli)
    acc = _ids(ws)["second"]
    code, out, _ = cli("act", "limit", "--by", "human:owner", "--json", "--", f"{acc}:week:88%")
    assert code == 0 and json.loads(out)["account"]["rule"]["limits"] == [
        {"value": 88, "unit": "%", "period": "week"}
    ]


def test_a_full_five_hour_window_is_full_not_ready(cli, fake_switcher, ws):
    _seed(cli)
    m = page.build(usage_cli.gather(ws), ws)
    row = {"on": True, "active": False, "use": {"5h": {"pct": 100.0, "resets_at": "2026-11-18T20:00:00Z"}}}
    assert page._state(row) == "full" and page._full_until(row) == "2026-11-18T20:00:00Z"
    assert page._state({**row, "use": {"5h": {"pct": 99.0}}}) == "ready"
    assert page._state({**row, "active": True}) == "in-use"
    assert all("full_until" in a for a in m["accounts"])


def test_many_switches_in_a_short_while_give_one_warning(ws):
    now = datetime(2026, 11, 18, 18, 0, tzinfo=UTC)
    assert page.switch_flapping(ws, now) is None
    rows = [
        {
            "at": (now - timedelta(minutes=10 * i)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "who": store.USAGE,
            "what": "switched to x",
            "label": "x",
            "account": None,
        }
        for i in range(8)
    ]
    store.usage_dir(ws).mkdir(parents=True, exist_ok=True)
    store._append_history(ws, rows)
    w = page.switch_flapping(ws, now)
    assert w and w["count"] == 8


def test_until_on_a_week_limit_is_refused_with_a_hint_to_use_end(cli, fake_switcher, ws):
    _seed(cli)
    f = store.usage_dir(ws) / "accounts.json"
    before = f.read_text()
    for argv in (
        ("limit", "first", "90%", "--period", "week", "--until", "2099-02-01"),
        ("limit", "first", "90%", "--period", "5h", "--until", "2099-02-01"),
        ("period", "first", "5h", "--of", "week", "--until", "2099-02-01"),
    ):
        code, out, err = cli(*argv)
        assert code == 2 and "--end" in (out + err), argv
    assert f.read_text() == before


def test_a_5_hour_window_without_its_own_limit_shows_the_default_early_switch(cli, fake_switcher, ws):
    """ORCH-643: an account with only a weekly limit still switches early at 90 % of its 5 hours (ORCH-642); the
    page says so on that bar. A window with its own limit shows that limit, never the default."""
    assert jrun(cli, "list")[0] == 0
    assert jrun(cli, "limit", "first", "98%", "--period", "week", "--by", "human:owner")[0] == 0
    m = page.build(usage_cli.gather(ws), ws)
    bars = {b["period"]: b for b in m["accounts"][0]["bars"]}
    assert bars["5h"].get("early") == switching.DEFAULT_EARLY["5h"] == 90.0 and "limit" not in bars["5h"]
    assert bars["week"]["limit"] == 98 and "early" not in bars["week"]
    _seed(cli)  # first now has its own 5-hour limit (95 %)
    bars = {b["period"]: b for b in page.build(usage_cli.gather(ws), ws)["accounts"][0]["bars"]}
    assert bars["5h"]["limit"] == 95 and "early" not in bars["5h"] and "early" not in bars["week"]


def test_the_page_draws_the_daily_prepare_limit_under_today(cli, fake_switcher, ws):
    """ORCH-811 (owner picked draft C): the page model carries the Prepare use, and the page draws it as one line
    under Today with a way to Settings; a full limit says until when."""
    import time

    run = ws / ".orch" / "run"
    run.mkdir(parents=True, exist_ok=True)
    now = time.time()
    (ws / ".orch" / "config.toml").write_text("[workflow]\nprepare_daily_limit = 2\n")
    (run / "prepare-starts.json").write_text(json.dumps({"starts": [now - 7200, now - 60]}))
    m = page.build(usage_cli.gather(ws), ws)
    assert m["prepare"]["used"] == 2 and m["prepare"]["limit"] == 2 and m["prepare"]["on"] is True
    assert "free_at" in m["prepare"]
    js = (Path(page.__file__).parent / "web" / "usage.js").read_text(encoding="utf-8")
    assert "if (m.prepare) parts.push(prepareLine(m.prepare));" in js
    assert js.index("parts.push(startedToday(m.spread))") < js.index("parts.push(prepareLine(m.prepare))")
    for words in (
        "Preparing new tickets: ",
        "Change in Settings",
        "/#settings/limits",
        " in the last 24 hours",
        "full until ",
    ):
        assert words in js


def test_an_older_lease_line_never_says_switching_while_it_is_off(ws):
    """ORCH-3740: lines written before the fix still read 'X switches the accounts now'; with switching off the page
    says the workspace watches the accounts."""
    _hist(
        ws,
        [
            {
                "at": _at(9),
                "who": "usage",
                "what": "Old switches the accounts now",
                "label": "Usage",
                "switching": True,
            },
            {"at": _at(5), "who": "usage", "what": "Pilatus switches the accounts now", "label": "Usage"},
            {
                "at": _at(1),
                "who": "usage",
                "what": "ws switches the accounts now (Pilatus stopped)",
                "label": "Usage",
            },
        ],
    )
    texts = [r["text"] for r in page.history_rows(ws)]
    assert texts[-1] == "Old switches the accounts now"  # written while switching was on: kept as it was
    texts = texts[:-1]
    assert texts == ["Ws watches the accounts now (Pilatus stopped)", "Pilatus watches the accounts now"]
    switching.set_switching(ws, "human:owner", True)
    assert [r["text"] for r in page.history_rows(ws)][-2] == "Pilatus switches the accounts now"


# ORCH-3732: the helper tool is not signed in: Usage says the dashboard's one sentence (helpers.js) and offers its
# Sign in, instead of "Nothing to do for you"; a tool not used here, or one that works, says nothing.
def test_signed_out_helper_tool_is_one_sentence(monkeypatch, tmp_path):
    from orch import health

    row = {
        "name": "codex",
        "label": "Codex",
        "kind": "login",
        "state": "renew",
        "worked": False,
        "helper": "codex",
        "chosen": True,
    }
    monkeypatch.setattr(health, "last", lambda root: {"schema": "orch.health/1", "items": [row]})
    out = page._signed_out(tmp_path)
    assert out == {
        "label": "Codex",
        "never": True,
        "text": "Your helper is not signed in yet. Helpers start no new work until you sign in.",
    }
    js = (Path(page.__file__).parents[3] / "dashboard/src/orch_dashboard/web/helpers.js").read_text()
    assert f"const SIGN_IN_WHY = '{page.SIGN_IN_WHY}';" in js, "the same sentence as the dashboard"
    monkeypatch.setattr(
        health, "last", lambda root: {"schema": "orch.health/1", "items": [{**row, "worked": True}]}
    )
    assert page._signed_out(tmp_path)["text"] == "Your helper's sign-in stopped working."
    for other in ({**row, "chosen": False}, {**row, "state": "works"}):
        monkeypatch.setattr(health, "last", lambda root, o=other: {"schema": "orch.health/1", "items": [o]})
        assert page._signed_out(tmp_path) is None
    monkeypatch.setattr(health, "last", lambda root: None)
    assert page._signed_out(tmp_path) is None


def test_a_message_never_covers_save_and_a_form_opens_whole(tmp_path):
    """ORCH-6527: a message from a form before stayed on screen and lay over the Save bar (1280x800), and Add a helper
    tool opened with its lower half and its Add button under the window's edge. Runs the page's own functions."""
    import shutil
    import subprocess

    js = (Path(page.__file__).parent / "web" / "usage.js").read_text(encoding="utf-8")
    assert (
        "'data-toast-clear': ''" in js[js.index("bar.node = h(") : js.index("$('content').append(bar.node)")]
    )
    node = shutil.which("node")
    if not node:
        pytest.skip("no node here")
    funcs = [
        re.search(rf"  function {n}\(.*?\n  }}\n", js, re.DOTALL).group(0) for n in ("updateBar", "openForm")
    ]
    run = tmp_path / "run.js"
    run.write_text(
        "const said = []; const window = {UI: {toastPlace: () => said.push('message moved')}};"
        "const drawBar = () => said.push('bar drawn');"
        "const host = {replaceChildren() {}, querySelector: () => ({focus: () => said.push('focus')}),"
        " scrollIntoView: () => said.push('form in view')};\n"
        + "\n".join(funcs)
        + "\nupdateBar(); openForm(host, []); console.log(said.join(', '));"
    )
    out = subprocess.run([node, str(run)], check=False, capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == "bar drawn, message moved, focus, form in view", out.stderr


def test_a_whole_page_of_requests_may_wait_for_the_server(tmp_path):
    """The page opens about a dozen connections at once. While the switching loop keeps the process busy nobody takes
    them, and with Python's own limit (5 before 3.15) macOS reset the rest: a page without its script (ORCH-6540)."""
    srv = server.make_server(tmp_path, 0, gather=dict, read=lambda root, argv: {})
    waiting = []  # the server listens and takes nothing yet
    try:
        for _ in range(40):
            waiting.append(socket.create_connection(("127.0.0.1", srv.server_port), timeout=5))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        for s in waiting:
            s.sendall(b"GET /kit/frame.js HTTP/1.0\r\nHost: 127.0.0.1:%d\r\n\r\n" % srv.server_port)
        assert [s.recv(12) for s in waiting] == [b"HTTP/1.0 200"] * 40
        srv.shutdown()
    finally:
        for s in waiting:
            s.close()
        srv.server_close()
