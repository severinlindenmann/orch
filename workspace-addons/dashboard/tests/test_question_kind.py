"""Answers wait 5 s with Undo, and one-tap answers are for plain questions only: every place that mounts the shared
question card from a ticket question passes its `kind`, and the needs-row dialog (permission and add-on questions) never asks for one-tap."""

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "src" / "orch_dashboard" / "web"
KIT = Path(__file__).resolve().parents[3] / "workspace" / "src" / "orch_ui" / "static"


def test_an_answer_on_the_ticket_page_can_be_undone():
    app = (WEB / "app.js").read_text()
    call = re.search(r"mountQuestion\(host, \{[^\n]*\},\n[^\n]*\}\);", app)
    # ORCH-6585: the page says "you can undo it", so its card waits 5 s with Undo like Home's row; nothing goes at once
    assert call and "oneTap" not in call.group(0) and "kind:q.kind" in call.group(0)


def test_needs_row_dialog_never_asks_for_one_tap():
    ticket = (WEB / "pages" / "ticket.js").read_text()
    line = next(x for x in ticket.splitlines() if "lock:'needs-you'" in x)
    assert "oneTap" not in line


def test_the_shared_card_needs_both_oneTap_and_no_kind():
    card = (KIT / "question-card.js").read_text()
    assert "immediate: question.oneTap === true && question.kind == null" in card


def test_every_ticket_question_mount_passes_the_helpers_reason():
    """ORCH-3400: the helper's reason for its suggested answer (`orch ask --because`) reaches the shared card from
    the ticket page and Chat (app.js), the Home needs-row dialog and an add-on page's question (ticket.js)."""
    app = (WEB / "app.js").read_text()
    ticket = (WEB / "pages" / "ticket.js").read_text()
    calls = re.findall(r"mountQuestion\(host, \{[^\n]*\}", app) + re.findall(
        r"mountQuestion\(host, \{[^\n]*\}", ticket
    )
    assert len(calls) == 3
    assert all("because:" in c for c in calls), calls
    assert "because:row.answer.because" in ticket
    card = (KIT / "question-card.js").read_text()
    assert "option.suggested && because" in card
