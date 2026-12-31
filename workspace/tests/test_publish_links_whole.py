"""ORCH-6867 (owner, 31 Dec 2026: "the link is cutoff how can we make sure this never happens again,
convenience before security please"): a publish link opens wherever the person reads it. The ticket file
still keeps it without its key (R5.1); every key below is made up."""

import io
import json
import time

import pytest
from test_no_password_check_in_chat import conn  # noqa: F401 - a workspace with one paired phone
from test_ticket_view import APP_TOKEN, FILE_KEY, PUB, _shared

from orch import askwhen, linkkeys, net, onesend, phone_view, secretrun, tickets, workrules

OWN = f"{PUB}/f/AbCdEf12"
THEIRS = "https://share.example/f/f_theirs01"
THEIR_KEY = "Tt0123456789abcdefghijklmnopqrstuvwxyzABCDE"
THEIR_APP, THEIR_TOKEN = "https://share.example/a/crm/", "apv_" + "Q7w8" * 6
SHAPES = [
    "{}",
    "Overview: {}",
    "Overview:{}",
    "**Overview:** {}",
    "**{}**",
    "`{}`",
    "[Overview]({})",
    "[Q3 report v1.pdf]({}) is ready",
    "[Overview](<{}>)",
    "[{}]({})",
    "[Übersicht]({})",
    "[Fertig?]({}), [a/b]({})",
    "Übersicht:{}",
    "Link={}",
    "| Plan | {} |",
    "- {}\n- next",
    "See ({}).",
    "Two: {} and {}",
]


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize(
    "link",
    [
        f"{OWN}#k={FILE_KEY}",
        f"{PUB}/a/board/?token={APP_TOKEN}",
        f"{THEIRS}#k={THEIR_KEY}",
        f"{THEIR_APP}?token={THEIR_TOKEN}",
    ],
    ids=["own file", "own app", "their file", "their app"],
)
def test_a_saved_link_is_read_whole_in_every_shape(proj, new_ticket, shape, link):
    _shared(proj)
    text = shape.replace("{}", link)
    t = tickets.load(proj, new_ticket("Trip"))
    t["summary"] = text
    tickets.write(proj, t)
    raw = tickets.ticket_path(proj, t["id"]).read_text("utf-8")
    assert not any(k in raw for k in (FILE_KEY, APP_TOKEN, THEIR_KEY, THEIR_TOKEN))
    assert phone_view.whole_links(proj, tickets.load(proj, t["id"]))["summary"] == text


@pytest.mark.parametrize(
    "before",
    [
        "https://evil.example/?u=",
        "https://evil.example/?u=(",
        "https://evil.example/?x=](",
        "[a](https://evil.example/?x=](",
        "[a](https://evil.example/",
        "[evil.example/x](",
        "[evil.example?u=](",
        "[https://evil.example/](",
        "[https://evil.example/?u=[a](",
        "https://evil.example/?u=[a](",
        "evil.example/?u=[a](",
        "[//evil.example](",
        "evil.example/?u=",
        "[evil\u3002example/x](",
        "[evil\uff0eexample/x](",
        "evil.example/?u=",
        "evil.example/](",
        "https://evil.example/?a:",
        "//evil.example/:",
        "https:",
        "https://user@",
        "x",
        "Overview\u00a0",
        "Overview:\u200b",
        "[Overview]\u2028(",
    ],
)
@pytest.mark.parametrize("own", [f"{OWN}#k=…", f"{PUB}/a/board/?token=…", f"{THEIRS}#k=…"])
def test_no_key_goes_into_another_address(proj, before, own):
    _shared(proj)
    linkkeys.learn(proj, [f"{THEIRS}#k={THEIR_KEY}"])
    assert phone_view.whole_links(proj, before + own) == before + own


def test_a_link_cut_inside_its_key_is_whole_again(proj):
    _shared(proj)
    assert phone_view.whole_links(proj, f"Page: {OWN}#k={FILE_KEY[:9]}…") == f"Page: {OWN}#k={FILE_KEY}"


