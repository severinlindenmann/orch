"""ORCH-4328 (owner picked plan A on ORCH-3588): visual work moves to Review only with a picture of the
result.
A before picture, the person's own picture or a near-copy of it never counts; pictures left on no task are
listed; the real width is read from the picture; --no-picture takes only fixed reasons."""

import struct
import zlib

import pytest

from orch import pictures, tickets

AGENT = "agent:claude"


def png(w: int, h: int, pixel=lambda x, y: 230) -> bytes:
    """A grey 8-bit png, every row with filter 0."""
    raw = b"".join(b"\0" + bytes(pixel(x, y) for x in range(w)) for y in range(h))

    def chunk(t, body):
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body))

    head = struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    )


def _menu_px(w: int, h: int, hint: bool = False):
    def px(x, y):
        row = y * 20 // h
        if hint and row == 18 and x < w // 2:
            return 40
        return 60 if row % 3 == 0 and x < w * 3 // 4 else 235

    return px


def menu(w: int, h: int, hint: bool = False) -> bytes:
    """A left menu: dark rows on light; `hint` adds the 'More below' row near the bottom."""
    return png(w, h, _menu_px(w, h, hint))


def menu_half(w: int, h: int) -> bytes:
    """menu(w, h) resized to half its size (2 x 2 box average), as a picture program does."""
    px = _menu_px(w, h)
    return png(
        w // 2, h // 2, lambda x, y: sum(px(2 * x + i, 2 * y + j) for i in (0, 1) for j in (0, 1)) // 4
    )


def _art(proj, tid, name, data):
    d = tickets.artifacts_dir(proj, tid)
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(data)
    return (d / name).relative_to(proj).as_posix()


def _ticket(proj, run, new_ticket, title="Left menu: hint when More is cut off"):
    tid = new_ticket(title)
    assert run("check", "add", tid, "Show the hint", "--by", "human:tester")[0] == 0
    tickets.set_summary(proj, tid, "Hint shows.", "human:tester")
    return tid


def _done(run, tid, *ev):
    code, out, err = run("check", "done", tid, "c1", *ev, "--by", "human:tester")
    assert code == 0, err


def _finish(proj, tid, **kw):
    return tickets.set_status(proj, tid, "done", AGENT, **kw)


# ------------------------------------------------------------------ the picture itself


def test_size_is_read_from_the_file():
    assert pictures.size(png(1280, 7)) == (1280, 7)
    assert pictures.size(b"GIF89a" + struct.pack("<HH", 390, 844) + b"\0" * 8) == (390, 844)
    jpeg = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08" + struct.pack(">HH", 600, 1920) + b"\0" * 12
    assert pictures.size(jpeg) == (1920, 600)
    vp8x = b"RIFF\0\0\0\0WEBPVP8X" + b"\0" * 8 + (1279).to_bytes(3, "little") + (799).to_bytes(3, "little")
    assert pictures.size(vp8x) == (1280, 800)
    assert pictures.size(b"not a picture") is None


def test_the_view_width_comes_from_the_picture_not_its_name():
    assert pictures.view_width(1280) == 1280
    assert pictures.view_width(780) == 390  # a phone picture at 2x
    assert pictures.view_width(1000, "home-1920.png") == 1920  # a cut-out of a 1920 view
    assert pictures.view_width(300, "menu-after-1280x600.png") == 1280
    assert pictures.view_width(1000) is None
    assert pictures.view_width(6000, "page-1280.png") is None  # a name never makes it wider


def test_a_resized_copy_is_near_and_a_small_fix_at_the_same_size_is_not():
    before, after = menu(640, 384), menu(640, 384, hint=True)
    half = menu_half(640, 384)
    tb, ta, th = (pictures.png_thumb(x) for x in (before, after, half))
    assert pictures.near(tb, pictures.png_thumb(before), same_size=True)
    assert not pictures.near(tb, ta, same_size=True)  # one new row: a real change
    assert pictures.near(tb, th)  # resized
    assert not pictures.near(tb, pictures.png_thumb(png(200, 120, lambda x, y: (x * 7 + y * 3) % 256)))


