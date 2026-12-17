"""ORCH-3022 (owner picked draft A): Keep it as a key on New ticket through the dashboard. A ticket.new refused for
one password or token answers 422 with the short refusal and the offered name in X-Orch-Keep-Key (never the
value); keep_key goes to the core as --keep-key, only from the signed-in person; the Keys row's Remove and Undo
go through the core's profile ticket-remove / ticket-add."""

import json

import pytest

from orch_dashboard import actions

from .test_act import acts, post

SECRET = "Qz7Xp2mK9-vL4zR8sT-Wn5d"  # made up
NOTE = f"Send one order to https://shop.example.com/hook?token={SECRET}"
PLAIN = (
    "The ticket has a password or secret value in its note, so nothing was saved. Remove it and try again."
)


@pytest.fixture
def secret_orch(act_orch):
    """The shared fake orch, answering `ticket new` without --keep-key like the core refuses a secret."""
    real = act_orch.read_text()
    act_orch.write_text(
        real.replace(
            'if a[:2] == ["ticket", "new"] and "--epic" in a:',
            f"""if a[:2] == ["ticket", "new"] and not any(x.startswith("--keep-key") for x in a):
    print(json.dumps({{"error": {PLAIN!r} + " To give a helper ... orch secret add", "code": "secret_in_ticket",
                      "plain": {PLAIN!r}, "keep_name": "shop-hook"}}))
    sys.stderr.write("Refused: x\\\\n")
    sys.exit(2)
if a[:2] == ["ticket", "new"]:
    print(json.dumps({{"ok": True, "id": "t_new0001", "kept_key": "shop-hook"}}))
    sys.exit(0)
if a[:2] == ["ticket", "new"] and "--epic" in a:""",
        )
    )
    return act_orch


def test_the_refusal_names_the_key_never_the_value(act_server, secret_orch):
    code, text, headers = post(act_server, {"op": "ticket.new", "args": {"title": "Shop hook", "note": NOTE}})
    assert code == 422 and headers.get("X-Orch-Keep-Key") == "shop-hook"
    assert text == "The ticket has a password or secret value in its note, so nothing was saved."
    assert SECRET not in text + json.dumps(headers) and "orch secret" not in text


def test_keep_key_is_sent_as_the_core_flag_by_the_signed_in_person_only(ws, secret_orch):
    args = {"title": "Shop hook", "note": NOTE, "keep_key": "shop-hook"}
    with pytest.raises(actions.NeedsPerson):
        actions.run_op(ws, str(secret_orch), "ticket.new", args, session=False)
    assert not [c for c in acts(secret_orch) if c[:2] == ["ticket", "new"]]
    code, _, out = actions.run_op(ws, str(secret_orch), "ticket.new", args, session=True)
    assert code == 200 and out["kept_key"] == "shop-hook"
    new = [c for c in acts(secret_orch) if c[:2] == ["ticket", "new"]]
    assert "--keep-key=shop-hook" in new[-1]


@pytest.mark.parametrize("bad", ["Shop", "-x", "a b", "x" * 33, 5, "", "../x"])
def test_a_bad_key_name_is_refused_before_anything_runs(ws, secret_orch, bad):
    with pytest.raises(actions.BadRequest):
        actions.run_op(
            ws, str(secret_orch), "ticket.new", {"title": "T", "note": NOTE, "keep_key": bad}, True
        )
    assert not [c for c in acts(secret_orch) if c[:2] == ["ticket", "new"]]


def test_keep_key_on_ticket_edit_goes_as_the_core_flag_by_the_person_only(ws, secret_orch):
    """ORCH-4312: a ticket's text refused on edit offers the key too; keep_key goes with the texts."""
    args = {"ticket": "t_abcdef", "note": NOTE, "keep_key": "shop-hook"}
    with pytest.raises(actions.NeedsPerson):
        actions.run_op(ws, str(secret_orch), "ticket.edit", args, session=False)
    argv = actions.build_argv("ticket.edit", args, ws)
    assert "--keep-key=shop-hook" in argv and "--texts-stdin" in argv and SECRET not in " ".join(argv)
    with pytest.raises(actions.BadRequest):  # a key comes with the text that holds it
        actions.build_argv("ticket.edit", {"ticket": "t_abcdef", "owner": "x", "keep_key": "shop-hook"}, ws)
    with pytest.raises(actions.BadRequest):
        actions.build_argv("ticket.edit", {"ticket": "t_abcdef", "note": NOTE, "keep_key": "Bad"}, ws)


