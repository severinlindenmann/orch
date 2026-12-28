"""ORCH-3003: a key kept for one ticket. Its helper uses it through orch secret env; another ticket's
helper is refused before any key is read; a person keeps it with orch secret add --ticket; the note names
[key <name>]."""

import io
import json
import os
import sys

import pytest

from orch import cli, keystore, runs, secretrun, secretscan
from orch.errors import Refused

TOKEN = "tok-Q7xP2mK9vL4zR8"  # made-up value, long enough to be stored
PY = sys.executable
POSIX = pytest.mark.skipif(os.name != "posix", reason="orch secret env/file/exec refuse on Windows")
RUN, TICKET, OTHER = "r_8k2m01", "t_inv7c2", "t_oth3r9"


@pytest.fixture
def ws(proj, monkeypatch):
    from orch import addons

    base = addons.real_home() / ".orch-test"
    root = base / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    (base / "home").mkdir()
    monkeypatch.setenv("ORCH_HOME", str(base / "home"))
    monkeypatch.chdir(root)
    for tid in (TICKET, OTHER):
        (root / ".orch" / "tickets" / f"{tid}.json").write_text(json.dumps({"id": tid, "title": tid}))
    return root


@pytest.fixture
def run(capsys, monkeypatch):
    def _run(*argv, stdin=""):
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = e.code
        cap = capsys.readouterr()
        return code, cap.out, cap.err

    return _run


@pytest.fixture
def events(monkeypatch):
    got = []
    monkeypatch.setattr(secretrun, "_recorder", lambda root, ev: got.append(ev))
    return got


def _as_helper_of(ws, monkeypatch, ticket):
    runs._write(ws, {"run": RUN, "ticket": ticket, "pid": os.getpid()})
    monkeypatch.setenv("ORCH_RUN", RUN)
    monkeypatch.setenv("ORCH_TICKET", ticket)
    monkeypatch.setenv("CLAUDECODE", "1")  # an agent tool in the environment


def _keep(run, name="teams-webhook", ticket=TICKET):
    return run("secret", "add", name, "--type", "token", "--ticket", ticket, stdin=TOKEN + "\n")


def test_a_person_keeps_a_key_for_one_ticket(ws, run, events):
    code, out, err = _keep(run)
    assert code == 0, out + err
    assert TOKEN not in out + err
    assert "[key teams-webhook]" in out and "orch secret env teams-webhook" in out and "$TEAMS_WEBHOOK" in out
    assert keystore.get_value(ws, "teams-webhook") == TOKEN
    prof = keystore.read_profiles(ws)["teams-webhook"]
    assert prof == {
        "env": {"TEAMS_WEBHOOK": "teams-webhook"},
        "agents_may_env": True,
        "tickets": [TICKET],
    }


@POSIX
def test_the_tickets_helper_uses_it_and_never_sees_it(ws, run, events, monkeypatch):
    assert _keep(run)[0] == 0
    _as_helper_of(ws, monkeypatch, TICKET)
    code, out, err = run(
        "secret", "env", "teams-webhook", "--", PY, "-c", "import os;print(os.environ['TEAMS_WEBHOOK'][:4])"
    )
    assert code == 0, out + err
    assert out.strip() == TOKEN[:4]  # it reached the command
    code, out, err = run(
        "secret", "env", "teams-webhook", "--", PY, "-c", "import os;print(os.environ['TEAMS_WEBHOOK'])"
    )
    assert code == 0 and TOKEN not in out + err  # printed whole: hidden
    assert any(e.get("outcome", {}).get("ok") for e in events)


KEY_FILE = "first line of a made-up key file\nsecond line of a made-up key file\n"


def _keep_file(run, tmp_path, ticket=TICKET):
    f = tmp_path / "shop key.pem"
    f.write_text(KEY_FILE, encoding="utf-8", newline="\n")
    return run("secret", "add", "shop-key", "--type", "key-file", "--file", str(f), "--ticket", ticket)


def test_a_key_file_for_a_ticket_is_handed_in_as_a_file(ws, run, tmp_path, events):
    """#6083: it was put in the profile as a plain variable, which every run refuses."""
    code, out, err = _keep_file(run, tmp_path)
    assert code == 0, out + err
    assert "orch secret file shop-key" in out and "path is in $SHOP_KEY" in out
    prof = keystore.read_profiles(ws)["shop-key"]
    assert prof["files"] == {"SHOP_KEY": "shop-key"} and not prof.get("env")
    assert prof["tickets"] == [TICKET] and prof["agents_may_env"] is True
    assert _keep_file(run, tmp_path, OTHER)[0] == 0
    assert keystore.read_profiles(ws)["shop-key"]["tickets"] == [TICKET, OTHER]


