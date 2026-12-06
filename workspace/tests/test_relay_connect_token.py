"""ORCH-2748: `orch relay connect` never needs the workspace token on the command line (shell history, the
process list). It asks for it with hidden typing, reads it from standard input, or finds it in the admin's
whole text (--paste)."""

import io
import json
import sys

import pytest
from fakes import WS

from orch import publish
from orch.errors import Refused


def _stdin(monkeypatch, text, tty=False):
    s = io.StringIO(text)
    s.isatty = lambda: tty
    monkeypatch.setattr(sys, "stdin", s)


def _saved(proj):
    return json.loads((proj / ".orch/secrets/relay.json").read_text())


def test_the_token_is_read_from_standard_input(proj, run, rel, monkeypatch):
    _stdin(monkeypatch, f"\n{rel.token}\n")
    code, out, err = run("relay", "connect", rel.url, "--workspace", WS)
    assert code == 0, err
    assert _saved(proj)["token"] == rel.token and rel.token not in out + err


def test_at_a_terminal_it_asks_with_hidden_typing(proj, run, rel, monkeypatch):
    from orch import cli_clients, term

    asked = []
    monkeypatch.setattr(term, "is_terminal", lambda s: True)
    monkeypatch.setattr(cli_clients.getpass, "getpass", lambda p: asked.append(p) or rel.token)
    code, _, err = run("relay", "connect", rel.url, "--workspace", WS)
    assert code == 0, err
    assert asked and "token" in asked[0] and _saved(proj)["token"] == rel.token


def test_no_token_says_how_to_hand_it_in_without_a_command_line(proj, run, rel, monkeypatch):
    _stdin(monkeypatch, "")
    code, out, err = run("relay", "connect", rel.url, "--workspace", WS)
    # the hint never suggests a command that would hold the token (shell history, an agent's command log)
    assert code != 0 and "typing stays hidden" in out + err and "printf" not in out + err
    assert not (proj / ".orch/secrets/relay.json").exists()


def test_paste_finds_everything_in_the_admins_text(proj, run, rel, monkeypatch):
    text = (
        "Connect this workspace to orch-relay. Run in the project folder:\n  orch addon add relay --yes\n"
        f"  orch relay connect {rel.url} --workspace {WS}\nWhen it asks for the token, paste: {rel.token}\n"
        "(Without a terminal: save this whole text as relay.txt, run orch relay connect --paste < relay.txt, "
        "then delete relay.txt)\n"
    )
    _stdin(monkeypatch, text)
    code, out, err = run("relay", "connect", "--paste")
    assert code == 0, err
    assert _saved(proj)["token"] == rel.token and rel.token not in out + err


def test_the_old_token_option_still_works_for_scripts(proj, run, rel):
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    assert _saved(proj)["token"] == rel.token


def test_without_address_it_says_what_to_give(run, rel):
    code, out, err = run("relay", "connect")
    assert code != 0 and "--paste" in out + err


TOKEN = "orn_" + "Ab-_9" * 9


@pytest.mark.parametrize(
    "text",
    [
        f"orch relay connect https://r.test --workspace ws_abcde12345 --token {TOKEN}",  # the old text
        f"  orch relay connect https://r.test --workspace ws_abcde12345\n"
        f"When it asks for the token, paste: {TOKEN}\n",
        f"Your token: `{TOKEN}`\n\n`orch relay connect https://r.test --workspace ws_abcde12345`",
    ],
)
def test_the_relay_text_is_parsed_old_and_new(text):
    assert publish.parse_connect_text(text, "relay") == ("https://r.test", "ws_abcde12345", TOKEN)


@pytest.mark.parametrize(
    "text, says",
    [
        ("orch relay connect https://r.test --workspace ws_a", "cut off"),
        (f"orch publish connect https://p.test --workspace ws_a --token orp_{'x' * 20}", "for publish"),
        ("Hello", "did not find"),
    ],
)
def test_a_relay_text_without_a_usable_line_says_what_to_do(text, says):
    with pytest.raises(Refused, match=says) as e:
        publish.parse_connect_text(text, "relay")
    assert "orp_" not in str(e.value)
