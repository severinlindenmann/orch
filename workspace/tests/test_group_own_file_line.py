"""The workspace that shares a file with its group sees it as a line in its own chat (ORCH-6929)."""

import pytest
from test_chat_groups import (  # noqa: F401
    BANK,
    HOME,
    grp,
    host,
    inbox,
    pdf_bytes,
    sent,
    sheet_bytes,
)

from orch import chat_groups as cg
from orch import tickets

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40


def file_lines(root, tid):
    return [e for e in tickets.load(root, tid)["history"] if e["text"].startswith("Group file: ")]


def in_folder(root, name, data):
    (root / name).write_bytes(data)
    return root / name


def on_ticket(root, tid, name, data):
    d = tickets.artifacts_dir(root, tid)
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(data)
    return d / name


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("Price list.xlsx", sheet_bytes()),
        ("bill.pdf", pdf_bytes()),
        ("notes.txt", b"fine words"),
        ("Grüsse (1).csv", b"a;b\n1;2\n"),
        ("page.html", b"<p>fine</p>"),
        ("shop.png", PNG),
    ],
)
def test_a_file_of_the_ticket_is_one_line_in_the_own_chat(proj, run, rel, grp, monkeypatch, name, data):  # noqa: F811
    tid, _, _ = grp
    f = on_ticket(proj, tid, name, data)
    monkeypatch.setattr(tickets, "require_human", lambda *a, **k: None)
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    kind = "image/png" if name.endswith("png") else cg.OTHER_FILE
    monkeypatch.setattr(cg, "_checked", lambda *a, **k: kind)
    cg.share_file(proj, tid, f, by_click=True, by="human:annasturm")
    (line,) = file_lines(proj, tid)
    assert line["text"] == f"Group file: {name}" and line["chat_message"] is True
    assert line["by"] == "human:annasturm"
    # the id of the group's message: the phone, which gets that message too, shows it once
    (home,) = sent(rel, to=HOME, type="file")
    assert line["id"] == home["body"]["origin"]["id"]
    assert [p.name for p in f.parent.iterdir()] == [name]  # no second copy on the ticket


def test_a_file_from_elsewhere_is_put_on_the_ticket_so_the_line_can_open_it(proj, run, rel, grp):  # noqa: F811
    tid, _, _ = grp
    f = proj / "bill.pdf"
    f.write_bytes(pdf_bytes())
    assert run("relay", "group", "share", tid, str(f), "--title", "Car tax bill")[0] == 0
    (line,) = file_lines(proj, tid)
    assert line["text"] == "Group file: Car tax bill (bill.pdf)"
    assert (tickets.artifacts_dir(proj, tid) / "bill.pdf").read_bytes() == pdf_bytes()


def test_a_helper_never_shares_as_the_person(proj, run, rel, grp, monkeypatch):  # noqa: F811
    tid, _, _ = grp
    monkeypatch.setenv("CLAUDECODE", "1")
    cg.share_file(proj, tid, in_folder(proj, "notes.txt", b"fine words"), by="human:annasturm")
    assert [e["by"] for e in file_lines(proj, tid)] == ["agent:claude"]


def test_a_sync_and_a_second_send_write_no_second_line(proj, run, rel, grp):  # noqa: F811
    tid, _, _ = grp
    f = in_folder(proj, "notes.txt", b"fine words")
    cg.share_file(proj, tid, f)
    for _ in range(2):
        inbox(run, rel)
    cg.share_file(proj, tid, f)
    assert len(file_lines(proj, tid)) == 1
    f.write_bytes(b"other words")  # the same name, another file: a line of its own
    cg.share_file(proj, tid, f)
    assert len(file_lines(proj, tid)) == 2
    cg.say(proj, tid, "And again the first one")
    cg.share_file(proj, tid, f)  # sent again later in the talk
    assert len(file_lines(proj, tid)) == 3


def test_no_line_when_nothing_was_sent_or_only_one_member_got_it(proj, run, rel, grp):  # noqa: F811
    tid, _, _ = grp
    with pytest.raises(cg.Refused):
        cg.share_file(proj, tid, in_folder(proj, "k.txt", b"ghp_" + b"a1B2c3D4e5" * 4))
    cg.share_file(proj, tid, in_folder(proj, "home.txt", b"for Home"), to=HOME)
    assert file_lines(proj, tid) == []


def test_who_joins_later_gets_the_file_and_no_line_about_it(proj, run, rel, host):  # noqa: F811
    run("relay", "group", "add", host, HOME)
    cg.say(proj, host, "Here it is")
    cg.share_file(proj, host, in_folder(proj, "notes.txt", b"fine words"))
    rel.sent.clear()
    assert run("relay", "group", "add", host, BANK)[0] == 0
    (card,) = [m for m in sent(rel, to=BANK) if "shared_ticket" in m["body"]]
    assert [x["text"] for x in card["body"]["shared_chat"]["lines"]] == ["Here it is"]
    assert len(sent(rel, to=BANK, type="file")) == 1
