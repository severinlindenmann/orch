"""ORCH-6478 (#5817): a workspace that runs only through a model gateway sent its short answers without tools
(the ticket guess, the meeting summary, the webhook check) through the tool's normal sign-in. The add-on that
decides the sign-in of a helper start is now asked for them too, and a no or no answer refuses them."""

import json
import stat
import sys
from pathlib import Path

import pytest

from orch import adapters, addons, config, gateway, inbox_suggest, keystart, keystore, startask, webhookcheck
from orch.errors import Refused

KEY = "usage-gateway-short1"
TOKEN = "made-up-" + "gateway-value-1"
MODELS = {"haiku": "gw-small", "sonnet": "gw-middle"}
MUST = 'before_start = true\nbefore_answer = "way"'
FAKE = """
import json, os, sys
names = ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_API_KEY")
seen = {k: os.environ.get(k) for k in names}
open(os.environ["FAKE_SEEN"], "a").write(json.dumps({"env": seen, "argv": sys.argv[1:]}) + "\\n")
print(json.dumps({"type": "result", "is_error": False, "total_cost_usd": 0.01,
                  "result": "yes " + (seen["ANTHROPIC_AUTH_TOKEN"] or "")}))
"""


@pytest.fixture
def ws(proj, run, tmp_path, monkeypatch):
    """A workspace with a gateway key, a stand-in tool that writes down its environment, and an add-on whose
    answers the test sets: (root, answers, what it was asked, the starts of the tool)."""
    if sys.platform == "win32":
        pytest.skip("the stand-in tool is a script")
    assert run("init")[0] == 0
    tool, seen = tmp_path / "claude", tmp_path / "seen.jsonl"
    tool.write_text(f"#!{sys.executable}\n{FAKE}", encoding="utf-8")
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FAKE_SEEN", str(seen))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "own-sign-in")
    monkeypatch.setattr(adapters, "chosen", lambda _root: "claude")
    monkeypatch.setattr(adapters, "find_binary", lambda _b: str(tool))
    keystore.add(proj, KEY, "json", gateway.value("https://gw.example.test/a", TOKEN, MODELS))
    answers, asked = [], []
    monkeypatch.setattr(startask, "askers", lambda _r: {"rules": {"run": "x", "before_answer": "way"}})

    def ask(_root, _name, _m, req):
        asked.append(req)
        return answers.pop(0)

    monkeypatch.setattr(startask, "_ask", ask)

    def starts() -> list[dict]:
        return [json.loads(x) for x in seen.read_text().splitlines()] if seen.exists() else []

    return proj, answers, asked, starts


def _set(root: Path, value: str = "only") -> None:
    config.set_key(root, "rules", "way", value)


THROUGH = {"go": True, "account": "Team gateway", "keyname": KEY}


def test_a_short_answer_runs_through_the_gateway(ws):
    root, answers, asked, starts = ws
    _set(root)
    answers.append(THROUGH)
    text, cost = inbox_suggest.ask(root, "q")
    (one,) = starts()
    assert one["env"] == {
        "ANTHROPIC_BASE_URL": "https://gw.example.test/a",
        "ANTHROPIC_AUTH_TOKEN": TOKEN,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": "gw-small",
        "ANTHROPIC_API_KEY": None,
    }
    assert TOKEN not in " ".join(one["argv"]) and TOKEN not in text and cost == 0.01
    assert asked[0]["answer"] is True and asked[0]["ticket"] == "" and asked[0]["agents"] == ["claude"]
    rows = [json.loads(x) for x in keystart._log_path(root).read_text().splitlines()]
    assert [r["usd"] for r in rows] == [None, 0.01] and len({r["id"] for r in rows}) == 1
    assert {r["account"] for r in rows} == {"Team gateway"}


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        ({"go": False, "why": "No room for helpers: Team gateway did not answer."}, "did not answer"),
        (None, "did not answer"),
        ({**THROUGH, "keyname": "not-there"}, "no key named"),
    ],
)
def test_without_its_gateway_no_short_answer_starts(ws, answer, why):
    root, answers, _, starts = ws
    _set(root)
    answers += [answer, answer]
    with pytest.raises(startask.NoSignIn, match=why):
        inbox_suggest.ask(root, "q")
    assert webhookcheck.judge(root, "{tag}{text}", "hello") == (["check_failed"], None)
    assert starts() == []


def test_the_webhook_check_goes_through_the_gateway_too(ws):
    root, answers, _, starts = ws
    _set(root)
    answers.append(THROUGH)
    webhookcheck.judge(root, "{tag}{text}", "hello")
    assert starts()[0]["env"]["ANTHROPIC_BASE_URL"] == "https://gw.example.test/a"


def test_a_plain_yes_and_a_setting_that_is_not_set_keep_the_own_sign_in(ws):
    root, answers, asked, starts = ws
    inbox_suggest.ask(root, "q")
    assert asked == [], "nobody is asked while the setting is not set"
    _set(root)
    answers.append({"go": True})
    inbox_suggest.ask(root, "q")
    assert [s["env"]["ANTHROPIC_BASE_URL"] for s in starts()] == [None, None]


def test_a_config_that_cannot_be_read_but_names_the_setting_refuses(ws):
    root, _, _, starts = ws
    config.path(root).write_text("[rules\nway = 'only'\n", encoding="utf-8")
    with pytest.raises(startask.NoSignIn, match="config.toml"):
        startask.for_answer(root, "claude")
    config.path(root).write_text("[other\nx = 1\n", encoding="utf-8")
    assert startask.for_answer(root, "claude") is None and starts() == []


def test_the_manifest_names_the_setting(tmp_path):
    from test_addons import make_addon

    folder = make_addon(tmp_path / "a", extra=MUST)
    assert addons.folder_manifest(folder)["before_answer"] == "way"
    for i, extra in enumerate(('before_answer = "way"', "before_start = true\nbefore_answer = true")):
        with pytest.raises(Refused, match="before_answer"):
            addons.folder_manifest(make_addon(tmp_path / f"d{i}", extra=extra))