@POSIX
def test_the_tickets_helper_uses_the_key_file(ws, run, tmp_path, events, monkeypatch):
    assert _keep_file(run, tmp_path)[0] == 0
    _as_helper_of(ws, monkeypatch, TICKET)
    show = "import os;print(len(open(os.environ['SHOP_KEY'], 'rb').read()))"
    code, out, err = run("secret", "file", "shop-key", "--", PY, "-c", show)
    assert code == 0 and out.strip() == str(len(KEY_FILE)), out + err
    code, out, err = run("secret", "env", "shop-key", "--", PY, "-c", "print(1)")
    assert code != 0 and "Use orch secret file" in out + err


def test_a_profile_made_before_the_fix_is_put_right(ws, run, events):
    keystore.add(ws, "shop-key", "key-file", KEY_FILE.encode())
    keystore.write_profiles(
        ws, {"shop-key": {"env": {"SHOP_KEY": "shop-key"}, "agents_may_env": True, "tickets": [TICKET]}}
    )
    code, out, err = run("secret", "profile", "ticket-add", "shop-key", OTHER)
    assert code == 0, out + err
    prof = keystore.read_profiles(ws)["shop-key"]
    assert prof["files"] == {"SHOP_KEY": "shop-key"} and not prof.get("env")
    assert prof["tickets"] == [TICKET, OTHER]


def test_a_key_replaced_by_another_kind_is_handed_in_as_that_kind(ws, run, tmp_path, events):
    assert _keep_file(run, tmp_path)[0] == 0
    assert _keep(run, "shop-key")[0] == 0
    prof = keystore.read_profiles(ws)["shop-key"]
    assert prof["env"] == {"SHOP_KEY": "shop-key"} and not prof.get("files") and not prof.get("extra")


@POSIX
def test_another_tickets_helper_is_refused_before_the_key_is_read(ws, run, events, monkeypatch):
    assert _keep(run)[0] == 0
    _as_helper_of(ws, monkeypatch, OTHER)
    read = []
    real = secretrun._value
    monkeypatch.setattr(secretrun, "_value", lambda *a, **k: read.append(a) or real(*a, **k))
    events.clear()
    code, out, err = run("secret", "env", "teams-webhook", "--", PY, "-c", "print(1)")
    assert code != 0 and "kept for other tickets" in out + err
    assert not read
    assert events and {e["refused"] for e in events} == {"other_ticket"}


@POSIX
def test_a_helper_without_a_run_is_refused(ws, run, monkeypatch):
    assert _keep(run)[0] == 0
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.delenv("ORCH_RUN", raising=False)
    monkeypatch.delenv("ORCH_TICKET", raising=False)
    code, out, err = run("secret", "env", "teams-webhook", "--", PY, "-c", "print(1)")
    assert code != 0 and "inside an active orch run" in out + err


@POSIX
def test_get_stays_refused_for_the_tickets_helper(ws, run, monkeypatch):
    assert _keep(run)[0] == 0
    _as_helper_of(ws, monkeypatch, TICKET)
    code, out, err = run("secret", "get", "teams-webhook", "teams-webhook")
    assert code != 0 and TOKEN not in out + err


def test_a_helper_cannot_keep_a_key(ws, run, monkeypatch):
    _as_helper_of(ws, monkeypatch, TICKET)
    code, out, err = run(
        "secret",
        "add",
        "teams-webhook",
        "--type",
        "token",
        "--ticket",
        TICKET,
        "--by",
        "agent:test",
        stdin=TOKEN,
    )
    assert code != 0
    assert "teams-webhook" not in keystore.read_profiles(ws)


