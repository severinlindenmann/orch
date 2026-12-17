"""ORCH-4315: a key the relay admin gives a workspace arrives as an admin key (orch.keystore.set_admin, the relay
refresh) and becomes an API credit of that workspace, first in the order, so helpers start on it with nothing
typed. Only names that follow the rule (`anthropic-api-key`, `anthropic-api-key-<x>`, OpenAI likewise) and only
token values; never a name with "admin" in it; never shadowed by a workspace key; the person cannot overwrite it."""

import json

from test_apikey import add_keyed, labels, model, req, two  # noqa: F401 - `two` is the fixture

from orch_usage import apikey, routing, store

ADMIN_KEY = "sk-ant-api03-" + "Adm1nCanary" * 6  # made up; must never show up outside the key store


def give(root, items):
    from orch import keystore

    assert keystore.set_admin(root, items) == []


def test_an_admin_key_becomes_the_first_credit_and_helpers_start_on_it_untyped(two):  # noqa: F811
    from orch import keystore

    add_keyed(two["run_a"], "Own credit")
    give(two["a"], {"anthropic-api-key-kunde-a": ADMIN_KEY, "orch-transcription": {"url": "x", "token": "y"}})
    ans = routing.decide(two["a"], req())
    assert ans["go"] is True and ans["keyname"] == "anthropic-api-key-kunde-a"
    assert ans["account"] == "Anthropic API key from your admin (kunde-a)"
    acc = store.load(two["a"])["accounts"][0]
    assert acc["admin"] is True and acc["tool"] == "claude" and acc["order"] == 1
    assert keystore.get_value(two["a"], acc["keyname"]) == ADMIN_KEY  # what the helper start reads
    assert labels(two["b"]) == []  # kunde-b got nothing
    _, out, _ = two["run_a"]("list")
    assert "API key from your admin; helpers here start on it." in out
    page_acc = next(a for a in model(two["a"])["accounts"] if a["label"] == acc["label"])
    assert page_acc["key"]["admin"] is True and page_acc["key"]["can"] is False
    hist = (store.usage_dir(two["a"]) / "history.jsonl").read_text()
    assert "API key from your admin (anthropic-api-key-kunde-a)" in hist
    for f in ("accounts.json", "history.jsonl"):
        assert ADMIN_KEY not in (store.usage_dir(two["a"]) / f).read_text()
    assert ADMIN_KEY not in out and ADMIN_KEY not in json.dumps(model(two["a"]))


def test_it_is_added_once_and_a_removed_one_stays_removed(two):  # noqa: F811
    give(two["a"], {"anthropic-api-key": ADMIN_KEY})
    assert apikey.from_admin(two["a"]) == ["Anthropic API key from your admin"]
    assert apikey.from_admin(two["a"]) == []
    routing.decide(two["a"], req())
    assert labels(two["a"]) == ["Anthropic API key from your admin"]
    assert two["run_a"]("remove", "Anthropic API key from your admin")[0] == 0
    assert apikey.from_admin(two["a"]) == []
    assert "keyname" not in routing.decide(two["a"], req())


def test_names_off_the_rule_admin_named_and_json_values_give_no_credit(two):  # noqa: F811
    give(
        two["a"],
        {
            "anthropic-admin-api-key": ADMIN_KEY,
            "anthropic-api-key-admin": ADMIN_KEY,
            "my-anthropic-api-key": ADMIN_KEY,
            "antrhopic-api-key": ADMIN_KEY,
            "anthropic-api-key-json": {"key": ADMIN_KEY},
        },
    )
    assert apikey.from_admin(two["a"]) == []
    assert labels(two["a"]) == []


def test_a_workspace_key_of_the_same_name_shadows_it(two):  # noqa: F811
    from orch import keystore

    keystore.add(two["a"], "anthropic-api-key", "token", "sk-ant-api03-" + "own" * 12)
    give(two["a"], {"anthropic-api-key": ADMIN_KEY})
    assert apikey.from_admin(two["a"]) == []


