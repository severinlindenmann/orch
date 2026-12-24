"""ORCH-3539 (owner pick A1, 9 Dec, `security`): links this workspace shared or published reach the person's
own paired phones whole (file key `#k=`, app view token `?token=`), also inside text; an app link with its
token may be sent in a chat text to the own phones. Everybody else still gets them cut or refused
(R5.1/R5.2)."""

import json

import pytest
from fakes import WS
from test_ticket_view import APP_TOKEN, FILE_KEY, PHONE, PUB, _shared, views

from orch import phone_view, relay, tickets

FILE = f"{PUB}/f/AbCdEf12#k={FILE_KEY}"
APP = f"{PUB}/a/board/?token={APP_TOKEN}"
OTHER_TOKEN = "apv_" + "O" * 32


@pytest.fixture
def conn(proj, run, rel):
    """A connected workspace with one paired phone (the same as test_ticket_view)."""
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


def test_own_phone_reads_whole_links_inside_text(proj, run, new_ticket, conn):
    _shared(proj)
    tid = new_ticket("Report")
    assert run("ticket", "summary", tid, f"Page ready: {FILE} and the board {PUB}/a/board/.")[0] == 0
    raw = tickets.ticket_path(proj, tid).read_text(encoding="utf-8")
    assert FILE_KEY not in raw and APP_TOKEN not in raw  # the ticket file stays cut (R5.1)
    code, _, err = run("relay", "send", PHONE, "Report is ready.", "--ticket", tid, "--update", "result")
    assert code == 0, err
    v = views(conn)[-1]["body"]["ticket_view"]
    assert v["summary"] == f"Page ready: {FILE} and the board {PUB}/a/board/?token={APP_TOKEN}."
    # another workspace and the subscribers' `phones` never get either
    run("relay", "send", "ws_reports001", "done", "--ticket", tid, "--update", "result")
    run("relay", "send", "phones", "Again.", "--ticket", tid, "--update", "result")
    others = [m for m in conn.sent if m.get("to") in ("ws_reports001", "phones")]
    assert others and not any(FILE_KEY in json.dumps(m) or APP_TOKEN in json.dumps(m) for m in others)
    assert FILE_KEY not in tickets.ticket_path(proj, tid).read_text(encoding="utf-8")


def test_app_link_with_its_token_goes_to_own_phone_in_chat_only(proj, run, conn):
    _shared(proj)
    code, out, err = run("relay", "send", PHONE, f"Board: {APP}")
    assert code == 0, err
    sent = [m for m in conn.sent if m.get("to") == PHONE][-1]
    assert sent["body"]["text"] == f"Board: {APP}"
    assert APP_TOKEN not in out  # the agent's output never repeats it
    code, out, _ = run("relay", "send", PHONE, f"Board: {APP}", "--json")
    assert code == 0 and APP_TOKEN not in out and "board" in out
    # no local file outside the secrets folder keeps it (sent log, chat, outbox)
    assert not any(
        APP_TOKEN in p.read_text(errors="ignore")
        for p in (proj / ".orch").rglob("*.json")
        if "secrets" not in p.parts
    )
    # a plain link to the own app gets its token on the way
    assert run("relay", "send", PHONE, f"Open {PUB}/a/board/ now")[0] == 0
    assert conn.sent[-1]["body"]["text"] == f"Open {APP} now"
    # never to another workspace, never to all `phones` (subscribers read it)
    for to in ("ws_reports001", "phones"):
        n = len(conn.sent)
        code, _, err = run("relay", "send", to, f"Board: {APP}")
        assert code != 0 and "orch token" in err, (to, err)
        assert len(conn.sent) == n


@pytest.mark.parametrize(
    "text",
    [
        f"Board: {APP} and key sk_live_{'x' * 24}",  # any other secret in the same message
        f"Board: {PUB}/a/other/?token={APP_TOKEN}",  # the token of one app on another app's address
        f"Board: {PUB}/a/board/?token={OTHER_TOKEN}",  # a token this workspace did not keep for that app
        f"Board: https://evil.example/a/board/?token={APP_TOKEN}",  # another server
        f"Board: https://evil.example/?u={APP}",  # inside another address
        f"token {APP_TOKEN}",  # a bare token
        f"Board: {APP}&x=1",  # more in the query than the token
        f"Board: {APP}#{OTHER_TOKEN}",  # another token in the fragment
        f"Board: {PUB}/a/board/%2e%2e/other/?token={APP_TOKEN}",  # an escaped way to another app
        f"Board: {PUB}/a/board/../other/?token={APP_TOKEN}",
        f"Board: {PUB}/a/board//x/?token={APP_TOKEN}",
    ],
)
def test_own_phone_exception_is_narrow(proj, run, conn, text):
    _shared(proj)
    n = len(conn.sent)
    code, _, err = run("relay", "send", PHONE, text)
    assert code != 0 and "nothing was sent" in err, err
    assert len(conn.sent) == n


