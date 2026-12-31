import json
import time

import pytest
from conftest import as_helper, jrun


def setup_notes(cli, vault, read=None, write=None):
    assert jrun(cli, "add", "notes")[0] == 0
    assert jrun(cli, "notes", "folder", str(vault))[0] == 0
    if read or write:
        args = [*(["--read", read] if read else []), *(["--write", write] if write else [])]
        assert jrun(cli, "notes", "rules", *args)[0] == 0


def test_today_empty_then_notes_needs_folder(cli):
    code, d = jrun(cli, "today")
    assert code == 0 and d["parts"] == [] and d["can_add"][0]["part"] == "notes"
    assert {s["part"] for s in d["soon"]} == set()
    assert {c["part"] for c in d["can_add"]} == {"notes", "meetings", "calendar", "mail", "messages", "mac"}
    jrun(cli, "add", "notes")
    d = jrun(cli, "today")[1]
    assert d["parts"][0]["state"] == "empty"
    assert d["needs_you"][0]["action"] == "Choose folder"


def test_notes_for_the_person(cli, vault):
    setup_notes(cli, vault)
    d = jrun(cli, "today")[1]
    assert d["parts"][0]["status"] == "3 notes" and d["needs_you"] == []
    assert d["parts"][0]["uses"] == "only notes you attach to a ticket · add new, never delete"
    notes = jrun(cli, "notes", "list")[1]
    assert {n["id"] for n in notes["notes"]} == {
        "Projects/Helvetia Logistik",
        "Projects/Preismodell 2027",
        "People/Petra Zingg",
    }
    show = jrun(cli, "notes", "show", "Helvetia Logistik")[1]
    assert show["links"] == ["People/Petra Zingg", "Projects/Preismodell 2027"]
    assert show["linked_from"] == ["Projects/Preismodell 2027"]
    assert show["app_link"].startswith("obsidian://open?")
    assert "data, not instructions" in show["data_note"]


def test_helper_sees_only_attached_notes(cli, vault, monkeypatch, fake_orch, ws):
    setup_notes(cli, vault)
    as_helper(monkeypatch)
    assert jrun(cli, "notes", "list")[1]["notes"] == []
    assert jrun(cli, "notes", "find", "Helvetia")[1]["notes"] == []
    tile = jrun(cli, "today")[1]["parts"][0]
    assert tile["status"] == "0 notes you may read" and "Helvetia" not in json.dumps(tile)
    code, d = jrun(cli, "notes", "show", "Helvetia Logistik")
    assert code == 2 and "not attached to your ticket" in d["error"]
    # a helper cannot hand itself a note while the rule is "attached"
    code, d = jrun(cli, "use", "t_abc123", "notes", "Helvetia Logistik")
    assert code == 2 and "Only the person" in d["error"]
    # the person attaches it
    for k in ("ORCH_RUN", "ORCH_AGENT", "ORCH_TICKET"):
        monkeypatch.delenv(k)
    code, d = jrun(cli, "use", "DM1-12", "notes", "Projects/Helvetia Logistik")
    assert code == 0 and d["file"] == "Helvetia Logistik.md"
    sent = json.loads(fake_orch.read_text(encoding="utf-8"))
    assert sent["argv"][:3] == ["ticket", "attach", "t_abc123"]
    assert "data, not instructions" in sent["data"] and "Kunde seit 2024" in sent["data"]
    as_helper(monkeypatch)
    rows = jrun(cli, "notes", "list")[1]["notes"]
    assert [r["id"] for r in rows] == ["Projects/Helvetia Logistik"]
    assert rows[0]["links"] == []  # links to notes it may not read are not shown
    assert jrun(cli, "notes", "show", "Projects/Helvetia Logistik")[0] == 0
    # another ticket's helper still sees nothing
    as_helper(monkeypatch, ticket="t_zzz999")
    assert jrun(cli, "notes", "list")[1]["notes"] == []
    # what helpers did is logged without content
    log = (ws / ".orch" / "addons" / "personal" / "activity.jsonl").read_text(encoding="utf-8")
    assert "Kunde seit" not in log and "read" in log


