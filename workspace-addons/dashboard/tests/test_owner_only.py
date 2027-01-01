"""ORCH-4980: a person signed in under their own name who is not the owner works on tickets; everything that runs a
command or changes helpers, add-ons, relay, publish, updates or settings is the owner's alone, whichever way the owner
signed in (the sign-in link, their own password or the relay)."""

import json
import os
import subprocess
import sys

import pytest

pytest.importorskip("orch")

from orch import pagelaunch, pagesession

from orch_dashboard import actions, tokenlogin

from .test_token_login import _relay_signin, live, req  # noqa: F401  (live is a fixture)

# Ops the server itself runs (never in actions.OPS)
SERVER_OPS = {
    "update.start",
    "dashboard.restart",
    "tools.update",
    "addon.add",
    "addon.link",
    "app.env.set",
    "link.connect",
    "link.share",
    "link.upload",
    "logins.code",
    "logins.replace",
    "relay.connect",
    "relay.web_app",
    "reach.add",
    "reach.check",
    "reach.code",
    "reach.allow",
    "reach.end",
    "reach.ok",
    "reach.remove",
    "spare.add",
    "spare.off",
    "spare.on",
    "spare.remove",
    "spare.use",
    "update.note.dismiss",
    "update.check.dismiss",
}
OWNERS = sorted((set(actions.OPS) | SERVER_OPS) - actions.EVERYONE_OPS - {"addon.act"})
# Ops the owner's own password or relay sign-in never had: only the sign-in link's session (ORCH-1486, 4190, 4320);
# addon.link without `do` counts as one from a link, its made-here half has its own test (ORCH-5304)
LINK_ONLY = {op for op in OWNERS if op.startswith("people.")} | {"relay.web_app", "addon.link"}
TERM = {
    "/api/term/input": {"ticket": "t_abc123", "data": "!id\r"},
    "/api/term/keys": {"ticket": "t_abc123", "items": [{"text": "!id"}]},
    "/api/term/confirm": {"ticket": "t_abc123", "answer": "yes", "digest": "a" * 64},
    "/api/term/typing": {"ticket": "t_abc123", "page": "p", "on": True},
}


def _password(monkeypatch, owner):
    """A password sign-in as orch.dashlogin keeps it; the person's record says whether they are the owner."""
    from orch import personid, signin

    cookie, page = _relay_signin(monkeypatch, "member")
    before = tokenlogin.current

    def current(h, need_page=True):
        tok = before(h, need_page=need_page)
        return {**tok, "door": "password", "person": "p_abcdefgh"} if tok else None

    monkeypatch.setattr(tokenlogin, "current", current)
    monkeypatch.setattr(signin, "person", lambda root, pid: {"id": pid, "name": "Anna", "owner": owner})
    monkeypatch.setattr(personid, "signin_label", lambda door, pid: f"pw.{pid}")
    return cookie, page


def _link(root, port):
    host = f"127.0.0.1:{port}"
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, body = req(port, "POST", "/session", {"token": tok}, host=host, https=False)
    assert st == 200
    return {"host": host, "https": False, "cookie": ck.split(";")[0], "page": json.loads(body)["secret"]}


def test_the_rule_covers_what_the_owner_named():
    named = {
        *("config.agent.add", "config.agent.test", "copies.set", "config.permissions", "card.run"),
        *(
            "checks.approve",
            "private.allow",
            "askwhen.set",
            "prooflist.set",
            "setting.set",
            "relay.connect",
            "link.connect",
        ),
        *("addon.add", "addon.set", "addon.uninstall", "update.start", "tools.update", "dashboard.restart"),
        *("logins.replace", "ticket.key", "config.agent", "workflow.set", "update.auto", "app.set"),
    }
    assert named <= set(OWNERS)
    # nothing in the list that does not exist (a typo would silently be the owner's)
    assert actions.EVERYONE_OPS <= set(actions.OPS) | {
        *("inbox.drop", "ticket.seen", "session.pin", "session.name", "person.set", "person.add"),
    }


@pytest.mark.parametrize("door", ["relay", "password"])
def test_another_person_is_refused_every_owner_op_and_nothing_runs(live, monkeypatch, door):  # noqa: F811
    _root, start, calls = live
    port = start()
    cookie, page = (
        _relay_signin(monkeypatch, "member") if door == "relay" else _password(monkeypatch, owner=False)
    )
    for op in OWNERS:
        for key in (page, None):  # with the page key, and with the cookie alone
            st, _, body = req(port, "POST", "/api/act", {"op": op, "args": {}}, cookie=cookie, page=key)
            text = body.decode()
            assert st == 403 and text.startswith("Only the owner"), (op, st, text)
    assert not calls


