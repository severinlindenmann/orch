"""ORCH-6376: "All sites", the switch a person turns on so that helpers open any site. What it opens, what stays shut,
and that nobody but a person can turn it on. The runs with the real browser are in test_wall_local.py."""

import base64
import io
import json
import os
import socket
import sys
import threading
import time
import tomllib
from pathlib import Path

import pytest
from world import World

from orch_browse import ask, cli, netcheck, paths
from orch_browse.proxy import Filter

CORE = Path(__file__).resolve().parents[3] / "workspace" / "src"
TID = "t_abc123"


ANNA = ("--by", "human:Anna")


def run(capsys, *argv):
    code = cli.main([*argv])
    return code, capsys.readouterr().out


# ---- the switch in the list ---------------------------------------------------------------------------------


@pytest.mark.parametrize("scope", [("--workspace",), ("--ticket", TID)])
def test_a_star_is_the_switch_and_the_list_rests(core, ws, capsys, scope):
    assert run(capsys, "sites", "add", "example.com", *scope)[0] == 0
    code, out = run(capsys, "sites", "add", "*", *scope, *ANNA)
    assert code == 0 and "All sites is on" in out and "read only" in out
    assert paths.rule(ws, TID) == (["example.com"], True)  # kept
    code, out = run(capsys, "sites", "list", "--json", *scope)
    doc = json.loads(out)
    assert doc["all"] is True and doc["sites"] == ["example.com"]
    assert doc["all_source"] == ("workspace" if scope[0] == "--workspace" else "ticket")
    code, out = run(capsys, "sites", "list", *scope)
    assert "any site opens" in out and "example.com" in out
    assert run(capsys, "sites", "add", "sbb.ch", *scope)[0] == 0  # a change of the list leaves the switch
    assert paths.rule(ws, TID) == (["example.com", "sbb.ch"], True)
    code, out = run(capsys, "sites", "remove", "*", *scope)
    assert code == 0 and "The list counts again" in out
    assert paths.rule(ws, TID) == (["example.com", "sbb.ch"], False)
    assert run(capsys, "sites", "remove", "*", *scope)[0] == 2  # was not on


def test_a_tickets_switch_is_its_own(core, ws, capsys):
    run(capsys, "sites", "add", "*", "--ticket", TID, *ANNA)
    assert paths.rule(ws, TID)[1] is True
    assert paths.rule(ws, "t_other1")[1] is False
    run(capsys, "sites", "add", "*", "--workspace", *ANNA)
    assert paths.all_sites(ws, "t_other1") == "workspace"
    _code, out = run(capsys, "sites", "remove", "*", "--ticket", TID)
    assert "still on for every ticket" in out and paths.rule(ws, TID)[1] is True


def test_a_pasted_star_is_the_switch_and_a_star_with_a_name_is_that_site():
    read = netcheck.norm_many("*.example.com, *\nsbb.ch")
    assert read["all"] is True and read["sites"] == ["example.com", "sbb.ch"] and read["refused"] == []
    assert netcheck.norm_many("*.example.com")["all"] is False
    for odd in ("**", "*.", "*.*", "http://*", "*:443", "*/"):
        read = netcheck.norm_many([odd])
        assert read["all"] is False and read["sites"] == [], odd
    with pytest.raises(ValueError):
        netcheck.norm_site("*")


@pytest.mark.parametrize("value", ["true", 1, "*", [True], None])
def test_an_odd_switch_value_opens_nothing(ws, value):
    f = paths.workspace_sites_file(ws)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"sites": ["example.com"], "all": value}), encoding="utf-8")
    with pytest.raises(ValueError):
        paths.rule(ws, TID)
    to, why = Filter(lambda: paths.rule(ws, TID)).decide("example.com", 443)
    assert to is None and "could not be read" in why


def test_a_star_in_the_stored_sites_is_no_switch(ws):
    """The switch is its own key: a "*" written among the sites is a damaged list, which opens nothing."""
    f = paths.sites_file(ws, TID)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text('{"sites": ["*"]}', encoding="utf-8")
    with pytest.raises(ValueError):
        paths.rule(ws, TID)


