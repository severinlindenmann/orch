"""ORCH-3589: `record counts` keeps each run's summary (counts_memo); its answer stays that of a full read."""

import json
import os
import zlib

import pytest
import test_cli_record
from test_cli_record import RUN_A, RUN_B, TICKET_B, at, cli_lines, example

from orch import cli_record, counts_memo, hider, record
from orch.record import RecordWriter, record_dir

ARGS = ("counts", "--from", "2026-11-16", "--to", "2026-11-16")
ws = test_cli_record.ws  # the two-run fixture
pytestmark = pytest.mark.skipif(os.name == "nt", reason="the counts memory is off on Windows")


@pytest.fixture
def reads(monkeypatch):
    """The runs read from their files, per counts call; every file counts as settled."""
    monkeypatch.setattr(counts_memo, "_SETTLED_NS", 0)
    seen = []
    real = record.read_run

    def read_run(workspace, run, **kw):
        seen.append(run)
        return real(workspace, run, **kw)

    monkeypatch.setattr(record, "read_run", read_run)
    return seen


def answer(capsys):
    code, (ans,) = cli_lines(capsys, *ARGS)
    assert code == 0
    ans.pop("generated_at")
    ans["inventory"].pop("generated_at")
    return ans


def fresh(ws, capsys):
    """The answer of a full read: no memory file."""
    counts_memo.path(ws).unlink(missing_ok=True)
    return answer(capsys)


def memo_read(ws):
    return json.loads(zlib.decompress(counts_memo.path(ws).read_bytes()))


def memo_write(ws, data):
    counts_memo.path(ws).write_bytes(zlib.compress(json.dumps(data).encode()))


def writer(ws):
    return RecordWriter(ws, hider=hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"}))


def test_second_call_reads_no_run_file_and_answers_the_same(ws, capsys, reads):
    first = answer(capsys)
    assert sorted(reads) == [RUN_A, RUN_B]
    reads.clear()
    assert answer(capsys) == first
    assert reads == []
    assert oct(counts_memo.path(ws).stat().st_mode & 0o777) == "0o600"


def test_a_changed_run_is_read_again(ws, capsys, reads):
    answer(capsys)
    writer(ws).append(example(run=RUN_B, ticket=TICKET_B, id="toolu_b9", at=at(40)))
    reads.clear()
    got = answer(capsys)
    assert RUN_B in reads  # a write may also make the pending folder: then every run is read again
    assert got == fresh(ws, capsys)
    assert next(i for i in got["items"] if i["name"] == "Read")["uses"] == 6


def test_same_size_rewrite_and_replace_are_read_again(ws, capsys, reads):
    path = record_dir(ws) / "runs" / f"{RUN_B}.jsonl"
    # `reads` turns the 2 s settle guard off, so the rewrite below may fall in the same clock tick as the
    # file's last write (coarse timestamps on some runners): put the modify time 10 s back first.
    old = path.stat().st_mtime_ns - 10 * 10**9
    os.utime(path, ns=(old, old))
    answer(capsys)
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b"boom", b"bang"))  # same size, same inode: the modify and change time move
    reads.clear()
    got = answer(capsys)
    assert reads == [RUN_B] and got == fresh(ws, capsys)
    answer(capsys)
    other = path.with_name("x.tmp")
    other.write_bytes(raw)
    os.replace(other, path)  # another inode
    reads.clear()
    got = answer(capsys)
    assert reads == [RUN_B]
    want = fresh(ws, capsys)
    assert {k: v for k, v in got.items() if got[k] != want.get(k)} == {}


def test_a_bad_entry_is_read_again_and_a_bad_file_is_ignored(ws, capsys, reads):
    first = answer(capsys)
    memo = counts_memo.path(ws)
    data = memo_read(ws)
    data["runs"][RUN_A]["s"]["uses"][0][5] = "great"
    memo_write(ws, data)
    reads.clear()
    assert answer(capsys) == first and reads == [RUN_A]
    good = memo.read_bytes()
    for bad in (
        b"{",
        zlib.compress(b"[]"),
        zlib.compress(json.dumps({**data, "stamp": "another orch"}).encode()),
        good[:-10],  # cut off
    ):
        memo.write_bytes(bad)
        reads.clear()
        assert answer(capsys) == first and sorted(reads) == [RUN_A, RUN_B]


