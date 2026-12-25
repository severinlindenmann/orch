"""`orch monitor` commands: who may do what, the background contract, the API server."""

import json
import threading
import urllib.request

import pytest

from orch_monitor import cli, server, store


def run(capsys, *argv):
    rc = cli.main([*argv])
    out = capsys.readouterr()
    return rc, out.out, out.err


@pytest.fixture
def helper(monkeypatch, ws):
    root, t = ws
    monkeypatch.setenv("ORCH_RUN", "r_test")
    monkeypatch.setenv("ORCH_TICKET", t["id"])
    monkeypatch.setenv("ORCH_ROOT", str(root))
    return root, t["id"]


@pytest.fixture
def person(monkeypatch, ws):
    root, t = ws
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ORCH_ROOT", str(root))
    monkeypatch.setattr(cli, "helper_run", lambda: False)
    return root, t["id"]


ADD = ["rule", "add", "--watch", "programs:Simulator", "--when", "count>2 for 10m", "--then", "stop",
       "--pick", "oldest", "--keep", "2", "--json"]  # fmt: skip


def test_helper_adds_an_own_run_rule_that_is_on_at_once(helper, capsys):
    """Owner pick C (ORCH-3577): a helper's stop rule watches its own run's programs and acts at once."""
    root, tid = helper
    rc, out, _ = run(capsys, *ADD)
    r = json.loads(out)
    assert rc == 0 and r["state"] == "on" and r["ticket"] == tid and r["ends"] == "ticket_done"
    assert r["watch"]["ticket"] == tid and r["watch"]["started_by"] == "orch"
    assert r["made_by"].startswith("agent:") and r["allowed_by"].startswith("own run: agent:")
    assert (store.rules_dir(root) / f"{r['id']}.json").is_file()
    assert store.find_rule(root, r["id"])["state"] == "on"  # the hash matches: the loop keeps it on


def test_helper_rule_for_every_ticket_starts_as_a_try_run(helper, capsys):
    _root, tid = helper
    r = json.loads(run(capsys, *ADD, "--any-ticket")[1])
    assert r["state"] == "trying" and "ticket" not in r["watch"] and r["ticket"] == tid
    assert "allowed_by" not in r


def test_helper_turns_its_own_rule_back_on_without_a_try_run(helper, capsys):
    root, _tid = helper
    r = json.loads(run(capsys, *ADD)[1])
    assert run(capsys, "rule", "off", r["id"], "--json")[0] == 0
    rc, _out, _ = run(capsys, "rule", "on", r["id"], "--json")
    assert rc == 0
    on = store.find_rule(root, r["id"])
    assert on["state"] == "on" and on["allowed_by"].startswith("own run: agent:")


def _tried(root, rid):
    st = store.state(root)
    st["rules"][rid] = {"tries": 1}
    store.save_state(root, st)


def test_only_ticket_stores_the_resolved_ticket_id(person, capsys):
    """ORCH-3990: --only-ticket without --ticket uses the own ticket; with a key it stores the t_ id."""
    root, tid = person
    from orch import tickets

    key = tickets.load(root, tid)["key"]
    r = json.loads(run(capsys, *ADD, "--ticket", key, "--only-ticket")[1])
    assert r["watch"]["ticket"] == tid and r["ticket"] == tid


def test_helper_only_ticket_defaults_to_its_own_ticket(helper, capsys):
    _root, tid = helper
    r = json.loads(run(capsys, *ADD, "--only-ticket")[1])
    assert r["watch"]["ticket"] == tid


def test_helper_can_not_turn_on_a_rule_that_reaches_other_tickets(helper, capsys):
    """ORCH-3990: a helper's own stop rule must watch only its ticket's programs; its own clean rule only the
    entries a helper may clean by hand."""
    root, _tid = helper
    r = json.loads(run(capsys, *ADD, "--any-ticket")[1])  # every ticket's programs
    _tried(root, r["id"])
    rc, out, _ = run(capsys, "rule", "on", r["id"], "--json")
    assert rc == 2 and "other tickets" in json.loads(out)["error"]
    assert store.find_rule(root, r["id"])["state"] == "trying"
    for entry, ok in (("uv-cache", 2), ("pytest-temp", 0)):
        c = json.loads(run(capsys, "rule", "add", "--watch", f"folders:{entry}", "--when", "count>0", "--then",
                           "clean", "--json")[1])  # fmt: skip
        _tried(root, c["id"])
        assert run(capsys, "rule", "on", c["id"], "--json")[0] == ok, entry


def test_helper_can_not_widen_or_switch_builtins(helper, capsys):
    _root, _ = helper
    r = json.loads(run(capsys, *ADD)[1])
    assert run(capsys, "rule", "wide", r["id"], "--json")[0] == 2
    assert run(capsys, "rule", "off", "b-memory-busy", "--json")[0] == 2
    assert run(capsys, "rule", "on", "b-uv-cache", "--json")[0] == 2
    # a helper saying it is a person is still a helper
    assert run(capsys, "rule", "on", "b-uv-cache", "--by", "human:x", "--json")[0] == 2


def test_helper_without_a_ticket_can_not_remove_or_stop_a_rule_without_one(person, capsys, monkeypatch):
    root, _ = person
    r = json.loads(run(capsys, *ADD)[1])
    assert r.get("ticket") is None
    monkeypatch.setattr(cli, "helper_run", lambda: True)  # a helper run, but no ORCH_TICKET
    assert run(capsys, "rule", "off", r["id"], "--json")[0] == 2
    assert run(capsys, "rule", "remove", r["id"], "--json")[0] == 2
    assert store.find_rule(root, r["id"]) is not None


