"""R8.2: `orch update` never breaks an existing ticket file. Tickets written by OLDER orch versions (the
folders under tests/fixtures/tickets/, made with that version's own CLI, see the README there) must still
list, show, take an edit and keep every field. A newer or broken file fails with one sentence and is not
overwritten. A new folder is picked up automatically."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from orch import tickets

FIXTURES = Path(__file__).parent / "fixtures" / "tickets"
FOLDERS = sorted(p for p in FIXTURES.iterdir() if (p / ".orch" / "tickets").is_dir())
NEWEST = FOLDERS[-1]


def _files(root: Path) -> dict[str, dict]:
    return {
        p.stem: json.loads(p.read_text(encoding="utf-8"))
        for p in sorted((root / ".orch" / "tickets").glob("t_*.json"))
    }


def _install(proj: Path, folder: Path) -> dict[str, dict]:
    shutil.copytree(folder / ".orch", proj / ".orch", dirs_exist_ok=True)
    return _files(proj)


def _plant_unknown(proj: Path) -> None:
    """Fields a peer, a newer orch or a removed feature (proof) may have left in a file."""
    for p in (proj / ".orch" / "tickets").glob("t_*.json"):
        t = json.loads(p.read_text(encoding="utf-8"))
        t["future_field"] = {"kept": [1, 2]}
        t["sig_field"] = {"alg": "old", "value": "AAAA"}
        t.setdefault("ext", {})["otheraddon"] = {"k": "v"}
        if t["checklist"]:
            t["checklist"][0]["extra"] = "keep"
            t["checklist"][0]["proof"] = {"mac": "BBBB"}
        p.write_text(json.dumps(t, indent=2), encoding="utf-8")


@pytest.mark.parametrize("folder", FOLDERS, ids=lambda p: p.name)
def test_old_tickets_load_and_list(folder, proj, run):
    before = _install(proj, folder)
    assert before, "fixture folder has no tickets"
    code, out, _ = run("ticket", "list")
    assert code == 0
    for tid in before:
        assert tid in out
    assert {t["id"] for t in tickets.list_all(proj)} == set(before)
    for tid, raw in before.items():
        code, shown, err = run("ticket", "show", tid)
        assert code == 0 and raw["title"] in shown, err
        loaded = tickets.load(proj, tid)
        assert loaded["checklist"] == raw["checklist"]
        tickets.proof_state(loaded, proj)  # the check of done items and evidence runs on old data
    assert run("ticket", "tree", next(iter(before)))[0] == 0
    assert run("needs")[0] == 0


@pytest.mark.parametrize("folder", FOLDERS, ids=lambda p: p.name)
def test_edit_save_round_trip_keeps_everything(folder, proj, run):
    _install(proj, folder)
    _plant_unknown(proj)
    before = _files(proj)
    for tid in before:
        assert run("check", "add", tid, "Added by the current orch", "--by", "human:tester")[0] == 0
        assert run("ticket", "edit", tid, "--note", "edited now", "--by", "human:tester")[0] == 0
        assert run("log", tid, "a note", "--by", "human:tester")[0] == 0
    after = _files(proj)
    assert set(after) == set(before)
    for tid, old in before.items():
        new = after[tid]
        for key, value in old.items():
            if key in ("updated_at", "revision", "history", "checklist", "note"):
                continue
            assert new[key] == value, f"{tid}: {key} changed"
        assert new["note"] == "edited now"
        assert new["history"][: len(old["history"])] == old["history"]
        n = len(old["checklist"])
        assert new["checklist"][:n] == old["checklist"]  # items, evidence and unknown item fields unchanged
        assert [len(i["evidence"]) for i in new["checklist"][:n]] == [
            len(i["evidence"]) for i in old["checklist"]
        ]
        assert new["checklist"][n]["text"] == "Added by the current orch"
        assert new["revision"] > old["revision"]
    # the new evidence write on an old open item works too
    tid = next(t for t, r in before.items() if any(not i["done"] for i in r["checklist"]))
    item = next(i for i in before[tid]["checklist"] if not i["done"])
    assert run("check", "done", tid, item["id"], "--note", "now done", "--by", "agent:fixture")[0] == 0
    done = _files(proj)[tid]["checklist"]
    assert next(i for i in done if i["id"] == item["id"])["done"] is True


@pytest.mark.parametrize("folder", FOLDERS, ids=lambda p: p.name)
def test_take_back_works_on_an_old_question(folder, proj, run):
    """`taken_back` is an additive field: an old open question (written by an older version) can be taken
    back, and every other field of the ticket stays as it was."""
    before = _install(proj, folder)
    open_q = [(tid, q) for tid, t in before.items() for q in t["questions"] if q["answer"] is None]
    assert open_q, "fixture folder has no open question"
    tid, q = open_q[0]
    assert "taken_back" not in q
    code, out, err = run("ask", tid, "--take-back", q["id"], "no longer needed", "--by", "agent:x")
    assert code == 0, out + err
    new = _files(proj)[tid]
    got = next(x for x in new["questions"] if x["id"] == q["id"])
    assert got["taken_back"]["reason"] == "no longer needed"
    for key in ("text", "options", "recommended"):
        assert got[key] == q[key]
    assert new["checklist"] == before[tid]["checklist"] and new["title"] == before[tid]["title"]
    assert all(
        r["ticket"] != tid or r.get("answer", {}).get("question") != q["id"]
        for r in json.loads(run("needs", "--json")[1])
    )


def test_old_ticket_through_the_cli_in_a_fresh_process(proj):
    _install(proj, NEWEST)
    src = Path(__file__).resolve().parents[1] / "src"
    env = {
        **os.environ,
        "PYTHONPATH": str(src),
        "ORCH_HOME": str(proj.parent / f"{proj.name}_home" / "orchhome"),
    }
    r = subprocess.run(
        [sys.executable, "-m", "orch", "ticket", "list"],
        cwd=proj,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stderr
    assert all(tid in r.stdout for tid in _files(proj))
    assert "Traceback" not in r.stderr


@pytest.fixture
def one_ticket(proj):
    _install(proj, NEWEST)
    tid = sorted(_files(proj))[0]
    return tid, proj / ".orch" / "tickets" / f"{tid}.json"


def test_newer_format_is_refused_and_not_overwritten(one_ticket, proj, run):
    tid, p = one_ticket
    t = json.loads(p.read_text(encoding="utf-8"))
    t["schema"] = "orch.ticket/2"
    p.write_text(json.dumps(t), encoding="utf-8")
    raw = p.read_bytes()
    for argv in (
        ("ticket", "show", tid),
        ("check", "add", tid, "x", "--by", "human:tester"),
        ("ticket", "edit", tid, "--note", "n", "--by", "human:tester"),
        ("ticket", "status", tid, "active", "--by", "human:tester"),
    ):
        code, out, err = run(*argv)
        assert code == 2 and "newer orch" in err and "Traceback" not in err + out, (argv, err)
    assert p.read_bytes() == raw
    assert tid not in {t["id"] for t in tickets.list_all(proj)}  # skipped in the list, not a crash
    assert run("ticket", "list")[0] == 0


def test_broken_json_is_refused_and_not_overwritten(one_ticket, proj, run):
    tid, p = one_ticket
    for garbage in ("{ not json", "", "[1, 2]", '{"id": "other"}'):
        p.write_text(garbage, encoding="utf-8")
        for argv in (("ticket", "show", tid), ("check", "add", tid, "x", "--by", "human:tester")):
            code, out, err = run(*argv)
            assert code == 2 and err.startswith("Refused: Ticket "), (garbage, argv, err)
            assert "Traceback" not in err + out
        assert p.read_text(encoding="utf-8") == garbage
        assert run("ticket", "list")[0] == 0


@pytest.mark.parametrize("variant", ["crlf", "bom", "bom-crlf"])
def test_ticket_file_saved_by_a_windows_editor_still_works(variant, proj, run, monkeypatch):
    """R1.6/R8.2: a ticket fixed by hand on Windows (Notepad, PowerShell 5 `Set-Content -Encoding UTF8`)
    comes back with CRLF line ends and/or a UTF-8 BOM, in a folder with spaces and umlauts. It lists,
    shows, takes a checklist item and an edit, and survives `orch update --project-only`."""
    # no agent tool on PATH: nothing here may start the real claude/copilot/codex
    bins = (sys.executable, shutil.which("git"))
    monkeypatch.setenv("PATH", os.pathsep.join(os.path.dirname(x) for x in bins))
    ws = proj / "Mein Ordner – Müller Ä"
    ws.mkdir()
    monkeypatch.chdir(ws)
    before = _install(ws, NEWEST)
    for p in (ws / ".orch" / "tickets").glob("t_*.json"):
        b = p.read_bytes()
        if "crlf" in variant:
            b = b.replace(b"\n", b"\r\n")
        if "bom" in variant:
            b = b"\xef\xbb\xbf" + b
        p.write_bytes(b)
    assert {t["id"] for t in tickets.list_all(ws)} == set(before)
    code, out, err = run("ticket", "list")
    assert code == 0 and all(tid in out for tid in before), err
    tid = sorted(before)[0]
    code, shown, err = run("ticket", "show", tid)
    assert code == 0 and before[tid]["title"] in shown, err
    assert run("check", "add", tid, "Schritt für Größe", "--by", "human:tester")[0] == 0
    assert run("ticket", "edit", tid, "--note", "geändert", "--by", "human:tester")[0] == 0
    code, out, err = run("update", "--project-only")
    assert code == 0 and "Traceback" not in err, err
    new = json.loads(tickets.ticket_path(ws, tid).read_text(encoding="utf-8"))  # orch writes plain UTF-8
    assert new["note"] == "geändert" and new["checklist"][-1]["text"] == "Schritt für Größe"
    assert new["title"] == before[tid]["title"]


def test_read_only_ticket_file_is_refused_with_a_next_step(one_ticket, proj, run, monkeypatch):
    """Windows refuses to replace a read-only file (OneDrive, a synced or copied folder): one sentence that
    says what to do, never a traceback, the file and its folder as they were."""
    tid, p = one_ticket
    from orch import procs

    real = procs.replace

    def windows_replace(src, dst):
        if Path(dst) == p:
            raise PermissionError(13, "Access is denied", str(dst))
        return real(src, dst)

    monkeypatch.setattr(procs, "replace", windows_replace)
    p.chmod(0o444)
    try:
        raw = p.read_bytes()
        code, out, err = run("check", "add", tid, "x", "--by", "human:tester")
        assert code == 2 and "Traceback" not in out + err, err
        assert "read-only" in err and "try again" in err.lower(), err
        assert p.read_bytes() == raw
        assert not list(p.parent.glob(".tmp-*"))
    finally:
        p.chmod(0o644)


def test_locked_ticket_file_is_refused_with_a_next_step(one_ticket, proj, run, monkeypatch):
    """Another program (OneDrive mid-download, an editor, a virus scan) holds the file open on Windows."""
    tid, p = one_ticket
    real = Path.read_text

    def locked(self, *a, **k):
        if self == p:
            raise PermissionError(13, "The process cannot access the file", str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", locked)
    code, out, err = run("ticket", "show", tid)
    assert code == 2 and "Traceback" not in out + err, err
    assert err.startswith(f"Refused: Ticket {tid}") and "try again" in err.lower(), err


def test_old_proof_fields_load_show_as_plain_and_are_kept(proj, run):
    """A ticket written while Done and Won't do carried extra fields (`verdicts[]`, `wont_mac`, `wont_nonce`,
    `wont_line`, `wont_by`): they stay in the file. Done shows as Done (not Review), the fields are ignored
    and are kept on every save."""
    t = tickets.create(proj, "Old proofs", "human:tester")
    tid = t["id"]
    tickets.check_add(proj, tid, "Kept step", "agent:claude")
    tickets.check_add(proj, tid, "Dropped step", "agent:claude")
    tickets.check_done(proj, tid, "c1", ['{"type":"note","ref":"seen"}'], "agent:claude")
    p = tickets.ticket_path(proj, tid)
    raw = json.loads(p.read_text(encoding="utf-8"))
    raw["status"] = "done"
    raw["verdicts"] = [
        {"kind": "person", "nonce": "0" * 16, "mac": "A" * 43, "person": "human:alice", "line": "0" * 64}
    ]
    raw["checklist"][1].update(
        wont_do=True,
        wont_mac="B" * 43,
        wont_nonce="1" * 16,
        wont_by="human:alice",
        wont_at="2026-11-01T10:00:00Z",
        wont_line="2" * 64,
        by="human:alice",
        at="2026-11-01T10:00:00Z",
    )
    p.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    before = json.loads(p.read_text(encoding="utf-8"))

    assert tickets.load(proj, tid)["status"] == "done"
    assert "verdict_needed" not in tickets.load(proj, tid)
    assert next(x for x in tickets.list_all(proj) if x["id"] == tid)["status"] == "done"
    code, shown, err = run("ticket", "show", tid)
    assert code == 0 and "Old proofs" in shown, err

    assert run("log", tid, "a note", "--by", "human:tester")[0] == 0
    assert run("ticket", "edit", tid, "--note", "edited", "--by", "human:tester")[0] == 0
    after = json.loads(p.read_text(encoding="utf-8"))
    assert after["status"] == "done"
    assert after["verdicts"] == before["verdicts"]
    for key in ("wont_do", "wont_mac", "wont_nonce", "wont_by", "wont_at", "wont_line"):
        assert after["checklist"][1][key] == before["checklist"][1][key]


def test_a_persons_done_and_wont_do_are_plain(proj, run):
    """A person's Done is a plain status change by human:<name>; Won't do is wont_do + wont_by (no MAC)."""
    t = tickets.create(proj, "Plain", "human:tester")
    tid = t["id"]
    tickets.check_add(proj, tid, "Skip me", "agent:claude")
    tickets.check_wont_do(proj, tid, "c1", "human:tester", "not needed")
    step = json.loads(tickets.ticket_path(proj, tid).read_text(encoding="utf-8"))["checklist"][0]
    assert step["wont_do"] is True and step["wont_by"] == "human:tester" and step["wont_at"]
    assert not {"wont_mac", "wont_nonce", "wont_line"} & set(step)
    done = tickets.set_status(proj, tid, "done", "human:tester")
    assert done["status"] == "done" and "verdicts" not in done and "verdict_needed" not in done
    assert done["history"][-1]["by"] == "human:tester"


def test_fresh_workspace_without_a_key_folder_lets_a_person_finish_from_the_cli(proj, child_trust):
    """A fresh process, a fresh orch home (no key folder): a person marks an item Done and the ticket Done
    from the CLI; both are recorded as human:<name>."""
    src = Path(__file__).resolve().parents[1] / "src"
    home = proj.parent / f"{proj.name}_fresh_home" / "orchhome"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "CODEX_", "ORCH_"))}
    path = os.pathsep.join([str(child_trust), str(src)])
    env.update(PYTHONPATH=path, ORCH_HOME=str(home), ORCH_TEST_CHILD_TRUST="1")

    def orch(*argv):
        r = subprocess.run(
            [sys.executable, "-m", "orch", *argv],
            cwd=proj, env=env, capture_output=True, text=True, timeout=120,
        )  # fmt: skip
        assert r.returncode == 0, f"orch {' '.join(argv)}: {r.stderr or r.stdout}"
        return r.stdout

    assert not home.exists()
    (proj / ".orch").mkdir()  # a workspace without what orch init writes in the orch home (ORCH-4888)
    tid = json.loads(orch("ticket", "new", "Fresh", "--by", "human:pat", "--json"))["id"]
    orch("check", "add", tid, "One step", "--by", "human:pat")
    orch("check", "done", tid, "c1", "--note", "seen", "--by", "human:pat")
    orch("ticket", "status", tid, "done", "--by", "human:pat")
    t = json.loads((proj / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))
    assert t["status"] == "done" and "verdicts" not in t
    assert t["checklist"][0]["done"] is True and t["checklist"][0]["evidence"][0]["by"] == "human:pat"
    assert any(h["by"] == "human:pat" and h["text"] == "Status active -> done" for h in t["history"]) or any(
        h["by"] == "human:pat" and h["text"].endswith("-> done") for h in t["history"]
    )
    assert not (home / "keys").exists()


@pytest.mark.parametrize("folder", FOLDERS, ids=lambda p: p.name)
def test_due_day_only_and_with_time_both_load_show_and_save(folder, proj, run):
    """G1: a day-only `due` (what every older version wrote) keeps working, and a `due` with a time
    (YYYY-MM-DDTHH:MM) loads, lists, shows and survives an edit."""
    before = _install(proj, folder)
    dated = [tid for tid, raw in before.items() if raw.get("due")]
    assert dated and all(len(before[t]["due"]) == 10 for t in dated), "fixtures keep a day-only due"
    other = next(t for t in before if t not in dated)
    p = proj / ".orch" / "tickets" / f"{other}.json"
    raw = json.loads(p.read_text(encoding="utf-8"))
    raw["due"] = "2020-01-01T09:00"  # as `orch ticket edit --due "2020-01-01 09:00"` writes it
    p.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    code, out, err = run("ticket", "list", "--all")
    assert code == 0, err
    code, shown, err = run("ticket", "show", other)
    assert code == 0 and ("Late since" in shown or "Due" in shown), err
    code, shown, _ = run("ticket", "show", dated[0])
    assert code == 0 and f"Due: {before[dated[0]]['due']}" in shown
    for tid in (other, dated[0]):
        assert run("ticket", "edit", tid, "--note", "x", "--by", "human:tester")[0] == 0
    after = _files(proj)
    assert after[other]["due"] == "2020-01-01T09:00" and after[dated[0]]["due"] == before[dated[0]]["due"]


def _drop(*keys):
    def f(t):
        for k in keys:
            t.pop(k, None)

    return f


def _drop_item(*keys):
    def f(t):
        for item in t["checklist"]:
            for k in keys:
                item.pop(k, None)

    return f


def _set(key, value):
    def f(t):
        t[key] = value

    return f


def _unknown_ext(t):
    t["ext"] = {"gone_addon": {"a": [1]}, "sync": 5, "relay": "not an object", "x.y": None}


def _huge_history(t):
    t["history"] += [
        {"at": "2026-01-01T00:00:00Z", "by": "agent:old", "text": f"step {i}"} for i in range(5000)
    ]


def _keep(t):
    pass


# old shapes an older orch, a hand edit or Windows tools may have left: all must keep working
OLD_SHAPES = {
    "no_optional_fields": _drop("key", "ext", "note", "revision", "parent", "waiting_on", "done_when", "due"),
    "no_schema_or_times": _drop("schema", "created_at", "updated_at"),
    "no_core_lists": _drop("checklist", "refs", "questions", "history"),
    "no_title_or_status": _drop("title", "status"),
    "items_without_by_at": _drop_item("by", "at"),
    "unknown_ext_keys": _unknown_ext,
    "empty_checklist": _set("checklist", []),
    "huge_history": _huge_history,
    "crlf": _keep,
    "bom": _keep,
    "bom_crlf": _keep,
}


def _write_shape(p: Path, t: dict, name: str) -> None:
    text = json.dumps(t, indent=2)
    if "crlf" in name:
        text = text.replace("\n", "\r\n")
    p.write_bytes((b"\xef\xbb\xbf" if "bom" in name else b"") + text.encode("utf-8"))


@pytest.mark.parametrize("name", OLD_SHAPES)
def test_old_shapes_load_list_and_save(name, one_ticket, proj, run):
    """R8.2: missing optional fields or core lists (read as empty), unknown `ext.*`, CRLF, a byte order
    mark, an empty checklist and a huge history: every command works and every field is kept."""
    tid, p = one_ticket
    t = json.loads(p.read_text(encoding="utf-8"))
    OLD_SHAPES[name](t)
    _write_shape(p, t, name)
    code, out, err = run("ticket", "list")
    assert code == 0 and tid in out, err
    assert tid in {x["id"] for x in tickets.list_all(proj)}
    for argv in (
        ("ticket", "show", tid),
        ("ticket", "tree", tid),
        ("needs",),
        ("check", "add", tid, "Added now", "--by", "human:tester"),
        ("ticket", "edit", tid, "--note", "edited now", "--by", "human:tester"),
        ("log", tid, "a note", "--by", "human:tester"),
    ):
        code, out, err = run(*argv)
        assert code == 0 and "Traceback" not in out + err, (argv, err)
    new = json.loads(p.read_text(encoding="utf-8"))
    for key, value in t.items():
        if key not in ("updated_at", "revision", "history", "checklist", "note"):
            assert new[key] == value, key
    for key in ("history", "checklist"):
        assert new[key][: len(t.get(key, []))] == t.get(key, [])
    assert new["checklist"][-1]["text"] == "Added now" and new["note"] == "edited now"


UNSUPPORTED = {
    "status_number": _set("status", 3),
    "history_numbers": _set("history", ["line"]),
    "refs_text": _set("refs", "x"),
    "questions_null": _set("questions", None),
    "checklist_text": _set("checklist", "step one"),
    "checklist_null": _set("checklist", None),
    "checklist_numbers": _set("checklist", [1, 2]),
    "history_null": _set("history", None),
    "title_null": _set("title", None),
    "ext_text": _set("ext", "x"),
}


@pytest.mark.parametrize("name", UNSUPPORTED)
def test_unsupported_shape_fails_safely_with_one_sentence(name, one_ticket, proj, run):
    """R8.2 + R8.4: a file of a shape this orch can't read is refused with one sentence that says what to
    do, never with a traceback, and never rewritten; the rest of the workspace keeps working."""
    tid, p = one_ticket
    t = json.loads(p.read_text(encoding="utf-8"))
    UNSUPPORTED[name](t)
    p.write_text(json.dumps(t, indent=2), encoding="utf-8")
    raw = p.read_bytes()
    for argv in (
        ("ticket", "show", tid),
        ("ticket", "tree", tid),
        ("check", "add", tid, "x", "--by", "human:tester"),
        ("ticket", "edit", tid, "--note", "n", "--by", "human:tester"),
        ("log", tid, "a note", "--by", "human:tester"),
    ):
        code, out, err = run(*argv)
        assert code == 2 and "Traceback" not in out + err, (argv, err)
        assert err.startswith(f"Refused: Ticket {tid} has a format this orch can't read"), (argv, err)
        assert err.strip().count("\n") == 0 and "restore the file from git" in err
    assert p.read_bytes() == raw
    assert tid not in {x["id"] for x in tickets.list_all(proj)}
    for argv in (("ticket", "list"), ("needs",)):
        assert run(*argv)[0] == 0


SHAPES = Path(__file__).parent / "fixtures" / "ticket_shapes"
SHAPE_FILES = sorted(SHAPES.glob("t_*.json"))


def _long_history(raw: dict) -> dict:
    raw = json.loads(json.dumps(raw))
    raw["id"] = "t_long003"
    raw["title"] = "Very long history"
    raw["history"] += [
        {"at": "2026-11-12T10:00:00Z", "by": "agent:fixture", "via": "cli", "text": f"Step {n}"}
        for n in range(1500)
    ]
    return raw


def _install_shapes(proj: Path) -> dict[str, dict]:
    d = proj / ".orch" / "tickets"
    d.mkdir(parents=True, exist_ok=True)
    raws = [json.loads(p.read_text(encoding="utf-8")) for p in SHAPE_FILES]
    raws.append(_long_history(raws[0]))
    for r in raws:
        (d / f"{r['id']}.json").write_text(json.dumps(r, indent=2), encoding="utf-8")
    return {r["id"]: r for r in raws}


def test_odd_shapes_load_check_show_and_round_trip(proj, run):
    """Missing optional fields, `ext` of a removed add-on, unknown fields (R3.1), an empty checklist,
    every evidence kind (also an unknown one) and a very long history: nothing crashes and nothing is lost."""
    before = _install_shapes(proj)
    assert run("ticket", "list", "--all")[0] == 0
    assert {t["id"] for t in tickets.list_all(proj)} == set(before)
    for tid, raw in before.items():
        code, shown, err = run("ticket", "show", tid)
        assert code == 0 and raw["title"] in shown and "Traceback" not in err, err
        state = tickets.proof_state(tickets.load(proj, tid), proj)
        assert set(state["per_item"]) == {c["id"] for c in raw["checklist"]}
        assert run("ticket", "show", tid, "--json")[0] == 0
    assert run("needs")[0] == 0
    assert run("ticket", "tree", "t_min001")[0] == 0

    for tid in before:
        assert run("ticket", "edit", tid, "--note", "edited", "--by", "human:tester")[0] == 0
        assert run("check", "add", tid, "Added", "--by", "human:tester")[0] == 0
        assert run("log", tid, "a note", "--by", "human:tester")[0] == 0
    assert run("check", "done", "t_all002", "c8", "--note", "now", "--by", "agent:fixture")[0] == 0

    after = _files(proj)
    for tid, old in before.items():
        new = after[tid]
        for key, value in old.items():
            if key in ("updated_at", "revision", "history", "checklist", "note", "status"):
                continue
            assert new[key] == value, f"{tid}: {key} changed"
        assert new["history"][: len(old["history"])] == old["history"]
        n = len(old["checklist"])
        for a, b in zip(new["checklist"][:n], old["checklist"], strict=True):
            assert {k: v for k, v in a.items() if k not in ("done", "evidence")} == {
                k: v for k, v in b.items() if k not in ("done", "evidence")
            }
            assert a["evidence"][: len(b["evidence"])] == b["evidence"]
        assert new["note"] == "edited" and new["revision"] > old["revision"]
    assert "ext" not in after["t_min001"] and "key" not in after["t_min001"]
    assert "removedaddon" in after["t_all002"]["ext"]


def test_removed_addon_ext_survives_ext_changes_of_another_addon(proj, run):
    _install_shapes(proj)
    code, _, err = run("ext", "set", "t_all002", "otheraddon", '{"a": 1}', "--by", "agent:fixture")
    ext = _files(proj)["t_all002"].get("ext", {})
    assert ext.get("removedaddon") == {"state": "gone", "list": [1, 2]}, (code, err)


def test_a_refused_replace_leaves_no_sync_record(proj, monkeypatch):
    """ORCH-3978: the lines core made are recorded as its own only once the ticket file is in place; a
    replace refused by a sync app or a read-only file leaves the own-lines record as it was."""
    from conftest import ensure_keys

    from orch import history, procs
    from orch.errors import Refused

    ensure_keys(proj)
    t = tickets.create(proj, "Synced work", "human:tester")
    history.enable_sync(proj, adopt=True)
    tickets.log(proj, t["id"], "first", "human:tester")
    own = history._own_path(proj, t["id"])
    before = own.read_bytes()
    p = tickets.ticket_path(proj, t["id"])
    real = procs.replace

    def refused(src, dst):
        if Path(dst) == p:
            raise PermissionError(13, "Access is denied", str(dst))
        return real(src, dst)

    monkeypatch.setattr(procs, "replace", refused)
    with pytest.raises(Refused):
        tickets.log(proj, t["id"], "never written", "human:tester")
    assert own.read_bytes() == before
    monkeypatch.setattr(procs, "replace", real)
    tickets.log(proj, t["id"], "second", "human:tester")
    assert own.read_bytes() != before  # a write that lands is still recorded