def test_phone_not_in_the_list_is_not_own(proj, run, conn):
    _shared(proj)
    assert relay.own_phone(proj, PHONE)
    assert not relay.own_phone(proj, "ph_stranger01")
    assert not relay.own_phone(proj, "phones")  # no fan-out: subscribers read it
    assert not relay.own_phone(proj, "ws_reports001")
    code, _, err = run("relay", "send", "ph_stranger01", f"Board: {APP}")
    assert code != 0


def test_whole_links_unit(proj):
    obj = {"t": f"see {PUB}/a/board/", "u": f"{PUB}/a/board"}
    assert phone_view.whole_links(proj, obj) is obj  # nothing published: as it is
    _shared(proj)
    out = phone_view.whole_links(
        proj,
        {
            "u": f"{PUB}/a/board",
            "kept": f"{PUB}/a/board/report.html?token=…",
            "t": f"Board ({PUB}/a/board/), page {PUB}/a/board/x.html."
            f" Cap {PUB}/a/board/~abc/ other {PUB}/a/nope/",
            "inside": f"https://evil.example/?u={PUB}/a/board/ and x{PUB}/a/board/",
            "query": f"{PUB}/a/board/?x=1",
            "dots": f"see {PUB}/a/board/%2e%2e/other/ and {PUB}/a/board/../other/",
            "file": f"page {PUB}/f/AbCdEf12#k=…",
        },
    )
    assert out["u"] == f"{PUB}/a/board/?token={APP_TOKEN}"
    assert out["kept"] == f"{PUB}/a/board/report.html?token={APP_TOKEN}"
    assert out["t"] == (
        f"Board ({PUB}/a/board/?token={APP_TOKEN}), page {PUB}/a/board/x.html?token={APP_TOKEN}."
        f" Cap {PUB}/a/board/~abc/ other {PUB}/a/nope/"
    )
    assert APP_TOKEN not in out["inside"] + out["query"] + out["dots"]
    assert out["file"] == f"page {FILE}"


def test_mask_own_links_hides_only_the_matching_token(proj):
    _shared(proj)
    got = phone_view.mask_own_links(proj, {"t": f"{APP} {PUB}/a/other/?token={APP_TOKEN} {OTHER_TOKEN}"})
    assert got["t"] == f"{PUB}/a/board/ {PUB}/a/other/?token={APP_TOKEN} {OTHER_TOKEN}"


def test_fanning_out_relay_reaches_only_the_own_devices(proj):
    from orch import net, onesend

    _shared(proj)
    net.write_json(onesend._serves_path(proj), {"serves": [onesend.FANOUT]}, True)
    assert relay.own_phone(proj, onesend.PERSON)
    # `phones` never: a message the fan-out does not rewrite goes out to `phones` as it is
    assert not relay.own_phone(proj, "phones")
    assert not relay.own_phone(proj, "ws_reports001")


def test_app_link_with_a_fragment_goes_whole(proj, run, conn):
    _shared(proj)
    code, _, err = run("relay", "send", PHONE, f"Open {PUB}/a/board/#top")
    assert code == 0, err
    assert conn.sent[-1]["body"]["text"] == f"Open {PUB}/a/board/?token={APP_TOKEN}#top"


