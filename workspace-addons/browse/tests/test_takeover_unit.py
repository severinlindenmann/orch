"""Take over and give back (ORCH-1495): the lock, the lease, the pause, and the input checks (no browser)."""

import math

import pytest

from orch_browse import takeover
from orch_browse.takeover import Control, Pressed, Rate, Refused, check_batch, to_cdp


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_take_waits_for_the_helper_then_the_person_drives():
    c = Control(Clock())
    assert c.snapshot()["state"] == "helper" and c.helper_may_run()
    assert c.take("pageA", 0) == "finishing"
    assert not c.helper_may_run()
    e = c.epoch
    assert c.settled(e) and c.state == "person" and c.holder == "pageA"
    assert c.snapshot("pageA")["mine"] and not c.snapshot("pageB")["mine"]


def test_a_take_over_needs_the_current_epoch_and_one_holder():
    c = Control(Clock())
    with pytest.raises(Refused, match="changed hands"):
        c.take("pageA", 5)
    c.take("pageA", 0)
    c.settled(c.epoch)
    with pytest.raises(Refused, match="Another page"):
        c.take("pageB", c.epoch)
    assert c.take("pageA", c.epoch) == "person"  # the holder asking again changes nothing
    with pytest.raises(Refused):
        c.take("", c.epoch)
    with pytest.raises(Refused):
        c.take("pageA", True)  # a bool is not an epoch


def test_settled_only_for_the_same_take_over():
    c = Control(Clock())
    c.take("pageA", 0)
    old = c.epoch
    c.give("pageA", old)  # changed their mind while finishing
    assert c.state == "helper"
    assert not c.settled(old)
    assert c.state == "helper"


def test_give_back_records_the_time_once():
    clock = Clock(1000.0)
    c = Control(clock)
    c.take("pageA", 0)
    c.settled(c.epoch)
    clock.t = 1120.0
    with pytest.raises(Refused, match="Another page"):
        c.give("pageB", c.epoch)
    assert c.give("pageA", c.epoch)
    assert c.state == "helper" and c.holder is None
    lines = c.take_used()
    assert len(lines) == 1 and lines[0].startswith("A person used the browser from ")
    assert "nothing typed was kept by orch" in lines[0]
    assert c.take_used() == []


def test_a_lost_page_pauses_and_never_resumes_the_helper():
    clock = Clock()
    c = Control(clock)
    c.take("pageA", 0)
    c.settled(c.epoch)
    assert not c.lost("pageB")  # another page leaving changes nothing
    assert c.lost("pageA")
    assert c.state == "paused" and c.holder is None and not c.helper_may_run()
    clock.t += 10_000
    assert not c.expired()
    assert c.state == "paused"
    # someone takes over again (another page): straight to them
    assert c.take("pageB", c.epoch) == "person"
    c.lost("pageB")
    # any watching page may give back while paused
    assert c.give("pageC", c.epoch) and c.state == "helper"


def test_a_lost_page_while_finishing_drops_the_take_over():
    c = Control(Clock())
    c.take("pageA", 0)
    assert c.lost("pageA")
    assert c.state == "helper"


def test_the_lease_runs_out_into_paused_and_renewing_keeps_it():
    clock = Clock()
    c = Control(clock)
    c.take("pageA", 0)
    c.settled(c.epoch)
    clock.t += takeover.LEASE_SECONDS - 1
    c.renew("pageA", c.epoch)
    clock.t += takeover.LEASE_SECONDS - 1
    assert not c.expired()
    clock.t += 2
    assert c.expired() and c.state == "paused"
    with pytest.raises(Refused):
        c.renew("pageA", c.epoch)


def test_cancel_only_while_finishing_and_by_the_holder():
    c = Control(Clock())
    with pytest.raises(Refused, match="no step"):
        c.cancel("pageA", 0)
    c.take("pageA", 0)
    with pytest.raises(Refused):
        c.cancel("pageB", c.epoch)
    c.cancel("pageA", c.epoch)  # the broker stops the step, then settled()


