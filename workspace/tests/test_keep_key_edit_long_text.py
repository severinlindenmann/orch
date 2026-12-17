"""ORCH-4312: Keep it as a key on ticket edit and for a long text kept as note.md.
`orch ticket edit --keep-key <name>` keeps the edited text's one password or token as a key for that ticket;
a new ticket's `long_text` (on stdin) is checked for secrets with the other texts, refused or kept as a key,
and the core keeps it as note.md. The value is never in the ticket, its files, its history, the answer or
the output."""

import io
import json

import pytest

from orch import cli, keystore, tickets

SECRET = "Qz7Xp2mK9-vL4zR8sT-Wn5d"  # made-up value, long enough to be stored
NOTE = f"Send one test order to https://shop.example.com/hook?token={SECRET}\nTell me if it shows up."
LONG = (
    "A long pasted text about the shop.\n" * 60
    + f"The hook is https://shop.example.com/hook?token={SECRET}\n"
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
    return root


@pytest.fixture
def run(capsys, monkeypatch):
    def _run(*argv, stdin: bytes = b""):
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(stdin), encoding="utf-8"))
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = e.code
        cap = capsys.readouterr()
        return code, cap.out, cap.err

    return _run


def _texts(**kw) -> bytes:
    return json.dumps(kw).encode()


def _files(ws) -> str:
    return "".join(
        p.read_text(encoding="utf-8", errors="replace") for p in (ws / ".orch").rglob("*") if p.is_file()
    )


def _new(run, title="Test the hook") -> str:
    code, out, err = run("ticket", "new", title, "--json")
    assert code == 0, out + err
    return json.loads(out)["id"]


# ---------------------------------------------------------------- ticket edit


def test_edit_refusal_offers_the_name_never_the_value(ws, run):
    tid = _new(run)
    code, out, err = run("ticket", "edit", tid, "--texts-stdin", "--json", stdin=_texts(note=NOTE))
    assert code == 2 and json.loads(out)["keep_name"] == "shop-hook"
    assert SECRET not in out + err and SECRET not in _files(ws)


def test_edit_keep_key_saves_the_text_and_keeps_the_key_for_this_ticket(ws, run):
    tid = _new(run)
    code, out, err = run(
        "ticket", "edit", tid, "--texts-stdin", "--keep-key", "shop-hook", "--json", stdin=_texts(note=NOTE)
    )
    assert code == 0, out + err
    t = json.loads(out)
    assert t["kept_key"] == "shop-hook" and "token=[key shop-hook]" in t["note"]
    assert SECRET not in out + err and SECRET not in _files(
        ws
    )  # not in the ticket, the history line or the index
    assert keystore.get_value(ws, "shop-hook") == SECRET
    assert keystore.read_profiles(ws)["shop-hook"]["tickets"] == [tid]
    hist = [h.get("text", "") for h in tickets.load(ws, tid)["history"]]
    assert "Kept shop-hook as a key for this ticket." in hist
    assert any(h.startswith("Edited note") and "[key shop-hook]" in h for h in hist)


def test_edit_keep_key_cuts_the_title_too(ws, run):
    tid = _new(run)
    title = f"Call https://shop.example.com/hook?token={SECRET}"
    code, out, _ = run(
        "ticket", "edit", tid, "--texts-stdin", "--keep-key", "shop-hook", "--json", stdin=_texts(title=title)
    )
    assert code == 0 and SECRET not in out
    assert json.loads(out)["title"] == "Call https://shop.example.com/hook?token=[key shop-hook]"


