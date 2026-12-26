def test_alert_value_shows_its_unit():
    from orch_monitor import act

    assert act.said("days_to_full", 1.64) == "full in 1.6 days"
    assert act.said("days_to_full", 1.0) == "full in 1 day"
    assert act.said("free_gb", 172.0) == "172 GB free"
    assert act.said("helpers", 3) == "3 helpers running"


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


def test_every_metric_of_a_rule_has_words_of_its_own():
    """No line a person reads holds the inner name of a number (free_gb, memory_pct ...)."""
    from orch_monitor import act, rules

    names = {m for group in rules.METRICS.values() for m in group}
    for metric in names:
        said = act.said(metric, 9.9)
        assert "_" not in said and said != "9.9", (metric, said)
    assert act.said("free_gb", 9.9) == "9.9 GB free"


def test_the_rule_list_says_the_disk_rule_in_words():
    from orch_monitor import cli, rules

    rule = next(r for r in rules.builtins() if r["id"] == "b-disk-reserve")
    line = cli.rule_line({**rule, "state": "on"})
    assert "free_gb" not in line and "less than 10 GB is free on the disk" in line
