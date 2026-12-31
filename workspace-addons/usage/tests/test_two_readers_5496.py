"""ORCH-5496: two reads of the spend log at the same moment count new spend once, and Usage's whole-file writes
(starts.json, the folded spend log, the merged history) wait out a reader holding the file on Windows."""

import json
import os
import threading

from orch import procs

from orch_usage import computer, picker
from orch_usage.readers import spend_log


def _line(usd):
    return json.dumps({"t": "2026-12-20T10:00:00Z", "account": "main", "usd": usd}) + "\n"


def test_two_readers_at_once_count_new_lines_once(tmp_path, monkeypatch):
    """The Usage page server answers in threads and api/page and api/whatif both read the log. Both readers are
    held at the same point (new lines read, not yet kept): without the lock both then add the same lines."""
    log = tmp_path / "spend.jsonl"
    log.write_text(_line(1) * 10, encoding="utf-8")
    source = {"path": str(log), "name": "main"}
    assert spend_log.read(source, None).spent == 10
    with open(log, "a", encoding="utf-8") as f:
        f.write(_line(1) * 3000)

    real, first, second, seen = spend_log._parse, threading.Event(), threading.Event(), []

    def parse(chunk):
        seen.append(1)
        if len(seen) == 1:
            first.set()
            second.wait(1)  # the other reader arrives here too, unless it has to wait its turn
        elif len(seen) == 2:
            second.set()
        return real(chunk)

    monkeypatch.setattr(spend_log, "_parse", parse)
    got = []
    threads = [
        threading.Thread(target=lambda: got.append(spend_log.read(source, None).spent)) for _ in range(2)
    ]
    threads[0].start()
    assert first.wait(5)
    threads[1].start()
    for t in threads:
        t.join(10)
    assert got == [3010, 3010]
    monkeypatch.setattr(spend_log, "_parse", real)
    assert spend_log.read(source, None).spent == 3010


def _busy_twice(monkeypatch):
    """A fake Windows reader: os.replace refuses twice, then works."""
    monkeypatch.setattr(procs, "_FILE_BUSY", True)
    real, calls = os.replace, []

    def busy(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError(13, "in use")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", busy)
    return calls


def test_starts_file_waits_out_a_reader(ws, monkeypatch):
    start = {"account": "a_sub001", "at": "2026-12-20T10:00:00Z"}
    picker._save(ws, {"k1": start})
    calls = _busy_twice(monkeypatch)
    picker._save(ws, {"k1": start, "k2": start})
    assert len(calls) == 3 and set(picker._load(ws)) == {"k1", "k2"}
    assert [x.name for x in picker._path(ws).parent.iterdir() if ".tmp" in x.name] == []


def test_whole_file_write_waits_out_a_reader(tmp_path, monkeypatch):
    p = tmp_path / "spent.jsonl"
    p.write_text("old\n", encoding="utf-8")
    calls = _busy_twice(monkeypatch)
    computer._replace(p, "new\n", ".spent.")
    assert len(calls) == 3 and p.read_text(encoding="utf-8") == "new\n"
    assert [x.name for x in tmp_path.iterdir()] == ["spent.jsonl"]