def test_a_linked_memory_file_is_not_read(ws, capsys, reads):
    first = answer(capsys)
    memo = counts_memo.path(ws)
    outside = ws.parent / f"outside-memo-{ws.name}"
    outside.write_bytes(memo.read_bytes())
    memo.unlink()
    memo.symlink_to(outside)
    reads.clear()
    assert answer(capsys) == first and sorted(reads) == [RUN_A, RUN_B]
    assert not memo.is_symlink()  # replaced by a file of its own, the link's target untouched


def test_a_memory_others_may_write_or_a_linked_folder_is_not_used(ws, capsys, reads, tmp_path):
    first = answer(capsys)
    memo = counts_memo.path(ws)
    memo.chmod(0o622)
    reads.clear()
    assert answer(capsys) == first and sorted(reads) == [RUN_A, RUN_B]
    cache = memo.parent
    real = tmp_path / "elsewhere"
    cache.rename(real)
    cache.symlink_to(real)
    before = (real / memo.name).read_bytes()
    reads.clear()
    assert answer(capsys) == first and sorted(reads) == [RUN_A, RUN_B]
    assert (real / memo.name).read_bytes() == before  # never written through the link


def test_a_file_changed_just_now_is_not_kept(ws, capsys, reads, monkeypatch):
    monkeypatch.setattr(counts_memo, "_SETTLED_NS", 10**12)
    answer(capsys)
    reads.clear()
    answer(capsys)
    assert sorted(reads) == [RUN_A, RUN_B]


def test_a_run_with_a_problem_is_never_kept(ws, capsys, reads):
    path = record_dir(ws) / "runs" / f"{RUN_B}.jsonl"
    path.write_bytes(path.read_bytes() + b"not a line\n")
    first = answer(capsys)
    assert [u["reason"] for u in first["unavailable"]] == ["content"]
    reads.clear()
    assert answer(capsys) == first and reads == [RUN_B]


def test_a_removed_run_leaves_the_memory(ws, capsys, reads):
    answer(capsys)
    (record_dir(ws) / "runs" / f"{RUN_B}.jsonl").unlink()
    got = answer(capsys)
    assert got["runs"] == 1
    assert set(memo_read(ws)["runs"]) == {RUN_A}


def test_one_tickets_counts_never_use_it(ws, capsys, reads):
    cli_lines(capsys, "counts", "--ticket", TICKET_B, "--from", "2026-11-16", "--to", "2026-11-16")
    assert not counts_memo.path(ws).exists()


def test_a_memory_that_cannot_be_written_changes_nothing(ws, capsys, reads):
    first = fresh(ws, capsys)
    counts_memo.path(ws).unlink()
    cache = counts_memo.path(ws).parent
    cache.chmod(0o500)
    try:
        assert answer(capsys) == first
        assert not counts_memo.path(ws).exists() and list(cache.iterdir()) == []
    finally:
        cache.chmod(0o700)


def test_a_use_with_other_fields_is_not_kept():
    s = {
        "ticket": None,
        "first": "2026-11-16T09:00:01Z",
        "day": "2026-11-16",
        "sees": None,
        "harness": None,
        "partial": False,
        "uses": [
            {
                "kind": "tool",
                "name": "Read",
                "action": None,
                "source": "builtin",
                "version": None,
                "result": "ok",
                "at": "2026-11-16T09:00:01Z",
            }
        ],
    }
    kept = counts_memo.pack(s)
    assert counts_memo.entry_ok({"id": [1, 2, 3, 4, 5], "s": kept})
    assert counts_memo.uses(kept) == s["uses"]
    s["uses"][0]["files"] = ["a"]
    assert counts_memo.pack(s) is False


def test_used_kinds_match():
    assert counts_memo._USED_KINDS == cli_record._USED_KINDS
