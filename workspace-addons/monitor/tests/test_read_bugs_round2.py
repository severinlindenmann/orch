"""Bugs found by reading, second round (ORCH-5035 was the first). Each test failed before its fix."""

import json

import pytest

from orch_monitor import charts, cli, page, rules, store

from .test_engine import T0, make_env, smp
from .test_helper_rules_3577 import add, sims, ten_minutes


@pytest.fixture
def env(ws, monkeypatch):
    e = make_env(ws, monkeypatch)
    monkeypatch.setenv("ORCH_RUN", "r_test")
    monkeypatch.setenv("ORCH_TICKET", e["tid"])
    monkeypatch.setenv("ORCH_ROOT", str(e["root"]))
    return e


@pytest.mark.parametrize("when", ["cpu_pct>1.2.3 for 5m", "count>. for 5m", "free_gb<20 for 5m clear 2.5.1"])
def test_a_number_with_two_dots_is_refused_in_a_sentence(when):
    """`--when "cpu_pct>1.2.3 for 5m"` ended in a traceback (float() ValueError), not in the sentence."""
    with pytest.raises(rules.RuleError, match="Write --when like"):
        rules.parse_when(when)


def test_a_dry_run_keeps_what_the_try_run_would_stop(env, capsys, monkeypatch):
    """A dry run of one rule wrote the number of targets hit (1) over the try run's programs, names and memory: the
    card then said '1 program: programs' for three Simulators, and `rule show` 'would stop 1'."""
    r = add(capsys, "--any-ticket", "--pick", "all", "--keep", "0")
    procs = sims(env)
    ten_minutes(env, procs)
    before = store.state(env["root"])["rules"][r["id"]]["last_try"]
    assert before["count"] == 3 and before["names"] == ["Simulator"]
    monkeypatch.setattr("orch_monitor.sample.take", lambda: smp(T0 + 720, procs=procs))
    assert cli.main(["dry-run", r["id"], "--json"]) == 0
    capsys.readouterr()
    after = store.state(env["root"])["rules"][r["id"]]["last_try"]
    assert after["dry_run"] is True
    assert (after["count"], after["names"], after["memory_gb"]) == (3, ["Simulator"], before["memory_gb"])


def test_rule_wide_also_drops_the_one_ticket_it_watched(env, capsys, monkeypatch):
    """`rule wide` said 'now matches any program, not only helpers'' but kept watch.ticket, which a helper's stop rule
    gets by default: the rule still saw only that one ticket's programs."""
    r = add(capsys, "--pick", "all")
    assert r["watch"]["ticket"] == env["tid"]
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(cli, "helper_run", lambda: False)
    assert cli.main(["rule", "wide", r["id"], "--json"]) == 0
    capsys.readouterr()
    monkeypatch.setattr("orch_monitor.sample.take", lambda: smp(T0, procs=sims(env)))
    assert cli.main(["dry-run", r["id"], "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)["dry_run"]
    assert "ticket" not in store.find_rule(env["root"], r["id"])["watch"]
    # six Simulators run (three of this ticket, two of another, the person's own): keep 2, so four would stop
    assert [len(x["would"]["stop"]) for x in rows if x["hit"]] == [4]


def test_the_line_written_before_a_clean_is_not_shown_as_a_clean():
    """Monitor writes what it is about to do (intent) before it acts. The Monitor tab and page listed that line too:
    a clean that removed nothing read 'Clean: 4 GB freed.' next to 'Clean: done.'"""
    acts = [
        {"at": "2026-12-10T13:00:00Z", "rule": "b-test-homes", "do": "clean", "intent": True, "count": 3, "gb": 4.0},
        {"at": "2026-12-10T13:00:01Z", "rule": "b-test-homes", "do": "clean", "cleaned": 0, "freed_gb": 0},
    ]
    titles = {"b-test-homes": "Clean"}
    texts = [i["title"] for i in charts.actions_list(acts, titles)["items"]]
    assert texts == ["Clean: done."]
    rules_doc = {"rules": [{"id": "b-test-homes", "title": "Clean"}]}
    shown = page.from_api({"generated_at": "2026-12-10T13:30:00Z"}, rules_doc, {"actions": acts})["actions"]
    assert [a["text"] for a in shown] == ["Clean: done."]