def test_helper_rule_can_not_hold_starts(helper, capsys):
    rc, out, _ = run(capsys, "rule", "add", "--watch", "computer", "--when", "memory_pct>50", "--then",
                     "hold_starts", "--json")  # fmt: skip
    assert rc == 2 and "Only built-in rules hold" in json.loads(out)["error"]


def test_person_turns_rules_on_and_off(person, capsys):
    root, _ = person
    r = json.loads(run(capsys, *ADD)[1])
    assert run(capsys, "rule", "on", r["id"], "--json")[0] == 0
    on = store.find_rule(root, r["id"])
    assert on["state"] == "on" and on["allowed_by"].startswith("human:") and on["allowed_hash"]
    assert run(capsys, "rule", "on", "b-uv-cache", "--json")[0] == 0
    assert store.find_rule(root, "b-uv-cache")["state"] == "on"
    assert run(capsys, "rule", "off", "b-test-homes", "--json")[0] == 0
    assert store.find_rule(root, "b-test-homes")["state"] == "off"
    rc, out, _ = run(capsys, "rule", "wide", r["id"], "--json")
    w = json.loads(out)
    assert rc == 0 and w["wide"] and w["state"] == "trying" and w["watch"]["started_by"] == "anyone"


def test_dashboard_click_runs_as_the_person(person, capsys):
    root, _ = person
    rc, _, _ = run(capsys, "act", "off", "--by", "human:test", "--json", "--", "b-disk-low")
    assert rc == 0 and store.find_rule(root, "b-disk-low")["state"] == "off"
    rc, _out, _ = run(capsys, "act", "explode", "--by", "human:test", "--json", "--", "x")
    assert rc == 2


def test_bad_input_is_refused_in_one_sentence(person, capsys):
    rc, out, err = run(capsys, "rule", "add", "--watch", "files:/etc", "--when", "count>1", "--json")
    assert rc == 2 and err.startswith("Refused: ") and "kind:name" in json.loads(out)["error"]
    assert run(capsys, "rule", "show", "r_nothere1", "--json")[0] == 2


def test_rules_list_and_now_and_status_contract(person, capsys, monkeypatch):
    _root, _ = person
    rc, out, _ = run(capsys, "rules", "--json")
    doc = json.loads(out)
    assert rc == 0 and doc["schema"] == "orch.monitor.rules/1" and len(doc["rules"]) >= 10
    rc, out, _ = run(capsys, "now", "--json")
    now = json.loads(out)
    assert now["schema"] == "orch.monitor.status/1" and now["live"] is False and now["computers"][0]["disks"]
    rc, out, _ = run(capsys, "status", "--json")
    st = json.loads(out)
    assert rc == 1 and st["running"] is False  # the background contract: exit 1 while not running
    rc, out, _ = run(capsys)
    assert "Next: orch monitor rules" in out


def test_dry_run_changes_nothing_but_notes_a_try(person, capsys):
    root, _ = person
    before = store.actions(root)
    rc, out, _ = run(capsys, "dry-run", "--json")
    assert rc == 0 and "dry_run" in json.loads(out)
    assert store.actions(root) == before


def test_clean_list_names_only_catalogue_entries(person, capsys):
    rc, out, _ = run(capsys, "clean", "--list", "--json")
    names = {e["entry"] for e in json.loads(out)["entries"]}
    assert {"test-homes", "pytest-temp", "uv-cache", "orch-folders"} <= names
    rc, out, _ = run(capsys, "clean", "/etc", "--json")
    assert rc == 2


def test_helper_may_clean_only_self_cleaning_entries(helper, capsys):
    assert run(capsys, "clean", "uv-cache", "--json")[0] == 2
    assert run(capsys, "clean", "test-homes", "--json")[0] == 0


def test_before_start_reads_stdin_and_answers(person, capsys, monkeypatch):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO('{"ticket": {"id": "t_x"}}'))
    rc, out, _ = run(capsys, "before-start", "--json")
    assert rc == 0 and json.loads(out) == {"go": True}


def test_api_server_answers_only_reads(person):
    root, _ = person
    srv = server.make_server(root, 0, nonce="0" * 32)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    port = srv.server_address[1]
    try:
        code, doc = server.answer(root, "/api/rules", "")
        assert code == 200 and doc["schema"] == "orch.monitor.rules/1"
        assert server.answer(root, "/api/history", "span=7y")[0] == 400
        assert server.answer(root, "/api/actions", "rule=../../x")[0] == 400
        assert server.answer(root, "/api/actions", "limit=5")[1]["schema"] == "orch.monitor.actions/1"
        assert server.answer(root, "/api/history", "span=1d")[1]["span_s"] == 86400
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/rules", method="POST", data=b"{}")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=5)
        assert e.value.code in (403, 405)
    finally:
        srv.shutdown()


def test_start_answer_is_one_line_orch_reads(person, capsys, monkeypatch):
    """ORCH-4099: orch start reads an add-on's answer from its last output line. Monitor printed indented JSON,
    so orch saw only '}' and never recorded Monitor's pid and page: the dashboard frame said Starting forever."""
    from orch import services

    from orch_monitor import service

    monkeypatch.setattr(service, "start", lambda root: 4242)
    monkeypatch.setattr(service, "page_url", lambda root: "http://127.0.0.1:8441")
    rc, out, _ = run(capsys, "start", "--json")
    assert rc == 0 and len(out.strip().splitlines()) == 1
    assert services._answer(rc, out, "", "start") == {"running": True, "pid": 4242, "url": "http://127.0.0.1:8441"}


def test_adding_a_disk_rule_answers_in_words(person, capsys):
    rc, out, _ = run(
        capsys, "rule", "add", "--watch", "disk:orch", "--when", "free_gb<30 for 5m", "--then", "hold_starts"
    )
    assert rc == 0, out
    assert "free_gb" not in out and "less than 30 GB is free on the disk" in out
