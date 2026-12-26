"""ORCH-4313: an API credit stays with its workspace when the folder is moved (it holds the workspace's own id, not
only its folder). ORCH-4314: a workspace can say its helpers never start on a subscription (`orch usage only-keys`).

Uses the two-workspace setup of test_apikey.py (one temp tool home, two test workspaces)."""

import json

import test_apikey
from test_apikey import KEY, add_keyed, labels, req

from orch_usage import routing, store

two = test_apikey.two  # the fixture: two workspaces on one computer


def _move(two, monkeypatch, new_name="kunde-a-moved"):
    """Move workspace a to a new folder, as a person does in Finder; the runner follows it."""
    old = two["a"]
    new = old.parent / new_name
    old.rename(new)
    monkeypatch.setenv("ORCH_ROOT", str(new))
    return new


# ---------------------------------------------------------------- ORCH-4313: a moved folder keeps its credits


def test_a_new_credit_holds_the_workspace_s_own_id(two):
    from orch import addons

    assert add_keyed(two["run_a"])[0] == 0
    a = store.load(two["a"])["accounts"][0]
    assert a["workspace_key"] == addons.workspace_id(two["a"]) and a["workspace"] == store.workspace_id(
        two["a"]
    )


def test_a_moved_workspace_still_sees_its_credit_and_names_its_new_folder(two, monkeypatch):
    assert (
        two["run_a"](
            "add", "Claude API kunde-a", "--provider", "anthropic", "--name", "main", "--limit", "$150"
        )[0]
        == 0
    )
    new = _move(two, monkeypatch)
    assert labels(new) == ["Claude API kunde-a"]
    assert labels(two["b"]) == []  # still not the other workspace's
    # the next change writes the new folder down
    from orch_usage.cli import main

    assert main(["--dir", str(new), "limit", "Claude API kunde-a", "$90", "--by", "human:owner"]) == 0
    raw = json.loads((store.usage_dir(new) / "accounts.json").read_text())["accounts"][0]
    assert raw["workspace"] == store.workspace_id(new)


def test_a_new_workspace_in_the_old_folder_does_not_get_the_credit(two, monkeypatch):
    assert add_keyed(two["run_a"])[0] == 0
    old = two["a"]
    new = _move(two, monkeypatch)
    (old / ".orch" / "tickets").mkdir(parents=True)  # someone starts a fresh workspace where it was
    assert labels(old) == []
    assert labels(new) == ["Claude API kunde-a"]


def test_an_older_credit_with_only_the_folder_gets_the_id_and_then_moves_too(two, monkeypatch):
    from orch import addons

    assert (
        two["run_a"](
            "add", "Claude API kunde-a", "--provider", "anthropic", "--name", "main", "--limit", "$150"
        )[0]
        == 0
    )
    p = store.usage_dir(two["a"]) / "accounts.json"
    doc = json.loads(p.read_text())
    doc["accounts"][0].pop("workspace_key")  # a credit from before ORCH-4313: only the folder
    p.write_text(json.dumps(doc))
    assert labels(two["a"]) == ["Claude API kunde-a"]  # still found by its folder
    assert two["run_a"]("limit", "Claude API kunde-a", "$90", "--by", "human:owner")[0] == 0  # any change
    raw = json.loads(p.read_text())["accounts"][0]
    assert raw["workspace_key"] == addons.workspace_id(two["a"])
    new = _move(two, monkeypatch)
    assert labels(new) == ["Claude API kunde-a"]


def test_a_shared_credit_gets_no_workspace_id(two):
    assert two["run_a"]("add", "Team OpenAI", "--provider", "openai", "--name", "team", "--shared")[0] == 0
    a = store.load(two["a"])["accounts"][0]
    assert "workspace" not in a and "workspace_key" not in a
    assert labels(two["b"]) == ["Team OpenAI"]


