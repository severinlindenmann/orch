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


def test_keep_key_is_not_for_an_epic(ws, secret_orch):
    with pytest.raises(actions.BadRequest):
        actions.run_op(
            ws,
            str(secret_orch),
            "ticket.new",
            {"title": "T", "keep_key": "shop-hook", "steps": [{"title": "a"}]},
            True,
        )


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
