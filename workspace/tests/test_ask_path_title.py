"""ORCH-3545: a helper gave a file's path as the card's name (`orch ask ... --draft <path>`, no --file).
The person saw a Review card titled with the path and nothing to read or open. The file now goes on the
card and the question is its name, on new cards and on cards already waiting."""

from __future__ import annotations

import json

from orch import review, tickets


def _artifact(proj, tid, name, body):
    folder = tickets.artifacts_path(proj, tid)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(body, encoding="utf-8")
    return f".orch/tickets/{tid}/artifacts/{name}"


def _card(proj, tid):
    return next(r for r in review.stack(proj) if r["ticket"] == tid and r["key"].startswith("q"))


def test_a_path_as_the_draft_name_shows_the_file(proj, run, new_ticket):
    tid = new_ticket("Storage role")
    path = _artifact(proj, tid, "request-2026-12-09.md", "Hi Dimitri,\n\nplease give us the role.\n")
    q = "Send Dimitri this request for the role?"
    code, out, err = run("ask", tid, q, "--draft", path, "--then", "I rerun the test", "--json")
    assert code == 0, err
    card = json.loads(out)["card"]
    assert card["title"] == q  # the question, never the path
    assert card["preview"]["type"] == "doc"
    assert "please give us the role." in card["preview"]["paras"]
    assert card["preview"]["heading"] == "request-2026-12-09.md"


def test_a_picture_path_as_the_name_shows_the_picture(proj, run, new_ticket):
    tid = new_ticket("Logo")
    folder = tickets.artifacts_path(proj, tid)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 32)
    code, out, err = run(
        "ask", tid, "Use this logo?", "--draft", "artifacts/logo.png", "--then", "I use it", "--json"
    )  # fmt: skip
    assert code == 0, err
    card = json.loads(out)["card"]
    assert card["title"] == "Use this logo?" and card["preview"]["type"] == "img"


def test_a_plain_title_and_a_missing_file_stay_as_given(proj, run, new_ticket):
    tid = new_ticket("Words")
    for title in ("The new intro text", "artifacts/not-there.md"):
        code, out, err = run("ask", tid, f"Go with {title}?", "--draft", title, "--then", "I go on", "--json")
        assert code == 0, err
        card = json.loads(out)["card"]
        assert card["title"] == title and "preview" not in card


def test_a_card_already_waiting_with_a_path_name_shows_the_file(proj, run, new_ticket):
    tid = new_ticket("Storage role")
    path = _artifact(proj, tid, "request.md", "Hi Dimitri,\n\nplease give us the role.\n")
    code, out, err = run("ask", tid, "Send it?", "--draft", "x", "--then", "I send it")
    assert code == 0, err
    f = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(f.read_text(encoding="utf-8"))
    # as it was asked before the fix: the path as the name, no file on the card
    t["questions"][-1]["card"] = {"kind": "draft", "title": path, "then": "I send it"}
    f.write_text(json.dumps(t), encoding="utf-8")
    card = _card(proj, tid)["card"]
    assert card["title"] == "Send it?"
    assert "please give us the role." in card["preview"]["paras"]
    stored = json.loads(f.read_text(encoding="utf-8"))["questions"][-1]["card"]
    assert stored["title"] == path and "preview" not in stored  # only shown, never rewritten


def test_a_card_file_path_on_a_waiting_card_is_not_read(proj, run, new_ticket):
    """A .json card file could name its own preview type and file; only `orch ask` checks those."""
    tid = new_ticket("Glance")
    path = _artifact(proj, tid, "glance.json", json.dumps({"type": "page", "src": "../../elsewhere.html"}))
    code, out, err = run("ask", tid, "Look?", "--draft", "x", "--then", "I go on")
    assert code == 0, err
    f = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(f.read_text(encoding="utf-8"))
    t["questions"][-1]["card"] = {"kind": "draft", "title": path, "then": "I go on"}
    f.write_text(json.dumps(t), encoding="utf-8")
    card = _card(proj, tid)["card"]
    assert card["title"] == path and "preview" not in card


def test_a_path_with_a_space_or_an_umlaut_shows_the_file(proj, run, new_ticket):
    """ORCH-5511: 'artifacts/Offer Q4.md' was not read as a path, so the card held only the path."""
    for name, kind in (("Offer Q4.md", "doc"), ("Offerte März.png", "img"), ("Offer Q4 final.html", "page")):
        tid = new_ticket("Offer")
        folder = tickets.artifacts_path(proj, tid)
        folder.mkdir(parents=True, exist_ok=True)
        if kind == "img":
            (folder / name).write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 32)
        else:
            (folder / name).write_text("Dear Ms Keller,\n\nhere is our offer.\n", encoding="utf-8")
        q = "Send Ms Keller this offer?"
        code, out, err = run("ask", tid, q, "--draft", f"artifacts/{name}", "--then", "I send it", "--json")
        assert code == 0, err
        card = json.loads(out)["card"]
        assert card["title"] == q, name  # a plain title, never the path
        assert card["preview"]["type"] == kind, name
        if kind == "doc":
            assert card["preview"]["heading"] == name
            assert "here is our offer." in card["preview"]["paras"]
        else:
            assert card["preview"]["src"].endswith(name)
        shown = _card(proj, tid)["card"]  # the finished card, as the person gets it
        assert shown["title"] == q and shown["preview"]["type"] == kind, name


def test_a_title_of_several_words_that_names_no_file_stays_as_given(proj, run, new_ticket):
    tid = new_ticket("Words")
    title = "The new intro for README.md"
    code, out, err = run("ask", tid, "Go with it?", "--draft", title, "--then", "I go on", "--json")
    assert code == 0, err
    card = json.loads(out)["card"]
    assert card["title"] == title and "preview" not in card


def test_a_card_already_waiting_with_a_path_with_a_space_shows_the_file(proj, run, new_ticket):
    tid = new_ticket("Offer")
    path = _artifact(proj, tid, "Offerte März.md", "Guten Tag,\n\nhier ist die Offerte.\n")
    code, out, err = run("ask", tid, "Send it?", "--draft", "x", "--then", "I send it")
    assert code == 0, err
    f = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(f.read_text(encoding="utf-8"))
    t["questions"][-1]["card"] = {"kind": "draft", "title": path, "then": "I send it"}
    f.write_text(json.dumps(t), encoding="utf-8")
    card = _card(proj, tid)["card"]
    assert card["title"] == "Send it?" and "hier ist die Offerte." in card["preview"]["paras"]