def test_another_workspaces_key_stays_with_its_own_address(proj):
    _shared(proj)
    linkkeys.learn(proj, [f"see {THEIRS}#k={THEIR_KEY}", f"{OWN}#k={'B' * 43}"])
    for other in (
        "https://evil.example/f/f_theirs01#k=…",
        f"{PUB}/f/f_theirs01#k=…",
        "http://share.example/f/f_theirs01#k=…",
    ):
        assert phone_view.whole_links(proj, f"see {other}") == f"see {other}"  # fmt: skip
    # nobody can replace the key of a file this workspace shared itself
    assert phone_view.whole_links(proj, f"see {OWN}#k=…") == f"see {OWN}#k={FILE_KEY}"
    kept = net.secrets_dir(proj) / "files" / "seen-links.json"
    assert THEIR_KEY in kept.read_text("utf-8")
    hidden = secretrun.record_writer(proj).hider.hide_text(f"open {THEIRS}#k={THEIR_KEY}")
    assert THEIR_KEY not in hidden  # a run record hides it like an own one


def test_a_later_wrong_link_never_replaces_a_good_key(proj):
    linkkeys.learn(proj, [f"{THEIRS}#k={THEIR_KEY}"])
    linkkeys.learn(proj, [f"{THEIRS}#k={THEIR_KEY[:-1]}X"])
    assert phone_view.whole_links(proj, f"See {THEIRS}#k=…") == f"See {THEIRS}#k={THEIR_KEY}"
    linkkeys.learn(proj, [f"{THEIR_APP}?token={THEIR_TOKEN}"])
    linkkeys.learn(proj, [f"{THEIR_APP}?token={THEIR_TOKEN}new"])  # a renewed token counts
    assert phone_view.whole_links(proj, f"See {THEIR_APP}?token=…").endswith(f"{THEIR_TOKEN}new")


def test_a_link_in_underscores_is_kept(proj):
    linkkeys.learn(proj, [f"_{THEIRS}#k={THEIR_KEY}_"])
    assert linkkeys.values(proj) == [THEIR_KEY]


def test_many_links_in_one_long_text_stay_quick(proj):
    _shared(proj)
    started = time.monotonic()
    phone_view.whole_links(proj, f"{OWN}#k=… and some words that follow it here\n" * 10_000)
    phone_view.whole_links(proj, f"{OWN}#k=…," * 2_000)
    assert time.monotonic() - started < 5


def test_lines_a_person_edits_never_take_a_key_into_a_file(proj):
    _shared(proj)
    line = f"Anything on the list at {OWN}#k={FILE_KEY}"
    askwhen.save(proj, [line, "Paying"])
    workrules.add(proj, "services", line)
    workrules.change(proj, "Anything on the list", line + " again")
    for f in (askwhen.path(proj), proj / ".orch" / workrules.FILE):
        text = f.read_text("utf-8")
        assert FILE_KEY not in text and f"{OWN}#k=…" in text


def test_the_kept_links_do_not_grow_for_ever(proj, monkeypatch):
    monkeypatch.setattr(linkkeys, "KEEP", 3)
    for n in range(5):
        linkkeys.learn(proj, [f"https://share.example/f/f_n{n}#k={THEIR_KEY}"])
    assert list(linkkeys.seen(proj)["files"]["https://share.example"]) == ["f_n2", "f_n3", "f_n4"]


def test_a_question_reaches_the_own_phone_with_whole_links(proj, run, new_ticket, conn, monkeypatch):  # noqa: F811
    _shared(proj)
    monkeypatch.setattr(onesend, "serves", lambda root, what=onesend.FANOUT: True)
    tid = new_ticket("Trip")
    link = f"{OWN}#k={FILE_KEY}"
    code, out, err = run(
        "ask", tid, f"Which variant of {link} fits?", "--option", "A", "--option", "B", "--recommend", "A",
        "--because", f"As in {link}", "--fact", f"Overview: {link}", "--fact", f"Board: {PUB}/a/board/",
    )  # fmt: skip
    assert code == 0, out + err
    assert run("ticket", "summary", tid, f"Page: {link}")[0] == 0
    assert run("relay", "send", "phones", "Done.", "--ticket", tid, "--update", "result")[0] == 0
    to_me = [m for m in conn.sent if m.get("to") == onesend.PERSON]
    asked = json.dumps([m for m in to_me if m.get("kind") == "request"], ensure_ascii=False)
    assert asked.count(link) >= 2 and "#k=…" not in asked
    views = json.dumps([m for m in to_me if "ticket_view" in json.dumps(m)], ensure_ascii=False)
    assert link in views and "#k=…" not in views
    assert not any(FILE_KEY in json.dumps(m) for m in conn.sent if m.get("to") != onesend.PERSON)


