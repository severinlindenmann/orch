"""ORCH-7035: the page is told which tickets are permanent, so it offers no Close it on their result."""

from orch_dashboard import data


def test_a_permanent_ticket_is_marked():
    for t in ({"kept_open": True}, {"ext": {"automation": {"cron": "0 6 * * *", "script": "x"}}}):
        data._mark_permanent(t)
        assert t["permanent"] is True


def test_a_stored_mark_never_counts():
    t = {"permanent": True}
    data._mark_permanent(t)
    assert "permanent" not in t


def test_a_repeating_report_is_not_marked():
    t = {"ext": {"automation": {"recurring": True, "cron": "0 7 * * *"}}}
    data._mark_permanent(t)
    assert "permanent" not in t