@pytest.mark.parametrize("door", ["link", "relay", "password"])
def test_the_owner_is_never_refused_by_the_rule(live, monkeypatch, door):  # noqa: F811
    root, start, _calls = live
    port = start()
    ran = []
    monkeypatch.setattr(
        actions,
        "run_op",
        lambda r, b, op, args, session=False: (ran.append((op, session)), (422, "ran", None))[1],
    )
    if door == "link":
        kw = _link(root, port)
    else:
        c, p = _relay_signin(monkeypatch, "owner") if door == "relay" else _password(monkeypatch, owner=True)
        kw = {"cookie": c, "page": p}
    ops = [op for op in OWNERS if op in actions.OPS and (door == "link" or op not in LINK_ONLY)]
    for op in ops:
        st, _, body = req(port, "POST", "/api/act", {"op": op, "args": {}}, **kw)
        assert (st, body) == (422, b"ran"), (op, st, body)
    assert ran == [(op, True) for op in ops]


ADDON_DO = {
    "own_read": {"name": "printer"},
    "own_on": {"name": "printer", "expect": "c" * 64},
    "read": {"link": "https://example.org/a.git"},
    "add": {"link": "https://example.org/a.git", "name": "printer", "commit": "a" * 40, "expect": "c" * 64},
    "look": {"name": "printer"},
    "update": {"name": "printer", "expect": "c" * 64},
    "back": {"name": "printer"},
}


@pytest.mark.parametrize("who", ["link", "relay-owner", "password-owner", "relay-member", "password-member"])
def test_made_here_is_the_owners_on_any_sign_in_and_a_link_only_the_sign_in_links(live, monkeypatch, who):  # noqa: F811
    """ORCH-5304: one op, two rules. Both walls (the server's and run_op's) are the real ones here."""
    root, start, _calls = live
    port = start()
    assert set(ADDON_DO) == set(actions.ADDON_LINK_DO)
    ran = []
    monkeypatch.setattr(
        actions,
        "addon_link",
        lambda r, b, args, session: (ran.append((args["do"], session)), (422, "ran", None))[1],
    )
    door, _, right = who.partition("-")
    if door == "link":
        kw = _link(root, port)
    else:
        c, p = (
            _relay_signin(monkeypatch, right)
            if door == "relay"
            else _password(monkeypatch, owner=right == "owner")
        )
        kw = {"cookie": c, "page": p}
    may = set(ADDON_DO) if door == "link" else set(actions.ADDON_OWN_DO) if right == "owner" else set()
    for do, more in ADDON_DO.items():
        ran.clear()
        body = {"op": "addon.link", "args": {"do": do, **more}}
        st, _, text = req(port, "POST", "/api/act", body, **kw)
        if do in may:
            assert (st, text, ran) == (422, b"ran", [(do, True)]), (who, do, st, text)
            if door != "link":  # the cookie alone, without the page key, turns nothing on
                assert req(port, "POST", "/api/act", body, cookie=kw["cookie"])[0] == 403 and len(ran) == 1
        else:
            why = (
                actions.ADDON_OWN_OWNER_ONLY if do in actions.ADDON_OWN_DO else actions.ADDON_LINK_OWNER_ONLY
            )
            assert (st, text.decode(), ran) == (403, why, []), (who, do, st, text)


@pytest.mark.parametrize(
    "args", [None, [], {}, {"do": None}, {"do": ["own_on"]}, {"do": "own_on "}, {"do": "new"}]
)
def test_an_add_on_click_that_is_not_plainly_made_here_needs_the_sign_in_link(args):
    assert actions.addon_link_refusal(args, link=False, owner=True) == actions.ADDON_LINK_OWNER_ONLY


@pytest.mark.parametrize("path", sorted(TERM))
def test_typing_and_the_helpers_prompt_are_the_owners(live, monkeypatch, path):  # noqa: F811
    from orch_dashboard import server, termbridge, termsession

    _root, start, _calls = live
    port = start()
    hit = []
    monkeypatch.setattr(server, "_typing_allowed", lambda root, plain=False: True)
    for mod, name in (
        (termbridge, "type_text"),
        (termbridge, "claim"),
        (termsession, "keys"),
        (termsession, "answer"),
    ):
        monkeypatch.setattr(mod, name, lambda *a, **k: (hit.append(1), (200, "{}"))[1])
    cookie, page = _relay_signin(monkeypatch, "member")
    st, _, body = req(port, "POST", path, TERM[path], cookie=cookie, page=page)
    assert st == 403 and body.startswith(b"Only the owner can type") and not hit, (st, body)
    cookie, page = _relay_signin(monkeypatch, "owner")
    st, _, body = req(port, "POST", path, TERM[path], cookie=cookie, page=page)
    assert st == 200 and hit == [1], (st, body)
    st, _, body = req(port, "POST", path, TERM[path], **_link(_root, port))
    assert st == 200 and hit == [1, 1], (st, body)