def test_asking_is_separate_from_control():
    c = Control(Clock())
    c.ask("  Please sign in\nto the portal  " + "x" * 400)
    snap = c.snapshot()
    assert snap["state"] == "helper" and snap["asking"].startswith("Please sign in to the portal")
    assert len(snap["asking"]) <= 300
    e = c.epoch
    c.unask()
    assert "asking" not in c.snapshot() and c.epoch == e  # asking never changes the owner


# ---------------------------------------------------------------------------- the input


def test_rate_drops_bursts_but_refills():
    clock = Clock(0.0)
    r = Rate(clock, rate=10, burst=3)
    assert [r.take() for _ in range(4)] == [True, True, True, False]
    clock.t = 0.2
    assert r.take() and r.take() and not r.take()


def test_mouse_events_inside_the_picture_map_to_page_pixels():
    ev = check_batch([{"t": "down", "x": 640, "y": 400, "button": "left", "count": 1}], 1280, 800)
    method, p = to_cdp(ev[0], 1280, 800, 1280, 800, 1)
    assert method == "Input.dispatchMouseEvent"
    assert p == {
        "type": "mousePressed",
        "x": 640.0,
        "y": 400.0,
        "modifiers": 0,
        "button": "left",
        "buttons": 1,
        "clickCount": 1,
    }
    # a smaller picture of the same page: scaled up
    ev = check_batch([{"t": "move", "x": 320, "y": 200}], 640, 400)
    _m, p = to_cdp(ev[0], 640, 400, 1280, 800)
    assert (p["x"], p["y"]) == (640.0, 400.0)
    ev = check_batch([{"t": "wheel", "x": 1, "y": 1, "dx": 0, "dy": 120}], 1280, 800)
    _m, p = to_cdp(ev[0], 1280, 800, 1280, 800)
    assert p["type"] == "mouseWheel" and p["deltaY"] == 120


@pytest.mark.parametrize(
    "ev",
    [
        {"t": "move", "x": 1280, "y": 10},  # just outside: refused, never clamped to the edge
        {"t": "move", "x": -1, "y": 10},
        {"t": "move", "x": math.nan, "y": 10},
        {"t": "move", "x": math.inf, "y": 10},
        {"t": "move", "x": "10", "y": 10},
        {"t": "move", "x": True, "y": 10},
        {"t": "move", "x": 1, "y": 1, "extra": 1},
        {"t": "down", "x": 1, "y": 1, "button": "back", "count": 1},
        {"t": "down", "x": 1, "y": 1, "button": "left", "count": 9},
        {"t": "key", "type": "down", "key": "F12"},
        {"t": "key", "type": "down", "key": "a"},  # a plain letter is text, not a key
        {"t": "key", "type": "press", "key": "Enter"},
        {"t": "text", "text": ""},
        {"t": "text", "text": 5},
        {"t": "eval", "text": "x"},
        "move",
    ],
)
def test_odd_events_are_refused(ev):
    with pytest.raises(Refused):
        check_batch([ev], 1280, 800)


def test_batch_size_text_length_and_no_picture_are_refused():
    with pytest.raises(Refused):
        check_batch([], 1280, 800)
    with pytest.raises(Refused):
        check_batch([{"t": "move", "x": 1, "y": 1}] * (takeover.MAX_EVENTS + 1), 1280, 800)
    with pytest.raises(Refused, match="2000"):
        check_batch([{"t": "text", "text": "a" * 1500}, {"t": "paste", "text": "b" * 501}], 1280, 800)
    assert check_batch([{"t": "paste", "text": "b" * 2000}], 1280, 800)
    with pytest.raises(Refused, match="no picture"):
        check_batch([{"t": "move", "x": 1, "y": 1}], 0, 0)
    with pytest.raises(Refused):
        check_batch({"t": "move"}, 1280, 800)