def test_an_edit_refusal_carries_the_name(ws):
    out = {
        "error": PLAIN + " To give ...",
        "code": "secret_in_ticket",
        "plain": PLAIN,
        "keep_name": "shop-hook",
    }
    code, text, extra = actions.secret_refusal(out)
    assert code == 422 and extra == {"keep_key": "shop-hook"} and SECRET not in text


EPIC_ARGS = {"title": "Shop", "epic": True}


@pytest.fixture
def no_keys(monkeypatch):
    """An empty key store for the core's checks the page runs before an epic is made (keepkey.take)."""
    from orch import keystore

    monkeypatch.setattr(keystore, "list_keys", lambda root: [])
    monkeypatch.setattr(keystore, "read_profiles", lambda root: {})


def test_an_epic_part_with_a_password_is_refused_before_the_epic_exists(ws, act_orch):
    """ORCH-4312: every part is checked with the core's scanner first; the refusal names the part and offers
    a key for it (keep_part), and nothing is made."""
    steps = [{"title": "Plain part"}, {"title": "Hook part", "note": NOTE}]
    code, text, extra = actions.run_op(ws, str(act_orch), "ticket.new", {**EPIC_ARGS, "steps": steps}, True)
    assert code == 422 and text.startswith("Part 2: ") and "nothing was saved" in text
    assert extra == {"keep_key": "shop-hook", "keep_part": 1} and SECRET not in text
    assert not [c for c in acts(act_orch) if c[:2] == ["ticket", "new"]]


def test_a_long_text_in_a_part_is_checked_too(ws, act_orch):
    long = "x\n" * 900 + NOTE
    steps = [{"title": "Long part", "long_text": long}]
    code, text, extra = actions.run_op(ws, str(act_orch), "ticket.new", {**EPIC_ARGS, "steps": steps}, True)
    assert code == 422 and "its pasted text on line 901" in text and extra["keep_part"] == 0


def test_an_epic_part_may_keep_its_key(ws, act_orch, no_keys):
    steps = [{"title": "Plain part"}, {"title": "Hook part", "note": NOTE, "keep_key": "shop-hook"}]
    with pytest.raises(actions.NeedsPerson):
        actions.run_op(ws, str(act_orch), "ticket.new", {**EPIC_ARGS, "steps": steps}, False)
    code, _, out = actions.run_op(ws, str(act_orch), "ticket.new", {**EPIC_ARGS, "steps": steps}, True)
    assert code == 200, out
    new = [c for c in acts(act_orch) if c[:2] == ["ticket", "new"]]
    assert len(new) == 3 and "--keep-key=shop-hook" in new[2] and not any("--keep-key" in x for x in new[1])


def test_the_epic_itself_may_keep_a_key_with_its_parts(ws, act_orch):
    args = {**EPIC_ARGS, "note": NOTE, "keep_key": "shop-hook", "steps": [{"title": "a"}]}
    code, _, _ = actions.run_op(ws, str(act_orch), "ticket.new", args, True)
    assert code == 200
    new = [c for c in acts(act_orch) if c[:2] == ["ticket", "new"]]
    assert "--keep-key=shop-hook" in new[0] and "--keep-key=shop-hook" not in new[1]