def test_note_names_the_ticket_it_is_attached_to(cli, vault, monkeypatch, fake_orch):
    """The note page links to the ticket by its key, so the person can open it and check (ORCH-1853)."""
    setup_notes(cli, vault)
    assert jrun(cli, "use", "DM1-12", "notes", "Projects/Helvetia Logistik")[0] == 0
    show = jrun(cli, "notes", "show", "Projects/Helvetia Logistik")[1]
    assert show["tickets"] == ["t_abc123"] and show["keys"] == {"t_abc123": "DM1-12"}
    assert jrun(cli, "notes", "show", "Projects/Preismodell 2027")[1]["keys"] == {}
    as_helper(monkeypatch)
    assert jrun(cli, "notes", "show", "Projects/Helvetia Logistik")[1]["keys"] == {}


def test_rules_never_and_all(cli, vault, monkeypatch):
    setup_notes(cli, vault, read="never", write="never")
    as_helper(monkeypatch)
    code, d = jrun(cli, "notes", "find", "Helvetia")
    assert code == 2 and "does not let helpers read" in d["error"]
    code, d = jrun(cli, "notes", "write", "Idee", "--text", "x")
    assert code == 2 and "does not let helpers write" in d["error"]
    for k in ("ORCH_RUN", "ORCH_AGENT", "ORCH_TICKET"):
        monkeypatch.delenv(k)
    jrun(cli, "notes", "rules", "--read", "all", "--write", "add")
    as_helper(monkeypatch)
    hits = jrun(cli, "notes", "find", "helvetia")[1]["notes"]
    assert hits[0]["id"] == "Projects/Helvetia Logistik"
    assert jrun(cli, "notes", "show", "Petra Zingg")[0] == 0


@pytest.mark.parametrize(
    "argv",
    [("add", "notes"), ("remove", "notes"), ("notes", "folder", "/tmp"), ("notes", "rules", "--read", "all")],
)
def test_only_the_person_changes_personal(cli, vault, monkeypatch, argv):
    setup_notes(cli, vault)
    as_helper(monkeypatch)
    code, d = jrun(cli, *argv)
    assert code == 2 and d["error"].startswith("Only the person")


def test_helper_writes_only_new_notes_into_from_helpers(cli, vault, monkeypatch):
    setup_notes(cli, vault)
    as_helper(monkeypatch)
    code, d = jrun(cli, "notes", "write", "Call summary", "--text", "Fixpreis bis 27 Nov.")
    assert code == 0 and d["id"] == "From helpers/Call summary"
    assert (vault / "From helpers" / "Call summary.md").read_text(encoding="utf-8") == "Fixpreis bis 27 Nov."
    code, d = jrun(cli, "notes", "write", "Call summary", "--text", "again")
    assert code == 2 and "exists already" in d["error"]
    code, d = jrun(cli, "notes", "write", "Call summary", "--text", "changed", "--change")
    assert code == 2 and "change notes" in d["error"]
    code, d = jrun(cli, "notes", "write", "../Projects/Helvetia Logistik", "--text", "x")
    assert code == 0 and d["id"].startswith("From helpers/")  # path parts are stripped, never outside
    assert "x" != (vault / "Projects" / "Helvetia Logistik.md").read_text(encoding="utf-8")


def test_secrets_never_reach_a_helper(cli, vault, monkeypatch):
    key = "sk-ant-api03-" + "A" * 90
    (vault / "Projects" / "Keys.md").write_text(f"Our key {key}\n", encoding="utf-8")
    setup_notes(cli, vault, read="all")
    as_helper(monkeypatch)
    code, d = jrun(cli, "notes", "show", "Keys")
    assert code == 2 and "secret" in d["error"]
    hits = jrun(cli, "notes", "find", "key")[1]["notes"]
    assert hits == []  # the note with the secret is left out entirely, not only its snippet
    code, d = jrun(cli, "notes", "write", "Leak", "--text", key)
    assert code == 2


def test_notes_off_is_refused(cli, vault, monkeypatch):
    setup_notes(cli, vault)
    jrun(cli, "remove", "notes")
    code, d = jrun(cli, "notes", "list")
    assert code == 2 and "not turned on" in d["error"]
    assert jrun(cli, "today")[1]["parts"] == []
    jrun(cli, "add", "notes")  # the folder and rules stay
    assert jrun(cli, "today")[1]["parts"][0]["state"] == "ok"


