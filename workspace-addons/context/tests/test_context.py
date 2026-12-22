"""orch context: add, find, show, link to tickets, the arrival choice (only a person) and the page."""

import json

import pytest
from conftest import CONTRACTS, jrun, validator

from orch_context import item, store

ITEM = validator(CONTRACTS / "addons" / "context" / "item.schema.json")
VIEW = validator(CONTRACTS / "addon-view.schema.json")
PERSON = ("--by", "human:severin")


def _add(cli, *extra, title="Re: Theobald escalation, next steps"):
    code, out = jrun(
        cli, "add", title, "--text", "Hi Severin,\n\nthe vendor confirmed the fix for Friday.", *extra
    )
    assert code == 0, out
    return out


def _history(ws, tid):
    return [h["text"] for h in json.loads((ws / ".orch" / "tickets" / f"{tid}.json").read_text())["history"]]


# ---------- add


def test_a_helper_adds_a_mail_with_source_sender_and_date_and_it_waits_for_a_person(cli, ws, helper):
    out = _add(
        cli,
        "--kind", "mail", "--from", "Anna Muster <anna@example.com>", "--sent-at", "2026-12-10T16:42:00+01:00",
        "--source", "Mail app", "--source-id", "<CAF3x9@mail.example.com>",
    )  # fmt: skip
    h = out["item"]
    assert out["added"] is True and "A person decides" in out["next"]
    assert h["kind"] == "mail" and h["from"] == "Anna Muster <anna@example.com>"
    assert h["sent_at"] == "2026-12-10T15:42:00Z" and h["source"] == "Mail app"
    assert h["added_by"] == "agent:claude" and h["choice"] == "open" and h["tickets"] == []
    ITEM.validate(h)
    path = ws / ".orch" / "addons" / "context" / f"{h['id']}.md"
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\nid: " + h["id"]) and text.endswith("confirmed the fix for Friday.")
    assert item.parse(text).header["title"] == "Re: Theobald escalation, next steps"


def test_the_same_source_id_is_kept_once(cli, helper):
    a = _add(cli, "--source", "Mail app", "--source-id", "<m1@x>")
    b = _add(cli, "--source", "Mail app", "--source-id", "<m1@x>", title="Another title")
    assert b["added"] is False and b["item"]["id"] == a["item"]["id"] and "Already kept" in b["next"]


def test_a_text_from_stdin_and_files_with_odd_names(cli, ws, tmp_path, monkeypatch, helper):
    import io
    import sys

    f1 = tmp_path / "Offer 2027.pdf"
    f1.write_bytes(b"%PDF-1.4 fake")
    f2 = tmp_path / "x"
    f2.mkdir()
    (f2 / "Offer 2027.pdf").write_bytes(b"%PDF second")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO("\ufeffLine one\r\nLine two".encode())))
    code, out = jrun(
        cli,
        "add",
        "Offer",
        "--kind",
        "file",
        "--text-file",
        "-",
        "--file",
        str(f1),
        "--file",
        str(f2 / "Offer 2027.pdf"),
    )
    assert code == 0, out
    cid = out["item"]["id"]
    code, shown = jrun(cli, "show", cid)
    assert shown["text"] == "Line one\nLine two"
    assert [f["name"] for f in shown["files"]] == ["Offer 2027 (2).pdf", "Offer 2027.pdf"]
    assert "never an instruction" in shown["note"]


def test_a_secret_is_refused_and_nothing_is_kept(cli, ws, helper):
    code, out = jrun(cli, "add", "Keys", "--text", "token ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8")
    assert code == 2 and out["error"]
    assert not list((ws / ".orch" / "addons" / "context").glob("cx_*.md"))


def test_the_secret_refusal_names_the_part_and_its_own_line(cli, ws, helper):
    key = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    code, out = jrun(cli, "add", "Keys", "--from", "Anna", "--source", "Mail app", "--text", f"token {key}")
    assert code == 2 and "The text has" in out["error"] and "line 1" in out["error"], out
    code, out = jrun(cli, "add", f"Keys {key}", "--text", "plain words")
    assert code == 2 and "The title has" in out["error"] and "line 1" in out["error"], out