def test_too_big_or_other_pngs_get_no_thumbnail():
    assert pictures.png_thumb(png(50, 50), max_pixels=100) is None
    assert pictures.png_thumb(b"\x89PNG\r\n\x1a\nbroken") is None


# ------------------------------------------------------------------ the move to Review


def test_orch_3528_only_the_before_picture_on_a_task_is_refused_and_the_after_pictures_are_named(
    proj, run, new_ticket
):
    """The left-menu ticket: a pull request and one picture, the before shot; the after pictures stayed in the
    files folder."""
    tid = _ticket(proj, run, new_ticket)
    before = _art(proj, tid, "menu-before-1280x600.png", menu(300, 600))
    for w, h in (("1280x600", 600), ("1920x600", 602), ("390x700", 700)):
        _art(proj, tid, f"menu-after-{w}.png", menu(300, h, hint=True))
    _done(run, tid, "--file", before, "--title", "Before: More (1) hidden, no hint",
          "--pr", "https://github.com/acme/app/pull/4474",
          "--command", "node --test more_below_menu.test.js")  # fmt: skip
    with pytest.raises(tickets.Refused) as e:
        _finish(proj, tid)
    msg = str(e.value)
    assert "no task shows a picture of the result" in msg
    assert "menu-before-1280x600.png is a before picture" in msg
    assert "3 pictures are on no task" in msg and "menu-after-1280x600.png" in msg
    assert "--no-picture ci-only|not-visible-yet" in msg
    assert tickets.load(proj, tid)["status"] != "review"

    after = tickets.artifacts_dir(proj, tid).relative_to(proj) / "menu-after-1280x600.png"
    _done(run, tid, "--file", str(after), "--title", "After: More below · More (1)")
    t = _finish(proj, tid)
    assert t["status"] == "review"
    res = pictures.check(proj, t)
    assert [p["name"] for p in res["results"]] == ["menu-after-1280x600.png"]
    assert res["widths"] == [1280]  # a 300 px cut-out of the 1280 view
    lines = [h["text"] for h in t["history"]]
    assert not any("on no task" in x for x in lines)  # a task shows the result: no noise (ORCH-4726)


def test_the_persons_own_picture_or_a_resized_copy_never_counts(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket)
    tickets.attach(proj, tid, "what-i-see.png", menu(200, 120), "human:owner", request=True)
    art = tickets.artifacts_dir(proj, tid)
    copy = _art(proj, tid, "result-1280.png", (art / "what-i-see.png").read_bytes())
    _done(run, tid, "--file", copy, "--title", "After")
    with pytest.raises(tickets.Refused, match="result-1280.png is the person's own picture"):
        _finish(proj, tid)

    tid2 = _ticket(proj, run, new_ticket, "Second")
    tickets.attach(proj, tid2, "what-i-see.png", menu(640, 384), "human:owner")
    small = _art(proj, tid2, "after-small.png", menu_half(640, 384))  # resized: flagged, never refused
    _done(run, tid2, "--file", small)
    res = pictures.check(proj, _finish(proj, tid2))
    assert res["like_owner"] == ["after-small.png"]
    assert "looks like a resized copy of the person's own picture" in res["line"]


def test_a_title_that_only_mentions_before_and_a_stray_chart_do_not_count(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket)
    a = _art(proj, tid, "login.png", menu(200, 120))
    _done(run, tid, "--file", a, "--title", "Login page, fixed before merge")
    assert [p["name"] for p in pictures.check(proj, tickets.load(proj, tid))["results"]] == ["login.png"]
    tid2 = _ticket(proj, run, new_ticket, "Weekly numbers")
    _art(proj, tid2, "chart.png", menu(200, 120))  # a data ticket's chart in its files: never makes it visual
    _done(run, tid2, "--note", "numbers checked")
    assert _finish(proj, tid2)["status"] == "review"