def test_keys_shortcuts_and_text():
    evs = check_batch(
        [
            {"t": "key", "type": "down", "key": "Enter"},
            {"t": "key", "type": "up", "key": "Enter"},
            {"t": "key", "type": "down", "key": "A", "mod": takeover.MOD_META},
            {"t": "text", "text": "grüezi\x00\x07 mitenand"},
        ],
        1280,
        800,
    )
    m, p = to_cdp(evs[0], 1280, 800, 1280, 800)
    assert m == "Input.dispatchKeyEvent" and p["type"] == "keyDown" and p["text"] == "\r"
    _m, p = to_cdp(evs[1], 1280, 800, 1280, 800)
    assert p["type"] == "keyUp" and "text" not in p
    _m, p = to_cdp(evs[2], 1280, 800, 1280, 800)
    assert p["commands"] == ["selectAll"] and p["key"] == "a"
    m, p = to_cdp(evs[3], 1280, 800, 1280, 800)
    assert m == "Input.insertText" and p == {"text": "grüezi mitenand"}  # control characters dropped


def test_pressed_keys_and_buttons_are_released():
    pr = Pressed()
    for ev in check_batch(
        [
            {"t": "down", "x": 10, "y": 20, "button": "left", "count": 1},
            {"t": "key", "type": "down", "key": "ArrowDown"},
            {"t": "key", "type": "down", "key": "Tab"},
            {"t": "key", "type": "up", "key": "Tab"},
        ],
        1280,
        800,
    ):
        m, p = to_cdp(ev, 1280, 800, 1280, 800)
        pr.note(ev, m, p)
    assert pr.mask() == 1
    rel = pr.releases()
    assert ("Input.dispatchMouseEvent", "mouseReleased") in [(m, p["type"]) for m, p in rel]
    assert [p["key"] for m, p in rel if m == "Input.dispatchKeyEvent"] == ["ArrowDown"]
    assert pr.releases() == [] and pr.mask() == 0


def test_the_give_back_reopens_only_the_origin_without_user_or_password():
    o = takeover.origin_of
    assert o("https://me:secret@site.test/x?q=1#frag") == ("https://site.test/", "site.test")
    assert o("http://site.test:8080/app/route/typed-words") == ("http://site.test:8080/", "site.test")
    assert o("https://[2001:db8::1]:8443/p?q=1") == ("https://[2001:db8::1]:8443/", "2001:db8::1")
    assert o("about:blank") == ("", "")
    assert o("chrome-error://chromewebdata/") == ("", "")
    assert o("http://[bad") == ("", "")


def test_a_lease_that_ran_out_is_never_renewed():
    clock = Clock()
    c = Control(clock)
    c.take("pageA", 0)
    c.settled(c.epoch)
    clock.t += takeover.LEASE_SECONDS + 1
    with pytest.raises(Refused, match="ran out"):
        c.renew("pageA", c.epoch)
    assert c.state == "paused"


def test_the_send_site_belongs_to_one_hold_of_one_page():
    """Owner pick A (q1): the ticked site counts only while that person drives; every other change clears it."""
    from orch_browse.takeover import Control, Refused

    c = Control(clock=lambda: 1000.0)
    c.take("p1", 0)
    c.allow_sends("p1", c.epoch, "site.test", ["site.test"])  # may tick while finishing
    assert c.may_send_to("site.test") is None  # but nothing leaves until the person drives
    assert c.settled(c.epoch)
    assert c.may_send_to("site.test") == "site.test" and c.may_send_to("www.site.test") == "site.test"
    assert c.may_send_to("evilsite.test") is None and c.may_send_to("site.test.evil") is None
    assert c.snapshot("p1")["send_site"] == "site.test"
    with pytest.raises(Refused):
        c.allow_sends("p2", c.epoch, None, ["site.test"])
    with pytest.raises(Refused):
        c.allow_sends("p1", c.epoch, "other.test", ["site.test"])
    with pytest.raises(Refused):
        c.allow_sends("p1", c.epoch - 1, None, ["site.test"])
    c.lost("p1")  # paused: nothing leaves, and taking over again starts with no site
    assert c.may_send_to("site.test") is None
    c.take("p2", c.epoch)
    assert c.state == "person" and c.may_send_to("site.test") is None
    c.allow_sends("p2", c.epoch, "site.test", ["site.test"])
    c.allow_sends("p2", c.epoch, None, ["site.test"])  # untick
    assert c.may_send_to("site.test") is None
    c.allow_sends("p2", c.epoch, "site.test", ["site.test"])
    c.give("p2", c.epoch)
    assert c.send_site is None and c.may_send_to("site.test") is None