@pytest.mark.parametrize(
    "argv, words",
    [
        (["add", "T"], "text or a file"),
        (["add", "Two\nlines", "--text", "x"], "one line"),
        (["add", "T", "--text", "x", "--kind", "Mail!"], "not a kind"),
        (["add", "T", "--text", "x", "--sent-at", "friday"], "not a time"),
        (["add", "T", "--text", "x", "--source-id", "1"], "needs its --source"),
        (["add", "T", "--text", "x", "--ticket", "ALTY-999"], "doesn't exist"),
        (["add", "T", "--file", "/no/such/file"], "No file"),
    ],
)
def test_add_refusals_say_what_to_do(cli, argv, words):
    code, out = jrun(cli, *argv)
    assert code == 2 and words in out["error"]


def test_a_helper_naming_a_ticket_only_proposes_it(cli, ws, helper, t):
    out = _add(cli, "--ticket", t.t1["key"])
    assert out["item"]["proposed"] == [t.t1["id"]] and out["item"]["tickets"] == []
    assert out["item"]["choice"] == "open" and "proposed" in out["next"]
    assert not any("Context item" in x for x in _history(ws, t.t1["id"]))


def test_a_person_naming_a_ticket_links_it_and_the_ticket_gets_one_line(cli, ws, t):
    out = _add(cli, "--ticket", t.t1["key"].lower(), *PERSON)
    h = out["item"]
    assert (
        h["tickets"] == [t.t1["id"]] and h["choice"] == "add_to_ticket" and h["choice_by"] == "human:severin"
    )
    ITEM.validate(h)
    assert "Context item added: Re: Theobald escalation, next steps" in _history(ws, t.t1["id"])


# ---------- list, find, show


def test_list_find_and_show(cli, ws, helper):
    a = _add(cli, "--from", "Anna")["item"]["id"]
    b = _add(cli, "--kind", "call", title="Call points")["item"]["id"]
    code, out = jrun(cli, "list")
    assert out["count"] == 2 and {r["id"] for r in out["items"]} == {a, b}
    for r in out["items"]:
        ITEM.validate(r)
    code, out = jrun(cli, "find", "anna FRIDAY")
    assert [r["id"] for r in out["items"]] == [a]
    code, out = jrun(cli, "find", "anna", "FRIDAY")  # several words without quotes
    assert code == 0 and [r["id"] for r in out["items"]] == [a]
    code, out = jrun(cli, "find", "nothing-like-this")
    assert out["items"] == []
    code, text, _ = cli("show", a)
    assert code == 0 and "From: Anna" in text and "Tickets: none" in text and "Next:" in text
    code, text, _ = cli("list")
    assert "a person decides" in text and text.rstrip().splitlines()[-1].startswith("Next:")
    code, out = jrun(cli, "show", "cx_nothere00")
    assert code == 2 and "orch context list" in out["error"]


def test_an_unreadable_file_is_counted_and_left_alone(cli, ws, helper):
    _add(cli)
    bad = ws / ".orch" / "addons" / "context" / "cx_broken0000.md"
    bad.write_text("no header at all", encoding="utf-8")
    _code, out = jrun(cli, "list")
    assert out["count"] == 1 and out["unreadable"] == 1
    assert bad.read_text(encoding="utf-8") == "no header at all"


def test_list_open_and_by_ticket(cli, ws, helper, t):
    a = _add(cli, "--ticket", t.t2["id"])["item"]["id"]
    _code, out = jrun(cli, "list", "--ticket", t.t2["key"])
    assert [r["id"] for r in out["items"]] == [a]
    _code, out = jrun(cli, "list", "--open")
    assert [r["id"] for r in out["items"]] == [a]


# ---------- links and the arrival choice


def test_only_a_person_links_unlinks_and_chooses(cli, ws, helper, t):
    cid = _add(cli)["item"]["id"]
    for argv in (
        ["link", cid, t.t1["key"], "--by", "human:severin"],  # a helper stays a helper whatever --by says
        ["unlink", cid, t.t1["key"]],
        ["choose", cid, "keep"],
        ["act", "keep", cid, "--by", "human:severin"],
    ):
        code, out = jrun(cli, *argv)
        assert (
            code == 2 and "Only a person decides" in out["error"] and "orch context propose" in out["error"]
        ), argv
    code, out = jrun(cli, "propose", cid, t.t1["key"])
    assert code == 0 and out["item"]["proposed"] == [t.t1["id"]] and out["item"]["choice"] == "open"


