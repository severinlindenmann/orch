"""ORCH-3062: Meetings hands the calls taken in to orch's inbox, which splits each into points and sorts them
to tickets. The transcript stays in Meetings; each point links back. Nothing goes out while guessing is off."""

import time

from orch_personal import meetings


def _meeting(root, mid, arrived_ago=0.0, transcript=True):
    meetings.save_meeting(
        root,
        {
            "schema": "orch.personal.meeting/1",
            "id": mid,
            "way": "companion",
            "source": "orch Companion",
            "ref": mid,
            "title": "Offerte Helvetia",
            "started": "2026-12-06T09:00:00Z",
            "minutes": 12,
            "people": [],
            "transcript": [{"who": "others", "at": "00:04", "text": "Zuerst die Offerte für Helvetia."}]
            if transcript
            else [],
            "arrived": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - arrived_ago)),
        },
    )


def test_calls_go_to_the_inbox_only_while_guessing_is_on(ws, monkeypatch):
    from orch import config, inbox_points

    got = []
    monkeypatch.setattr(inbox_points, "take_all", lambda root, calls: got.extend(calls) or [])
    _meeting(ws, "m_aaaaaaaaaaaa")
    assert meetings.sort_points(ws) == [] and got == [], "guessing is off: nothing leaves Meetings"
    config.set_sort_mode(ws, "suggest")
    _meeting(ws, "m_bbbbbbbbbbbb", arrived_ago=8 * 86400)  # older than a week: left alone
    _meeting(ws, "m_cccccccccccc", transcript=False)  # no words: nothing to split
    meetings.sort_points(ws)
    (call,) = got
    assert call["id"] == "m_aaaaaaaaaaaa" and call["title"] == "Offerte Helvetia" and call["minutes"] == 12
    assert call["link"] == "orch personal meetings show m_aaaaaaaaaaaa"
    assert call["transcript"][0]["text"] == "Zuerst die Offerte für Helvetia."