# ---------------------------------------------------------------- the hold's bookkeeping (ORCH-3873, was broker.py)


def _person(c, page="p1"):
    c.take(page, c.epoch)
    c.settled(c.epoch)
    return c


def test_sends_are_counted_per_hold_and_flushed_once():
    c = _person(Control(Clock()))
    assert c.sent("site.test") == 1 and c.sent("site.test") == 2 and c.sent("one.test") == 1
    assert c.hold_ended() is None  # still driving: nothing settled
    c.give("p1", c.epoch)
    assert c.hold_ended() == "While a person had the browser they sent forms: 2 to site.test."
    assert c.hold_ended() is None and c.sends == {}  # once


def test_a_single_send_needs_no_closing_line():
    c = _person(Control(Clock()))
    c.sent("site.test")
    assert c.flush_sends() is None and c.sends == {}


def test_stopped_sends_become_the_helpers_lines_after_the_hold():
    c = _person(Control(Clock()))
    c.stopped_unpicked("b.test")
    c.stopped_unpicked("a.test")
    c.stopped_unpicked("a.test")
    c.lost("p1")  # paused: the hold ended
    c.hold_ended()
    lines = c.person_lines()
    assert lines == [takeover.stopped_line("a.test", 2), takeover.stopped_line("b.test", 1)]
    assert c.person_lines() == []  # once each


def test_person_lines_put_the_used_line_first():
    clock = Clock(1000.0)
    c = _person(Control(clock))
    c.stopped_unpicked("a.test")
    clock.t = 1060.0
    c.give("p1", c.epoch)
    c.hold_ended()
    lines = c.person_lines()
    assert lines[0].startswith("A person used the browser from") and "1 send to a.test" in lines[1]


def test_form_sends_are_let_through_or_stopped_once_each():
    c = Control(Clock())
    c.form_asked("https://a.test/?q=1", True)
    c.form_asked("https://b.test/?q=2", False)
    assert c.take_allowed_form("https://a.test/?q=1") and not c.take_allowed_form("https://a.test/?q=1")
    assert not c.take_allowed_form("https://b.test/?q=2")
    assert c.take_stopped_form("https://b.test/?q=2") and not c.take_stopped_form("https://b.test/?q=2")
    for i in range(150):
        c.form_asked(f"https://a.test/?q={i}", True)
    assert len(c.allowed_navs) == 100  # bounded


def test_only_web_addresses_are_kept_for_give_back():
    c = Control(Clock())
    c.saw_address("https://shop.test/cart?x=1")
    c.saw_address("chrome-error://chromewebdata/")
    c.saw_address("about:blank")
    assert c.last_web_url == "https://shop.test/cart?x=1"
    assert takeover.origin_of(c.last_web_url) == ("https://shop.test/", "shop.test")


def test_quiet_counts_waiting_helper_commands_and_a_person_driving():
    c = Control(Clock())
    assert c.quiet()
    c.wait_begin()
    assert not c.quiet()
    c.wait_end()
    c.wait_end()  # never below zero
    assert c.waiting == 0 and c.quiet()
    _person(c)
    assert not c.quiet()
    c.lost("p1")
    assert c.state == "paused" and c.quiet()


def test_cancel_marks_only_the_step_it_stopped():
    c = Control(Clock())
    c.take("p1", 0)
    step, other = object(), object()
    with pytest.raises(Refused):
        c.cancel_begin("p2", c.epoch, step)  # not the holder: nothing marked
    assert not c.resetting and not c.was_cancelled(step)
    c.cancel_begin("p1", c.epoch, step)
    assert c.resetting and c.was_cancelled(step) and not c.was_cancelled(other)
    c.cancel_end()
    c.step_ended()
    assert not c.resetting and not c.was_cancelled(step)
    c.cancel_begin("p1", c.epoch, None)  # no step running: nothing to mark
    assert not c.was_cancelled(None)


def test_control_owns_the_pressed_keys_and_the_rate():
    c = Control(Clock())
    assert isinstance(c.pressed, Pressed) and isinstance(c.rate, Rate)
