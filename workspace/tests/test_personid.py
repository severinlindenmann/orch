"""ORCH-3473: people act under a stable sign-in id and read as their current name; one name rule."""

import json

import pytest

from orch import people, personid, signin, tickets, whoami
from orch.errors import Refused

PW_ID = "p_1a2b3c4d5e6f"
RELAY_ID = "rp_k3f9q2m1xa0b7c5d"


@pytest.fixture
def ws(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    (root / ".orch").mkdir(parents=True)
    monkeypatch.setattr(signin, "people", lambda r: [])
    personid._SEEN.clear()
    return root


# ------------------------------------------------------------------ the one name rule


@pytest.mark.parametrize(
    "raw,name",
    [
        ("Jürg Müller", "Jürg Müller"),
        ("  Severin   Lindenmann ", "Severin Lindenmann"),
        ("O'Brien", "O'Brien"),
        ("Zoë <script>", "Zoë script"),
        ("Ｊürg", "Ｊürg"),  # any letters stay
        ("Jürg".encode().decode("utf-8"), "Jürg"),
    ],
)
def test_a_name_keeps_letters_of_any_language(raw, name):
    assert personid.clean_name(raw) == name
    assert whoami.clean_name(raw) == name  # the dashboard's "You: ..." uses the same rule
    assert people.clean_name(raw) == name  # and the person list


def test_decomposed_umlauts_are_the_same_name():
    assert personid.clean_name("Jürg") == "Jürg"


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "<>", None, 5, "pw.p_1a2b3c4d5e6f", "relay.rp_k3f9q2m1xa0b7c5d", "pr_k3f9q2m1xa", "ph_abc"],
)
def test_no_name_and_no_id_shaped_name(raw):
    """A name can never look like an id: nobody can pick a name that reads as someone else's sign-in."""
    with pytest.raises(personid.BadName):
        personid.clean_name(raw)
    with pytest.raises(whoami.BadName):
        whoami.clean_name(raw)
    with pytest.raises(Refused):
        people.clean_name(raw)


@pytest.mark.parametrize(
    "by",
    [
        "human:Jürg Müller",
        "human:Severin Lindenmann",
        "human:lume",
        "agent:claude",
        "human:pw.p_1a2b3c4d5e6f",
        "human:relay.rp_k3f9q2m1xa0b7c5d",
        "human:pr_k3f9q2m1xa",
        "human:a@b.c",
    ],
)
def test_valid_actor_takes_names_and_ids(by):
    assert personid.valid_actor(by)
    assert tickets.current_actor(by) == by


@pytest.mark.parametrize(
    "by", ["human:", "robot:x", "human:<b>", "human:a\nb", "human: x", "human:x ", "human:" + "x" * 65, None]
)
def test_valid_actor_refuses(by):
    assert not personid.valid_actor(by)
    if isinstance(by, str) and by:
        with pytest.raises(Refused):
            tickets.current_actor(by)


def test_login_actor_never_empty_and_keeps_umlauts():
    assert personid.login_actor("jürg") == "human:jürg"
    assert personid.login_actor("a b") == "human:a_b"
    assert personid.login_actor("") == "human:user"
    assert personid.valid_actor(personid.login_actor("x" * 200))


# ------------------------------------------------------------------ sign-in ids


def test_signin_labels():
    assert personid.signin_actor("password", PW_ID) == "human:pw." + PW_ID
    assert personid.signin_actor("relay", RELAY_ID) == "human:relay." + RELAY_ID
    assert personid.signin_label("password", "p_XYZ") is None
    assert personid.signin_label("password", RELAY_ID) is None  # never a relay id under the password door
    assert personid.signin_label("relay", PW_ID) is None
    assert personid.signin_label("link", PW_ID) is None
    assert personid.signin_label("relay", "rp_" + "a" * 64) is None  # too long for a by field
    assert personid.label_of("human:pw." + PW_ID) == "pw." + PW_ID
    assert personid.label_of("human:Anna") is None


def test_names_and_show_follow_a_rename(ws):
    label = "relay." + RELAY_ID
    personid.remember(ws, label, "Anna")
    assert personid.show(ws, "human:" + label) == "Anna"
    personid.remember(ws, label, "Anna Berger")
    assert personid.show(ws, "human:" + label) == "Anna Berger"
    doc = json.loads(personid.path(ws).read_text(encoding="utf-8"))
    assert doc == {"schema": personid.SCHEMA, "names": {label: "Anna Berger"}}
    assert people.show(ws, "human:" + label) == "Anna Berger"
    assert people.names(ws)[label] == "Anna Berger"


def test_remember_refuses_what_is_not_a_signin_id(ws):
    personid.remember(ws, "Anna", "Bob")
    personid.remember(ws, "pr_k3f9q2m1xa", "Bob")  # the person list names its own ids
    personid.remember(ws, "pw." + PW_ID, "pr_k3f9q2m1xa")  # an id-shaped name is never kept
    assert not personid.path(ws).exists()


def test_password_name_is_read_live(ws, monkeypatch):
    personid.remember(ws, "pw." + PW_ID, "Old Name")
    monkeypatch.setattr(signin, "people", lambda r: [{"id": PW_ID, "name": "Jürg Müller"}])
    assert personid.show(ws, "human:pw." + PW_ID) == "Jürg Müller"  # an admin's rename shows at once