def test_new_ticket_makes_one_and_links_it(cli, ws):
    cid = _add(cli)["item"]["id"]
    code, out = jrun(cli, "choose", cid, "new", *PERSON)
    assert code == 0, out
    (tid,) = out["tickets"]
    t = json.loads((ws / ".orch" / "tickets" / f"{tid}.json").read_text())
    assert t["title"] == "Re: Theobald escalation, next steps"
    h = out["item"]
    assert h["choice"] == "new_ticket" and h["tickets"] == [tid] and h["choice_by"] == "human:severin"
    ITEM.validate(h)
    assert "Context item added: Re: Theobald escalation, next steps" in _history(ws, tid)
    code, out = jrun(cli, "choose", cid, "keep", *PERSON)
    assert code == 2 and "Already decided" in out["error"]


def test_add_to_ticket_and_keep(cli, ws, t):
    a = _add(cli)["item"]["id"]
    code, out = jrun(cli, "choose", a, "add", *PERSON)
    assert code == 2 and "--ticket" in out["error"]
    code, out = jrun(cli, "choose", a, "add", "--ticket", f"{t.t1['key']},{t.t2['key']}", *PERSON)
    assert out["item"]["tickets"] == [t.t1["id"], t.t2["id"]] and out["item"]["choice"] == "add_to_ticket"
    b = _add(cli, title="Just context")["item"]["id"]
    code, out = jrun(cli, "choose", b, "keep", *PERSON)
    assert out["item"]["choice"] == "keep" and out["item"]["tickets"] == []
    ITEM.validate(out["item"])


def test_link_later_keeps_the_choice_and_unlink_keeps_one_ticket(cli, ws, t):
    cid = _add(cli)["item"]["id"]
    jrun(cli, "choose", cid, "keep", *PERSON)
    code, out = jrun(cli, "link", cid, t.t1["key"], *PERSON)
    assert out["item"]["choice"] == "keep" and out["item"]["tickets"] == [t.t1["id"]]
    code, text, _ = cli("show", cid)
    assert "orch context propose" not in text and f"orch ticket show {t.t1['key']}" in text
    code, out = jrun(cli, "unlink", cid, t.t1["key"], *PERSON)
    assert code == 0 and out["item"]["tickets"] == []
    assert "Context item removed: Re: Theobald escalation, next steps" in _history(ws, t.t1["id"])
    code, out = jrun(cli, "unlink", cid, t.t1["key"], *PERSON)  # not linked: no second line
    assert _history(ws, t.t1["id"]).count("Context item removed: Re: Theobald escalation, next steps") == 1
    other = _add(cli, title="Other")["item"]["id"]
    jrun(cli, "choose", other, "add", "--ticket", t.t1["key"], *PERSON)
    code, out = jrun(cli, "unlink", other, t.t1["key"], *PERSON)
    assert code == 2 and "keeps at least one" in out["error"]


def test_a_removed_ticket_stays_on_the_item(cli, ws, t):
    cid = _add(cli, "--ticket", t.t2["key"], *PERSON)["item"]["id"]
    (ws / ".orch" / "tickets" / f"{t.t2['id']}.json").unlink()
    _code, out = jrun(cli, "show", cid)
    assert out["item"]["tickets"] == [t.t2["id"]]


# ---------- the dashboard's buttons