def test_edit_keep_key_refuses_before_anything_is_written(ws, run):
    tid = _new(run)
    keystore.add(ws, "shop-hook", "token", "tok-OLDvalue12345")
    before = tickets.load(ws, tid)["revision"]
    for name, words in (("shop-hook", "already a key named"), ("Bad Name", "lower-case")):
        code, out, err = run(
            "ticket", "edit", tid, "--texts-stdin", "--keep-key", name, stdin=_texts(note=NOTE)
        )
        assert code == 2 and words in out + err and SECRET not in out + err
    code, out, err = run(
        "ticket", "edit", tid, "--texts-stdin", "--keep-key", "shop-x", stdin=_texts(note="nothing secret")
    )
    assert code == 2 and "could not find one password or token" in out + err
    assert tickets.load(ws, tid)["revision"] == before
    assert keystore.get_value(ws, "shop-hook") == "tok-OLDvalue12345"


def test_a_helper_cannot_keep_a_key_on_edit(ws, run, monkeypatch):
    tid = _new(run)
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out, err = run(
        "ticket",
        "edit",
        tid,
        "--texts-stdin",
        "--keep-key",
        "shop-hook",
        "--by",
        "agent:x",
        stdin=_texts(note=NOTE),
    )
    assert code == 2 and SECRET not in out + err
    assert "shop-hook" not in {k["name"] for k in keystore.list_keys(ws)}
    assert SECRET not in (tickets.load(ws, tid).get("note") or "")


# ---------------------------------------------------------------- a long text kept as note.md


def test_a_long_text_is_kept_as_note_md_by_the_core(ws, run):
    clean = "A long pasted text about the shop.\n" * 60
    code, out, err = run(
        "ticket", "new", "--texts-stdin", "--json", stdin=_texts(title="Shop", long_text=clean)
    )
    assert code == 0, out + err
    t = json.loads(out)
    assert t["long_text_file"] == "note.md"
    assert (ws / ".orch" / "tickets" / t["id"] / "artifacts" / "note.md").read_text(encoding="utf-8") == clean
    assert tickets.load(ws, t["id"])["request"]["files"] == ["note.md"]


def test_a_secret_in_the_long_text_is_refused_with_an_offer(ws, run):
    code, out, err = run(
        "ticket", "new", "--texts-stdin", "--json", stdin=_texts(title="Shop", long_text=LONG)
    )
    assert code == 2, out + err
    answer = json.loads(out)
    assert answer["keep_name"] == "shop-hook" and "in its pasted text on line 61" in answer["plain"]
    assert SECRET not in out + err
    assert not list((ws / ".orch" / "tickets").glob("t_*.json"))  # nothing was made


def test_keep_key_cuts_the_long_text(ws, run):
    code, out, err = run(
        "ticket",
        "new",
        "--texts-stdin",
        "--keep-key",
        "shop-hook",
        "--json",
        stdin=_texts(title="Shop", long_text=LONG),
    )
    assert code == 0, out + err
    t = json.loads(out)
    kept = (ws / ".orch" / "tickets" / t["id"] / "artifacts" / "note.md").read_text(encoding="utf-8")
    assert "token=[key shop-hook]\n" in kept and SECRET not in kept
    assert SECRET not in out + err and SECRET not in _files(ws)
    assert keystore.get_value(ws, "shop-hook") == SECRET
    assert keystore.read_profiles(ws)["shop-hook"]["tickets"] == [t["id"]]


def test_the_same_value_in_the_title_and_the_long_text_is_one_key(ws, run):
    title = f"Call https://shop.example.com/hook?token={SECRET}"
    code, out, _ = run(
        "ticket",
        "new",
        "--texts-stdin",
        "--keep-key",
        "shop-hook",
        "--json",
        stdin=_texts(title=title, long_text=LONG),
    )
    assert code == 0 and SECRET not in out and SECRET not in _files(ws)


def test_long_text_is_for_new_tickets_and_has_a_limit(ws, run):
    tid = _new(run)
    code, out, err = run("ticket", "edit", tid, "--texts-stdin", stdin=_texts(long_text="x"))
    assert code == 2 and "only texts for title" in out + err
    code, out, err = run(
        "ticket", "new", "--texts-stdin", stdin=_texts(title="T", long_text="x" * (tickets.LONG_TEXT_MAX + 1))
    )
    assert code == 2 and "at most 500000 characters" in out + err
