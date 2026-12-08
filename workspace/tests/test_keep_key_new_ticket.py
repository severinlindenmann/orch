"""ORCH-3022 (owner picked draft A): Keep it as a key on New ticket. A refusal for one password or token
offers a name; `orch ticket new --keep-key <name>` keeps the value as a key for the new ticket only and the
text says [key <name>]. The value is never in the ticket, its history, the answer, the output or a record."""

import io
import json

import pytest

from orch import cli, keepkey, keystore, secretrun, tickets
from orch.errors import Refused, SecretInTicket

SECRET = "Qz7Xp2mK9-vL4zR8sT-Wn5d"  # made-up value, long enough to be stored
SLACK = "q7Xp2mK9vL4zR8abCD12"  # made up; a Slack hook's last part has no dashes
NOTE = f"Send one test order to https://shop.example.com/hook?token={SECRET}\nTell me if it shows up."


@pytest.fixture
def ws(proj, monkeypatch):
    from orch import addons

    base = addons.real_home() / ".orch-test"
    root = base / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    (base / "home").mkdir()
    monkeypatch.setenv("ORCH_HOME", str(base / "home"))
    monkeypatch.chdir(root)
    return root


@pytest.fixture
def run(capsys, monkeypatch):
    def _run(*argv):
        monkeypatch.setattr("sys.stdin", io.StringIO(""))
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


def _files(ws) -> str:
    return "".join(p.read_text(encoding="utf-8") for p in (ws / ".orch").rglob("*") if p.is_file())


@pytest.mark.parametrize(
    "text,name,kept",
    [
        (NOTE, "shop-hook", "https://shop.example.com/hook?token=[key shop-hook]\n"),
        (
            f"db at postgres://bob:{SECRET}@db.example.com/app",
            "db-app",
            "postgres://bob:[key db-app]@db.example",
        ),
        (f"Authorization: Bearer {SECRET}", "authorization", "Authorization: Bearer [key authorization]"),
        (f"api_key={SECRET} for the shop", "api-key", "api_key=[key api-key] for"),
        (
            f"hook https://hooks.slack.com/services/T0001/B0002/{SLACK}",
            "slack-services",
            "/services/[key slack",
        ),
    ],
)
def test_one_value_is_cut_and_the_words_around_it_stay(ws, text, name, kept):
    assert keepkey.pick_name(ws, {"note": text}) == name
    out, value = keepkey.take(ws, name, {"note": text})
    secret = SLACK if SLACK in text else SECRET
    assert secret in value and kept in out["note"] and secret not in out["note"]


@pytest.mark.parametrize(
    "text",
    [
        f"one api_key={SECRET} and secret=OTHER-{SECRET}",  # two different values
        "password: short1",  # too short to be a key
        "nothing secret here",
        f"already [hidden] and token={SECRET}",  # the scrub's own mark: a cut would be a guess
    ],
)
def test_no_offer_when_it_is_not_one_value(ws, text):
    assert keepkey.pick_name(ws, {"note": text}) is None


def test_a_taken_name_gets_a_number(ws):
    keystore.add(ws, "shop-hook", "token", "tok-OLDvalue12345")
    assert keepkey.pick_name(ws, {"note": NOTE}) == "shop-hook-2"


def test_the_refusal_offers_the_name_never_the_value(ws, run):
    with pytest.raises(SecretInTicket) as e:
        tickets.no_secret(ws, {"title": "Test the hook", "note": NOTE}, "ticket")
    assert e.value.extra == {"code": "secret_in_ticket", "plain": e.value.plain, "keep_name": "shop-hook"}
    code, out, err = run("ticket", "new", "Test the hook", "--note", NOTE, "--json")
    assert code == 2 and json.loads(out)["keep_name"] == "shop-hook"
    assert SECRET not in out + err


def test_keep_key_saves_the_ticket_and_keeps_the_key_for_it_only(ws, run, events):
    code, out, err = run(
        "ticket", "new", "Test the hook", "--note", NOTE, "--keep-key", "shop-hook", "--json"
    )
    assert code == 0, out + err
    t = json.loads(out)
    assert t["kept_key"] == "shop-hook" and "[key shop-hook]" in t["note"]
    assert SECRET not in out + err and SECRET not in _files(ws)  # not in the ticket, its history or the index
    assert keystore.get_value(ws, "shop-hook") == SECRET
    profile = keystore.read_profiles(ws)["shop-hook"]
    assert profile["tickets"] == [t["id"]] and profile["env"] == {"SHOP_HOOK": "shop-hook"}
    hist = [h.get("text", "") for h in tickets.load(ws, t["id"])["history"]]
    assert "Kept shop-hook as a key for this ticket." in hist
    assert all(SECRET not in json.dumps(ev) for ev in events)


