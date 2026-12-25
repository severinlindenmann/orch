"""Usage bugs found by reading the add-on, second round (ORCH-5008 was the first). Each test fails on develop."""

import json
import time
from datetime import UTC, datetime

import pytest

from orch_usage import computer, evenpace, gateway, store
from orch_usage.readers import SubscriptionUse, Window
from orch_usage.store import Refused

WHO = "human:owner"


def _credit(i, label, order, **more):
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
        **more,
    }


def _sub(i, label, order):
    return {
        "id": f"a_sub00{i}",
        "label": label,
        "type": "subscription",
        "provider": "anthropic",
        "source": {"reader": "cswap", "key": f"c_{i}"},
        "on": True,
        "order": order,
        "rule": {"limits": [], "for": [], "ends": None},
        "prev": None,
    }


def _write(ws, accounts, **more):
    d = store.usage_dir(ws)
    d.mkdir(parents=True, exist_ok=True)
    doc = {"schema": store.SCHEMA, "accounts": accounts, **more}
    (d / "accounts.json").write_text(json.dumps(doc), encoding="utf-8")


def _shown(ws):
    return [a["label"] for a in store.load(ws)["accounts"] if not a.get("removed")]


# ---------------------------------------------------------------- 1. a gateway added again under a removed name


def test_a_gateway_added_under_the_name_of_a_removed_one_is_refused_not_saved_unseen(ws, monkeypatch):
    """gateway.setup found the removed account by its label and "set it again": the key was saved, the answer
    said so, and the gateway stayed removed, on no list. A plain credit of that name is refused with the way
    to bring it back (store.add_account); a gateway now too."""
    gone = _credit(1, "Databricks EU", 1, removed=True, tool="main-tool")
    gone["gateway"] = {"keyname": "usage-gateway-key001", "kind": "anthropic"}
    _write(ws, [gone])
    saved = []
    monkeypatch.setattr(
        "orch.gateway.list_models", lambda *a, **k: ["gw-opus-4", "gw-sonnet-4", "gw-haiku-4"]
    )
    monkeypatch.setattr(gateway, "bearer", lambda url, cred, kind="databricks": "t")
    monkeypatch.setattr(gateway, "save_key", lambda *a, **k: saved.append(a))
    monkeypatch.setattr(gateway, "remember_models", lambda *a, **k: None)
    with pytest.raises(Refused, match="was removed. Bring it back: orch usage restore"):
        gateway.setup(ws, WHO, "databricks eu", "https://gateway.example.com", "tok", kind="anthropic")
    assert saved == []  # no key is written for an account nobody sees


# ---------------------------------------------------------------- 2. a workspace's old files: the limit together


def test_a_limit_over_all_accounts_of_a_provider_comes_along_from_the_workspaces_old_files(ws):
    """computer.import_local took the accounts of the workspace's old accounts.json and dropped its `together`:
    the one money limit over every credit of a provider was gone, without a word, and spending went on."""
    old = computer.local_dir(ws)
    old.mkdir(parents=True)
    limit = {"provider": "openai", "limit": {"value": 100, "unit": "$", "period": "month"}}
    doc = {"schema": store.SCHEMA, "accounts": [_credit(1, "Key main", 1)], "together": [limit]}
    (old / "accounts.json").write_text(json.dumps(doc), encoding="utf-8")
    got = store.load(ws)
    assert (
        store.usage_dir(ws) != old and (old / computer.MOVED).exists()
    )  # taken over into the computer's folder
    assert [a["label"] for a in got["accounts"]] == ["Key main"]
    assert got["together"] == [limit]


def test_the_computers_own_limit_together_wins_and_the_old_one_of_another_provider_is_added(ws):
    old = computer.local_dir(ws)
    old.mkdir(parents=True)
    theirs = [
        {"provider": "openai", "limit": {"value": 5, "unit": "$", "period": "week"}},
        {"provider": "anthropic", "limit": {"value": 70, "unit": "$", "period": "month"}},
    ]
    doc = {"schema": store.SCHEMA, "accounts": [_credit(1, "Key main", 1)], "together": theirs}
    (old / "accounts.json").write_text(json.dumps(doc), encoding="utf-8")
    mine = {"provider": "openai", "limit": {"value": 100, "unit": "$", "period": "month"}}
    shared = computer.shared_dir(ws)
    shared.mkdir(parents=True, exist_ok=True)
    (shared / "accounts.json").write_text(
        json.dumps({"schema": store.SCHEMA, "accounts": [], "together": [mine]}), encoding="utf-8"
    )
    assert store.load(ws)["together"] == [mine, theirs[1]]


