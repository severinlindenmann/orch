"""Parsers that read text from outside (notes, calendar answers, step lines): CRLF, umlauts, odd Unicode (R1.6)."""

import datetime as dt
import json
import os
import unicodedata
from pathlib import Path

import pytest

from orch_personal import calendar as cal
from orch_personal import cli, store
from orch_personal.notes import Vault


def put(folder: Path, name: str, data: bytes | str) -> None:
    path = folder / (name + ".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)


def test_notes_crlf_fences_and_links(tmp_path: Path) -> None:
    put(tmp_path, "Büro", "x")
    put(tmp_path, "Alpha", "[[Büro]]\r\n```\r\n[[Hidden]]\r\n```\r\n[[Alpha]]\r\n")
    put(tmp_path, "Hidden", "x")
    vault = Vault(tmp_path)
    assert vault.get("Alpha").links == ("Büro", "Alpha")
    assert vault.get("Hidden").linked_from == ()


def test_notes_bom_and_invalid_bytes(tmp_path: Path) -> None:
    put(tmp_path, "Bom", b"\xef\xbb\xbf[[Ziel]]\r\n")
    put(tmp_path, "Ziel", b"gr\xfc\xdfe \xff\r\n")
    vault = Vault(tmp_path)
    assert vault.get("Bom").links == ("Ziel",)
    assert "\ufffd" in vault.text("Ziel")


def test_notes_link_and_search_match_across_unicode_forms(tmp_path: Path) -> None:
    # macOS and iCloud store file names decomposed, people type composed
    put(tmp_path, unicodedata.normalize("NFD", "Übersicht"), "Grüße")
    put(tmp_path, "Index", unicodedata.normalize("NFC", "[[Übersicht]]"))
    vault = Vault(tmp_path)
    assert len(vault.get("Index").links) == 1
    assert vault.get(unicodedata.normalize("NFC", "Übersicht")).title
    hits = vault.find(unicodedata.normalize("NFC", "grüße"))
    assert [n.title for n, _ in hits] == [unicodedata.normalize("NFD", "Übersicht")]


def test_notes_snippet_with_crlf(tmp_path: Path) -> None:
    put(tmp_path, "Meeting", "Titel\r\nDas Wärmepumpen-Angebot ist da\r\n")
    ((_note, snippet),) = Vault(tmp_path).find("wärmepumpen")
    assert snippet == "Das Wärmepumpen-Angebot ist da"


def test_parse_step_pipes_umlauts_and_crlf() -> None:
    assert cli._parse_step("Offerte prüfen | Zoë | 2026-11-20") == {
        "text": "Offerte prüfen",
        "who": "Zoë",
        "due": "2026-11-20",
    }
    assert cli._parse_step("Nur Text\r\n") == {"text": "Nur Text", "who": "", "due": ""}


def test_parse_day(monkeypatch) -> None:
    assert cal.parse_day("2026-11-16") == dt.date(2026, 11, 16)
    assert cal.parse_day("today", None) == dt.date.today()
    assert cal.parse_day(None) == dt.date.today()
    with pytest.raises(cal.Refused, match="YYYY-MM-DD"):
        cal.parse_day("16.11.2026")
    assert cal.week_start(dt.date(2026, 11, 18)) == dt.date(2026, 11, 16)


def _raw(**event):
    base = {
        "cal": "c1",
        "start": "2026-11-18T09:00:00+01:00",
        "end": "2026-11-18T10:00:00+01:00",
        "title": "x",
    }
    return {
        "schema": cal.SCHEMA,
        "status": "full",
        "zone": "Europe/Zurich",
        "calendars": [{"id": "c1", "title": "Büro", "kind": "icloud"}],
        "events": [{**base, **event}],
    }


def test_calendar_clean_crlf_umlauts_and_controls() -> None:
    got = cal.clean(_raw(title="Zügel\r\nbesprechung\x00 ✓", people=["Jörg\r\n", "  ", "Zoë"]))
    ev = got["events"][0]
    assert ev["title"] == "Zügel besprechung ✓"
    assert ev["people"] == ["Jörg", "Zoë"]
    assert got["calendars"][0]["title"] == "Büro"


def test_calendar_clean_drops_bad_times_and_unknown_calendars() -> None:
    raw = _raw()
    raw["events"] += [
        {"cal": "c1", "start": "2026-11-18T09:00:00", "end": "2026-11-18T10:00:00", "title": "no offset"},
        {"cal": "c1", "start": "2026-11-18T10:00:00+01:00", "end": "2026-11-18T09:00:00+01:00"},
        {"cal": "other", "start": "2026-11-18T09:00:00Z", "end": "2026-11-18T10:00:00Z"},
        "junk",
    ]
    assert len(cal.clean(raw)["events"]) == 1
    with pytest.raises(cal.Refused):
        cal.clean({"schema": "nope"})


def test_calendar_clean_all_day_and_unknown_zone() -> None:
    raw = _raw(all_day=True, start="2026-11-18", end="2026-11-19")
    raw["zone"] = "Nowhere/Land"
    got = cal.clean(raw)
    assert got["events"][0]["start"] == dt.date(2026, 11, 18)
    assert str(got["zone"]) == "UTC"


def test_ics_uses_crlf_and_escapes_title() -> None:
    row = {
        "id": "s_1",
        "title": "Käse; Wein, \\ mehr\r\nBEGIN:VEVENT",
        "start": "2026-11-18T09:00:00+01:00",
        "minutes": 30,
    }
    text = cal.ics(row)
    lines = text.split("\r\n")
    assert lines[0] == "BEGIN:VCALENDAR" and lines[-2] == "END:VCALENDAR"
    assert "SUMMARY:Käse\\; Wein\\, \\\\ mehr BEGIN:VEVENT" in lines
    assert "DTSTART:20261118T080000Z" in lines
    assert "DTEND:20261118T083000Z" in lines
    assert lines.count("BEGIN:VEVENT") == 1


def test_locked_update_loses_no_change_and_writes_nothing_on_refusal(tmp_path: Path) -> None:
    import threading

    f = tmp_path / "x" / "count.json"

    def bump(d: dict) -> None:
        d["n"] = d.get("n", 0) + 1

    threads = [
        threading.Thread(target=lambda: [store.locked_update(f, bump) for _ in range(10)]) for _ in range(6)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert json.loads(f.read_text(encoding="utf-8")) == {"n": 60}

    def refuse(d: dict) -> None:
        d["n"] = -1
        raise store.Refused("no")

    with pytest.raises(store.Refused):
        store.locked_update(f, refuse)
    assert json.loads(f.read_text(encoding="utf-8")) == {"n": 60}
    assert not [p for p in f.parent.iterdir() if p.name.startswith(".tmp-")]


def test_activity_log_keeps_the_newest_rows_through_the_locked_update(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    (root / ".orch").mkdir(parents=True)
    for i in range(store.ACTIVITY_KEEP + 5):
        store.log(root, "notes", f"row {i}", "agent:claude")
    lines = (store.base(root) / "activity.jsonl").read_text(encoding="utf-8").splitlines()
    assert (
        len(lines) == store.ACTIVITY_KEEP
        and json.loads(lines[-1])["what"] == f"row {store.ACTIVITY_KEEP + 4}"
    )


def test_used_and_settings_go_through_the_same_update(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    (root / ".orch").mkdir(parents=True)
    store.add_part(root, "notes")
    store.set_rules(root, "notes", "all", None, None)
    assert store.settings(root)["parts"]["notes"]["read"] == "all"
    with pytest.raises(store.Refused):
        store.set_rules(root, "notes", "bogus", None, None)
    assert store.settings(root)["parts"]["notes"]["read"] == "all"
    store.mark_used(root, "t_abc123", "notes", "n1", "agent:x", "f.md")
    store.mark_used(root, "t_abc123", "notes", "n1", "agent:x", "f.md")
    assert store.used_on(root, "t_abc123", "notes") == {"n1"} and len(store.used(root)["t_abc123"]) == 1
    store.forget_used(root, "notes")
    assert store.used(root) == {}


def test_activity_log_crlf_and_umlauts(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "Wörkspace mit Leerzeichen"
    (root / ".orch").mkdir(parents=True)
    store.log(root, "notes", "Notiz für Zoë gelesen", "agent:claude")
    f = store.base(root) / "activity.jsonl"
    f.write_bytes(f.read_bytes().replace(b"\n", b"\r\n"))
    store.log(root, "notes", "zweite", "agent:claude")
    rows = store.activity(root)
    assert [r["what"] for r in rows] == ["zweite", "Notiz für Zoë gelesen"]
    assert os.fspath(root) not in f.read_text(encoding="utf-8")


_WRITER = """
import sys, threading
from pathlib import Path
from orch_personal import store

root, me, n = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
sys.stdin.readline()  # every process starts writing at the same moment


def work(t):
    for i in range(n):
        store.log(root, "notes", f"{me}-{t}-{i}", "agent:x", "t_abc123")
        store.mark_used(root, "t_abc123", "notes", f"{me}-{t}-{i}", "agent:x", "f.md")


threads = [threading.Thread(target=work, args=(t,)) for t in range(2)]
for th in threads:
    th.start()
for th in threads:
    th.join()
"""


def test_activity_and_used_lose_no_row_when_processes_and_threads_write_at_once(tmp_path: Path) -> None:
    """The page server writes from several threads while helpers run the CLI in other processes (ORCH-3819)."""
    import subprocess
    import sys

    root = tmp_path / "ws"
    (root / ".orch").mkdir(parents=True)
    src = str(Path(store.__file__).resolve().parents[1])
    env = {**os.environ, "PYTHONPATH": src + os.pathsep + os.environ.get("PYTHONPATH", "")}
    procs, n = 3, 15
    running = [
        subprocess.Popen(
            [sys.executable, "-c", _WRITER, str(root), f"p{p}", str(n)], stdin=subprocess.PIPE, env=env
        )
        for p in range(procs)
    ]
    for p in running:
        p.stdin.write(b"go\n")
        p.stdin.flush()
    for p in running:
        p.stdin.close()
        assert p.wait(timeout=120) == 0

    want = {f"p{p}-{t}-{i}" for p in range(procs) for t in range(2) for i in range(n)}
    assert len(want) < store.ACTIVITY_KEEP
    lines = (store.base(root) / "activity.jsonl").read_text(encoding="utf-8").splitlines()
    assert sorted(json.loads(x)["what"] for x in lines) == sorted(want)
    assert store.used_on(root, "t_abc123", "notes") == want
