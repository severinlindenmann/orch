import json

import pytest
from conftest import switcher_data

from orch_usage.readers import credit, cswap, spend_log


def test_switcher_answer_becomes_labels_numbers_and_keys_without_addresses(fake_switcher):
    rows = cswap.read()
    assert [r.label for r in rows] == ["first", "second", "TEAMCO"]
    assert [r.active for r in rows] == [True, False, False]
    assert rows[0].windows["5h"].pct == 97.0 and rows[0].windows["week"].pct == 80.0
    assert rows[0].windows["week"].lasts_to_reset is False
    text = json.dumps([r.__dict__ for r in rows], default=lambda o: o.__dict__)
    assert "@" not in text and "example.test" not in text  # the address is never kept
    assert rows[0].key == cswap.key_of("FIRST@example.test")  # stable, case does not matter
    assert fake_switcher.calls() == ["list --json"]


def test_missing_switcher_reads_none(no_switcher):
    assert cswap.read() is None


@pytest.mark.parametrize(
    "answer", ["not json", json.dumps({"schemaVersion": 2, "accounts": []}), json.dumps([1, 2])]
)
def test_unknown_switcher_answer_is_refused_in_plain_words(fake_switcher, answer):
    fake_switcher.answer(answer)
    with pytest.raises(cswap.ReaderError, match="account switcher"):
        cswap.read()


def test_rows_without_an_address_or_number_are_skipped():
    data = switcher_data()
    data["accounts"][1].pop("email")
    data["accounts"][2]["number"] = "3"
    assert [r.label for r in cswap.parse(data)] == ["first"]


def test_spend_log_sums_one_account_since_a_time(tmp_path):
    log = tmp_path / "spend.jsonl"
    log.write_text(
        "\n".join(
            [
                json.dumps({"t": "2026-11-01T10:00:00Z", "account": "main", "usd": 1.5}),
                json.dumps({"t": "2026-11-05T10:00:00Z", "account": "main", "usd": 0.25}),
                json.dumps({"t": "2026-11-06T10:00:00Z", "account": "second", "usd": 9}),
                "broken line",
                json.dumps({"t": "2026-11-07T10:00:00+01:00", "account": "main", "usd": 2}),
            ]
        ),
        encoding="utf-8",
    )
    use = spend_log.read({"reader": "spend-log", "path": str(log), "name": "main"}, "2026-11-03T00:00:00Z")
    assert use.spent == 2.25 and use.estimated and use.as_of == "2026-11-07T09:00:00Z"
    assert spend_log.read({"path": str(log), "name": "main"}, None).spent == 3.75


def test_a_big_spend_log_still_counts_and_reads_only_new_lines(tmp_path, monkeypatch):
    """ORCH-3852: past a size the log was not read at all (dollar limits stopped blocking); now a big log is read
    from shortly before the period start, and a second read takes only the lines written since."""
    monkeypatch.setattr(spend_log, "TAIL_FROM", 2000)
    monkeypatch.setattr(spend_log, "STEP", 256)
    log = tmp_path / "helper-spend.jsonl"
    old = [{"t": f"2026-10-{d:02d}T10:00:00Z", "account": "main", "usd": 100} for d in range(1, 29)]
    new = [{"t": f"2026-11-{d:02d}T10:00:00Z", "account": "main", "usd": 1} for d in range(1, 11)]
    log.write_text("".join(json.dumps(r) + "\n" for r in old * 20 + new), encoding="utf-8")
    assert log.stat().st_size > 10 * spend_log.TAIL_FROM
    use = spend_log.read({"path": str(log), "name": "main"}, "2026-11-01T00:00:00Z")
    assert use.spent == 10
    assert spend_log._CACHE[str(log)]["end"] > 0 and spend_log._CACHE[str(log)]["from"] is not None
    assert len(spend_log._CACHE[str(log)]["rows"]) < 100  # the October lines were skipped, not parsed
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": "2026-11-11T10:00:00Z", "account": "main", "usd": 2.5}) + "\n")
        f.write(
            json.dumps({"t": "2026-11-11T11:00:00Z", "account": "main", "usd": 4})[:-3]
        )  # still being written
    seen = []
    real = spend_log._parse
    monkeypatch.setattr(spend_log, "_parse", lambda chunk: seen.append(len(chunk)) or real(chunk))
    assert spend_log.read({"path": str(log), "name": "main"}, "2026-11-01T00:00:00Z").spent == 12.5
    assert sum(seen) < 200  # only the new bytes
    log.write_text(
        json.dumps({"t": "2026-11-12T10:00:00Z", "account": "main", "usd": 7}) + "\n", encoding="utf-8"
    )
    assert (
        spend_log.read({"path": str(log), "name": "main"}, "2026-11-01T00:00:00Z").spent == 7
    )  # written anew