def test_two_parts_never_get_the_same_key_name(ws, act_orch, no_keys):
    steps = [
        {"title": "A", "note": NOTE, "keep_key": "shop-hook"},
        {"title": "B", "note": NOTE.replace("Send", "Try")},
    ]
    code, _, extra = actions.run_op(ws, str(act_orch), "ticket.new", {**EPIC_ARGS, "steps": steps}, True)
    assert code == 422 and extra == {"keep_key": "shop-hook-2", "keep_part": 1}
    steps[1]["keep_key"] = "shop-hook"
    code, text, _ = actions.run_op(ws, str(act_orch), "ticket.new", {**EPIC_ARGS, "steps": steps}, True)
    assert code == 422 and "already a key named shop-hook" in text


def test_the_keys_row_remove_and_undo(ws, act_orch):
    assert actions.build_argv("ticket.key", {"ticket": "t_abcdef", "name": "shop-hook"}, ws)[:5] == [
        "secret", "profile", "ticket-remove", "shop-hook", "t_abcdef",
    ]  # fmt: skip
    assert actions.build_argv("ticket.key", {"ticket": "t_abcdef", "name": "shop-hook", "keep": True}, ws)[
        2
    ] == ("ticket-add")
    for bad in ({"ticket": "t_abcdef", "name": "Shop"}, {"ticket": "x", "name": "a"}, {"ticket": "t_abcdef"}):
        with pytest.raises(actions.BadRequest):
            actions.build_argv("ticket.key", bad, ws)
    assert actions.needs_session("ticket.key")  # not a free op: the signed-in person only


def test_keys_on_a_ticket_are_names_from_the_profiles(ws, monkeypatch):
    from orch import keystore

    from orch_dashboard import data

    monkeypatch.setattr(
        keystore,
        "read_profiles",
        lambda root: {
            "shop-hook": {"tickets": ["t_a00001"]},
            "db": {"tickets": ["t_a00001", "t_b00002"]},
            "x": {},
        },
    )
    from orch import keepkey

    monkeypatch.setattr(  # ORCH-3417: when each key was last used, from the ticket's run record
        keepkey,
        "last_uses",
        lambda root, tid, names: {n: "2026-12-08T10:00:00Z" if n == "db" else None for n in names},
    )
    ts = [
        {"id": "t_a00001"},
        {"id": "t_b00002"},
        {"id": "t_c00003", "keys": ["old"], "key_uses": {"old": None}},
    ]
    data.add_keys(ws, ts)
    assert [t.get("keys") for t in ts] == [["db", "shop-hook"], ["db"], None]
    assert [t.get("key_uses") for t in ts] == [
        {"db": "2026-12-08T10:00:00Z", "shop-hook": None},
        {"db": "2026-12-08T10:00:00Z"},
        None,
    ]

    def broken(root):
        raise ValueError("damaged")

    monkeypatch.setattr(keystore, "read_profiles", broken)
    data.add_keys(ws, ts)  # never fails the page


def test_the_core_keeps_the_long_text_and_the_answer_names_it(ws, act_orch):
    """ORCH-4312: the long text goes on stdin with the other texts; the core keeps it as note.md and the
    answer lists it with the other files."""
    real = act_orch.read_text()
    act_orch.write_text(
        real.replace(
            'if a[:2] == ["ticket", "new"] and "--epic" in a:',
            """if a[:2] == ["ticket", "new"]:
    print(json.dumps({"ok": True, "id": "t_new0001", "long_text_file": "note.md"}))
    sys.exit(0)
if a[:2] == ["ticket", "new"] and "--epic" in a:""",
        )
    )
    long = "x" * 2000
    args = {"title": "T", "long_text": long, "files": [{"name": "a.md", "text": "x"}]}
    code, _, out = actions.run_op(ws, str(act_orch), "ticket.new", args, True)
    assert code == 200 and out["attached"] == {"saved": ["note.md"], "failed": ["a.md"]}
    sent = [json.loads(x) for x in (act_orch.parent / "stdin.jsonl").read_text().splitlines()]
    assert sent[-1]["long_text"] == long
    attach = [c for c in acts(act_orch) if c[:2] == ["ticket", "attach"]]
    assert [c[3] for c in attach] == ["--name=a.md"]  # note.md is not attached by the page any more