# ---------------------------------------------------------------- 3. a place until a date, then kept


def _kept_place(accounts):
    """C is moved first until a date, then the person keeps the rule (no end), then moves C to place 2."""
    c = accounts[2]
    store.set_order(accounts, c, [], WHO, 1, end="2030-01-01T00:00:00Z")
    store.set_end(c, [], WHO, None)  # "rule kept, no end": the place is C's own now
    store.set_order(accounts, c, [], WHO, 2)
    return c


def test_a_place_kept_for_good_is_not_taken_back_by_a_later_temporary_rule():
    """set_end(None) left the temporary place (`order`) inside the rule that was now for good. The next rule
    with an end carried it along, and when that ended the account jumped to the old place."""
    accounts = [_sub(1, "A", 1), _sub(2, "B", 2), _sub(3, "C", 3)]
    c = _kept_place(accounts)
    assert [a["label"] for a in sorted(accounts, key=lambda a: a["order"])] == ["A", "C", "B"]
    store.set_limit(c, [], WHO, 90, "%", "week", None, "2030-02-01T00:00:00Z")
    rows: list = []
    store.expire(accounts, rows, datetime(2030, 2, 2, tzinfo=UTC))
    assert [a["label"] for a in sorted(accounts, key=lambda a: a["order"])] == ["A", "C", "B"]
    assert "back to place" not in rows[-1]["what"]


def test_order_by_pace_works_again_after_a_place_until_a_date_was_kept():
    """Order by pace leaves the order alone while a place holds until a date (`order` in a rule). The stale
    `order` of a rule kept for good switched it off for every subscription, for ever."""
    accounts = [_sub(1, "A", 1), _sub(2, "B", 2), _sub(3, "C", 3)]
    _kept_place(accounts)
    at = datetime(2030, 3, 4, 12, tzinfo=UTC)
    fetched = at.strftime("%Y-%m-%dT%H:%M:%SZ")

    def use(i, week, resets):
        w = {"5h": Window(pct=5.0, resets_at="2030-03-04T15:00:00+00:00"), "week": Window(week, resets)}
        return SubscriptionUse(key=f"c_{i}", label="x", slot=i, windows=w, fetched_at=fetched)

    found = [
        use(1, 90.0, "2030-03-10T12:00:00+00:00"),  # A, first: nearly used, days left: loses little
        use(3, 50.0, "2030-03-10T12:00:00+00:00"),
        use(2, 10.0, "2030-03-04T22:00:00+00:00"),  # B: 90 % unused and 10 hours left: loses most
    ]
    rows: list = []
    assert evenpace.reorder(accounts, found, rows, at) is True
    assert min(accounts, key=lambda a: a["order"])["label"] == "B"


# ---------------------------------------------------------------- 4. the name of a removed credit


def test_adding_a_credit_with_the_skill_name_of_a_removed_one_says_it_was_removed():
    """The refusal said "An account of openai with the name name1 is already listed", but it is on no list: the
    credit was removed, and only `orch usage restore` gets the person on."""
    accounts = [_credit(1, "Old credit", 1, removed=True)]
    with pytest.raises(Refused) as e:
        store.add_account(
            accounts, [], WHO, label="New credit", provider="openai", type_="api-key", name="name1",
            kinds=[], limit=None,
        )  # fmt: skip
    assert "already listed" not in str(e.value)
    assert 'was removed. Bring it back: orch usage restore "Old credit"' in str(e.value)


# ---------------------------------------------------------------- 5. a removed account holds no place


def test_up_on_the_page_moves_an_account_past_the_one_shown_above_it(ws, cli, no_switcher):
    """A removed credit kept its place in the order. Up on the account below it traded places with the removed
    one: the click was saved and the list looked the same."""
    _write(ws, [_credit(1, "First", 1), _credit(2, "Gone", 2, removed=True), _credit(3, "Third", 3)])
    assert _shown(ws) == ["First", "Third"]
    code, out, err = cli("act", "order", "a_key003:up", "--json")
    assert code == 0, out + err
    assert _shown(ws) == ["Third", "First"]


