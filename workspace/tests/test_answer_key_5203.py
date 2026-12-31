"""ORCH-5203: a key a person pastes into an answer is not readable on the ticket. The answer is never refused
(ORCH-4718 stays): orch keeps the one key of a known make for that ticket's helper and the ticket, its history
and the output say [key <name>]. And `orch secret add` in a terminal a helper started says how a person goes
on. Key values are built at run time."""

import io
import json

import pytest

from orch import cli, keepkey, keystore, renew, secretrun, tickets

KEY = "sk-ant-" + "oat01-hXcAF5KQxgYUNzxtdje0KeKAF" + "BMYuQ7gJ79yy99aPv3GpIK"
OTHER = "ghp_" + "A1b2C3d4E5" * 3
ME = "human:tester"
HELPER = "agent:helper"
PASTED = (
    f"{KEY} // ive got a error but here is the key Paste the key shown above, then press Enter (it stays "
    "hidden): Refused: Only a person renews a login or replaces a key."
)


@pytest.fixture
def ws(proj, monkeypatch):
    from orch import addons

    base = addons.real_home() / ".orch-test"
    root = base / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    (base / "home").mkdir()
    monkeypatch.setenv("ORCH_HOME", str(base / "home"))
    monkeypatch.chdir(root)
    monkeypatch.setattr(secretrun, "_recorder", lambda root, ev: None)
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


def _ask(tid, text):
    opts = ("--option", "Done", "--option", "Not now", "--recommend", "Done")
    return ("ask", tid, text, *opts, "--by", HELPER)


@pytest.fixture
def asked(ws, run):
    code, out, err = run("ticket", "new", "Spare Macs", "--by", ME, "--json")
    assert code == 0, out + err
    tid = json.loads(out)["id"]
    code, out, err = run(*_ask(tid, "Can you make the sign-in key?"))
    assert code == 0, out + err
    return tid


def _files(ws) -> str:
    return "".join(p.read_text(encoding="utf-8") for p in (ws / ".orch").rglob("*") if p.is_file())


def test_a_pasted_key_is_kept_and_the_ticket_names_it(ws, run, asked):
    code, out, err = run("answer", asked, "q1", PASTED, "--by", ME)
    assert code == 0, out + err
    t = tickets.load(ws, asked)
    q = t["questions"][0]
    assert (
        q["answer"].startswith("[key api-key] // ive got a error") and "Refused: Only a person" in q["answer"]
    )
    assert KEY not in _files(ws) + out + err  # not in the ticket, its history, a record or the output
    assert "kept it as api-key" in out and "orch secret env api-key" in out
    said = [h["text"] for h in t["history"] if h["text"].startswith("Kept api-key as a key for this ticket")]
    assert len(said) == 1 and "orch secret env api-key -- <command>" in said[0]  # the helper reads how
    assert keystore.read_profiles(ws)["api-key"]["tickets"] == [t["id"]]  # this ticket's helper only
    assert {k["name"] for k in keystore.list_keys(ws)} == {"api-key"}


def test_a_second_key_gets_its_own_name(ws, run, asked):
    assert run("answer", asked, "q1", KEY, "--by", ME)[0] == 0
    assert run(*_ask(asked, "And the other one?"))[0] == 0
    assert run("answer", asked, "q2", f"here: {OTHER}", "--by", ME)[0] == 0
    assert tickets.load(ws, asked)["questions"][1]["answer"] == "here: [key github-token]"
    assert run(*_ask(asked, "Once more?"))[0] == 0
    assert run("answer", asked, "q3", OTHER, "--by", ME)[0] == 0
    assert tickets.load(ws, asked)["questions"][2]["answer"] == "[key github-token-2]"


@pytest.mark.parametrize(
    "text",
    [
        "password: " + "hunter2" + "Kx9",  # a label and a word: no known make (ORCH-4718)
        "see https://pub.example.org/a/crm/?token=apv_" + "Q7w8" * 6,  # a publish link passes as written
        f"both {KEY} and {OTHER}",  # two different keys: not one key
        "use sk-learn-pipeline-for-the-model",  # plain words with a key's start
        "id " + "AKIA" + "Q7W8E9R0T1Y2U3I4",  # an AWS key id: its secret is a separate value
        "sid " + "SK" + "0a1b2c3d" * 4,  # a Twilio key SID, the same
        "Yes, go on",
    ],
)
def test_every_other_answer_is_saved_as_written(ws, run, asked, text):
    code, out, err = run("answer", asked, "q1", text, "--by", ME)
    assert code == 0, out + err
    assert tickets.load(ws, asked)["questions"][0]["answer"] == tickets.drop_link_keys(text)
    assert keystore.list_keys(ws) == [] and "kept it as" not in out


def test_a_key_the_question_shows_already_stays_as_written(ws, run, asked):
    code, out, err = run(
        "ask", asked, f"Use {OTHER}?", "--option", f"Yes, {OTHER}", "--option", "No", "--recommend", "No",
        "--by", ME,
    )  # fmt: skip
    assert code == 0, out + err
    assert run("answer", asked, "q2", f"Take {OTHER}", "--by", ME)[0] == 0
    assert (
        tickets.load(ws, asked)["questions"][1]["answer"] == f"Take {OTHER}" and keystore.list_keys(ws) == []
    )


def test_a_helpers_answer_keeps_nothing(ws, run, asked):
    assert run("answer", asked, "q1", KEY, "--by", "agent:helper")[0] == 0
    assert keystore.list_keys(ws) == []


def test_no_key_is_left_when_the_answer_is_not_saved(ws, asked, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk")

    monkeypatch.setattr(tickets, "apply_op", boom)
    with pytest.raises(OSError):
        tickets.answer(ws, asked, "q1", KEY, ME, "cli")
    assert keystore.list_keys(ws) == [] and keystore.read_profiles(ws) == {}


def test_the_key_stays_when_the_answer_was_written_before_the_failure(ws, asked, monkeypatch):
    real = tickets.apply_op

    def written_then_boom(*a, **k):
        real(*a, **k)
        raise OSError("later step")

    monkeypatch.setattr(tickets, "apply_op", written_then_boom)
    with pytest.raises(OSError):
        tickets.answer(ws, asked, "q1", KEY, ME, "cli")
    assert {k["name"] for k in keystore.list_keys(ws)} == {"api-key"}


def test_an_answered_question_keeps_no_key(ws, run, asked):
    assert run("answer", asked, "q1", "Yes", "--by", ME)[0] == 0
    assert run("answer", asked, "q1", KEY, "--by", ME)[0] != 0
    assert keystore.list_keys(ws) == []


def test_an_answer_is_saved_as_written_when_the_key_cannot_be_kept(ws, asked, monkeypatch):
    monkeypatch.setattr(keepkey, "keep_answer", lambda *a: False)
    _, q = tickets.answer(ws, asked, "q1", KEY, ME, "cli")
    assert q["answer"] == KEY  # never refused, never lost


def test_secret_add_in_a_helpers_terminal_says_how_a_person_goes_on(ws, run, monkeypatch):
    monkeypatch.setenv("ORCH_RUN", "r_1")
    code, out, err = run("secret", "add", "spare", "--type", "token", "--by", ME, stdin=KEY)
    assert code != 0 and keystore.list_keys(ws) == []
    assert renew.KEY_PERSON_ONLY in out + err
    assert "new terminal window" in err + out and "Keep it as a key" in err + out
    assert "renews a login" not in out + err
