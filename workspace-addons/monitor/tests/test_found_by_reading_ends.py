"""Found by reading: a rule's end date (`ends`: YYYY-MM-DD).

1. The day was judged on the UTC calendar: east of UTC a rule lived on into the next day, west of it the rule
   was removed in the afternoon of its last day.
2. A date that does not exist (31 Feb, month 13) was taken, and such a rule then ended on some other day or not
   in that year at all.
"""

import calendar
import time

import pytest

from orch_monitor import loop, rules

RULE = {
    "id": "r_ends0001",
    "title": "Tell me about node",
    "watch": {"programs": "node"},
    "when": {"metric": "count", "over": 3},
    "then": {"do": "tell"},
}


@pytest.fixture
def zone(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("this computer cannot change its time zone for a test")

    def use(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield use
    monkeypatch.undo()
    time.tzset()


def _utc(y, mo, d, h, mi=0):
    return float(calendar.timegm((y, mo, d, h, mi, 0)))


def test_a_rule_ends_when_its_day_is_over_where_the_computer_is(zone, tmp_path):
    rule = rules.validate({**RULE, "ends": "2026-12-23"})
    zone("Pacific/Auckland")  # 13 hours ahead of UTC in December
    assert not loop._ended(tmp_path, rule, _utc(2026, 12, 23, 10, 30))  # 23:30 on the 23rd there
    assert loop._ended(tmp_path, rule, _utc(2026, 12, 23, 11, 30)), "00:30 on the 24th there: the day is over"
    zone("America/Los_Angeles")  # 8 hours behind UTC
    assert not loop._ended(tmp_path, rule, _utc(2026, 12, 24, 4, 0)), "20:00 on the 23rd there: still its day"
    assert loop._ended(tmp_path, rule, _utc(2026, 12, 24, 8, 30))  # 00:30 on the 24th there


@pytest.mark.parametrize("ends", ["2026-02-31", "2026-13-01", "2026-00-10", "2027-02-29"])
def test_an_end_date_that_is_no_day_is_refused(ends):
    with pytest.raises(rules.RuleError, match="ends is"):
        rules.validate({**RULE, "ends": ends})


def test_a_real_end_date_is_kept_as_the_day():
    assert rules.validate({**RULE, "ends": "2026-12-23"})["ends"] == "2026-12-23"
    assert rules.validate({**RULE, "ends": "2028-02-29"})["ends"] == "2028-02-29"