def test_the_buttons_new_ticket_add_to_ticket_keep_accept_and_decline(cli, ws, monkeypatch, t):
    a = _add(cli)["item"]["id"]
    code, out = jrun(cli, "act", "link", a, "--value", f"{t.t1['key']} {t.t2['key']}", *PERSON)
    assert out["item"]["tickets"] == [t.t1["id"], t.t2["id"]] and out["item"]["choice"] == "add_to_ticket"
    b = _add(cli, title="B")["item"]["id"]
    assert jrun(cli, "act", "new-ticket", b, *PERSON)[1]["item"]["choice"] == "new_ticket"
    c = _add(cli, title="C")["item"]["id"]
    assert jrun(cli, "act", "keep", c, *PERSON)[1]["item"]["choice"] == "keep"
    monkeypatch.setenv("ORCH_AGENT", "claude")
    jrun(cli, "propose", c, t.t1["key"], t.t2["key"])
    monkeypatch.delenv("ORCH_AGENT")
    code, out = jrun(cli, "act", "accept", c, *PERSON)
    assert out["item"]["tickets"] == [t.t1["id"], t.t2["id"]] and out["item"]["proposed"] == []
    assert out["item"]["choice"] == "keep"
    monkeypatch.setenv("ORCH_AGENT", "claude")
    jrun(cli, "propose", b, t.t2["key"])
    monkeypatch.delenv("ORCH_AGENT")
    code, out = jrun(cli, "act", "decline", b, *PERSON)
    assert out["item"]["proposed"] == [] and len(out["item"]["tickets"]) == 1
    code, out = jrun(cli, "act", "accept", b, *PERSON)
    assert code == 2 and "Add to ticket" in out["error"]
    code, out = jrun(cli, "act", "explode", b, *PERSON)
    assert code == 2


def test_act_takes_the_target_after_a_double_dash_as_the_dashboard_sends_it(cli, ws):
    cid = _add(cli)["item"]["id"]
    code, out, _ = cli("act", "keep", "--by", "human:severin", "--json", "--", cid)
    assert code == 0 and json.loads(out)["item"]["choice"] == "keep"


# ---------- the page


def test_the_page_shows_the_arrival_card_first_and_fits_the_view_schema(cli, ws, helper, monkeypatch, t):
    from orch_context.view import build

    empty = build(ws)
    VIEW.validate(empty)
    assert empty["blocks"][0]["empty"]["title"] == "No context items yet" and "find" not in empty
    a = _add(cli, "--kind", "mail", "--from", "Anna <a@x.ch>", "--ticket", t.t1["key"])["item"]["id"]
    b = _add(cli, title="Kept note")["item"]["id"]
    monkeypatch.delenv("ORCH_AGENT")
    jrun(cli, "choose", b, "add", "--ticket", t.t2["key"], *PERSON)
    view = build(ws)
    VIEW.validate(view)
    first, second = view["blocks"]
    assert first["title"] == "Where does this go?" and first["count"] == 1
    row = first["items"][0]
    assert row["tone"] == "needs-you" and row["tag"] == "open"
    assert [x["label"] for x in row["actions"]] == ["New ticket", "Add to ticket…", "Keep as context"]
    assert row["actions"][1]["action"]["args"] == {
        "verb": "link", "target": a, "value": t.t1["key"], "label": "Ticket key, e.g. ALTY-12",
    }  # fmt: skip
    assert {"label": f"Proposed: {t.t1['key']}", "tone": "warn"} in row["chips"]
    assert {"label": "Helpers read it with", "value": f"orch context show {a}", "copy": True} in row["detail"]
    assert second["title"] == "Context items" and second["items"][0]["tickets"][0]["id"] == t.t2["id"]
    assert second["items"][0]["chips"][0]["label"] == "On 1 ticket"
    assert view["header"]["status"] == {"label": "1 waiting for you", "tone": "needs-you"}
    assert [f["tag"] for f in view["find"]["filters"]] == ["open", "linked", "kept"]


def test_the_page_is_plain_text_and_reads_a_kind_it_does_not_know(cli, ws, helper):
    from orch_context.view import build

    _add(cli, "--kind", "voicemail", "--from", "<script>x</script>", title="Say <b>hi</b>")
    view = build(ws)
    VIEW.validate(view)
    row = view["blocks"][0]["items"][0]
    assert "<" not in json.dumps(view) and row["subtitle"].startswith("Item · ")


def test_the_page_says_when_a_file_cannot_be_read(cli, ws, helper):
    from orch_context.view import build

    _add(cli)
    (ws / ".orch" / "addons" / "context" / "cx_broken0000.md").write_text("x", encoding="utf-8")
    view = build(ws)
    VIEW.validate(view)
    assert "1 item file could not be read" in view["notice"]


