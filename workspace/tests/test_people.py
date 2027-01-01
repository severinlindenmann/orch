"""Who works in a workspace (ORCH-1161, ORCH-6954): its owner. orch.people keeps which phones are cut off
here, and the names of people a file from before still holds."""

import json

import pytest
from conftest import old_people_file

from orch import people, tickets
from orch.errors import Refused

PHONE = "ph_lea00000001"


def _paired(monkeypatch, *phones):
    monkeypatch.setattr(people, "_relay_phones", lambda root: [{"id": p, "name": "iPhone"} for p in phones])


@pytest.fixture
def on(proj, monkeypatch):
    """A workspace with one phone cut off and let in again: the file is there, with the owner in it."""
    from orch import whoami

    whoami.choose(proj, "Sev", add=True)
    _paired(monkeypatch, PHONE)
    people.cut(proj, PHONE)
    people.let_in(proj, PHONE)
    return people.load(proj)


def test_off_by_default_and_nothing_is_stamped(proj, run, new_ticket):
    assert people.state(proj) == "off"
    code, out, _ = run("people", "--json")
    assert code == 0 and json.loads(out)["state"] == "off"
    tid = new_ticket()
    line = tickets.load(proj, tid)["history"][0]
    assert "person" not in line and "device" not in line


def test_nobody_can_be_added_or_given_a_phone(proj, run):
    for gone in ("turn_on", "add", "rename", "set_rights", "remove", "tie"):
        assert not hasattr(people, gone)
    for words in (
        ("on",),
        ("add", "Lea"),
        ("tie", PHONE, "Lea"),
        ("rights", "Lea", "write"),
        ("remove", "Lea"),
    ):
        with pytest.raises(SystemExit):
            run("people", *words)
    assert people.state(proj) == "off"
    assert "Only you work here" in run("people")[1]


def test_the_first_cut_makes_the_file_with_the_owner(proj, on):
    o = people.owner(on)
    assert o["name"] == "Sev" and people._ID_RE.fullmatch(o["id"]) and len(on["people"]) == 1
    assert [x["what"] for x in on["log"]] == [f"Cut phone {PHONE}", f"Let phone {PHONE} in again"]
    assert all(x["by"] == "human:" + o["id"] and x["device"] == "machine" for x in on["log"])
    assert on["revision"] == 2


def test_stale_revision_is_refused(proj, on):
    with pytest.raises(Refused, match="changed meanwhile"):
        people.cut(proj, PHONE, expect=on["revision"] - 1)
    people.cut(proj, PHONE, expect=on["revision"])


def test_broken_file_fails_closed(proj, on, new_ticket):
    people.path(proj).write_text("{not json", encoding="utf-8")
    assert people.state(proj) == "broken"
    assert people.names(proj) == {}
    with pytest.raises(Refused):
        people.cut(proj, PHONE)
    with pytest.raises(people.PhoneRefused, match="damaged"):
        people.who_sent(proj, PHONE, "text")
    tid = new_ticket()
    assert "person" not in tickets.load(proj, tid)["history"][0]


@pytest.mark.parametrize(
    "part, bad", [("log", {}), ("devices", "x"), ("devices", [1]), ("log", ["x"]), ("people", {})]
)
def test_damaged_parts_are_broken_not_a_crash(proj, on, part, bad):
    on[part] = bad
    people.path(proj).write_text(json.dumps(on), encoding="utf-8")
    assert people.state(proj) == "broken"
    with pytest.raises(Refused):
        people.cut(proj, PHONE)


def test_file_without_owner_is_broken(proj, on):
    on["people"][0]["owner"] = False
    people.path(proj).write_text(json.dumps(on), encoding="utf-8")
    assert people.state(proj) == "broken"


def test_new_lines_record_person_and_device(proj, run, on, new_ticket):
    owner = people.owner(on)
    tid = new_ticket()
    assert run("check", "add", tid, "Step one", "--by", "human:tester")[0] == 0
    hist = tickets.load(proj, tid)["history"]
    assert hist and all(h["person"] == owner["id"] and h["device"] == "machine" for h in hist)


def test_helpers_and_phones_are_not_stamped(proj, run, on, new_ticket, monkeypatch):
    tid = new_ticket()
    assert run("check", "add", tid, "Helper step", "--by", "agent:claude")[0] == 0
    t = tickets.load(proj, tid)
    agent_line = t["history"][-1]
    assert agent_line["by"] == "agent:claude" and "person" not in agent_line
    phone = {"by": "human:Pixel", "via": "phone", "text": "x"}
    people.stamp(proj, phone)
    assert "person" not in phone
    for other in (
        {"by": "human:Lea (Product)", "via": "relay", "text": "x"},  # a line from another workspace
        {"by": "human:ph_8d2k1m0q7z", "via": "cli", "text": "x"},
        {"by": "human:tester", "text": "x"},  # no via: not known to be local
    ):
        people.stamp(proj, other)
        assert "person" not in other
    typed = {"by": "human:pr_leaaaaaaaa", "via": "cli", "text": "x"}  # --by human:pr_... at the machine
    people.stamp(proj, typed)
    assert typed["person"] == people.owner(on)["id"]  # the machine is the owner
    monkeypatch.setenv("ORCH_AGENT", "claude")
    claimed = {"by": "human:tester", "via": "cli", "text": "x"}
    people.stamp(proj, claimed)  # a helper claiming human: is not a person
    assert "person" not in claimed