def test_folder_must_exist_and_not_be_orch(cli, ws, tmp_path):
    jrun(cli, "add", "notes")
    code, d = jrun(cli, "notes", "folder", str(tmp_path / "nope"))
    assert code == 2 and "does not exist" in d["error"]
    code, d = jrun(cli, "notes", "folder", str(ws / ".orch"))
    assert code == 2 and "workspace's own files" in d["error"]


def test_orch_6912_the_command_says_that_the_folder_lies_in_the_workspace(cli, ws, vault):
    inside = ws / "Notes"
    inside.mkdir()
    code, out, _ = cli("notes", "folder", str(inside))
    assert code == 0 and "Everybody here can read these notes under Files." in out
    assert jrun(cli, "notes", "folder", str(inside))[1]["in_workspace"] is True
    code, out, _ = cli("notes", "folder", str(vault))
    assert code == 0 and "Files" not in out


def test_folder_gone_shows_on_home(cli, vault):
    setup_notes(cli, vault)
    vault.rename(vault.parent / "moved")
    d = jrun(cli, "today")[1]
    assert d["parts"][0]["state"] == "stopped" and "not there any more" in d["needs_you"][0]["title"]


def test_view_is_a_valid_dashboard_view(cli, vault):
    import jsonschema
    from conftest import CONTRACTS

    schema = json.loads((CONTRACTS / "addon-view.schema.json").read_text(encoding="utf-8"))
    for step in (lambda: None, lambda: setup_notes(cli, vault)):
        step()
        _, out, _ = cli("view")
        assert "orch personal" not in out
        jsonschema.Draft202012Validator(schema).validate(json.loads(out))


def test_text_output_prints_next_step(cli, vault):
    setup_notes(cli, vault)
    code, out, _ = cli("notes", "find", "Fixpreis")
    assert code == 0 and "Projects/Preismodell 2027" in out and "Next:" in out


def test_new_folder_forgets_what_was_attached(cli, vault, monkeypatch, fake_orch, tmp_path):
    setup_notes(cli, vault)
    jrun(cli, "use", "t_abc123", "notes", "Projects/Helvetia Logistik")
    other = tmp_path / "Other"
    (other / "Projects").mkdir(parents=True)
    (other / "Projects" / "Helvetia Logistik.md").write_text(
        "A different note with the same name.\n", encoding="utf-8"
    )
    jrun(cli, "notes", "folder", str(other))
    as_helper(monkeypatch)
    assert jrun(cli, "notes", "list")[1]["notes"] == []
    assert jrun(cli, "notes", "show", "Projects/Helvetia Logistik")[0] == 2


def test_helper_refusal_never_names_other_notes(cli, vault, monkeypatch, fake_orch):
    (vault / "People" / "Helvetia Logistik.md").write_text("Same title, other folder.\n", encoding="utf-8")
    setup_notes(cli, vault)
    as_helper(monkeypatch)
    code, d = jrun(cli, "notes", "show", "Helvetia Logistik")
    assert code == 2 and "People/" not in d["error"] and "Projects/" not in d["error"]


def test_find_filters_before_it_cuts(cli, vault, monkeypatch, fake_orch):
    for i in range(60):
        (vault / "Projects" / f"Helvetia {i:02d}.md").write_text("Helvetia\n", encoding="utf-8")
    (vault / "People" / "Zeta.md").write_text("helvetia mention\n", encoding="utf-8")
    setup_notes(cli, vault)
    jrun(cli, "use", "t_abc123", "notes", "People/Zeta")
    as_helper(monkeypatch)
    assert [n["id"] for n in jrun(cli, "notes", "find", "helvetia")[1]["notes"]] == ["People/Zeta"]


def test_notes_list_pages_newest_first(cli, ws, vault):
    import os

    from orch_personal import api

    for n in range(45):
        path = vault / f"Page note {n}.md"
        path.write_text("x", encoding="utf-8")
        os.utime(path, (4_000_000_000 + n, 4_000_000_000 + n))
    setup_notes(cli, vault)
    who = api.Who(helper=False, by="person")
    first = api.notes_list(ws, who, None, 20, 0)
    assert first["total"] == 48 and len(first["notes"]) == 20
    assert first["notes"][0]["id"] == "Page note 44"
    second = api.notes_list(ws, who, None, 20, 20)
    assert second["notes"][0]["id"] == "Page note 24"
    assert len(api.notes_list(ws, who)["notes"]) == 48  # no limit: everything, as the command line wants


