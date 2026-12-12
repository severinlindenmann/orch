def test_alert_value_shows_its_unit():
    from orch_monitor import act

    assert act.value_text("days_to_full", 1.64) == "1.6 days"
    assert act.value_text("free_gb", 172.0) == "172.0 GB"
    assert act.value_text("helpers", 3) == "3"


def test_now_json_touches_the_heartbeat_the_core_reads(tmp_path):
    """ORCH-3906: every now.json also touches .orch/run/monitor/alive (how the core sees that the loop runs,
    also one `orch start` did not register); the loop's end removes it."""
    from orch_monitor import store

    (tmp_path / ".orch").mkdir()
    alive = tmp_path / ".orch" / "run" / "monitor" / "alive"
    store.save_now(tmp_path, {"sentence": "ok"})
    assert alive.is_file() and (tmp_path / ".orch" / "addons" / "monitor" / "now.json").is_file()
    store.drop_alive(tmp_path)
    assert not alive.exists()
    store.drop_alive(tmp_path)  # twice is fine