BROWSE = {
    "/api/browse/take": {"ticket": "t_abc123", "generation": 1, "page": "p", "epoch": 1, "action": "take"},
    "/api/browse/input": {
        "ticket": "t_abc123",
        "generation": 1,
        "page": "p",
        "epoch": 1,
        "w": 9,
        "h": 9,
        "events": [],
    },
    "/api/browse/send": {"ticket": "t_abc123", "generation": 1, "page": "p", "epoch": 1, "site": ""},
    "/api/browse/open": {"address": "https://example.com"},
    "/api/browse/locked": {"on": True},
    "/api/browse/sites": {"scope": "workspace", "ticket": "", "add": "a.ch", "remove": "", "check": False},
}


@pytest.mark.parametrize("path", sorted(BROWSE))
def test_a_browser_on_this_computer_is_the_owners(live, monkeypatch, path):  # noqa: F811
    from orch_dashboard import browseview

    _root, start, _calls = live
    port = start()
    hit = []
    for name in ("person", "open_own", "sites_change", "locked_change"):
        monkeypatch.setattr(browseview, name, lambda *a, **k: (hit.append(1), (200, "{}"))[1])
    cookie, page = _relay_signin(monkeypatch, "member")
    st, _, body = req(port, "POST", path, BROWSE[path], cookie=cookie, page=page)
    assert st == 403 and body.startswith(b"Only the owner can") and not hit, (st, body)
    cookie, page = _relay_signin(monkeypatch, "owner")
    st, _, body = req(port, "POST", path, BROWSE[path], cookie=cookie, page=page)
    assert st == 200 and hit == [1], (st, body)


def test_another_person_still_works_on_tickets(live, monkeypatch):  # noqa: F811
    _root, start, calls = live
    port = start()
    cookie, page = _relay_signin(monkeypatch, "member")
    for op, args in (
        ("log", {"ticket": "t_abc123", "text": "hello"}),
        ("run.start", {"ticket": "t_abc123"}),
        ("session.new", {"kind": "empty"}),
    ):
        calls.clear()
        st, _, body = req(port, "POST", "/api/act", {"op": op, "args": args}, cookie=cookie, page=page)
        assert b"Only the owner" not in body and calls, (op, st, body)
        assert any("human:relay.rp_sev01" in argv for argv in calls), (op, calls)


@pytest.mark.parametrize(
    "op, args, ok",
    [
        ("session.new", {"kind": "terminal"}, False),
        ("session.new", {"kind": "empty"}, True),
        ("addon.act", {"addon": "services", "verb": "start", "target": "x"}, False),
        ("addon.act", {"addon": "automation", "verb": "allow-script", "target": "x"}, False),
        ("addon.act", {"addon": "factory", "verb": "start", "target": "x"}, False),
        ("addon.act", {"addon": "services", "verb": "list", "target": "services"}, True),
        ("addon.act", {"addon": ["services"], "verb": "list"}, False),
        ("addon.act", None, False),
        ("something.new", {}, False),
    ],
)
def test_what_depends_on_the_arguments(op, args, ok):
    assert actions.everyone_may(op, args) is ok


@pytest.mark.parametrize("op", ["session.new", "session.end", "session.bind", "session.unbind"])
def test_the_plain_terminal_named_by_its_id_is_the_owners(live, op):  # noqa: F811
    """kind says "empty", the id is the terminal's: the core goes by the id, so the rule does too."""
    from orch import tickets

    root, _start, _calls = live
    shell = tickets.ensure_session(root, "terminal", "human:t")
    empty = tickets.ensure_session(root, "empty", "human:t")
    args = {"kind": "empty", "session": shell}
    assert actions.everyone_may(op, args, root) is False
    assert actions.everyone_may(op, {**args, "session": empty}, root) is True
    tok = actions.REQUEST_PERSON.set("relay.rp_sev01")
    try:
        with pytest.raises(actions.NeedsPerson, match="Only the owner"):
            actions.run_op(root, pagesession.SELF, op, args, session=True)
    finally:
        actions.REQUEST_PERSON.reset(tok)