def test_old_entries_read_as_written(ws):
    assert people.show(ws, "human:Severin Lindenmann") == "human:Severin Lindenmann"
    assert people.show(ws, "human:lume") == "human:lume"
    assert personid.show(ws, "human:pw." + PW_ID) is None  # nobody known: the caller shows it as written
    assert people.line_who(people.names(ws), "human:Severin Lindenmann") == "human:Severin Lindenmann"


def test_line_who_names_a_signin_id(ws):
    personid.remember(ws, "relay." + RELAY_ID, "Anna")
    assert people.line_who(people.names(ws), "human:relay." + RELAY_ID) == "Anna"


def test_a_damaged_names_file_reads_as_nobody(ws):
    personid.path(ws).parent.mkdir(parents=True, exist_ok=True)
    personid.path(ws).write_text("{nope", encoding="utf-8")
    assert personid.names(ws) == {}
    personid.path(ws).write_text(
        json.dumps({"schema": personid.SCHEMA, "names": {"pw." + PW_ID: "<>", "bad": "x"}}), encoding="utf-8"
    )
    assert personid.names(ws) == {}
    personid.remember(ws, "pw." + PW_ID, "Anna")  # and is written fresh
    assert personid.names(ws) == {"pw." + PW_ID: "Anna"}


# ------------------------------------------------------------------ one rule: the copies stay equal

REPO = __import__("pathlib").Path(__file__).resolve().parents[2]


def test_every_copy_of_the_rule_equals_the_core():
    """Add-ons run without the core in their own tests, so each keeps a copy of the rule for that case."""
    import re

    copies = {}
    for f in sorted((REPO / "workspace-addons").glob("*/src/*/*.py")):
        m = re.search(r'_ACTOR_RULE = re\.compile\(r"([^"]+)"\)', f.read_text(encoding="utf-8"))
        if m:
            copies[f.relative_to(REPO).as_posix()] = m.group(1)
    assert len(copies) >= 4, copies
    assert {k: v for k, v in copies.items() if v != personid.ACTOR_RE.pattern} == {}


def test_every_schema_reads_the_same_by_pattern():
    import re

    want = personid.ACTOR_PATTERN
    seen = 0
    for f in [
        *(REPO / "contracts").rglob("*.schema.json"),
        *(REPO / "workspace-addons").glob("*/src/*/*.schema.json"),
    ]:
        text = f.read_text("utf-8")
        for pat in re.findall(r'"pattern": "(\^\((?:agent\|human|human\|agent)\):[^"]*)"', text):
            pat = json.loads(f'"{pat}"')
            if "{1,64}" in pat and "[" in pat:
                seen += 1
                assert pat.replace("(human|agent)", "(agent|human)") == want, f
                assert re.fullmatch(pat, "human:Jürg Müller") and re.fullmatch(pat, "human:pw.p_1a2b3c4d5e6f")
    assert seen >= 6


def test_answered_elsewhere_names_the_person_not_the_id(ws):
    from orch import review

    personid.remember(ws, "relay." + RELAY_ID, "Jürg Müller")
    q = {"id": "q1", "answer": "Yes", "answered_by": "human:relay." + RELAY_ID}
    line = review.answered_elsewhere(ws, {"id": "t_abcdef", "questions": [q], "history": []}, q)
    assert "by Jürg Müller" in line and RELAY_ID not in line


# ------------------------------------------------------------------ review: look-alikes and old names


@pytest.mark.parametrize(
    "other",
    [
        "Severin Lindenmann",
        "severin  lindenmann",
        "Ѕеverin Lindenmann",
        "Ｓｅｖｅｒｉｎ Lindenmann",
        "Séverin Lindenmann",
    ],
)
def test_look_alike_names_share_one_key(other):
    assert personid.name_key(other) == personid.name_key("Severin Lindenmann")


def test_look_alike_capitals_map_by_their_look():
    assert personid.name_key("ΗΑΝΝΑ") == personid.name_key("Hanna")  # Greek Eta, Alpha, Nu
    assert personid.name_key("ΥΝΕ") == personid.name_key("yne")


def test_different_names_keep_different_keys():
    assert personid.name_key("Jürg Müller") == personid.name_key("Jurg Muller")  # accents do not count
    assert personid.name_key("Anna") != personid.name_key("Anne")


def test_a_relay_look_alike_of_someone_here_is_taken(ws, monkeypatch):
    from orch import signin_relay

    monkeypatch.setattr(signin, "people", lambda r: [{"id": PW_ID, "name": "Severin Lindenmann"}])
    monkeypatch.setattr(signin, "_owner_names", lambda r: {"lume"})
    monkeypatch.setattr(signin, "_profile_names", lambda r: {"lea"})
    assert signin_relay.name_taken(ws, "Ѕеverin Lindenmann")  # Cyrillic S and e
    assert signin_relay.name_taken(ws, "ＬＵＭＥ")  # fullwidth
    assert signin_relay.name_taken(ws, "Léa")  # a name of the people lists
    assert not signin_relay.name_taken(ws, "Anna")


def test_an_id_shaped_old_name_never_follows_human():
    assert personid.not_an_id("pw.p_1a2b3c4d5e6f") == ""
    assert personid.not_an_id("relay.rp_k3f9q2m1xa0b7c5d") == ""
    assert personid.not_an_id("Lea's phone") == "Lea's phone"