def test_a_workspace_key_added_later_is_never_started_as_the_admin_s(two):  # noqa: F811
    from orch import keystore

    give(two["a"], {"anthropic-api-key": ADMIN_KEY})
    assert routing.decide(two["a"], req())["keyname"] == "anthropic-api-key"
    keystore.add(two["a"], "anthropic-api-key", "token", "sk-ant-api03-" + "own" * 12)
    assert "keyname" not in routing.decide(two["a"], req())


def test_a_key_of_another_provider_is_never_started_by_hand_edit(two):  # noqa: F811
    give(two["a"], {"anthropic-api-key": ADMIN_KEY, "openai-api-key": "sk-proj-" + "o" * 40})
    apikey.from_admin(two["a"])  # no OpenAI helper tool here: only the Claude credit
    assert labels(two["a"]) == ["Anthropic API key from your admin"]
    with store.change(two["a"]) as (accounts, _):
        accounts[0]["keyname"] = "openai-api-key"
    assert apikey.has_key(two["a"], store.load(two["a"])["accounts"][0]) is False


def test_removing_the_credit_leaves_the_admin_key_alone(two):  # noqa: F811
    from orch import keystore

    give(two["a"], {"anthropic-api-key": ADMIN_KEY})
    apikey.from_admin(two["a"])
    assert two["run_a"]("remove", "Anthropic API key from your admin")[0] == 0
    assert keystore.get_value(two["a"], "anthropic-api-key") == ADMIN_KEY


def test_admin_takes_it_back_then_gives_it_again(two):  # noqa: F811
    give(two["a"], {"anthropic-api-key": ADMIN_KEY})
    assert routing.decide(two["a"], req())["keyname"] == "anthropic-api-key"
    give(two["a"], {})
    assert "keyname" not in routing.decide(two["a"], req())
    _, out, _ = two["run_a"]("list")
    assert "Your admin took this API key back" in out
    give(two["a"], {"anthropic-api-key": ADMIN_KEY})
    assert routing.decide(two["a"], req())["keyname"] == "anthropic-api-key"
    assert labels(two["a"]) == ["Anthropic API key from your admin"]


def test_the_person_cannot_overwrite_it_and_a_hand_edited_name_does_not_start(two):  # noqa: F811
    from orch import keystore

    give(two["a"], {"anthropic-api-key": ADMIN_KEY, "orch-other": "sk-ant-api03-" + "q" * 40})
    apikey.from_admin(two["a"])
    code, out, err = two["run_a"](
        "key", "Anthropic API key from your admin", "--key", "-", stdin="sk-ant-api03-" + "n" * 40
    )
    assert code == 2 and "managed by your admin" in out + err
    assert keystore.get_value(two["a"], "anthropic-api-key") == ADMIN_KEY
    with store.change(two["a"]) as (accounts, _):
        accounts[0]["keyname"] = "orch-other"  # pointed by hand at another admin key
    edited = store.load(two["a"])["accounts"][0]
    assert apikey.has_key(two["a"], edited) is False
    assert routing.decide(two["a"], req()).get("keyname") != "orch-other"


def test_at_most_three_per_provider_and_a_broken_key_store_never_stops_a_start(two, monkeypatch):  # noqa: F811
    give(two["a"], {f"anthropic-api-key-k{i}": ADMIN_KEY for i in range(5)})
    assert len(apikey.from_admin(two["a"])) == 3
    give(two["a"], {f"anthropic-api-key-k{i}": ADMIN_KEY for i in range(3, 5)})  # the first three taken back
    assert len(apikey.from_admin(two["a"])) == 2  # those that are gone no longer count

    def broken(root):
        raise OSError("damaged")

    monkeypatch.setattr("orch.keystore.list_keys", broken)
    assert apikey.from_admin(two["a"]) == []