@POSIX
def test_a_second_ticket_widens_and_ticket_remove_narrows(ws, run, monkeypatch):
    assert _keep(run)[0] == 0
    assert _keep(run, ticket=OTHER)[0] == 0
    assert keystore.read_profiles(ws)["teams-webhook"]["tickets"] == [TICKET, OTHER]
    code, out, err = run("secret", "profile", "ticket-remove", "teams-webhook", TICKET, "--by", "agent:test")
    assert code == 0, out + err  # taking a ticket off is a lowering: anyone may
    code, out, err = run("secret", "profile", "ticket-remove", "teams-webhook", OTHER)
    assert code == 0, out + err
    assert keystore.read_profiles(ws)["teams-webhook"]["tickets"] == []  # empty: nobody, never everybody
    _as_helper_of(ws, monkeypatch, TICKET)
    code, out, err = run("secret", "env", "teams-webhook", "--", PY, "-c", "print(1)")
    assert code != 0 and "kept for other tickets" in out + err


@pytest.mark.parametrize(
    ("name", "ticket", "why"),
    [
        ("Teams_Hook", TICKET, "lower-case"),
        ("path", TICKET, "PATH"),
        ("teams-webhook", "t_nothere", "doesn't exist"),
    ],
)
def test_refused_keep_leaves_no_key_behind(ws, run, name, ticket, why):
    code, out, err = _keep(run, name, ticket)
    assert code != 0 and why in out + err
    assert name not in {k["name"] for k in keystore.list_keys(ws)}
    assert name not in keystore.read_profiles(ws)


def test_a_profile_for_other_uses_is_not_taken_over(ws, run):
    keystore.add(ws, "deploy", "token", TOKEN)
    keystore.write_profiles(ws, {"deploy": {"env": {"DEPLOY_TOKEN": "deploy"}}})
    code, out, err = _keep(run, "deploy")
    assert code != 0 and "for other uses" in out + err
    assert keystore.read_profiles(ws)["deploy"] == {"env": {"DEPLOY_TOKEN": "deploy"}}
    assert keystore.get_value(ws, "deploy") == TOKEN  # the key that was there stays


def test_profiles_without_tickets_still_serve_every_helper(ws):
    assert secretrun.for_this_ticket({"env": {"X": "x"}})
    assert not secretrun.for_this_ticket({"env": {"X": "x"}, "tickets": []})


@pytest.mark.parametrize("bad", [["T_UPPER1"], ["t_ok1234", "t_ok1234"], "t_ok1234", [1], [[]], [{}]])
def test_a_bad_tickets_list_is_refused(ws, bad):
    with pytest.raises(Refused):
        keystore.write_profiles(ws, {"k": {"env": {"K": "k"}, "tickets": bad}})


def test_the_note_placeholder_passes_the_secret_check():
    assert not secretscan.find("Send a test message to [key teams-webhook] and check it arrives.")


FAKE_GH = "ghp_" + "Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4zZa7B"  # made-up, GitHub token shape


def test_a_ticket_refused_for_a_secret_names_keep_it_as_a_key(ws, run):
    code, out, err = run("ticket", "new", "Send a test message", "--note", f"use {FAKE_GH} for it")
    assert code == 2
    assert "nothing was saved" in out + err
    assert "orch secret add <name> --type token --ticket" in out + err and "[key <name>]" in out + err
    assert FAKE_GH not in out + err


def test_the_plain_refusal_is_kept_for_pages(ws):
    from orch import tickets
    from orch.errors import SecretInTicket

    with pytest.raises(SecretInTicket) as e:
        tickets.no_secret(ws, {"note": f"use {FAKE_GH}"}, "ticket")
    assert "nothing was saved" in e.value.plain and "orch secret" not in e.value.plain


def test_other_refusals_get_no_hint(ws):
    from orch import tickets
    from orch.errors import SecretInTicket

    with pytest.raises(Refused) as e:
        tickets.no_secret(ws, {"text": f"use {FAKE_GH}"}, "chat message")
    assert not isinstance(e.value, SecretInTicket) and "orch secret add" not in str(e.value)


def test_a_failing_profile_write_removes_only_the_new_key(ws, run, monkeypatch):
    from orch import cli_secret

    keystore.add(ws, "teams-webhook", "token", "tok-OLDvalue12345")

    def boom(*a, **k):
        raise Refused("Refused: test failure.")

    monkeypatch.setattr(cli_secret, "keep_for_ticket", boom)
    assert _keep(run)[0] != 0
    assert keystore.get_value(ws, "teams-webhook") == TOKEN  # was there before: stays (with the new value)
    assert _keep(run, "new-hook")[0] != 0
    assert "new-hook" not in {k["name"] for k in keystore.list_keys(ws)}  # made by this call: removed