def test_old_lines_are_never_changed(proj, run, new_ticket, monkeypatch):
    tid = new_ticket()  # made while there was no file
    before = tickets.load(proj, tid)["history"][0]
    _paired(monkeypatch, PHONE)
    people.cut(proj, PHONE)
    assert run("check", "add", tid, "Later", "--by", "human:tester")[0] == 0
    hist = tickets.load(proj, tid)["history"]
    assert hist[0] == before and "person" not in hist[0]
    assert "person" in hist[-1]


def test_people_of_an_old_file_keep_their_name_and_nothing_else(proj):
    anna = old_people_file(proj)
    assert people.show(proj, "human:" + anna) == "Anna (removed)"
    assert people.show(proj, "human:lume") == "human:lume"  # old history keeps its old names
    assert people.show(proj, "human:ph_8d2k1m0q7z") == "human:ph_8d2k1m0q7z"
    assert people.show(proj, "agent:claude") == "agent:claude"
    assert not people.person_may(proj, "human:" + anna, "write")
    assert [p["name"] for p in people.view(proj)["people"]] == ["Severin"]


def test_lines_with_person_fields_still_validate(proj, on, new_ticket, validate):
    tid = new_ticket()
    validate(tickets.load(proj, tid))


def test_people_file_is_machine_local(proj, on):
    assert people.path(proj).relative_to(proj).parts[:2] == (".orch", "local")


# ---- ORCH-1486: only the owner changes it (review of #2269, Medium) ----


def _refused_everywhere(proj, by=None):
    before = people.path(proj).read_text(encoding="utf-8")
    for call in (people.cut, people.let_in):
        with pytest.raises(Refused, match="Only the owner can cut off a phone"):
            call(proj, PHONE, by=by)
        assert people.path(proj).read_text(encoding="utf-8") == before


def test_a_browser_of_someone_else_is_refused(proj, on, monkeypatch):
    monkeypatch.setenv(people.BROWSER_ENV, "Lea")
    _refused_everywhere(proj, by="human:Lea")
    _refused_everywhere(proj)  # the marker alone is enough, whatever --by says


def test_a_helper_is_refused(proj, on, monkeypatch):
    monkeypatch.setenv("ORCH_AGENT", "claude")
    _refused_everywhere(proj)
    _refused_everywhere(proj, by="human:Sev")  # a helper claiming to be a person


@pytest.mark.parametrize(
    "by", ["human:pr_zzzzzzzzzz", "human:" + PHONE, "human:br_abcdefghij", "agent:claude"]
)
def test_another_person_a_phone_and_a_browser_are_refused(proj, on, by):
    _refused_everywhere(proj, by=by)


def test_while_a_phone_message_is_handled_it_is_refused(proj, on):
    with people.acting((people.owner(on)["id"], PHONE)):  # even the owner's own phone
        _refused_everywhere(proj)


def test_a_refused_first_cut_makes_no_file(proj, monkeypatch):
    _paired(monkeypatch, PHONE)
    for by in ("human:pr_abcdefghij", "human:" + PHONE):
        with pytest.raises(Refused, match="Only the owner"):
            people.cut(proj, PHONE, by=by)
    assert people.state(proj) == "off"


def test_the_owner_may(proj, on):
    for by in (None, "human:Sev", "human:" + people.owner(on)["id"]):
        assert people.cut(proj, PHONE, by=by)["cut_at"]
        assert people.let_in(proj, PHONE, by=by)["cut_at"] is None


def test_cli_passes_who_acts(proj, run, on, monkeypatch):
    """`orch people ... --by` (what the dashboard runs): a non-owner is refused with exit 2."""
    code, out, err = run("people", "cut", PHONE, "--by", "human:pr_zzzzzzzzzz")
    assert code == 2 and "Only the owner" in (out + err)
    monkeypatch.setenv(people.BROWSER_ENV, "Lea")
    code, out, err = run("people", "cut", PHONE, "--by", "human:Lea")
    assert code == 2 and "Only the owner" in (out + err)
    monkeypatch.delenv(people.BROWSER_ENV)
    assert run("people", "cut", PHONE, "--by", "human:Sev")[0] == 0


def test_a_token_browser_line_is_not_stamped_as_the_owner(proj, on, monkeypatch):
    monkeypatch.setenv(people.BROWSER_ENV, "Lea")
    line = {"by": "human:Lea", "via": "dashboard", "text": "x"}
    people.stamp(proj, line)
    assert "person" not in line and "device" not in line


def test_settings_shows_phones_and_refusals_also_without_a_file(proj, monkeypatch):
    _paired(monkeypatch, PHONE)
    people.note_refused(proj, PHONE, "this phone was cut off")
    view = people.view(proj)
    assert view["state"] == "off" and view["refused"][0]["device"] == PHONE
    assert "cut off" in view["refused"][0]["why"] and view["refused"][0]["at"]