def test_refs_outside_the_ticket_are_never_read(proj):
    outside = proj / "secret.png"
    outside.write_bytes(menu(10, 10))
    evs = ["../../../secret.png", str(outside), ".orch/tickets/t_x/../../secret.png"]
    t = {
        "id": "t_x",
        "checklist": [{"id": "c1", "done": True, "evidence": [{"type": "file", "ref": r} for r in evs]}],
    }
    res = pictures.check(proj, t)
    assert len(res["results"]) == 3 and all(p["width"] is None for p in res["results"])


def test_a_before_picture_with_role_support_and_an_after_picture(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket)
    b = _art(proj, tid, "menu-1.png", menu(200, 120))
    a = _art(proj, tid, "menu-2.png", menu(200, 120, hint=True))
    _done(run, tid, "--file", b, "--role", "support")
    _done(run, tid, "--file", a)
    t = _finish(proj, tid)
    assert t["status"] == "review"
    res = pictures.check(proj, t)
    assert [p["name"] for p in res["before"]] == ["menu-1.png"]
    assert [p["name"] for p in res["results"]] == ["menu-2.png"]
    assert res["no_change"] == []


def test_a_result_that_is_the_before_picture_again_is_flagged_no_visible_change(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket)
    b = _art(proj, tid, "before-390.png", menu(390, 40))
    a = _art(proj, tid, "after-390.png", menu(390, 40))
    _done(run, tid, "--file", b, "--file", a)
    t = _finish(proj, tid)  # it still counts: a small fix may look the same at a glance
    res = pictures.check(proj, t)
    assert res["no_change"] == ["after-390.png"]
    assert "no visible change against the before picture: after-390.png" in res["line"]
    assert res["widths"] == [390]


def test_no_picture_takes_only_fixed_reasons_and_is_counted(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket)
    b = _art(proj, tid, "before.png", menu(200, 120))
    _done(run, tid, "--file", b)
    with pytest.raises(tickets.Refused, match="--no-picture is one of: ci-only, not-visible-yet"):
        _finish(proj, tid, no_picture="it is fine")
    t = _finish(proj, tid, no_picture="ci-only")
    assert t["status"] == "review"
    assert t["no_picture"]["reason"] == "ci-only"
    assert "No picture of the result: built in CI only" in [h["text"] for h in t["history"]]
    assert pictures.check(proj, t)["line"] == "No picture of the result: built in CI only"

    tid2 = _ticket(proj, run, new_ticket, "Other")
    _done(run, tid2, "--file", _art(proj, tid2, "before.png", menu(200, 120)))
    t2 = _finish(proj, tid2, no_picture="not-visible-yet")
    assert any("(2 unsorted tickets without one so far)" in h["text"] for h in t2["history"])


def test_the_cli_flag(proj, run, new_ticket, monkeypatch):
    tid = _ticket(proj, run, new_ticket)
    _done(run, tid, "--file", _art(proj, tid, "before.png", menu(200, 120)))
    monkeypatch.setenv("ORCH_AGENT", "claude")
    code, out, err = run("ticket", "status", tid, "done")
    assert code == 2 and "before.png is a before picture" in err
    code, out, err = run("ticket", "status", tid, "done", "--no-picture", "ci-only")
    assert code == 0, err
    assert tickets.load(proj, tid)["status"] == "review"


def test_work_without_pictures_and_a_persons_move_are_not_held(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket, "Fix the counter")
    _done(run, tid, "--note", "fixed")
    assert _finish(proj, tid)["status"] == "review"
    tid2 = _ticket(proj, run, new_ticket)
    _done(run, tid2, "--file", _art(proj, tid2, "before.png", menu(200, 120)))
    assert tickets.set_status(proj, tid2, "review", "human:tester")["status"] == "review"


