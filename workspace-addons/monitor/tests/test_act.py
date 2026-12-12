def test_alert_value_shows_its_unit():
    from orch_monitor import act

    assert act.value_text("days_to_full", 1.64) == "1.6 days"
    assert act.value_text("free_gb", 172.0) == "172.0 GB"
    assert act.value_text("helpers", 3) == "3"