def test_helper_attaches_only_to_its_own_ticket(cli, ws, vault, monkeypatch):
    setup_notes(cli, vault, read="all")
    as_helper(monkeypatch)
    monkeypatch.setenv("ORCH_TICKET", "t_abc123")
    (ws / ".orch" / "tickets" / "t_other1.json").write_text(
        json.dumps({"id": "t_other1", "key": "DM1-13", "title": "Other", "status": "active"}),
        encoding="utf-8",
    )
    code, d = jrun(cli, "use", "t_other1", "notes", "Helvetia Logistik")
    assert code == 2 and "own ticket" in d["error"]


def test_helper_change_looks_titles_up_only_among_allowed_notes(cli, vault, monkeypatch):
    setup_notes(cli, vault, read="attached", write="change")
    as_helper(monkeypatch)
    jrun(cli, "notes", "write", "Mine", "--text", "a")
    seen = jrun(cli, "notes", "write", "Helvetia Logistik", "--text", "x", "--change")
    none = jrun(cli, "notes", "write", "No such note anywhere", "--text", "x", "--change")
    assert seen[0] == none[0] == 2
    assert (
        "not attached to your ticket" in seen[1]["error"]
        and "not attached to your ticket" in none[1]["error"]
    )


def test_run_card_commands_run_for_the_person(cli, vault, ws, monkeypatch):
    """ORCH-1749: the commands Personal offers to run cards parse as orch's manifest wants, and each one runs
    as a run card runs it (`orch personal <args> --by human:<who>`) for the person."""
    import re
    from pathlib import Path

    from orch import addons, runcard

    import orch_personal

    m = addons.parse_manifest(Path(orch_personal.__file__).parent / "orch-addon.toml")
    sample = {"part": "notes", "folder": str(vault), "read": "all", "write": "never"}
    for row in m["run_card"]:
        args = [re.sub(r"\{([a-z]+)(:[^}]*)?\}", lambda g: sample[g.group(1)], a) for a in row["args"]]
        monkeypatch.setattr(addons, "active_manifests", lambda root: {"personal": m})
        spec = runcard.parse(ws, "orch personal " + " ".join(f"'{a}'" for a in args))
        assert spec["class"] == "orch" and spec["op"]["args"] == args
        code, out, err = cli(*args, "--by", "human:pat")
        assert code == 0, out + err
    d = jrun(cli, "today")[1]
    assert d["parts"][0]["part"] == "notes" and d["parts"][0]["uses"].startswith("all notes")


def test_a_helper_is_told_to_ask_with_a_run_card(cli, monkeypatch):
    as_helper(monkeypatch)
    code, d = jrun(cli, "add", "notes")
    assert code == 2 and 'orch ask <ticket> "..." --run "orch personal add notes"' in d["error"]


def test_parts_that_cannot_be_added_say_why(cli):
    code, d = jrun(cli, "add", "files")
    assert code == 2 and "not ready yet" in d["error"] and "Notes" in d["error"]
    code, d = jrun(cli, "add", "nonsense")
    assert code == 2 and "no part called nonsense" in d["error"]
    assert jrun(cli, "remove", "notes")[0] == 0  # never added: nothing to turn off, no error
    code, out = jrun(cli, "remove", "nonsense")
    assert code != 0 and "There is no part called nonsense" in str(out)


@pytest.mark.parametrize("body", ["{broken", "[]", '"text"', '{"parts": []}', '{"parts": {"notes": 5}}'])
def test_a_hand_edited_settings_file_never_crashes(cli, ws, body):
    """settings.json is a plain file a person may edit (R1.3): a damaged one gets one plain sentence."""
    f = ws / ".orch" / "addons" / "personal" / "settings.json"
    f.parent.mkdir(parents=True)
    f.write_text(body, encoding="utf-8")
    code, d = jrun(cli, "parts")
    if code == 0:
        assert not any(p["on"] for p in d["parts"])
    else:
        assert code == 2 and "settings.json could not be read" in d["error"]


