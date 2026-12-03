"""Round 9 Nov, dashboard A: source contracts for fb2, fb6, fb15, fb29, fb30."""

from tests import webjs


def test_home_has_no_next_step_line_and_lists_the_whole_needs_list():
    home = (webjs.WEB / "pages/home.js").read_text()
    assert "Next step" not in home  # fb6
    assert "'Send back'" not in home and "'Mark done'" not in home  # Dash 04: sign-off is in the result view
    # UX round 15 Nov, item 4: no fold; one row and one button per further item, notices are one quiet line
    assert "needsOpen" not in home and "' more questions'" not in home
    # O-01 D (28 Nov): no question or result row at all; what is neither blocked nor on Review is a quiet row
    assert "needListRow" not in home and "noteRow" in home and "notesLine" in home


def test_new_ticket_button_stays_right_with_hidden_switch():
    css = (webjs.WEB / "style.css").read_text()
    assert (
        ".topbar>.topbar-actions{display:flex;flex:0 0 auto;flex-wrap:nowrap;gap:8px;align-items:center;margin-left:auto}"
        in css
    )
    assert "mm-toggle" not in css  # the phone switch is gone (ORCH-2833): nothing sits before the actions


def test_send_button_states_and_live_session_strip():
    chat = (webjs.WEB / "pages/chat.js").read_text()
    assert "'data-state':sending ? 'sending' : draft.trim() ? 'ready' : 'empty'" in chat  # fb30
    ticket = (webjs.WEB / "pages/ticket.js").read_text()
    assert "'Watch (read only)'" in ticket and "'Take over (you can type)'" in ticket  # fb15
    assert "' --watch'" in ticket