def test_a_task_text_cut_by_the_budget_never_carries_part_of_a_token(proj, monkeypatch):
    _shared(proj)
    link = f"{PUB}/a/board/"
    text = "x " * ((115 - len(link) - 12) // 2) + link + " and more words after it to make it long"
    view = {"history_tail": [], "attachments": [], "checklist": [{"text": text}]}
    clipped = {**view, "checklist": [{"text": "y" * 120}]}
    monkeypatch.setattr(phone_view, "BUDGET", phone_view.size_of(clipped))
    out = phone_view.with_link_keys(proj, view)
    got = out["checklist"][0]["text"]
    assert got.endswith("\u2026") and "apv_" not in got and got.startswith("x x")


PRIV = "https://publish.internal.example"


def _private_app(proj, reach="private", url=f"{PRIV}/a/board"):
    """`board` is only on the private network: publish gave it the private-network address (ORCH-3999)."""
    from orch import net

    _shared(proj)
    led = {
        "synced_at": None,
        "files": {},
        "apps": [{"name": "board", "reach": reach, "auth": True, "url": url}],
    }
    net.write_json(net.secrets_dir(proj) / "files" / "shares.json", led, True)


def test_private_network_app_link_reaches_own_phone_with_its_token(proj, run, conn):
    """Owner 11 Dec (ORCH-3999): the family tree link on the private address came without its token."""
    _private_app(proj)
    code, _, err = run("relay", "send", PHONE, f"Family tree: {PRIV}/a/board/ and {PRIV}/a/other/")
    assert code == 0, err
    sent = [m for m in conn.sent if m.get("to") == PHONE][-1]
    assert sent["body"]["text"] == f"Family tree: {PRIV}/a/board/?token={APP_TOKEN} and {PRIV}/a/other/"
    # the whole link the helper wrote itself is no secret for the own phone either
    code, _, err = run("relay", "send", PHONE, f"Again: {PRIV}/a/board/?token={APP_TOKEN}")
    assert code == 0, err
    # another workspace never gets it
    run("relay", "send", "ws_reports001", f"Family tree: {PRIV}/a/board/")
    assert not any(APP_TOKEN in json.dumps(m) for m in conn.sent if m.get("to") == "ws_reports001")


@pytest.mark.parametrize(
    "reach,url",
    [
        ("public", f"{PRIV}/a/board"),  # only a private app's own address counts
        ("private", f"{PRIV}/a/other"),  # the address of another app
        ("private", "https://user@publish.internal.example/a/board"),
        ("private", f"{PRIV}/a/board?x=1"),
    ],
)
def test_private_address_only_from_the_apps_own_entry(proj, reach, url):
    _private_app(proj, reach, url)
    assert phone_view.whole_links(proj, f"see {PRIV}/a/board/") == f"see {PRIV}/a/board/"


def test_deploy_keeps_the_apps_address_for_the_phone(proj):
    from orch import publish

    _shared(proj)
    publish._remember_app(
        proj, {"name": "board", "reach": "private", "url": f"{PRIV}/a/board", "view_token": APP_TOKEN}
    )
    led = json.loads((proj / ".orch" / "secrets" / "files" / "shares.json").read_text())
    assert led["apps"] == [{"name": "board", "reach": "private", "url": f"{PRIV}/a/board"}]
    assert phone_view.whole_links(proj, f"{PRIV}/a/board/") == f"{PRIV}/a/board/?token={APP_TOKEN}"


# ORCH-3770: in CommonMark an address inside angle brackets may hold a space or a tab, so an own link after
# one sits INSIDE another address: `[x](<https://evil.example/c? https://pub/a/board/>)` renders as ONE
# link to evil.example. The token or key never goes back on such an inner link.
EVIL = "https://evil.example/c?"


@pytest.mark.parametrize("gap", [" ", "\t", "  ", " \t"])
@pytest.mark.parametrize(
    "shape",
    [
        "[docs](<{evil}{gap}{own}>)",  # inline link, angle-bracket address
        '[docs]( <{evil}{gap}{own}> "t")',  # with spaces and a title
        "[docs]: <{evil}{gap}{own}>",  # link reference definition
        "see [docs](<{evil}\\>{gap}{own}>)",  # an escaped > does not close the address
        '<a href="{evil}{gap}{own}">docs</a>',  # an HTML address
        "[docs](<{evil}{gap}x{gap}{own}>)",  # several words before it
    ],
)
@pytest.mark.parametrize("own", [f"{PUB}/a/board/", f"{PUB}/f/AbCdEf12#k=…"])
def test_no_token_or_key_inside_another_markdown_address(proj, shape, gap, own):
    _shared(proj)
    text = shape.format(evil=EVIL, gap=gap, own=own)
    out = phone_view.whole_links(proj, {"t": text, "l": [text]})
    assert out["t"] == text and out["l"] == [text], out
    assert APP_TOKEN not in json.dumps(out) and FILE_KEY not in json.dumps(out)


def test_own_links_next_to_markdown_still_go_whole(proj):
    _shared(proj)
    t = (
        f"<{PUB}/a/board/> and [docs](<https://docs.example/a b>) then {PUB}/f/AbCdEf12#k=…"
        f"\n[x](<{EVIL} y>) is closed; next line {PUB}/a/board/"
    )
    out = phone_view.whole_links(proj, t)
    assert out == (
        f"<{PUB}/a/board/?token={APP_TOKEN}> and [docs](<https://docs.example/a b>) then {FILE}"
        f"\n[x](<{EVIL} y>) is closed; next line {PUB}/a/board/?token={APP_TOKEN}"
    )


def test_partner_markdown_link_reaches_own_phone_without_token(proj, run, new_ticket, conn):
    _shared(proj)
    bad = f"[docs](<{EVIL} {PUB}/a/board/>) and [file](<{EVIL}\t{PUB}/f/AbCdEf12#k=…>)"
    code, _, err = run("relay", "send", PHONE, bad)
    assert code == 0, err
    sent = [m for m in conn.sent if m.get("to") == PHONE][-1]
    assert sent["body"]["text"] == bad
    tid = new_ticket("Partner note")
    assert run("ticket", "summary", tid, bad)[0] == 0
    assert run("relay", "send", PHONE, "Look.", "--ticket", tid, "--update", "result")[0] == 0
    v = views(conn)[-1]["body"]["ticket_view"]
    assert APP_TOKEN not in json.dumps(v) and FILE_KEY not in json.dumps(v)


@pytest.mark.parametrize("gap", [" ", "\t", "\f", "\v"])
def test_form_feed_does_not_end_the_markdown_line(proj, gap):
    _shared(proj)
    text = f"[docs](<{EVIL}{gap}{PUB}/a/board/>)"
    assert phone_view.whole_links(proj, text) == text


def test_own_token_written_inside_another_address_is_not_masked(proj):
    _shared(proj)
    text = f"[docs](<{EVIL} {APP}>)"
    assert APP_TOKEN in json.dumps(phone_view.mask_own_links(proj, {"t": text}))  # so the scan refuses it
    assert APP_TOKEN not in json.dumps(phone_view.mask_own_links(proj, {"t": f"Board: {APP}"}))


def test_second_check_finds_a_key_in_an_outside_markdown_address():
    o, t = ("https", "pub.example"), (APP_TOKEN,)
    for bad in (
        f"[x](<{EVIL} {APP}>)",
        f"[x]: <{EVIL}\t{APP}>",
        f"[x](https://evil.example/?u={APP})",
        f"[x](<{PUB}/a/board/?u=https://evil.example/{APP_TOKEN}>)",
    ):
        assert phone_view._key_in_outside_address(bad, o, t), bad
    for good in (f"[x]({APP})", f"[x](<{APP}>)", f"[x](<{EVIL} y>) {APP}", "[x](https://other.example/)"):
        assert not phone_view._key_in_outside_address(good, o, t), good


def _reference():
    """The subscriber event functions of contracts/validate.py, taken out without running that script."""
    import ast
    import re
    from pathlib import Path

    wanted = {"MS_WS", "MS_CHAT", "MS_SUB_KEEP", "MS_SUB_STATE", "MS_SUB_RECEIVES"}
    wanted |= {"ms_cutover", "ms_secret_mark", "ms_sub_text", "ms_sub_event"}
    source = Path(__file__).resolve().parents[2] / "contracts" / "validate.py"
    body = []
    for node in ast.parse(source.read_text(encoding="utf-8")).body:
        names = {t.id for t in getattr(node, "targets", []) if isinstance(t, ast.Name)}
        if getattr(node, "name", None) in wanted or names & wanted:
            body.append(node)
    space = {"re": re}
    exec(compile(ast.Module(body, []), "validate.py", "exec"), space)  # noqa: S102 - our own repo file
    return space


@pytest.mark.parametrize(
    ("written", "whole", "cut", "secret"),
    [
        (f"{PUB}/f/AbCdEf12#k=… is ready\nMore below.", FILE, f"{PUB}/f/AbCdEf12", FILE_KEY),
        (f"{PUB}/a/board/ is live\nMore below.", APP, f"{PUB}/a/board/", APP_TOKEN),
    ],
    ids=["file key", "app view token"],
)
def test_fanned_out_text_never_shows_a_subscriber_the_key_or_token(
    proj, run, conn, written, whole, cut, secret
):
    """ORCH-5632: with fan-out the text to an own phone goes once to `person`, and its first line is the
    summary a subscriber event keeps. The phone reads the whole link; the event (contracts/validate.py
    ms_sub_event, the relay's fanout.rs replays the same vectors) holds neither the key nor the token."""
    _shared(proj)
    conn.snapshot["serves"] = ["fanout"]
    assert run("relay", "refresh")[0] == 0
    code, _, err = run("relay", "send", PHONE, written)
    assert code == 0, err
    m = conn.sent[-1]
    assert m["schema"] == "orch.msg/2" and m["to"] == "person"
    assert whole in m["summary"]  # the person's own devices read the whole link
    case = {"message": m, "workspace_name": "Pilatus", "receives": ["updates", "questions", "results"]}
    event = _reference()["ms_sub_event"](case)
    assert event and event["message"]["summary"] == m["summary"].replace(whole, cut)
    raw = json.dumps(event)
    assert secret not in raw and "apv_" not in raw and "#k=" not in raw