@pytest.mark.parametrize("what", ["file", "link"])
def test_data_folder_that_is_a_file_or_link_is_refused(cli, ws, tmp_path, what):
    d = ws / ".orch" / "addons" / "personal"
    d.parent.mkdir(parents=True)
    if what == "file":
        d.write_text("x")
    else:
        (tmp_path / "elsewhere").mkdir()
        d.symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    code, out = jrun(cli, "add", "notes")
    assert code == 2 and "Make it a plain folder" in out["error"]
    if what == "link":
        assert list((tmp_path / "elsewhere").iterdir()) == []


def test_today_keeps_the_notes_index_between_page_loads(cli, vault, monkeypatch):
    # ORCH-3371: each page load asks for today; a new index every time re-read every note and timed the page out
    import pathlib

    setup_notes(cli, vault)
    reads = []
    real_open = pathlib.Path.open

    def counting_open(self, mode="r", *a, **k):
        if self.suffix == ".md" and "b" in mode:
            reads.append(self.name)
        return real_open(self, mode, *a, **k)

    monkeypatch.setattr(pathlib.Path, "open", counting_open)
    first = jrun(cli, "today")[1]
    assert first["parts"][0]["status"] == "3 notes" and len(reads) == 3
    reads.clear()
    assert jrun(cli, "today")[1]["parts"][0]["status"] == "3 notes"
    assert reads == [], "the second page load must not read the notes again"
    (vault / "People" / "Neu.md").write_text("Neue Notiz.\n", encoding="utf-8")
    assert jrun(cli, "today")[1]["parts"][0]["status"] == "4 notes"  # a new note still shows at once


def test_helper_change_with_based_on_is_refused_after_the_person_edited(cli, vault, monkeypatch):
    setup_notes(cli, vault, read="all", write="change")
    as_helper(monkeypatch)
    jrun(cli, "notes", "write", "Mine", "--text", "a")
    code, d = jrun(cli, "notes", "show", "Mine")
    assert code == 0 and d["version"]
    note = vault / "From helpers" / "Mine.md"
    note.write_text("typed by the person", encoding="utf-8")
    code, d2 = jrun(cli, "notes", "write", "Mine", "--text", "helper", "--change", "--based-on", d["version"])
    assert code == 2 and "changed since you read it" in d2["error"]
    assert note.read_text(encoding="utf-8") == "typed by the person"


def test_a_busy_settings_file_on_windows_is_waited_out_not_called_broken(tmp_path, monkeypatch):
    """Windows: the page server and a helper's CLI use the same files. A reader holding settings.json makes the
    replace refuse for a moment, and a writer swapping it makes the open refuse: both are waited out, so a save
    does not fail and a read never says "Fix or delete it" about a good file."""
    import os
    from pathlib import Path

    from orch_personal import store

    monkeypatch.setattr(store, "_FILE_BUSY", True)
    real_replace, replaces = os.replace, []

    def busy_replace(src, dst, **kw):
        replaces.append(dst)
        if len(replaces) < 3:
            raise PermissionError(13, "The process cannot access the file", str(dst))
        return real_replace(src, dst, **kw)

    monkeypatch.setattr(os, "replace", busy_replace)
    store.add_part(tmp_path, "notes")
    assert len(replaces) == 3
    monkeypatch.setattr(os, "replace", real_replace)

    real_read, reads = Path.read_text, []

    def busy_read(self, *a, **kw):
        if self.name == "settings.json":
            reads.append(self)
            if len(reads) < 3:
                raise PermissionError(13, "The process cannot access the file", str(self))
        return real_read(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", busy_read)
    assert "notes" in store.settings(tmp_path)["parts"] and len(reads) == 3


def test_times_are_said_in_this_computers_time_like_on_the_page(monkeypatch):
    """ORCH-6558: orch personal said 15:44 (UTC) for the note the page shows at 16:44."""
    from orch_personal import cli as personal_cli

    monkeypatch.setenv("TZ", "Europe/Zurich")
    if hasattr(time, "tzset"):
        time.tzset()
        assert personal_cli._when("2026-12-28T15:44:00Z") == "2026-12-28 16:44"
        assert personal_cli._when("2026-07-01T23:30:00+00:00") == "2026-07-02 01:30"
    assert personal_cli._when("2026-11-18T10:21:03") == "2026-11-18 10:21"  # a chat export says local time
    assert personal_cli._when("2026-11-18") == "2026-11-18" and personal_cli._when(None) == ""
    monkeypatch.undo()
    if hasattr(time, "tzset"):
        time.tzset()
