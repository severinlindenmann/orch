"""Chat + Groups page contracts (pages/chat.js, chat.css): feature-detected groups, no VPN names, safe DOM, 44 px targets."""

import json
import re

from tests import webjs

JS = (webjs.WEB / "pages" / "chat.js").read_text(encoding="utf-8")
CSS = (webjs.WEB / "pages" / "chat.css").read_text(encoding="utf-8")


def test_page_is_wired_into_the_shell():
    app = (webjs.WEB / "app.js").read_text(encoding="utf-8")
    assert "chatPage()" in app and "navLink('#chat', 'Chat'" in app
    assert "function generalPage" not in webjs.all_js()
    index = (webjs.WEB / "index.html").read_text(encoding="utf-8")
    assert "pages/chat.js" in index and "pages/chat.css" in index


def test_groups_render_only_when_data_exists():
    assert "state?.groups?.hosted" in JS and "state?.groups?.joined" in JS
    for text in (
        "'Finished groups'",
        " · you can read, not reply",
        "Search chats",
        "'Show earlier messages'",
        "Your helper starts each day without yesterday’s conversation.",
        "'Needs your OK'",
        "is thinking…",
        "Your helper is writing…",
        "Not sent. Check the connection.",
        "Saved. Your helper reads it when it starts.",
        "Members",
        "Remove from group",
        "Answer on your phone or in ",
    ):
        assert text in JS
    assert "'chat.say'" in JS and "'group.say'" in JS and "'group.remove'" in JS and "'group.add'" in JS
    assert "chat.group_" not in JS
    # one entry point to Earlier, no counter chips, no second name for the AI where a person reads it
    for gone in (
        "Done groups → History",
        "'All History'",
        "From phone · ",
        "Running · ",
        "Context cleared daily",
        "'Chat · '",
        "A new conversation starts each day at 04:00",  # ORCH-2171: earlier days by scrolling up, no rule to read
        "'Back to today'",
    ):
        assert gone not in JS, gone


def test_history_is_read_only_and_data_never_goes_through_innerhtml():
    assert "/api/chat/days" in JS and "/api/chat/day/" in JS
    assert "innerHTML" not in JS
    assert not re.search(r"vpn|netbird", JS, re.IGNORECASE)


def test_css_is_scoped_small_screens_and_touch_targets():
    assert "min-height:44px" in CSS
    assert "@media" in CSS and "prefers-reduced-motion" in CSS
    selectors = re.findall(r"(?m)^([^{@}/]+)\{", CSS)
    # the one rule outside .chat-page lets the Chat frame fill the page (ORCH-2171: full height, no page title)
    assert selectors and all(
        s.strip().startswith(".chat-page") or s.strip() == ".page:has(>.chat-frame)" for s in selectors
    )


def test_group_talk_is_marked_by_the_data_layer(ws):
    from orch_dashboard.data import load_tickets

    tdir = ws / ".orch" / "tickets"
    path = next(tdir.glob("t_weekly01.json"))
    t = json.loads(path.read_text())
    t["history"] = [
        {
            "at": "2026-11-08T10:00:00+01:00",
            "by": "agent:Home",
            "text": "hi",
            "via": "relay",
            "chat_message": True,
        },
        {
            "at": "2026-11-08T10:01:00+01:00",
            "by": "human:me",
            "text": "yo",
            "via": "dashboard",
            "chat_message": True,
        },
        {"at": "2026-11-08T10:01:30+01:00", "by": "agent:Home", "text": "Added a task", "via": "relay"},
        {"at": "2026-11-08T10:01:40+01:00", "by": "agent:Home", "text": "Claude started", "via": "dashboard"},
        {"at": "2026-11-08T10:02:00+01:00", "by": "agent:x", "text": "note", "via": "cli"},
    ]
    path.write_text(json.dumps(t))
    got = next(x for x in load_tickets(ws)[0] if x["id"] == "t_weekly01")["history"]
    assert [bool(e.get("in_chat")) for e in got] == [True, True, False, False, False]
    assert "in_chat === true" in JS and "rel' + 'ay" not in JS


def test_legacy_lines_count_only_from_a_person_or_the_relay_phone_intake_never_via_alone():
    from orch_dashboard.mobile import is_chat_entry

    assert is_chat_entry({"at": "2026-11-01T10:00:00Z", "by": "human:me", "via": "dashboard", "text": "x"})
    assert is_chat_entry(
        {"at": "2026-11-01T10:00:00Z", "by": "agent:relay from ph_abc", "via": "phone", "text": "x"}
    )
    assert not is_chat_entry(
        {"at": "2026-11-01T10:00:00Z", "by": "agent:x", "via": "phone", "text": "x"}
    )  # ORCH_VIA=phone spoof
    assert not is_chat_entry({"by": "agent:x", "via": "relay", "text": "Added a task"})
    assert not is_chat_entry({"by": "human:me", "via": "dashboard", "text": "x", "chat_message": False})
    assert is_chat_entry({"by": "agent:x", "via": "cli", "text": "x", "chat_message": True})
    assert not is_chat_entry(
        {"at": "2026-12-01T10:00:00Z", "by": "human:me", "via": "dashboard", "text": "x"}
    )  # unflagged and new


