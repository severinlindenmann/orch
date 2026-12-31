"""ORCH-6811: scripts planned for the same minute start one after another, not all in the same second.

A script waits while another one started less than GAP seconds ago. It stays due meanwhile, so a later pass starts it:
nothing is dropped and nothing has to be remembered over a restart. It waits at most half its own interval (never
over MOST), so every planned time still gets its run. A repeat that comes every SHORT seconds or more
often never waits: one slow pass could cost it a run."""

from __future__ import annotations

from datetime import datetime, timedelta, tzinfo

from .cron import last_due, next_after

GAP = 45  # seconds between two starts: with a pass a minute that is one script a minute
SHORT = 5 * 60  # seconds: a repeat with this interval or a shorter one goes first and never waits
MOST = 10 * 60  # seconds a start waits at most after its planned time
LOOKS = 60  # seconds: a loop that looks less often makes nothing wait, its next look could be too late


def latest(cron: str, now: datetime, tz: tzinfo | None = None) -> datetime:
    """The moment from which this repeat, due now, waits no longer."""
    planned = last_due(cron, now, tz)
    after = next_after(cron, planned, tz) if planned else None
    if planned is None or after is None:
        return now
    every = (after - planned).total_seconds()
    return planned if every <= SHORT else planned + timedelta(seconds=min(every / 2, MOST))


class Turns:
    """Who may start in this pass. on=False (a single pass, or a loop that rarely looks): everybody."""

    def __init__(self) -> None:
        self.on = False
        self.last: datetime | None = None

    def take(self, cron: str, now: datetime, tz: tzinfo | None = None) -> bool:
        """True when a script due by this plan starts now; False when it waits for a later pass."""
        busy = self.last is not None and timedelta(0) <= now - self.last < timedelta(seconds=GAP)
        if self.on and busy and now < latest(cron, now, tz):
            return False
        self.last = now
        return True