def test_credit_readers_never_raise_for_a_missing_source(tmp_path):
    assert spend_log.read({"path": str(tmp_path / "nope.jsonl")}, None).spent is None
    assert credit.READERS["none"]({}, None).note


def test_spend_log_counts_a_helper_step_once_and_unknown_spend_as_unknown(tmp_path):
    """orch's own helper runs on a key (keystart.py): a row with usd null before the step, the reported dollars
    after it; the last row of an id counts, and a step that never reported stays unknown, never 0."""
    log = tmp_path / "helper-spend.jsonl"
    rows = [
        {"t": "2026-11-18T10:00:00Z", "id": "r_a:1", "account": "OpenAI credit", "usd": None},
        {"t": "2026-11-18T10:05:00Z", "id": "r_a:1", "account": "OpenAI credit", "usd": 0.4},
        {"t": "2026-11-18T11:00:00Z", "id": "r_b:1", "account": "OpenAI credit", "usd": None},
        {"t": "2026-11-18T11:00:00Z", "id": "r_c:1", "account": "Claude credit", "usd": 2},
        {"t": "2026-11-18T12:00:00Z", "account": "OpenAI credit", "usd": 0.1},
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    use = spend_log.read({"path": str(log), "name": "OpenAI credit"}, None)
    assert use.spent == 0.5
    assert use.note == "1 helper step did not report its spend (unknown)"
    assert spend_log.read({"path": str(log), "name": "Claude credit"}, None).note is None


def test_spend_log_with_only_unknown_steps_is_unknown_not_zero(tmp_path):
    log = tmp_path / "helper-spend.jsonl"
    log.write_text(
        json.dumps({"t": "2026-11-18T10:00:00Z", "id": "r_a:1", "account": "A", "usd": None}), "utf-8"
    )
    use = spend_log.read({"path": str(log), "name": "A"}, None)
    assert use.spent is None and use.note.startswith("1 helper step")


def test_a_step_still_at_work_is_not_counted_as_unreported(tmp_path, monkeypatch):
    """ALTY-59: the start line (usd null) of a step whose run still holds the ticket is no unknown spend yet."""
    from orch import runs

    log = tmp_path / ".orch" / "run" / "helper-spend.jsonl"
    log.parent.mkdir(parents=True)
    rows = [
        {"t": "2026-11-03T10:00:00Z", "id": "r_live:1", "ticket": "t_aaaaaa", "account": "gw", "usd": None},
        {"t": "2026-11-03T09:00:00Z", "id": "r_old:1", "ticket": "t_bbbbbb", "account": "gw", "usd": None},
        {"t": "2026-11-03T08:00:00Z", "id": "r_old:2", "ticket": "t_bbbbbb", "account": "gw", "usd": 1.5},
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    recs = {
        "t_aaaaaa": {"run": "r_live", "ticket": "t_aaaaaa"},
        "t_bbbbbb": {"run": "r_newer", "ticket": "t_bbbbbb"},
    }
    monkeypatch.setattr(runs, "read", lambda root, tid: recs.get(tid))
    monkeypatch.setattr(runs, "state", lambda rec, at=None: "alive")
    use = spend_log.read({"path": str(log), "name": "gw"}, None)
    assert use.spent == 1.5 and "1 helper step did not report its spend" in use.note  # r_old's run is over
    monkeypatch.setattr(runs, "state", lambda rec, at=None: "dead")
    assert "2 helper steps did not report" in spend_log.read({"path": str(log), "name": "gw"}, None).note


def test_a_long_team_name_ends_in_dots_and_its_whole_name_stays_for_the_hover():
    from conftest import switcher_data

    from orch_usage import store, switching

    team = "Fernscout Travel and Mountain Guides Association"
    data = switcher_data()
    data["accounts"][2]["organizationName"] = team
    u = cswap.parse(data)[2]
    assert u.label == "Fernscout Travel and Mountain Guides As…" and len(u.label) == 40 and u.full == team
    assert cswap.parse(switcher_data())[2].full is None
    assert switching._from_row(switching._found_row(u)).full == team
    kept = [{"id": "a_1", "label": team[:40], "source": {"key": u.key}}, {"id": "a_2", "label": "mine"}]
    store.sync_found(kept, [], [u], provider="anthropic", reader="cswap")  # kept by an earlier orch, cut
    assert [a["label"] for a in kept] == [u.label, "mine"]