def test_run_op_is_a_second_wall(tmp_path):
    tok = actions.REQUEST_PERSON.set("relay.rp_sev01")
    try:
        for op in OWNERS:
            with pytest.raises(actions.NeedsPerson, match="Only the owner"):
                actions.run_op(tmp_path, pagesession.SELF, op, {}, session=True)
    finally:
        actions.REQUEST_PERSON.reset(tok)


def test_another_person_gets_no_grant_to_raise_a_permission_mode(live):  # noqa: F811
    from orch import renew

    root, _start, _calls = live
    tok = actions.REQUEST_PERSON.set("relay.rp_sev01")
    try:
        env, fds = actions._person_env(root, pagesession.SELF, "session.new", True)
        assert renew.GRANT_ENV not in env and fds == ()
    finally:
        actions.REQUEST_PERSON.reset(tok)


def test_session_me_lists_what_another_person_may_do(live, monkeypatch):  # noqa: F811
    _root, start, _calls = live
    port = start()
    for right in ("owner", "member"):
        cookie, page = _relay_signin(monkeypatch, right)
        st, _, body = req(port, "GET", "/session/me", cookie=cookie, page=page)
        me = json.loads(body)
        assert st == 200
        if right == "owner":
            assert "may" not in me
        else:
            assert me["may"]["ops"] == sorted(actions.EVERYONE_OPS)
            assert ["services", "list"] in me["may"]["acts"] and me["may"]["why"] == actions.OWNER_ONLY


@pytest.mark.parametrize("right", ["member", "owner"])
def test_another_person_signs_out_only_their_own_devices(live, monkeypatch, right):  # noqa: F811
    from orch import dashlogin

    root, start, _calls = live
    port = start()
    link = _link(root, port)
    cookie, page = _relay_signin(monkeypatch, right)
    st, _, body = req(port, "GET", "/session/list", cookie=cookie, page=page)
    assert st == 200
    owners = [r["sid"] for r in dashlogin.list_sessions(root) if r["door"] == "link"]
    assert owners
    shown = {r["sid"] for r in json.loads(body)["sessions"]}
    assert set(owners) <= shown if right == "owner" else not set(owners) & shown
    if right == "owner":
        return
    st, _, body = req(port, "POST", "/session/end", {"sid": owners[0]}, cookie=cookie, page=page)
    assert st == 403 and body.startswith(b"Only the owner can")
    req(port, "POST", "/session/end", {"all": True}, cookie=cookie, page=page)
    assert owners[0] in {r["sid"] for r in dashlogin.list_sessions(root)}
    assert req(port, "GET", "/session/list", **link)[0] == 200  # the owner is still in


def _cards(root):
    """A ticket with a helper's own question, a card orch made that acts on the setup, and a made card that is a
    ticket's own field."""
    from orch import tickets

    tid = tickets.create(root, "Cards", "human:t")["id"]
    ids = {}
    for name, kind, by in (
        ("plain", None, "agent:claude"),
        ("setup", "update:request", "agent:claude"),
        ("field", "wait:start-when", "agent:helper-watcher"),
        ("program", None, "agent:release-keeper"),  # "Deploy it to production now?" has no kind
        ("person", None, "human:t"),
    ):
        _, q = tickets.ask(root, tid, f"{name}?", ["Yes", "No"], None, by, kind=kind)
        ids[name] = q["id"]
    return tid, ids


CARD_ARGS = {
    "answer": lambda tid, q: {"ticket": tid, "question": q, "answer": "Yes", "digest": "a" * 64},
    "review.answer": lambda tid, q: {"ticket": tid, "key": q, "verdict": "ok", "digest": "a" * 64},
    "question.discard": lambda tid, q: {"ticket": tid, "question": q, "digest": "a" * 64},
}


@pytest.mark.parametrize("op", sorted(CARD_ARGS))
def test_a_card_that_changes_the_setup_is_the_owners(live, op):  # noqa: F811
    """ORCH-5001: Update now, Always allow or Turn on a rule through a card is the same change as its button."""
    root, _start, _calls = live
    tid, ids = _cards(root)
    args = CARD_ARGS[op]
    assert actions.everyone_may(op, args(tid, ids["plain"]), root) is True
    assert actions.everyone_may(op, args(tid, ids["field"]), root) is True
    assert actions.everyone_may(op, args(tid, ids["person"]), root) is True
    assert actions.everyone_may(op, args(tid, ids["setup"]), root) is False
    assert actions.everyone_may(op, args(tid, ids["program"]), root) is False, (
        "a card one of orch's programs asked"
    )
    assert actions.everyone_may(op, args(tid, "q99"), root) is False, "a card that cannot be read"
    assert actions.everyone_may(op, args("t_nosuch1", "q1"), root) is False
    assert actions.everyone_may(op, args(tid, ids["setup"])) is False, "no workspace to look it up in"
    assert actions.everyone_may("review.answer", {"ticket": tid, "key": "review", "verdict": "ok"}, root)
    tok = actions.REQUEST_PERSON.set("relay.rp_sev01")
    try:
        with pytest.raises(actions.NeedsPerson, match="Only the owner can answer this card"):
            actions.run_op(root, pagesession.SELF, op, args(tid, ids["setup"]), session=True)
    finally:
        actions.REQUEST_PERSON.reset(tok)