def test_a_secret_in_the_title_is_cut_there_too(ws, run):
    title = f"Call https://shop.example.com/hook?token={SECRET}"
    code, out, _ = run("ticket", "new", title, "--note", NOTE, "--keep-key", "shop-hook", "--json")
    assert code == 0 and SECRET not in out
    assert json.loads(out)["title"] == "Call https://shop.example.com/hook?token=[key shop-hook]"


def test_keep_key_refuses_before_anything_is_written(ws, run):
    keystore.add(ws, "shop-hook", "token", "tok-OLDvalue12345")
    for name, words in (
        ("shop-hook", "already a key named"),
        ("Bad Name", "lower-case"),
        ("path", "orch does not"),
    ):
        code, out, err = run("ticket", "new", "Test", "--note", NOTE, "--keep-key", name)
        assert code == 2 and words in out + err and SECRET not in out + err
    code, out, err = run("ticket", "new", "Test", "--note", "no secret at all", "--keep-key", "shop-x")
    assert code == 2 and "could not find one password or token" in out + err
    assert keystore.get_value(ws, "shop-hook") == "tok-OLDvalue12345"  # never replaced
    assert not list((ws / ".orch" / "tickets").glob("t_*.json"))


def test_a_helper_cannot_keep_a_key(ws, run, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out, err = run(
        "ticket", "new", "Test", "--note", NOTE, "--keep-key", "shop-hook", "--by", "agent:x"
    )
    assert code == 2 and SECRET not in out + err
    assert "shop-hook" not in {k["name"] for k in keystore.list_keys(ws)}


def test_remove_and_keep_again_from_the_ticket(ws, run, monkeypatch):
    code, out, _ = run("ticket", "new", "Test the hook", "--note", NOTE, "--keep-key", "shop-hook", "--json")
    tid = json.loads(out)["id"]
    assert run("secret", "profile", "ticket-remove", "shop-hook", tid)[0] == 0
    assert keystore.read_profiles(ws)["shop-hook"]["tickets"] == []
    assert run("secret", "profile", "ticket-add", "shop-hook", tid)[0] == 0
    assert keystore.read_profiles(ws)["shop-hook"]["tickets"] == [tid]
    hist = [h.get("text", "") for h in tickets.load(ws, tid)["history"]]
    assert "Took the key shop-hook away from this ticket." in hist
    monkeypatch.setenv("CLAUDECODE", "1")  # keeping it again widens: a person only
    run("secret", "profile", "ticket-remove", "shop-hook", tid)
    code, out, err = run("secret", "profile", "ticket-add", "shop-hook", tid, "--by", "agent:x")
    assert code != 0 and keystore.read_profiles(ws)["shop-hook"]["tickets"] == []


def test_a_failed_keep_after_the_ticket_says_so(ws, run, monkeypatch):
    from orch import cli_secret

    def boom(*a, **k):
        raise Refused("Refused: test failure.")

    monkeypatch.setattr(cli_secret, "keep_for_ticket", boom)
    code, out, err = run("ticket", "new", "Test", "--note", NOTE, "--keep-key", "shop-hook")
    assert code == 2 and "was saved with [key shop-hook]" in out + err and "test failure" in out + err
    assert SECRET not in out + err and SECRET not in _files(ws)
    assert "shop-hook" not in {k["name"] for k in keystore.list_keys(ws)}  # rolled back
    with pytest.raises(Refused):
        keystore.get_value(ws, "shop-hook")


def test_the_key_mark_is_a_placeholder_and_nothing_glued_to_it_passes(ws):
    from orch import secretscan

    for ok in ("token=[key shop-hook]", "password: [key db]", "api_key=[key api-key] for the shop"):
        assert secretscan.find(ok, None, shape=True) == [], ok
    real = "R3alSecretValue99"
    for bad in (
        f"password=[key db]{real}",
        f"password=[key db]&{real}",
        f"password=[key db],{real}",
        f"password=[key db] password={real}",
        "password=[key Db9]",  # not a key name: upper case
        f"password=[key {real}x]",  # not a key name either (upper case)
    ):
        assert secretscan.find(bad, None, shape=True), bad
