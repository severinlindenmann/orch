"""ORCH-4334: the Rules page reads `orch config changes --json --did` once (the page filters in the browser) and the
next 200 with --before; a bad time or an answer of the wrong shape is no answer."""

from __future__ import annotations

from orch_dashboard import data

GOOD = {"started": None, "week_start": "2026-12-14T00:00:00Z", "changes": [], "areas": []}


def test_reads_everything_with_what_the_rules_did(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(data, "run_orch", lambda b, args, root, timeout=5.0: seen.append(args) or GOOD)
    assert data.load_rule_changes(tmp_path, "orch") == GOOD
    assert seen[0] == ["config", "changes", "--json", "--did", "--limit", "200"]


def test_the_next_page_passes_before(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(data, "run_orch", lambda b, args, root, timeout=5.0: seen.append(args) or GOOD)
    assert data.load_rule_changes(tmp_path, "orch", "2026-12-08T09:30:00Z") == GOOD
    assert seen[0][-2:] == ["--before", "2026-12-08T09:30:00Z"]


def test_a_bad_time_or_shape_is_none(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: GOOD)
    assert data.load_rule_changes(tmp_path, "orch", "--limit 1; rm") is None
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: {"changes": "x"})
    assert data.load_rule_changes(tmp_path, "orch") is None
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: None)
    assert data.load_rule_changes(tmp_path, "orch") is None