def test_without_send_once_the_phones_and_their_subscribers_get_no_key(proj, run, new_ticket, conn):  # noqa: F811
    _shared(proj)
    tid = new_ticket("Trip")
    page = f"Page: {OWN}#k={FILE_KEY}"
    run("ask", tid, "Which?", "--option", "A", "--option", "B", "--recommend", "A", "--fact", page)
    assert conn.sent and not any(FILE_KEY in json.dumps(m) for m in conn.sent if m.get("to") == "phones")


CUT = [f"{OWN}#k=…", f"{OWN}#k=...", f"{OWN}#k=", OWN, f"{OWN}#k={FILE_KEY[:20]}", f"{PUB}/a/board/?token=…"]


def _writes(tid, text):
    return [
        ("ask", tid, "Which?", "--option", "A", "--option", "B", "--recommend", "A", "--fact", text),
        ("ask", tid, f"Is {text} right?", "--option", "A", "--option", "B", "--recommend", "A"),
        ("ticket", "new", f"Read {text}"),
        ("ticket", "edit", tid, "--note", text),
        ("ticket", "summary", tid, text),
        ("ticket", "outcome", tid, "--changed", text, "--why", "asked"),
        ("check", "add", tid, text),
        ("check", "done", tid, "c1", "--note", text),
        ("check", "done", tid, "c1", "--url", text),
        ("ref", "add", tid, text),
        ("log", tid, text),
        ("chat", "reply", "--ticket", tid, text),
    ]


@pytest.mark.parametrize("cut", CUT)
def test_a_helper_cannot_write_a_link_that_does_not_open(proj, run, new_ticket, monkeypatch, cut):
    _shared(proj)
    tid = new_ticket("Trip")
    run("check", "add", tid, "Share it")
    before = tickets.ticket_path(proj, tid).read_text("utf-8")
    monkeypatch.setenv("CLAUDECODE", "1")
    for argv in _writes(tid, cut):
        code, out, err = run(*argv)
        assert code == 2 and "orch publish list" in err and "lost its key" in err, (argv, out, err)
        assert FILE_KEY not in out + err and APP_TOKEN not in out + err
    found = io.TextIOWrapper(io.BytesIO(json.dumps({"facts": [f"Page: {cut}"]}).encode()), encoding="utf-8")
    monkeypatch.setattr("sys.stdin", found)
    assert run("ticket", "found", tid)[0] == 2
    texts = io.TextIOWrapper(io.BytesIO(json.dumps({"note": f"Page: {cut}"}).encode()), encoding="utf-8")
    monkeypatch.setattr("sys.stdin", texts)
    assert run("ticket", "edit", tid, "--texts-stdin")[0] == 2
    assert tickets.ticket_path(proj, tid).read_text("utf-8") == before


def test_whole_links_known_links_and_people_are_never_held_up(proj, run, new_ticket, monkeypatch):
    _shared(proj)
    linkkeys.learn(proj, [f"{THEIRS}#k={THEIR_KEY}"])
    tid = new_ticket("Trip")
    assert run("ticket", "summary", tid, f"Page: {OWN}#k=…", "--by", "human:tester")[0] == 0  # a person
    monkeypatch.setenv("CLAUDECODE", "1")
    fine = (
        f"Page: {OWN}#k={FILE_KEY}",
        f"Theirs: {THEIRS}#k=…",  # its key is kept here: it is shown whole
        f"The board: {PUB}/a/board/",  # an app's address without its token may be recorded
        "https://docs.example/f/intro and https://docs.example/f/intro#kinds",
    )
    for text in fine:
        code, out, err = run("log", tid, text)
        assert code == 0, (text, out, err)
    code, _, err = run("log", tid, "Theirs: https://share.example/f/f_unknown1#k=…")
    assert code == 2 and "Ask who shared it" in err
    assert run("ticket", "list", "--search", f"{OWN}#k=…")[0] == 0  # looking is no writing
    # what helpers read cut: the old words of a task, an address of the ticket's list, a command that ran
    assert run("check", "add", tid, f"Share {OWN}#k={FILE_KEY} now")[0] == 0
    assert run("check", "edit", tid, "c1", "--was", f"Share {OWN}#k=… now", "Send it")[0] == 0
    assert run("check", "done", tid, "c1", "--command", f"curl -I {OWN}", "--summary", "200")[0] == 0
    assert run("log", tid, "see https://viewer.example/f/chart#k=12")[0] == 0
    _, out, err = run("relay", "send", "ws_reports001", f"See {OWN}#k=…")
    assert "publish list" not in out + err  # never told to send the key to another workspace
