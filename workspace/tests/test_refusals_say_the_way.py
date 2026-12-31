"""A problem report showed two refusals helpers met again and again: the Waiting one led with advice and hid
its reason, and the locked-key one named no way to ask. Both now say what to do, and the way named works."""

import json
import re
import shlex

from orch import keystore, tickets
from tests import test_secret_ticket_keys as keys
from tests.test_secret_ticket_keys import OTHER, POSIX, PY, TICKET, TOKEN

ws, run, events = keys.ws, keys.run, keys.events  # the same workspace, runner and use record
SHOW = "import os;print(len(os.environ['HOOK_URL']))"


def _set_by_hand(ws):
    keystore.add(ws, "teams-webhook", "token", TOKEN)
    keystore.write_profiles(
        ws,
        {"chat": {"env": {"HOOK_URL": "teams-webhook"}, "agents_may_env": True, "tickets": [TICKET]}},
    )


def test_a_person_adds_a_ticket_to_a_profile_set_up_by_hand(ws, run):
    _set_by_hand(ws)
    before = keystore.read_profiles(ws)["chat"]
    code, out, err = run("secret", "profile", "ticket-add", "chat", OTHER)
    assert code == 0, out + err
    assert keystore.read_profiles(ws)["chat"] == {**before, "tickets": [TICKET, OTHER]}


def test_adding_a_ticket_leaves_helper_use_off(ws, run):
    keystore.add(ws, "teams-webhook", "token", TOKEN)
    keystore.write_profiles(ws, {"chat": {"env": {"HOOK_URL": "teams-webhook"}, "tickets": [TICKET]}})
    assert run("secret", "profile", "ticket-add", "chat", OTHER)[0] == 0
    assert not keystore.read_profiles(ws)["chat"].get("agents_may_env")


def test_a_profile_for_every_helper_is_not_narrowed(ws, run):
    keystore.add(ws, "teams-webhook", "token", TOKEN)
    keystore.write_profiles(ws, {"chat": {"env": {"HOOK_URL": "teams-webhook"}}})
    code, out, err = run("secret", "profile", "ticket-add", "chat", OTHER)
    assert code != 0 and "not limited to tickets" in out + err
    assert "tickets" not in keystore.read_profiles(ws)["chat"]


@POSIX
def test_the_locked_key_refusal_names_a_way_that_works(ws, run, events, monkeypatch):
    _set_by_hand(ws)
    keys._as_helper_of(ws, monkeypatch, OTHER)
    use = ("secret", "env", "chat", "--", PY, "-c", SHOW)
    code, out, err = run(*use)
    assert code != 0
    ask = re.search(r"(orch ask .*--option \"Not now\")", out + err).group(1)
    argv = shlex.split(ask)[1:]
    code, out, err = run(*argv)
    assert code == 0, out + err  # the question itself passes orch ask's own checks
    asked = tickets.load(ws, OTHER)["questions"][-1]
    command = f"orch secret profile ticket-add chat {OTHER}"
    assert command in json.dumps(asked)
    for name in ("CLAUDECODE", "ORCH_RUN", "ORCH_TICKET"):
        monkeypatch.delenv(name)
    assert run(*shlex.split(command)[1:])[0] == 0  # the person's click or terminal
    keys._as_helper_of(ws, monkeypatch, OTHER)
    code, out, err = run(*use)
    assert code == 0, out + err
    assert out.strip() == str(len(TOKEN))