def test_the_list_numbers_the_accounts_it_shows_without_a_gap(ws, cli, no_switcher):
    _write(ws, [_credit(1, "First", 1), _credit(2, "Gone", 2, removed=True), _credit(3, "Third", 3)])
    code, out, err = cli("list")
    assert code == 0, out + err
    assert "1. First" in out and "2. Third" in out and "3. Third" not in out
    # the number the list shows is the account, and a place past the list is refused with the right count
    code, out, err = cli("order", "2", "1", "--json")
    assert code == 0 and _shown(ws) == ["Third", "First"], out + err
    code, out, err = cli("order", "Third", "3", "--json")
    assert code == 2 and "There are 2 accounts. Pick a place from 1 to 2." in out + err


def test_a_removed_account_comes_back_at_the_end_and_keeps_its_rule(ws, cli, no_switcher):
    gone = _credit(2, "Gone", 2, removed=True)
    gone["rule"]["limits"] = [{"value": 30, "unit": "$", "period": "month"}]
    _write(ws, [_credit(1, "First", 1), gone, _credit(3, "Third", 3)])
    code, out, err = cli("restore", "Gone", "--json")
    assert code == 0, out + err
    assert _shown(ws) == ["First", "Third", "Gone"]
    assert store.find(store.load(ws)["accounts"], "Gone")["rule"]["limits"][0]["value"] == 30


# ---------------------------------------------------------------- 6. the last day of a limit until a date


@pytest.fixture
def zone(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("this computer's zone cannot be set in a test here")

    def go(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield go
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("tz", ["UTC", "America/New_York"])
def test_a_limit_until_a_date_names_the_day_the_person_typed(ws, cli, no_switcher, zone, tz):
    """The day was cut from the stored UTC time: the end of 10 March is 11 March 00:00 UTC (or 04:00 UTC in New
    York), so everywhere at or west of UTC the answer, the list and the history named the day after."""
    zone(tz)
    _write(ws, [_credit(1, "Key main", 1)])
    code, out, err = cli("limit", "Key main", "$50", "--period", "until", "--until", "2031-03-10")
    assert code == 0, out + err
    assert "$50 until 2031-03-10" in out
    code, out, _ = cli("list")
    assert "$50 until 2031-03-10" in out
    rule = store.load(ws)["accounts"][0]["rule"]
    assert store.limits_words(rule) == "$50 until 2031-03-10"


def test_the_last_day_of_a_limit_ends_in_the_workspaces_zone(ws, cli, no_switcher, zone):
    """`--until` was read on this computer's clock, every other time of a rule on the workspace's
    (`[workspace] tz`): on a server in UTC the limit of a workspace in Auckland ended 13 hours late."""
    zone("UTC")
    (ws / ".orch" / "config.toml").write_text('[workspace]\ntz = "Pacific/Auckland"\n', encoding="utf-8")
    _write(ws, [_credit(1, "Key main", 1)])
    code, out, err = cli("limit", "Key main", "$50", "--period", "until", "--until", "2031-03-10")
    assert code == 0, out + err
    lim = store.load(ws)["accounts"][0]["rule"]["limits"][0]
    assert lim["until"] == "2031-03-10T11:00:00Z"  # midnight after 10 March in Auckland (UTC+13)
    assert "$50 until 2031-03-10" in out


def test_a_place_until_a_date_names_the_day_in_the_history(zone):
    zone("America/New_York")
    accounts = [_sub(1, "A", 1), _sub(2, "B", 2)]
    rows: list = []
    store.set_order(
        accounts, accounts[1], rows, WHO, 1, end="2031-03-11T04:00:00Z"
    )  # the end of 10 March there
    assert rows[-1]["what"] == "order 2 to 1 until 2031-03-10"


# ---------------------------------------------------------------- 7. a number that is no number


@pytest.mark.parametrize("ref", ["²", "①", "٣"])
def test_an_account_asked_for_by_an_odd_digit_is_refused_in_plain_words(ref):
    """'²'.isdigit() is true and int('²') raises: `orch usage on ²` ended in a traceback."""
    accounts = [_credit(1, "First", 1), _credit(2, "Second", 2), _credit(3, "Third", 3)]
    if ref == "٣":  # a real decimal digit of another script is the number it is
        assert store.find(accounts, ref)["label"] == "Third"
        return
    with pytest.raises(Refused, match="No account called"):
        store.find(accounts, ref)
