"""ORCH-5696: Home says that the computer's record of the add-ons that are on was damaged, and what went off."""

from __future__ import annotations

from orch import addons

from orch_dashboard import data
from orch_dashboard.state_cache import StateCache
from orch_dashboard.state_delta import VOLATILE

OFF = {"kind": "repaired", "off": ["relay"]}


def test_live_state_carries_the_damaged_record_and_snapshots_do_not(ws, act_orch):
    addons.consent_path().parent.mkdir(parents=True, exist_ok=True)
    addons.consent_path().write_text('[{"workspace_id": "a', encoding="utf-8")
    live = data.load_state(ws, orch_bin=str(act_orch), with_settings=True)
    assert live["addon_record"]["kind"] == "damaged"
    assert set(live["addon_record"]) == {"kind", "off"}  # no path of this computer on the page
    assert data.load_state(ws, orch_bin=str(act_orch), with_addons=False)["addon_record"] is None


def test_no_damage_and_an_older_orch_say_nothing(ws, monkeypatch):
    assert data.addon_record(ws) is None
    monkeypatch.delattr(addons, "consent_problem")
    assert data.addon_record(ws) is None


def test_the_open_page_hears_of_it_without_a_change_in_the_workspace(ws, monkeypatch):
    cache = StateCache(ws, None)
    monkeypatch.setattr(addons, "consent_problem", lambda root: None)
    cache._store({"rev": "r1", "settings": {}, "addon_record": None}, None)
    assert cache._served()[0]["rev"] == "r1"
    monkeypatch.setattr(addons, "consent_problem", lambda root: {**OFF, "text": "x", "fix": "y"})
    served = cache._served()[0]
    assert served["addon_record"] == OFF and served["rev"] != "r1"
    assert "addon_record" in VOLATILE  # always sent in a delta
