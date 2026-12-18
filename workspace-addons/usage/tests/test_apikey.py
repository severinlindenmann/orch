"""ORCH-2746 + ORCH-2747: an API credit belongs to the workspace it was added in, and it can carry its own API key.

Two test workspaces share one temp tool home (ORCH_HOME), as two workspaces on one computer do. A credit added in
one is not listed, offered or picked in the other; subscriptions and credits kept for every workspace stay shared.
A credit with its own key (key on stdin or typed, never on the command line, never in accounts.json) is picked for
this workspace's helper starts with that key's name, and the spend orch logs for those helpers counts against its
dollar limit."""

import io
import json

import pytest
from conftest import jrun
from test_gateway import _key_store_here

from orch_usage import apikey, page, routing, store
from orch_usage.cli import main

KEY = "sk-ant-api03-" + "x1Y2z3" * 8  # the shape of an Anthropic API key; made up


@pytest.fixture
def two(tmp_path, ws, capsys, no_switcher, monkeypatch):
    """`ws` and a second workspace on the same computer, a runner for each; Claude is the helper tool here."""
    monkeypatch.setattr("orch.tickets.agent_tool", lambda: None)  # a person in a terminal, not a helper
    monkeypatch.setattr("orch.adapters.found_names", lambda root=None: ["claude"])
    _key_store_here(monkeypatch)
    other = tmp_path / "kunde-b"
    (other / ".orch" / "tickets").mkdir(parents=True)

    def runner(root):
        def run(*argv, stdin=None):
            if stdin is not None:
                monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
            code = main(["--dir", str(root), *argv])
            out = capsys.readouterr()
            return code, out.out, out.err

        return run

    return {"a": ws, "b": other, "run_a": runner(ws), "run_b": runner(other)}


def model(root):
    from orch_usage.cli import gather

    return page.build(gather(root), root)


def labels(root):
    return [a["label"] for a in store.load(root)["accounts"]]


def req(**kw):
    return {
        "schema": "orch.before-start/1",
        "ticket": "t_aaaaaa",
        "key": "X-1",
        "title": "Some work",
        "parent": None,
        "manager": False,
        "chat": False,
        "ext": {},
        "by": "agent:automation",
        "mode": None,
        "agent": "claude",
        "agents": ["claude"],
        "model": None,
        "chosen": {"agent": False, "model": False},
        **kw,
    }


def add_keyed(run, label="Claude API kunde-a", *extra):
    return run(
        "add", label, "--provider", "anthropic", "--limit", "$150", "--key", "-", "--json", *extra, stdin=KEY
    )


# ---------------------------------------------------------------- ORCH-2746: one workspace's credits


def test_a_credit_added_in_one_workspace_is_not_listed_or_offered_in_the_other(two):
    a, b = two["run_a"], two["run_b"]
    assert (
        a("add", "Claude API kunde-a", "--provider", "anthropic", "--name", "main", "--limit", "$150")[0] == 0
    )
    assert (
        b("add", "Claude API kunde-b", "--provider", "anthropic", "--name", "main", "--limit", "$150")[0] == 0
    )
    assert labels(two["a"]) == ["Claude API kunde-a"] and labels(two["b"]) == ["Claude API kunde-b"]
    # order is counted inside the workspace's own view: each is place 1 in its own list
    assert [x["order"] for x in store.load(two["b"])["accounts"]] == [1]
    _, out, _ = b("ask", "helpers", "--provider", "anthropic", "--json")
    assert "kunde-a" not in out and "kunde-b" in out
    _, out, _ = b("list")
    assert "kunde-a" not in out and "belong to this workspace" in out
    # a change in one workspace keeps the other's credit in the shared file, untouched
    assert b("limit", "Claude API kunde-b", "$90", "--by", "human:owner")[0] == 0
    assert (
        store.find(store.load(two["a"])["accounts"], "Claude API kunde-a")["rule"]["limits"][0]["value"]
        == 150
    )
    assert b("off", "Claude API kunde-a")[0] == 2  # not here: nothing to switch off


def test_a_credit_kept_for_every_workspace_and_an_old_one_stay_shared(two):
    a = two["run_a"]
    assert a("add", "Team OpenAI", "--provider", "openai", "--name", "team", "--shared")[0] == 0
    assert "Team OpenAI" in labels(two["b"])
    p = store.usage_dir(two["a"]) / "accounts.json"
    doc = json.loads(p.read_text())
    doc["accounts"][0].pop("workspace", None)  # a credit from before ORCH-2746: no owner
    p.write_text(json.dumps(doc))
    assert labels(two["a"]) == labels(two["b"]) == ["Team OpenAI"]


# ---------------------------------------------------------------- ORCH-2747: its own API key


def test_add_with_a_key_keeps_the_key_in_the_key_store_only(two):
    from orch import keystore

    code, out, err = add_keyed(two["run_a"])
    assert code == 0, out + err
    assert KEY not in out and KEY not in err
    acc = store.load(two["a"])["accounts"][0]
    assert acc["keyname"] == apikey.keyname(acc["id"]) and acc["tool"] == "claude" and acc["order"] == 1
    assert acc["source"]["reader"] == "spend-log" and acc["source"]["name"] == "Claude API kunde-a"
    assert KEY not in (store.usage_dir(two["a"]) / "accounts.json").read_text()
    assert KEY not in (store.usage_dir(two["a"]) / "history.jsonl").read_text()
    assert keystore.get_value(two["a"], acc["keyname"]) == KEY
    assert labels(two["b"]) == []  # the key's credit belongs to kunde-a
    _, out, _ = two["run_a"]("list")
    assert "API key saved in this workspace" in out and KEY not in out


