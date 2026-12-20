"""Source contracts for the paste-first new ticket dialog."""

from .webjs import WEB, all_js


def test_new_ticket_has_one_large_paste_box_and_optional_metadata():
    js = (WEB / "pages" / "newticket.js").read_text()
    assert "'What needs doing?'" in js
    assert "input.rows = 3; input.maxLength = 500000; input.required = true" in js
    assert "What should the helper do? A sentence or a long text; it is split into tasks." in js
    # Simpler window: helper, due date and "done when" are shown plainly, not behind "More options".
    assert "More options" not in js
    assert "t ? ['owner', 'due', 'note', 'done_when'] : []" in js
    assert "'Done when'" in js
    # ORCH-2162 (option A): request with its files and parts, the helper, Save ticket and Start now side by side,
    # then one plain "Optional" box
    assert "el('h2', 'new-ticket-side-title', 'Optional')" in js
    assert (
        "form.append(fields, ...(spaceBox ? [spaceBox] : []), ...(helperBox ? [helperBox] : []), go, more, reload)"
        in js
    )  # ORCH-4500: the Space card sits before the helper
    assert (
        "startCell.append(startBtn, startLine, startFix, planLabel)" in js
    )  # ORCH-3732: Sign in next to the greyed Start now
    assert "'Describe what needs doing before you continue.'" in js
    for removed in ("One point per line", "Something new", "Something broken", "Small job"):
        assert removed not in js


def test_paste_title_and_description_use_existing_create_action():
    js = all_js()
    assert "const fullText = inputs.text.value;" in js
    # one helper builds the ticket.new args for the main ticket and for each ticket of an epic (ORCH-14)
    assert "const base = ticketFromText(fullText, shortText, longText, files);" in js
    assert "short.length <= 1500" in js
    assert "inputs.text.setCustomValidity(empty ? EMPTY_TICKET : '')" in js
    assert "const args = {...base" in js and "act('ticket.new', args, {id:newActIdOnce})" in js
    assert "long_text:longText" in js
    assert "files.map(({name, text, data})" in js


def test_attachments_and_safe_preview():
    js = (WEB / "pages" / "newticket.js").read_text()
    assert "maxLength = 20000" not in js
    assert "button('＋ Add files', 'btn outline sm new-ticket-attach'" in js
    assert "At most" not in js  # no file-count limit
    assert "up to 25 MB each" in js  # the real per-file limit
    assert "for (const target of [form])" in js  # drops land on the whole form
    assert "pre.textContent = file.text.slice(0, 200000)" in js
    assert "innerHTML" not in js
    assert "URL.revokeObjectURL" in js
    assert "previewActions.firstChild.textContent = 'Close'" in js
    app = (WEB / "app.js").read_text()
    assert "body.length < 60000 ? {keepalive:true} : {}" in app


def test_edit_and_create_start_semantics_are_preserved():
    js = all_js()
    assert (
        "act('ticket.edit', {ticket:t.id, owner:values.owner, due:values.due, note:values.note, done_when:values.done_when, if_revision:t.revision})"
        in js
    )
    assert (
        "let startAfter = false" in js
    )  # ORCH-1852: Save ticket is the default; Start now is pressed on purpose
    assert "if (!created) startAfter = true; form.requestSubmit()" in js  # Start now
    assert "const planFirst = (startAfter || !startBtn) && !!planBox?.checked" in js  # Show me the plan first
    assert "act('run.start', {ticket:created.id})" in js
    assert "t.title === values.title && !previous.has(t.id)" in js
    assert "creationUnresolved = true" in js
    assert "submit.disabled = creationUnresolved" in js
    assert "The ticket was created, but the helper did not start: " in js
    assert "The ticket was created, but could not be found in the reply." in js


def test_paste_styles_are_scoped_to_new_ticket():
    css = (WEB / "pages" / "newticket.css").read_text()
    assert ".new-ticket .new-ticket-text" in css
    for rule in (
        "width: 100%",
        "resize: vertical",
        "font-size: 16px",
        "min-height: 44px",
    ):
        assert rule in css


def test_window_closes_through_the_shared_overlay_and_uses_the_shared_date_picker():
    js = (WEB / "pages" / "newticket.js").read_text()
    assert "'Close new ticket'" not in js  # the Close button, Esc and backdrop come from kit/overlay.js
    assert "window.UI.date(dueInput, dueToggle, null, {time:true})" in js
    assert "ticketDatePicker" not in js
