"""ORCH-1693 / ORCH-2748: Settings > Relay paste box. The admin's whole text goes on stdin to the same
`orch relay connect --paste` the terminal uses; the token is never in the argv (the process list) or the answer."""

import json
import subprocess

import pytest

from orch_dashboard import actions

TOKEN = "orn_" + "Ab-_9" * 9
OLD = f"orch relay connect https://relay.example.org --workspace ws_abcde12345 --token {TOKEN}"
NEW = (
    "Connect this workspace to orch-relay. Run in the project folder:\n  orch addon add relay --yes\n"
    "  orch relay connect https://relay.example.org --workspace ws_abcde12345\n"
    f"When it asks for the token, paste: {TOKEN}\n"
)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    seen = {}

    def run(argv, **kw):
        seen.update(argv=argv, kw=kw)
        return seen.get("answer") or subprocess.CompletedProcess(argv, 0, json.dumps({"name": "Pilatus"}), "")

    monkeypatch.setattr(actions, "_run", run)
    monkeypatch.setattr(actions, "human_env", lambda root, orch_bin: {})
    return seen


@pytest.mark.parametrize("text", [OLD, NEW, f"Hi!\n\n{OLD}\n\nThanks, Sam"])
def test_the_text_goes_on_stdin_to_relay_connect_paste(tmp_path, fake, text):
    code, msg, out = actions.run_op(tmp_path, "orch", "relay.connect", {"line": text}, session=True)
    assert (code, msg, out) == (200, "", {"name": "Pilatus"})
    i = fake["argv"].index("relay")
    assert fake["argv"][i : i + 3] == ["relay", "connect", "--paste"] and "--json" in fake["argv"]
    assert TOKEN not in json.dumps(fake["argv"]) and fake["kw"]["input"] == text


def test_watch_only_runs_nothing(tmp_path, fake):
    with pytest.raises(actions.NeedsPerson):
        actions.run_op(tmp_path, "orch", "relay.connect", {"line": OLD})
    assert fake == {}


@pytest.mark.parametrize(
    "args", [{}, {"line": "  "}, {"line": 5}, {"line": "x" * 9000}, {"line": "a\x00b"}, {"line": OLD, "x": 1}]
)
def test_bad_text_is_refused_before_anything_runs(tmp_path, fake, args):
    with pytest.raises(actions.BadRequest):
        actions.run_op(tmp_path, "orch", "relay.connect", args, session=True)
    assert fake == {}


def test_a_refusal_says_what_to_do(tmp_path, fake):
    err = "That text is for publish, not for the relay. Paste it on the Publish page instead."
    fake["answer"] = subprocess.CompletedProcess([], 2, json.dumps({"error": err}), "")
    code, msg, out = actions.run_op(tmp_path, "orch", "relay.connect", {"line": OLD}, session=True)
    assert (code, out) == (422, None) and msg == err