def test_a_bad_workspace_id_makes_the_row_unreadable_and_it_is_kept(two):
    add_keyed(two["run_a"])
    p = store.usage_dir(two["a"]) / "accounts.json"
    doc = json.loads(p.read_text())
    doc["accounts"][0]["workspace_key"] = "../not-an-id"
    p.write_text(json.dumps(doc))
    got = store.load(two["a"])
    assert got["unreadable"] == 1 and got["kept"][0]["workspace_key"] == "../not-an-id"


# ---------------------------------------------------------------- ORCH-4314: never fall back to a subscription


def _sub(root):
    """A Claude subscription that is on and has room (no numbers read: it never holds a start back)."""
    p = store.usage_dir(root) / "accounts.json"
    doc = json.loads(p.read_text()) if p.exists() else {"schema": store.SCHEMA, "accounts": []}
    doc["accounts"].append(
        {
            "id": "a_sub001",
            "label": "Claude Max",
            "type": "subscription",
            "provider": "anthropic",
            "source": {"reader": "none"},
            "on": True,
            "order": 9,
            "rule": {"limits": [], "for": [], "ends": None},
            "prev": None,
        }
    )
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc))


def _spend(root, usd):
    log = root / ".orch" / "run" / "helper-spend.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    row = {"t": store.now(), "id": "r:1", "account": "Claude API kunde-a", "ticket": "t_aaaaaa", "usd": usd}
    log.write_text(json.dumps(row) + "\n")


def test_off_by_default_and_a_used_up_key_falls_back_as_before(two):
    assert routing.only_keys(two["a"]) is False
    add_keyed(two["run_a"], "Claude API kunde-a", "--limit", "$5")
    _sub(two["a"])
    _spend(two["a"], 5.2)
    ans = routing.decide(two["a"], req())
    assert ans["go"] is True and "keyname" not in ans  # on the subscription, as before


def test_on_a_used_up_key_makes_starts_wait_instead_of_using_a_subscription(two):
    add_keyed(two["run_a"], "Claude API kunde-a", "--limit", "$5")
    _sub(two["a"])
    assert two["run_a"]("only-keys", "on", "--by", "human:owner")[0] == 0
    assert routing.only_keys(two["a"]) is True
    assert "keyname" in routing.decide(two["a"], req())  # room on the key: runs on it
    _spend(two["a"], 5.2)
    ans = routing.decide(two["a"], req())
    assert ans["go"] is False and "Claude API kunde-a reached $5 (month)" in ans["why"]


def test_on_without_any_key_waits_and_says_why(two):
    assert two["run_a"]("only-keys", "on")[0] == 0
    ans = routing.decide(two["a"], req())
    assert ans["go"] is False and routing.ONLY_KEYS_WHY in ans["why"]
    code, out, _ = two["run_a"]("only-keys")
    assert code == 0 and "No API key is set up here yet" in out
    assert routing.decide(two["b"], req()) == {"go": True}  # the other workspace is not touched


def test_on_a_subagent_that_asks_is_never_sent_to_a_subscription(two):
    """`orch usage ask <kind>`: the same setting as a helper start. A helper on the key asks before its own subagent
    spends; "Use Claude Max" would let it go on past the key's limit."""
    run = two["run_a"]
    add_keyed(run, "Claude API kunde-a", "--limit", "$5")
    _sub(two["a"])
    assert run("only-keys", "on")[0] == 0
    code, out, _ = run("ask", "code", "--json")
    assert code == 0 and json.loads(out)["account"] == "Claude API kunde-a"  # room on the key
    _spend(two["a"], 5.2)
    code, out, _ = run("ask", "code", "--json")
    ans = json.loads(out)
    assert code == 3 and "Claude API kunde-a reached $5 (month)" in ans["why"]
    assert run("only-keys", "off")[0] == 0
    code, out, _ = run("ask", "code", "--json")
    assert code == 0 and json.loads(out)["account"] == "Claude Max"  # off: as before


