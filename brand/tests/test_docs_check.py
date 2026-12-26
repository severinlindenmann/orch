"""e2e/docs_check.py reads every docs file (ORCH-5098): a comment for the reader stopped it, and no CI job runs it."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("docs_check", ROOT / "e2e" / "docs_check.py")
docs_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(docs_check)


def _parse(tmp_path, *lines):
    doc = tmp_path / "a.md"
    doc.write_text("```\n" + "\n".join(lines) + "\n```\n", encoding="utf-8")
    return [(toks, tag) for _, toks, tag in docs_check.parse(doc)]


def test_every_docs_file_can_be_read():
    assert sum(len(docs_check.parse(f)) for f in docs_check.doc_files()) > 100


def test_a_tag_counts_and_any_other_comment_is_for_the_reader(tmp_path):
    assert _parse(
        tmp_path,
        "$ orch check done <id> c1  # refused",
        "$ orch start      # the watcher's page, it wakes your agent",
        '$ orch ask "why #1?" --json   # skipping is fine too',
        "$ scripts/demo.sh stop   # stop Demo's own services only",
        "$ orch status",
    ) == [
        (["orch", "check", "done", "<id>", "c1"], "refused"),
        (["orch", "start"], ""),
        (["orch", "ask", "why #1?", "--json"], ""),
        (["orch", "status"], ""),
    ]