def test_open_agent_proposal_and_moved_conversation():
    app = (webjs.WEB / "app.js").read_text()
    index = (webjs.WEB / "index.html").read_text()
    assert 'data-action="open-agent"' in index
    assert "getElementById('open-agent').hidden = snapshot" in app
    assert '<span class="btn-word-wide">Chat</span></button>' in index and ">Open agent<" not in index
    for text in (
        "New conversation with your helper",
        "Talk it through first. When you are ready, the helper can make the ticket.",
        "Make ticket",
        "This conversation now belongs to ticket",
        "chat.make_ticket",
        "convo_start",
        "moved_to",
    ):
        assert text in JS


def test_open_helper_lives_in_the_topbar_only():
    app = (webjs.WEB / "app.js").read_text(encoding="utf-8")
    index = (webjs.WEB / "index.html").read_text(encoding="utf-8")
    # the shell moved "Chat" out of the sidebar nav; the topbar button is the one entry
    assert "nav-helper" not in app and "'data-nav':'open-agent'" not in app
    # on a phone it opens the chat of the ticket on the page, where there is one (ORCH-4701); else the Chat page
    assert (
        "getElementById('open-agent').addEventListener('click', () => "
        "{ if (!liveLayerPhone() || !chatFollowPhone()) chatOpenAgent(); })" in app
    )
    assert 'id="open-agent"' in index


def test_open_agent_button_sits_directly_left_of_new_ticket():
    from pathlib import Path

    web = Path(__file__).parents[1] / "src" / "orch_dashboard" / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    css = (web / "style.css").read_text(encoding="utf-8")
    assert html.index('id="open-agent"') < html.index('id="new-ticket"')
    assert html.index('id="new-ticket"') - html.index('id="open-agent"') < 400  # adjacent buttons
    assert 'class="topbar-actions"' in html and html.index('class="topbar-actions"') < html.index(
        'id="open-agent"'
    )
    assert (
        ".topbar>.topbar-actions{display:flex;flex:0 0 auto;flex-wrap:nowrap" in css
    )  # one row at 390 px too


def test_ticket_chats_are_wired_after_the_chat_page():
    """Ticket chats (ORCH-1168): pages/ticketchat.js loads right after chat.js (it wraps its functions), the page
    server serves it, it writes text only (no innerHTML) and it sends only the chat ops the action table knows."""
    from orch_dashboard import actions

    index = (webjs.WEB / "index.html").read_text(encoding="utf-8")
    assert '<script src="pages/chat.js"></script>\n<script src="pages/ticketchat.js"></script>' in index
    # ORCH-4585: the helper's chats build on both (they wrap the list, the header and Send)
    assert (
        '<script src="pages/ticketchat.js"></script>\n<script src="pages/helperchats.js"></script>' in index
    )
    assert "ticketchat" in (webjs.WEB.parent / "server.py").read_text(encoding="utf-8")
    tc = (webjs.WEB / "pages" / "ticketchat.js").read_text(encoding="utf-8")
    assert "innerHTML" not in tc and "insertAdjacentHTML" not in tc
    sent = set(re.findall(r"act\('([a-z.]+)'", tc))
    assert sent == {"chat.read", "chat.say", "run.start"} and sent <= set(actions.OPS)
    # ORCH-2538 (draft A): Chat info beside the chat replaced the Decided list; answers stay in the chat
    assert "'Chat info'" in tc and "'Ticket chat'" in tc
    # ORCH-3018: ticket chats join the one list newest first, no Tickets heading
    assert "chatMoreRows = " in tc and "'Tickets'" not in tc
    assert "let chatRich" in JS  # ticketchat.js widens it


def test_helper_picture_is_not_a_spinner_look_and_phone_header_stacks():
    # ORCH-2527: the sunburst "spark" icon read as a busy spinner beside "Not running"
    assert "iconEl('spark')" not in JS
    assert "chat-helper-pic', 'aria-hidden':'true'}, iconEl('comment')" in JS
    assert (
        ".chat-page .chat-head-meta{flex-direction:column;align-items:flex-start;white-space:normal}" in CSS
    )  # E2E r12 #24: wraps, never cut


def test_ticket_chat_add_offers_only_workspaces_that_talk_both_ways():
    """ORCH-2846: before the group exists, + Add lists only contacts the admin lets text this workspace both ways
    (`both_ways` from orch chat contacts), the same rule the group's own `connectable` list follows; no invite."""
    tc = (webjs.WEB / "pages" / "ticketchat.js").read_text(encoding="utf-8")
    assert "const tcTalks = c => c?.can?.chat && c?.both_ways === true;" in tc
    assert "chatDm.contacts.filter(tcTalks)" in tc and "chatDm.contacts.some(tcTalks)" in tc
    assert "c?.can?.chat)" not in tc
    assert "Only workspaces the admin lets talk with this one show here." in tc