def test_on_without_any_key_a_subagent_waits_and_says_why(two):
    _sub(two["a"])
    assert two["run_a"]("only-keys", "on")[0] == 0
    code, out, _ = two["run_a"]("ask", "code", "--json")
    assert code == 3 and routing.ONLY_KEYS_WHY in json.loads(out)["why"]
    assert (
        two["run_a"]("ask", "code", "--provider", "openai")[0] == 0
    )  # a credit skill: not a helper's own work


def test_on_a_subagent_is_not_sent_to_a_key_this_workspace_no_longer_has(two):
    """Room by its limit, but the key was removed from the key store: a helper start waits, so `ask` waits too."""
    from orch import keystore

    run = two["run_a"]
    add_keyed(run, "Claude API kunde-a", "--limit", "$5")
    assert run("only-keys", "on")[0] == 0
    keystore.remove(two["a"], store.load(two["a"])["accounts"][0]["keyname"])
    assert routing.decide(two["a"], req())["go"] is False
    code, out, _ = run("ask", "code", "--json")
    assert code == 3 and routing.ONLY_KEYS_WHY in json.loads(out)["why"]


def test_off_again_and_only_a_person_turns_it(two, monkeypatch):
    run = two["run_a"]
    assert run("only-keys", "on")[0] == 0
    assert run("only-keys", "off", "--by", "agent:claude")[0] == 2  # a helper cannot turn it off
    assert routing.only_keys(two["a"]) is True
    monkeypatch.setenv("ORCH_RUN", "r_x")  # a helper run
    assert run("only-keys", "off")[0] == 2
    monkeypatch.delenv("ORCH_RUN")
    assert run("only-keys", "off")[0] == 0
    assert routing.only_keys(two["a"]) is False
    assert "only_keys" not in (two["a"] / ".orch" / "config.toml").read_text()
    code, out, _ = run("only-keys", "--json")
    assert code == 0 and json.loads(out)["only_keys"] is False
    assert KEY not in out


def test_on_a_helper_tool_on_its_own_sign_in_is_not_used(two):
    """A helper-tool account (no key of its own: it runs on the tool's sign-in) is left out too."""
    assert (
        two["run_a"](
            "add",
            "Claude tool",
            "--type",
            "helper-tool",
            "--provider",
            "anthropic",
            "--name",
            "main",
            "--tool",
            "claude",
        )[0]
        == 0
    )
    assert routing.decide(two["a"], req())["go"] is True  # off: it may run on it
    assert two["run_a"]("only-keys", "on")[0] == 0
    ans = routing.decide(two["a"], req())
    assert ans["go"] is False and routing.ONLY_KEYS_WHY in ans["why"]


def test_a_copy_of_a_live_workspace_does_not_take_its_credits(two):
    import shutil

    assert add_keyed(two["run_a"])[0] == 0
    copy = two["a"].parent / "kunde-a-copy"
    shutil.copytree(two["a"], copy)  # the same .local-id, and the original folder is still there
    assert labels(copy) == []
    assert labels(two["a"]) == ["Claude API kunde-a"]


def test_a_broken_config_that_names_only_keys_counts_as_on(two):
    (two["a"] / ".orch" / "config.toml").write_text("[usage]\nonly_keys = tru\n")
    assert routing.only_keys(two["a"]) is True
    (two["a"] / ".orch" / "config.toml").write_text("[workspace\nname = 'x'\n")
    assert routing.only_keys(two["a"]) is False


def test_the_core_waits_when_usage_does_not_answer_while_only_keys_is_on(two):
    """ORCH-5454: the switch held only while Usage answered; its manifest names it, so a crash waits too."""
    from pathlib import Path

    from orch import addons, startask

    import orch_usage

    m = addons.parse_manifest(Path(orch_usage.__file__).parent / addons.MANIFEST)
    assert startask.must_answer(two["a"], "usage", m) is False
    assert two["run_a"]("only-keys", "on")[0] == 0
    assert startask.must_answer(two["a"], "usage", m) is True
    assert startask.must_answer(two["b"], "usage", m) is False