def test_the_key_is_never_taken_from_the_command_line_or_from_a_helper(two, monkeypatch):
    run = two["run_a"]
    code, _, err = run("add", "Claude API", "--provider", "anthropic", "--key", KEY)
    assert code == 2 and "Never put the key on the command line" in err and KEY not in err
    assert labels(two["a"]) == []
    code, out, _ = add_keyed(run, "Claude API", "--by", "agent:claude")
    assert code == 2 and "A person sets an API key" in out
    code, _, err = run("add", "Claude API", "--provider", "anthropic")
    assert code == 2 and "--key" in err  # neither a key nor a skill's name


def test_usage_picks_the_credit_with_its_key_and_stops_at_its_limit(two):
    assert add_keyed(two["run_a"], "Claude API kunde-a", "--limit", "$5")[0] == 0
    acc = store.load(two["a"])["accounts"][0]
    ans = routing.decide(two["a"], req())
    assert ans == {
        "go": True,
        "account": "Claude API kunde-a",
        "keyname": acc["keyname"],
        "say": "Runs on Claude API kunde-a for Helpers.",
    }
    assert routing.decide(two["b"], req()) == {"go": True}  # kunde-b: not its credit, nothing set there
    log = two["a"] / ".orch" / "run" / "helper-spend.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    row = {"t": store.now(), "id": "r:1", "account": "Claude API kunde-a", "ticket": "t_aaaaaa", "usd": 5.2}
    log.write_text(json.dumps(row) + "\n")
    ans = routing.decide(two["a"], req())
    assert ans["go"] is False and "Claude API kunde-a reached $5 (month)" in ans["why"]
    listed = jrun(two["run_a"], "list")[1]["accounts"][0]
    assert listed["use"]["month"]["spent"] == 5.2  # Claude Code's own spend on the key counts in Usage


def test_a_credit_whose_key_is_gone_is_not_picked(two):
    from orch import keystore

    add_keyed(two["run_a"])
    keystore.remove(two["a"], store.load(two["a"])["accounts"][0]["keyname"])
    assert "keyname" not in routing.decide(two["a"], req())
    _, out, _ = two["run_a"]("list")
    assert "Its API key is missing here" in out


def test_orch_usage_key_gives_an_old_shared_credit_its_key_and_this_workspace(two):
    from orch import keystore

    a = two["run_a"]
    assert a("add", "Claude API kunde-a", "--provider", "anthropic", "--name", "main", "--shared")[0] == 0
    assert "Claude API kunde-a" in labels(two["b"])
    code, out, err = a("key", "Claude API kunde-a", "--key", "-", "--json", stdin=KEY)
    assert code == 0, err
    data = json.loads(out)
    assert data["first"] is True and KEY not in out
    acc = store.load(two["a"])["accounts"][0]
    assert keystore.get_value(two["a"], acc["keyname"]) == KEY
    assert labels(two["b"]) == []  # now it belongs to kunde-a
    code, out, _ = a("key", "Claude API kunde-a", "--key", "-", stdin="sk-ant-api03-new" + "z" * 30)
    assert code == 0 and "API key replaced" in out
    assert keystore.get_value(two["a"], acc["keyname"]).startswith("sk-ant-api03-new")
    assert any(r["what"] == "API key set again" for r in store.history(two["a"]))


# ---------------------------------------------------------------- the Usage page


def test_the_page_adds_a_credit_with_its_key_on_stdin_only(two):
    from orch import keystore

    a = two["run_a"]
    m = model(two["a"])
    assert m["key_new"]["providers"] == [{"id": "anthropic", "label": store.provider_words("anthropic")}]
    form = json.dumps({"label": "Claude API kunde-a", "provider": "anthropic", "key": KEY, "limit": "150"})
    code, out, err = a("act", "save", m["key_new"]["item"], "--value", m["key_new"]["revision"], stdin=form)
    assert code == 0, err
    assert KEY not in out and json.loads(out)["added"] is True
    acc = store.load(two["a"])["accounts"][0]
    assert acc["rule"]["limits"][0]["value"] == 150 and keystore.get_value(two["a"], acc["keyname"]) == KEY
    m = model(two["a"])
    card = m["accounts"][0]
    assert card["key"] == {
        "set": True,
        "here": True,
        "item": apikey.item(acc["id"]),
        "can": True,
        "admin": False,
    }
    assert KEY not in json.dumps(m)
    # an old page (before this credit was added) cannot add another one blindly
    code, _, err = a("act", "save", m["key_new"]["item"], "--value", "old", stdin=form)
    assert code == 2 and "Reload" in err
    # a new key for the card's credit
    form = json.dumps({"key": "sk-ant-api03-other" + "q" * 30})
    code, out, err = a("act", "save", card["key"]["item"], "--value", m["key_new"]["revision"], stdin=form)
    assert code == 0, err
    assert keystore.get_value(two["a"], acc["keyname"]).startswith("sk-ant-api03-other")


def test_a_helper_cannot_save_a_key_from_the_page_path(two, monkeypatch):
    m = model(two["a"])
    monkeypatch.setenv("ORCH_RUN", "r_x")
    form = json.dumps({"label": "Claude API", "provider": "anthropic", "key": KEY})
    code, _, err = two["run_a"](
        "act", "save", m["key_new"]["item"], "--value", m["key_new"]["revision"], stdin=form
    )
    assert code == 2 and "A person sets up" in err and labels(two["a"]) == []
