"""Update notes: what to check before an update, with the command that keeps the old way (ORCH-4446)."""

import json
import subprocess

from orch import addons, updateinfo, updatenotes


def test_shipped_notes_are_complete_and_name_the_way_back():
    raw = json.loads(updatenotes.FILE.read_text(encoding="utf-8"))
    assert len({r["id"] for r in raw}) == len(raw) == len(updatenotes.shipped())
    for r in raw:
        assert set(r) == {"id", "ticket", "text"} and len(r["text"]) <= updatenotes.MAX_CHARS, r["id"]
    listen = {r["ticket"]: r["text"] for r in raw if r["id"].startswith("dashboard-")}
    assert {"ORCH-4310", "ORCH-4391"} <= set(listen)
    assert all("--listen 0.0.0.0" in t for t in listen.values())


def test_after_an_update_only_new_notes_and_all_for_an_orch_that_had_none():
    have = updatenotes.ids()
    assert updatenotes.arrived(have) == []
    assert len(updatenotes.arrived(have[1:])) == 1
    assert len(updatenotes.arrived(None)) == len(have)


def test_before_an_update_the_new_notes_lead_the_changes(proj, monkeypatch):
    old, new = "a" * 40, "b" * 40
    addons.home().mkdir(parents=True, exist_ok=True)
    (addons.home() / "installed.json").write_text(json.dumps({"sha": old, "release": 15}))
    monkeypatch.setattr(addons, "_source_sha", lambda: new)
    merged = [f"Merge pull request #{i} from u/x\n\nThing number {i}" for i in range(9)]
    monkeypatch.setattr(updateinfo, "_fetch_messages", lambda *a, **k: merged)
    rows = [{"id": "listen-x", "text": "Check X. Keep it: orch x"}, *updatenotes.shipped()]
    monkeypatch.setattr(updatenotes, "_at", lambda sha: rows if sha == new else [])
    changes = updateinfo.info(use_cache=False)["changes"]
    assert changes[0] == "Check X. Keep it: orch x" and changes[1] == "Thing number 0"
    assert "  - Check X. Keep it: orch x" in updateinfo.announce_lines()


def test_notes_are_read_from_a_git_source_at_that_commit(tmp_path, monkeypatch):
    src = tmp_path / "src"
    f = src / updatenotes.IN_REPO
    f.parent.mkdir(parents=True)

    def git(*a):
        who = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
        r = subprocess.run(["git", *who, *a], cwd=src, check=True, capture_output=True, text=True)
        return r.stdout.strip()

    git("init", "-q")
    f.write_text(json.dumps([{"id": "new-one", "ticket": "T-1", "text": "Check it\x1b[31m."}]))
    git("add", ".")
    git("commit", "-qm", "x")
    monkeypatch.setattr(addons, "repo", lambda: src.as_uri())
    assert updatenotes.coming(git("rev-parse", "HEAD")) == ["Check it[31m."]
    assert updatenotes.coming("f" * 40) == []


def test_no_answer_or_an_odd_file_gives_no_notes(monkeypatch):
    def broken(sha):
        raise OSError("no network")

    monkeypatch.setattr(updatenotes, "_at", broken)
    assert updatenotes.coming("a" * 40) == []
    for text in ("{", '{"id": 1}', '[1, {"id": 2}]'):
        assert updatenotes._rows(text) == []
