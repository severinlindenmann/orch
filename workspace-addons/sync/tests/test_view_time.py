"""local_time must not use a platform-only strftime code: Windows refuses '%-d' and the Backup page never shows."""

import re
from datetime import datetime
from pathlib import Path

from orch_sync import view


class StrictDatetime(datetime):
    """Behaves like Windows' strftime: a '%-' code raises ValueError ('Invalid format string')."""

    def strftime(self, fmt):
        if "%-" in fmt:
            raise ValueError("Invalid format string")
        return super().strftime(fmt)

    def __format__(self, fmt):
        return self.strftime(fmt) if fmt else str(self)

    def astimezone(self, tz=None):
        d = super().astimezone(tz)
        return StrictDatetime(d.year, d.month, d.day, d.hour, d.minute, d.second, d.microsecond, d.tzinfo)


def test_local_time_works_where_percent_dash_is_refused(monkeypatch):
    monkeypatch.setattr(view, "datetime", StrictDatetime)
    out = view.local_time("2026-03-05T12:07:00+00:00")
    # Day without a leading zero, month name, 24h time; the day may shift by one with this computer's zone.
    assert re.fullmatch(r"[1-9]\d? \w+, \d{2}:\d{2}", out), out
    assert out.split()[0] in {"4", "5", "6"}


def test_local_time_never_on_bad_input():
    assert view.local_time(None) == "never"
    assert view.local_time("not a time") == "never"


def test_no_platform_only_strftime_codes_in_sync():
    """'%-d', '%-H' and friends work on Linux and Mac only; keep them out of the whole add-on."""
    src = Path(view.__file__).parent
    bad = [p.name for p in src.glob("*.py") if re.search(r"%-[a-zA-Z]", p.read_text(encoding="utf-8"))]
    assert not bad, f"platform-only strftime code in {bad}"
