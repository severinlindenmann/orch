"""Windows e2e r12 small fixes (ORCH-4183): the shape of the page code that the browser tests do not reach."""

from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "src" / "orch_dashboard" / "web" / "pages"
SRC = Path(__file__).resolve().parents[1] / "src" / "orch_dashboard"


def test_home_never_lists_the_dashboard_as_stopped_while_it_serves():  # r12 #32
    s = (WEB / "home.js").read_text(encoding="utf-8")
    assert "s.addon !== 'dashboard'" in s


def test_tickets_list_counts_tasks_like_the_ticket_page():  # r12 #33
    s = (WEB / "tickets.js").read_text(encoding="utf-8")
    assert "array(t.checklist).filter(task => !task.wont_do)" in s
    assert "tasks.filter(window.DashHelpers.resolved)" not in s


def test_open_in_live_is_outlined_when_no_helper_is_set_up():  # r12 #35
    s = (WEB / "ticket.js").read_text(encoding="utf-8")
    assert "filled || yourTurn || ticketNoHelperTool() ? 'outline' : 'primary'" in s


def test_the_pages_are_made_before_the_first_link_opens():  # r12 #37
    s = (SRC / "server.py").read_text(encoding="utf-8")
    assert 'versioned_page(web_file(page))' in s.split("def warm(srv)")[1].split("def warm_views")[0]