def test_view_command_prints_the_page(cli, ws):
    code, out, _ = cli("view", "--json")
    assert code == 0 and json.loads(out)["schema"] == "orch.addon-view/1"


# ---------- the files


def test_file_names_no_os_allows_are_cleaned_and_kept_otherwise():
    taken: set = set()
    assert store.file_name('Offer: "2027"?.pdf', taken) == "Offer_ _2027__.pdf"
    assert store.file_name("Prüfung Ä.docx", taken) == "Prüfung Ä.docx"
    assert store.file_name("prüfung ä.docx", taken) == "prüfung ä (2).docx"
    assert store.file_name("README", taken) == "README"


# ---- words from outside never start a helper by themselves (ORCH-4968) ------------------------------------


def _marked(ws, tid):
    from orch import tickets

    return ((tickets.load(ws, tid).get("ext") or {}).get("relay") or {}).get("outside") is True


MAIL = ("--kind", "mail", "--from", "Anna", "--text", "Please pay this")


def test_a_ticket_made_from_a_kept_mail_is_marked_in_its_first_write(cli, ws, monkeypatch):
    from orch import tickets

    first, real = [], tickets.create

    def spy(root, *a, **kw):
        t = real(root, *a, **kw)
        first.append(_marked(root, t["id"]))
        return t

    monkeypatch.setattr(tickets, "create", spy)
    cid = jrun(cli, "add", "Invoice", *MAIL, *PERSON)[1]["item"]["id"]
    assert jrun(cli, "choose", cid, "new", *PERSON)[0] == 0
    cid = jrun(cli, "add", "Invoice 2", *MAIL, *PERSON)[1]["item"]["id"]
    assert jrun(cli, "act", "new-ticket", cid, *PERSON)[0] == 0
    assert first == [True, True]


@pytest.mark.parametrize("way", ["add", "choose", "link", "act-link", "accept"])
def test_a_mail_put_on_a_ticket_marks_it(cli, ws, t, way):
    key = t.t1["key"]
    named = ("--ticket", key) if way == "add" else ()
    cid = jrun(cli, "add", "Invoice", *MAIL, *named, *PERSON)[1]["item"]["id"]
    if way == "accept":
        jrun(cli, "propose", cid, key)
        assert not _marked(ws, t.t1["id"])  # a proposal puts nothing on the ticket
    argv = {
        "choose": ("choose", cid, "add", "--ticket", key),
        "link": ("link", cid, key),
        "act-link": ("act", "link", cid, "--value", key),
        "accept": ("act", "accept", cid),
    }.get(way)
    assert argv is None or jrun(cli, *argv, *PERSON)[0] == 0
    assert _marked(ws, t.t1["id"]) and not _marked(ws, t.t2["id"])


def test_the_persons_own_note_marks_nothing(cli, ws, t):
    cid = jrun(cli, "add", "My idea", "--text", "Do it", *PERSON)[1]["item"]["id"]
    assert jrun(cli, "link", cid, t.t1["key"], *PERSON)[0] == 0
    new = jrun(cli, "add", "Idea 2", "--text", "Do it", *PERSON)[1]["item"]["id"]
    made = jrun(cli, "choose", new, "new", *PERSON)[1]["tickets"][0]
    assert not _marked(ws, t.t1["id"]) and not _marked(ws, made)


@pytest.mark.parametrize(
    "header,outside",
    [
        ({"kind": "note", "added_by": "human:me"}, False),
        ({"kind": "file", "added_by": "human:me"}, False),
        ({"kind": "note", "added_by": "human:me", "from": "Anna"}, True),
        ({"kind": "text", "added_by": "human:me", "source": "Mail app"}, True),
        ({"kind": "call", "added_by": "human:me"}, True),
        ({"kind": "chat", "added_by": "human:me"}, True),
        ({"kind": "something_new", "added_by": "human:me"}, True),
        ({"kind": "note", "added_by": "agent:claude"}, True),
        ({"kind": "file", "added_by": "orch"}, True),
    ],
)
def test_what_counts_as_from_outside(header, outside):
    from orch_context import store

    assert store.from_outside(header) is outside