@pytest.mark.parametrize("door", ["relay", "password"])
def test_another_person_answers_a_helpers_question_but_no_setup_card(live, monkeypatch, door):  # noqa: F811
    root, start, calls = live
    tid, ids = _cards(root)
    port = start()
    cookie, page = (
        _relay_signin(monkeypatch, "member") if door == "relay" else _password(monkeypatch, owner=False)
    )
    for op, args in CARD_ARGS.items():
        body = {"op": op, "args": args(tid, ids["setup"])}
        for key in (page, None):
            st, _, text = req(port, "POST", "/api/act", body, cookie=cookie, page=key)
            assert st == 403 and text.startswith(b"Only the owner can answer this card"), (op, st, text)
    assert not calls
    body = {"op": "answer", "args": CARD_ARGS["answer"](tid, ids["plain"])}
    st, _, text = req(port, "POST", "/api/act", body, cookie=cookie, page=page)
    assert b"Only the owner" not in text and any("answer" in argv for argv in calls), (st, text)


@pytest.mark.parametrize("door", ["link", "relay", "password"])
def test_the_owner_answers_every_card(live, monkeypatch, door):  # noqa: F811
    root, start, calls = live
    tid, ids = _cards(root)
    port = start()
    if door == "link":
        kw = _link(root, port)
    else:
        c, p = _relay_signin(monkeypatch, "owner") if door == "relay" else _password(monkeypatch, owner=True)
        kw = {"cookie": c, "page": p}
    body = {"op": "answer", "args": CARD_ARGS["answer"](tid, ids["setup"])}
    st, _, text = req(port, "POST", "/api/act", body, **kw)
    assert b"Only the owner" not in text and any("answer" in argv for argv in calls), (st, text)


# ---- #7023: the owner's own sign-in changes what the Manager may do; nobody else's does ----

MANAGER_SETS = {
    "manager.limit": ({"dollars": 4}, "limit"),
    "manager.may": ({"task": "questions", "level": "ask"}, "task_questions"),
    "manager.always": ({"line": "del", "on": False}, "always"),
}


@pytest.mark.parametrize("op", sorted(MANAGER_SETS))
@pytest.mark.parametrize("door,right", [("relay", "owner"), ("password", "owner"), ("relay", "member")])
def test_the_owner_sets_the_manager_from_their_own_sign_in(live, monkeypatch, op, door, right):  # noqa: F811
    """The people list is on and the orch command really runs: its own check says who the owner is."""
    from orch import addons, config, people, signin

    root, start, _calls = live
    path = os.pathsep.join(p for p in sys.path if p)
    # the child gets the test's account home too: a runner's temp folder is outside its real one
    core = (
        "import sys, pathlib; from orch import addons, cli; "
        f"addons.real_home = lambda: pathlib.Path({str(addons.real_home())!r}); sys.exit(cli.main(sys.argv[1:]))"
    )

    def real(argv, **k):
        """The page's own words and environment; only how the core is found differs (it is not installed here)."""
        words = argv[argv.index("manager") :]
        k["env"] = {**k["env"], "PYTHONPATH": path}
        k.pop("check", None)
        return subprocess.run([sys.executable, "-c", core, *words], check=False, **k)

    monkeypatch.setattr(actions, "_run", real)
    people.turn_on(root, "Severin", by="human:t")
    monkeypatch.setattr(signin, "person", lambda r, pid: {"name": "Sev", "owner": True})
    port = start()
    args, key = MANAGER_SETS[op]
    person = "rp_sev01" if door == "relay" else "p_1a2b3c4d5e6f"
    cookie, page = _relay_signin(monkeypatch, right, door=door, person=person)
    st, _, body = req(port, "POST", "/api/act", {"op": op, "args": args}, cookie=cookie, page=page)
    table = config.read(root).get("manager") or {}
    if right == "owner":
        assert st == 200, body
        assert any(k.startswith(key) for k in table), table
    else:
        assert st == 403 and b"Only the owner" in body and not table