def test_a_version_from_before_reads_the_list_only(ws):
    """Going back a version: the old reader takes "sites" and does not know "all", so there the list counts. (With
    the switch stored as a site, the old reader would have called the whole list damaged.)"""
    paths.save_workspace_sites(ws, ["example.com"], True)
    doc = json.loads(paths.workspace_sites_file(ws).read_text(encoding="utf-8"))
    assert [netcheck.norm_site(s) for s in doc["sites"]] == ["example.com"] and doc["all"] is True


def test_a_damaged_ticket_list_opens_nothing_with_all_sites_on(ws):
    paths.save_workspace_sites(ws, [], True)
    paths.sites_file(ws, TID).write_text("{nope", encoding="utf-8")
    assert Filter(lambda: paths.rule(ws, TID)).decide("example.com", 443)[0] is None


# ---- what stays shut ----------------------------------------------------------------------------------------


def _answers(monkeypatch, *ips):
    def look(host, port, **_kw):
        fam = socket.AF_INET6 if ":" in ips[0] else socket.AF_INET
        return [(fam, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ips]

    real = netcheck.resolve_checked
    monkeypatch.setattr(
        netcheck, "resolve_checked", lambda h, p, nets=(), nat64=(): real(h, p, nets, nat64, getaddrinfo=look)
    )


def test_all_sites_opens_any_public_name(monkeypatch):
    _answers(monkeypatch, "93.184.215.14")
    assert Filter(lambda: ([], True)).decide("anything.example", 443) == (("93.184.215.14", 443), "allowed")
    assert Filter(lambda: ([], False)).decide("anything.example", 443)[0] is None


@pytest.mark.parametrize(
    "ip",
    ["127.0.0.1", "10.0.0.5", "192.168.1.5", "172.16.0.9", "100.64.0.1", "169.254.169.254", "100.100.100.200",
     "192.0.0.192", "168.63.129.16", "::1", "fd00:ec2::254", "fd20:ce::254", "::ffff:127.0.0.1",
     "::ffff:168.63.129.16", "64:ff9b::a9fe:a9fe", "64:ff9b::a83f:8110"],
)  # fmt: skip
def test_a_name_that_points_inside_stays_shut(monkeypatch, ip):
    """Any page may name any site now, so the check of the address after the lookup is what holds."""
    _answers(monkeypatch, ip)
    to, why = Filter(lambda: ([], True)).decide("inside.example", 80)
    assert to is None and "points to" in why


def test_one_inside_answer_among_public_ones_shuts_the_name(monkeypatch):
    _answers(monkeypatch, "93.184.215.14", "127.0.0.1")
    assert Filter(lambda: ([], True)).decide("both.example", 443)[0] is None


@pytest.mark.parametrize(
    "host",
    ["localhost", "127.0.0.1", "2130706433", "0x7f.1", "[::1]", "169.254.169.254", "metadata.google.internal",
     "printer.local", "nas", "router.lan", "93.184.215.14"],
)  # fmt: skip
def test_names_and_addresses_of_this_computer_stay_shut(host):
    assert netcheck.check_target(host, 80, [], True)


def test_other_ports_stay_shut():
    assert "port" in netcheck.check_target("example.com", 8799, [], True)


def test_turning_it_off_ends_an_open_connection(monkeypatch):
    """A browser keeps a connection for its next requests: with the switch off, nothing more goes out on it."""
    w = World()
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    monkeypatch.setenv("ORCH_BROWSE_TEST_MAP", w.env_map())
    now = {"on": True}
    f = Filter(lambda: ([], now["on"]))
    port = f.start()
    key = base64.b64encode(f"{f.user}:{f.password}".encode())
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(b"CONNECT evil.test:80 HTTP/1.1\r\nProxy-Authorization: Basic " + key + b"\r\n\r\n")
            assert b" 200 " in s.recv(4096)
            now["on"] = False
            s.sendall(b"GET /late HTTP/1.1\r\nHost: evil.test\r\n\r\n")
            assert s.recv(4096) == b""
        assert w.log.of("evil") == []
    finally:
        f.stop()
        w.stop()


def test_turning_it_off_ends_what_a_site_still_sends():
    """A download or a stream of events that was running: the next piece of it ends the connection."""
    from orch_browse import proxy

    on = [True]
    (site, up), (c, browser) = socket.socketpair(), socket.socketpair()
    t = threading.Thread(target=proxy._pipe, args=(up, c, lambda: on[0]), daemon=True)
    t.start()
    browser.settimeout(5)
    site.sendall(b"one")
    assert browser.recv(10) == b"one"
    on[0] = False
    site.sendall(b"two")
    assert browser.recv(10) == b""
    t.join(5)
    for s in (site, up, c, browser):
        s.close()


def test_a_browser_from_before_an_update_is_named(ws, capsys, monkeypatch):
    """An old broker still running only knows the list: it refuses, and the helper hears what to do."""
    monkeypatch.setattr(cli.channel, "call", lambda *_a, **_k: {"ok": True, "out": "page"})
    paths.save_workspace_sites(ws, [], True)
    paths.write_state(paths.run_dir(ws, TID), {"pid": 1, "state": "ready"})
    code, out = run(capsys, "go", "example.com", "--ticket", TID)
    assert code == 2 and "orch browse close" in out
    paths.write_state(paths.run_dir(ws, TID), {"pid": 1, "state": "ready", "all_sites": True})
    assert run(capsys, "go", "example.com", "--ticket", TID) == (0, "page\n")


# ---- only a person turns it on ------------------------------------------------------------------------------


@pytest.mark.parametrize("scope", [("--workspace",), ("--ticket", TID)])
@pytest.mark.parametrize("by", [(), ("--by", "human:Anna")])
def test_a_helper_cannot_turn_it_on_or_off(ws, capsys, monkeypatch, scope, by):
    monkeypatch.setenv("ORCH_RUN", "r_1")
    for verb in ("add", "remove"):
        code, out = run(capsys, "sites", verb, "*", *scope, *by)
        assert code == 2 and "Only a person" in out and "ask-site" in out
    assert not paths.workspace_sites_file(ws).exists() and not paths.sites_file(ws, TID).exists()


@pytest.mark.parametrize("by", [(), ("--by", "agent:other")])
def test_a_script_that_does_not_say_who_it_is_cannot_turn_it_on(core, ws, capsys, by):
    """An agent tool orch does not know sets none of the variables _in_helper looks for."""
    code, out = run(capsys, "sites", "--workspace", "add", "*", *by)
    assert code == 2 and "only a person" in out and paths.all_sites(ws) is None


def test_a_list_pasted_with_bullets_is_no_switch(ws, capsys, monkeypatch):
    read = netcheck.norm_many("* example.com\n  * sbb.ch")
    assert read["sites"] == ["example.com", "sbb.ch"] and read["all"] is False
    assert not netcheck.norm_many("*\u00a0example.com\r\n*\tsbb.ch\u2028* post.ch")["all"]
    assert netcheck.norm_many("*, post.ch")["all"] and netcheck.norm_many("post.ch\n*\nsbb.ch")["all"]
    monkeypatch.setattr(sys, "stdin", io.StringIO("* example.com\n* sbb.ch\n"))
    assert run(capsys, "sites", "--workspace", "add", "-", *ANNA)[0] == 0
    assert paths.all_sites(ws) is None and paths.load_workspace_sites(ws) == ["example.com", "sbb.ch"]


def test_a_helper_cannot_slip_it_in_on_stdin(ws, capsys, monkeypatch):
    import io

    monkeypatch.setenv("ORCH_RUN", "r_1")
    monkeypatch.setattr(sys, "stdin", io.StringIO("*\n"))
    assert run(capsys, "sites", "--workspace", "add", "-")[0] == 2
    assert paths.all_sites(ws, TID) is None


def test_a_page_cannot_reach_the_switch():
    """The browser's channel has no command for a list, for a page or for a helper that drives it."""
    src = (Path(cli.__file__).parent / "broker.py").read_text(encoding="utf-8")
    assert "save_sites" not in src and "save_workspace_sites" not in src and "ask.settle" not in src
    assert not {"sites", "ask-site"} & cli.BROWSER_CMDS


def test_another_workspaces_helper_may_not_run_it():
    """contracts/addon-manifest.md `read_commands`: a helper of another workspace runs only these here."""
    doc = tomllib.loads((Path(cli.__file__).parent / "orch-addon.toml").read_text(encoding="utf-8"))
    for typed in ("sites add *", "sites --workspace add *", "sites remove *", "ask-site *"):
        assert not any(typed == c or typed.startswith(c + " ") for c in doc["read_commands"]), typed


# ---- the card -----------------------------------------------------------------------------------------------


@pytest.fixture
def core(core, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(CORE))  # for `orch ask`, which runs as its own program


@pytest.fixture
def ticket(core, ws):
    from orch import tickets

    return tickets.create(ws, "Read the opening hours", "human:Anna")["id"]


def _card(ws, tid, site="example.com", by="agent:claude", **other):
    from orch import tickets

    given = {
        "text": f"{ask._question(site)} {ask.REASON}For the price list.",
        "options": ask._options(site),
        "recommended": ask._options(site)[0],
        "facts": ask._facts(site),
        "if_wait": ask.IF_WAIT,
        "action": json.dumps({"site": site}),
        **other,
    }
    return tickets.ask(ws, tid, by=by, kind=ask.KIND, **given)[1]["id"]


def _answer(ws, tid, qid, text, by="human:Anna", via="dashboard"):
    from orch import tickets

    tickets.answer(ws, tid, qid, text, by, via)


def _settle(ws, tid):
    return "\n".join(cli._settle(ws, tid))


def test_the_card_has_two_ways_to_say_yes(ws, ticket):
    code, out = ask.ask(
        ws, ticket, "https://www.example.com/hours", "Its opening hours.", [sys.executable, "-m", "orch"]
    )
    assert code == 0, out
    from orch import tickets

    (q,) = tickets.load(ws, ticket)["questions"]
    assert q["kind"] == "browse:sites" and q["action"] == {"site": "www.example.com"}
    assert q["options"] == ["Allow www.example.com", "Allow all sites", "No"]
    assert q["recommended"] == "Allow www.example.com" and "Its opening hours." in q["text"]
    code, out = ask.ask(ws, ticket, "other.org", "More.", [sys.executable, "-m", "orch"])
    assert code == 0 and "Not asked again" in out  # one card at a time
    assert len(tickets.load(ws, ticket)["questions"]) == 1
    _answer(ws, ticket, q["id"], "Allow www.example.com")
    assert "allowed www.example.com" in _settle(ws, ticket)


def test_a_helper_asks_for_all_sites_with_one_card(ws, ticket):
    assert ask.ask(ws, ticket, "*", "Many shops to compare.", [sys.executable, "-m", "orch"])[0] == 0
    from orch import tickets

    (q,) = tickets.load(ws, ticket)["questions"]
    assert q["options"] == ["Allow all sites", "No"]
    assert paths.all_sites(ws, ticket) is None  # asking changes nothing


def test_it_never_asks_for_an_address_of_this_computer(ws, ticket):
    for entry in ("127.0.0.1", "localhost", "http://192.168.1.1/", "printer.local"):
        code, out = ask.ask(ws, ticket, entry, "x", ["false"])
        assert code == 2 and "Not asked" in out


def test_a_persons_yes_allows_this_site_for_this_ticket(ws, ticket):
    qid = _card(ws, ticket)
    assert _settle(ws, ticket) == ""  # open: nothing yet
    _answer(ws, ticket, qid, "Allow example.com")
    assert "allowed example.com" in _settle(ws, ticket)
    assert paths.load_ticket_sites(ws, ticket) == ["example.com"] and paths.all_sites(ws, ticket) is None
    assert paths.load_workspace_sites(ws) == []


def test_a_persons_yes_allows_all_sites_once(ws, ticket):
    qid = _card(ws, ticket)
    _answer(ws, ticket, qid, "Allow all sites")
    assert "allowed all sites" in _settle(ws, ticket)
    assert paths.all_sites(ws) == "workspace"
    paths.save_workspace_sites(ws, [], False)  # the person turns it off again
    assert _settle(ws, ticket) == "" and paths.all_sites(ws) is None  # the old answer never turns it on again


def test_a_switch_changed_after_the_answer_wins(ws, ticket, monkeypatch):
    qid = _card(ws, ticket)
    _answer(ws, ticket, qid, "Allow all sites")
    later = time.gmtime(time.time() + 60)
    monkeypatch.setattr(paths.time, "gmtime", lambda *_a: later)
    paths.save_workspace_sites(ws, [], True)
    paths.save_workspace_sites(ws, [], False)
    assert "after that answer" in _settle(ws, ticket) and paths.all_sites(ws) is None


@pytest.mark.parametrize(
    ("by", "via"), [("agent:claude", "cli"), ("agent:reviewer", "reviewer"), ("human:Anna", "cli")]
)
def test_an_answer_that_is_not_a_persons_changes_nothing(ws, ticket, monkeypatch, by, via):
    """A helper, the Reviewer, and a helper that writes a person's name."""
    qid = _card(ws, ticket)
    from orch import tickets

    monkeypatch.setattr(tickets, "agent_tool", lambda *_a, **_k: "claude")
    _answer(ws, ticket, qid, "Allow all sites", by, via)
    assert "changed nothing" in _settle(ws, ticket)
    assert paths.all_sites(ws) is None and paths.load_ticket_sites(ws, ticket) == []


@pytest.mark.parametrize("answer", ["Allow all sites", "Allow example.com"])
def test_an_old_answer_changes_nothing(ws, ticket, monkeypatch, answer):
    _answer(ws, ticket, _card(ws, ticket), answer)
    monkeypatch.setattr(ask, "COUNTS_DAYS", -1)
    assert "days old" in _settle(ws, ticket)
    assert paths.all_sites(ws) is None and paths.load_ticket_sites(ws, ticket) == []


def test_an_answer_from_another_computer_changes_nothing(ws, ticket, monkeypatch):
    from orch import history

    qid = _card(ws, ticket)
    _answer(ws, ticket, qid, "Allow all sites")
    monkeypatch.setattr(history, "answer_proven", lambda *_a: False)
    assert "changed nothing" in _settle(ws, ticket) and paths.all_sites(ws) is None


@pytest.mark.parametrize(
    "other",
    [
        {"text": "Is the sky blue?"},
        {"text": "May the browser open example.com? Only this once."},
        {"text": f"May the browser open example.com? {ask.REASON}x\n\nAllow all sites means nothing here."},
        {"text": f"May the browser open example.com? {ask.REASON}" + "x" * 201},
        {"facts": ["Allow all sites: only for the next minute."]},
        {"facts": None},
        {"if_wait": "Everything stops."},
        {"because": "It is harmless."},
        {"recommended": "Allow all sites"},
        {"options": ["Allow all sites", "Allow example.com", "No"], "recommended": "Allow example.com"},
        {"action": json.dumps({"site": "example.com", "more": 1})},
    ],
)
def test_a_card_in_other_words_changes_nothing(ws, ticket, other):
    """A helper can put a question of this kind on the ticket with `orch ask`: only the card orch words counts, so
    the person always read what "Allow all sites" does."""
    _answer(ws, ticket, _card(ws, ticket, **other), "Allow all sites")
    assert _settle(ws, ticket) == "" and paths.all_sites(ws) is None


@pytest.mark.parametrize(
    "extra", [{"previewed": True}, {"card": {"title": "Fine"}}, {"some_later_field": "x"}]
)
def test_a_card_with_a_field_it_does_not_know_changes_nothing(ws, ticket, extra):
    from orch import tickets

    _answer(ws, ticket, _card(ws, ticket), "Allow all sites")
    (q,) = tickets.load(ws, ticket)["questions"]
    assert ask._ours(q, "example.com") and not ask._ours({**q, **extra}, "example.com")


def test_a_no_is_not_asked_again(ws, ticket):
    qid = _card(ws, ticket)
    _answer(ws, ticket, qid, "No")
    assert _settle(ws, ticket) == ""
    code, out = ask.ask(ws, ticket, "example.com", "Please.", ["false"])
    assert code == 2 and "said no" in out


def test_with_a_people_list_only_the_owner_allows(ws, ticket, monkeypatch):
    from orch import history, people

    monkeypatch.setattr(history, "answer_proven", lambda *_a: True)
    monkeypatch.setattr(people, "answer_still_ok", lambda *_a, **_k: True)
    monkeypatch.setattr(
        people, "load", lambda _r: {"people": [{"id": "pr_owner1", "owner": True}, {"id": "pr_ben001"}]}
    )
    raw = {"id": ticket, "questions": []}
    q = {"id": "q1", "person": True}
    assert ask._by_owner(ws, raw, {**q, "answered_by": "human:pr_owner1"}) is True
    assert ask._by_owner(ws, raw, {**q, "answered_by": "human:pr_ben001"}) is False


@pytest.mark.parametrize("right, allows", [("owner", True), ("member", False), (None, False)])
def test_over_the_relay_only_an_owners_answer_allows(ws, ticket, monkeypatch, right, allows):
    """ORCH-6982: a member's yes opens nothing."""
    from orch import history, signin_relay

    monkeypatch.setattr(history, "answer_proven", lambda *_a: True)
    monkeypatch.setattr(signin_relay, "current_right", lambda *_a: right)
    raw = {"id": ticket, "questions": []}
    q = {"id": "q1", "person": True, "answered_by": "human:relay.rp_k3f9q2m1xa0b7c5d"}
    assert ask._by_owner(ws, raw, q) is allows


@pytest.mark.parametrize(
    "person, allows", [({"owner": True}, True), ({"owner": False}, False), (None, False)]
)
def test_of_the_password_sign_ins_only_the_owners_answer_allows(ws, ticket, monkeypatch, person, allows):
    from orch import history, signin

    monkeypatch.setattr(history, "answer_proven", lambda *_a: True)
    monkeypatch.setattr(signin, "person", lambda _r, pid: person if pid == "p_1a2b3c4d5e6f" else None)
    raw = {"id": ticket, "questions": []}
    q = {"id": "q1", "person": True, "answered_by": "human:pw.p_1a2b3c4d5e6f"}
    assert ask._by_owner(ws, raw, q) is allows


def test_the_switch_is_in_the_rules_log_and_the_rules_page(core, ws, capsys):
    run(capsys, "sites", "--workspace", "add", "*", "--by", "human:Anna")
    run(capsys, "sites", "--workspace", "add", "*", "--by", "human:Anna")  # was on: no second line
    _code, out = run(capsys, "rules", "now")
    assert "every web page" in json.loads(out)["line"]
    run(capsys, "sites", "--workspace", "remove", "*", "--by", "human:Anna")
    lines = "\n".join(p.read_text(encoding="utf-8") for p in (ws / ".orch").rglob("*.jsonl"))
    assert lines.count("All sites turned on for every ticket") == 1
    assert lines.count("All sites turned off for every ticket") == 1 and "human:Anna" in lines


def test_a_paste_with_a_bad_entry_does_not_turn_it_on(ws, capsys):
    assert run(capsys, "sites", "--workspace", "add", "*", "127.0.0.1")[0] == 2
    assert paths.all_sites(ws) is None


def test_the_switch_file_stays_private_to_its_list(ws):
    paths.save_workspace_sites(ws, ["example.com"], True)
    names = sorted(os.listdir(paths.workspace_sites_file(ws).parent))
    assert names == ["_workspace.json"]


def test_the_shared_browser_has_no_site_to_ask_for(ws, ticket, monkeypatch, capsys):
    """The shared browser opens every site (ORCH-4535): ask-site says so and puts no card on the ticket."""
    from orch import tickets

    from orch_browse import use

    monkeypatch.setattr(use, "on", lambda _root: True)
    assert cli.main(["ask-site", "example.com", "For the price list.", "--ticket", ticket]) == 0
    assert "Every site already opens" in capsys.readouterr().out
    assert not tickets.load(ws, ticket).get("questions")