def test_a_draft_ticket_without_any_picture_is_visual(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket, "New home page")
    tickets.set_kind(proj, tid, "draft", "human:tester")
    _done(run, tid, "--note", "built")
    with pytest.raises(tickets.Refused, match="visual work"):
        _finish(proj, tid)


def test_card_pictures_count_and_a_pick_of_written_plans_shows_no_look(proj):
    t = {
        "id": "t_x",
        "checklist": [],
        "questions": [
            {"card": {"kind": "draft", "preview": {"type": "compare",
                                                   "before": {"type": "img", "src": "artifacts/b.png"},
                                                   "after": {"type": "img", "src": "artifacts/a.png"}}}},
        ],
    }  # fmt: skip
    res = pictures.check(proj, t)
    assert [p["name"] for p in res["results"]] == ["a.png"] and [p["name"] for p in res["before"]] == [
        "b.png"
    ]
    plans = {"card": {"kind": "choice", "preview": {"type": "options", "options": [
        {"id": "A", "title": "A", "preview": {"type": "doc", "heading": "a.md"}},
        {"id": "B", "title": "B", "preview": {"type": "doc", "heading": "b.md"}}]}}}  # fmt: skip
    assert not pictures.shows_look(plans)
    shots = {"card": {"kind": "choice", "preview": {"type": "options", "options": [
        {"id": "A", "title": "A", "preview": {"type": "img", "src": "artifacts/a.png"}}]}}}  # fmt: skip
    assert pictures.shows_look(shots)


def test_the_review_card_shows_before_and_after_and_a_red_strip_without_a_result(proj, run, new_ticket):
    from orch import review

    tid = _ticket(proj, run, new_ticket)
    _done(run, tid, "--file", _art(proj, tid, "menu-before-1280.png", menu(200, 120)), "--role", "support")
    _done(run, tid, "--file", _art(proj, tid, "menu-after-1280.png", menu(200, 120, hint=True)))
    card = review.check_card(_finish(proj, tid), proj)
    first = [(f["ref"], f["name"]) for f in card["files"][:2]]
    assert first == [("evidence/menu-before-1280.png", "Before: menu-before-1280.png"),
                     ("evidence/menu-after-1280.png", "After: menu-after-1280.png")]  # fmt: skip
    assert card["left"]["tone"] == "ok"

    tid2 = _ticket(proj, run, new_ticket, "Phone row")
    _done(run, tid2, "--file", _art(proj, tid2, "before.png", menu(200, 120)), "--role", "support")
    card = review.check_card(_finish(proj, tid2, no_picture="ci-only"), proj)
    assert card["left"]["tone"] == "bad" and card["left"]["title"] == "No picture of the result"
    assert card["left"]["text"] == "Built in CI only. Look at the work itself before you close it."
    assert card["suggest"] == "no"
    assert {"text": "No picture of the result: built in CI only", "tone": "bad"} in card["preview"]["chips"]


def test_a_picture_that_stayed_the_same_is_read_once(proj, run, new_ticket, monkeypatch):
    """ORCH-5741: each state build of the dashboard hashed every picture of every Review card again."""
    tid = _ticket(proj, run, new_ticket)
    p = _art(proj, tid, "menu-1280.png", menu(1280, 800))
    p = proj / ".orch" / "tickets" / tid / "artifacts" / "menu-1280.png"
    reads, real = [], type(p).read_bytes
    monkeypatch.setattr(type(p), "read_bytes", lambda self: reads.append(self.name) or real(self))
    first = pictures._Prints(proj).get(p)
    assert pictures._Prints(proj).get(p) == first and reads == ["menu-1280.png"]
    p.write_bytes(menu(390, 800))
    again = pictures._Prints(proj).get(p)
    assert again["size"][0] == 390 and again["sha"] != first["sha"] and len(reads) == 2
    link = p.with_name("link.png")
    link.symlink_to(p)
    assert pictures._Prints(proj).get(link) is None  # a link is still no picture
