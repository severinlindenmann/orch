"""Find a ticket from the phone (ORCH-5923, relay-api.md "Find a ticket"): the words come as body.find, the
workspace answers with one state `found` from its ticket index; a ticket found this way can be opened on
that phone."""

import json
import time
from pathlib import Path

import pytest
from fakes import WS
from test_phone_load import conn, load_msg, views_for  # noqa: F401 (conn is a fixture)
from test_ticket_view import PHONE, _second_phone

from orch import chatstate, hider, phone_find, phone_results, phone_view, tickets
from orch.errors import Refused

VEC = json.loads(
    (Path(__file__).parents[2] / "contracts" / "vectors" / "phone-find-v1.json").read_text(encoding="utf-8")
)
CID = "5a0c7f52-3b1e-4c6d-9f20-7a1b2c3d4e5f"
OLD_KEY = "2026-03-14T10:00:00Z"


@pytest.fixture
def served(proj, run, conn):  # noqa: F811
    """A relay of today: it sends once to `person` and knows what a phone may ask."""
    conn.snapshot["serves"] = ["fanout"]
    assert run("relay", "refresh")[0] == 0
    return conn


def find_msg(words, mid="m_f1nd000000000001", cid=CID, frm=PHONE):
    return {
        "schema": "orch.msg/1",
        "id": mid,
        "from": frm,
        "to": WS,
        "type": "text",
        "created_at": "2026-12-25T10:00:00Z",
        "body": {"client_id": cid, "general": True, "find": {"words": words}},
    }


def answers(rel):
    return [m for m in rel.sent if m.get("kind") == "state" and m.get("subtype") == "found"]


def write(proj, **t):
    """One ticket file as an older orch left it."""
    at = t.pop("at")
    done = t.get("status") in ("done", "dropped")
    doc = {
        "schema": "orch.ticket/1",
        "created_at": at,
        "updated_at": at,
        "checklist": [],
        "questions": [],
        "history": [],
        **({"done_at": at} if done else {}),
        **t,
    }
    p = proj / ".orch" / "tickets" / f"{t['id']}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def test_the_vectors_match_as_written(proj):
    for t in VEC["tickets"]:
        write(proj, **t)
    for c in VEC["match"]:
        assert [r["id"] for r in phone_find.matches(proj, c["words"])] == c["ids"], c["name"]
    got = phone_find.search(proj, "supplier 2025")
    assert got == {"hits": [{k: v for k, v in VEC["tickets"][0].items()}]}


def test_a_search_is_answered_in_the_same_pull_and_is_no_message_in_chat(proj, run, served):
    for t in VEC["tickets"]:
        write(proj, **t)
    before = len(list((proj / ".orch" / "tickets").glob("t_*.json")))
    served.inbox.append(find_msg("flower order"))
    assert run("relay", "inbox")[0] == 0
    (m,) = answers(served)
    assert m["to"] == "person" and m["reply_to"] == "m_f1nd000000000001"
    assert m["state"]["found"]["find"] == CID
    assert [h["id"] for h in m["state"]["found"]["hits"]] == ["t_flower31", "t_flower8", "t_compare5"]
    assert "note" not in json.dumps(m), "a hit found by its note never carries the note"
    assert_v2(m)
    assert len(list((proj / ".orch" / "tickets").glob("t_*.json"))) == before, "no ticket, no Chat line"
    assert not [x for x in served.sent if x.get("kind") == "message"], "nothing is written into a chat"
    assert "finds" not in phone_view.load_state(proj)
    assert run("relay", "inbox")[0] == 0
    assert len(answers(served)) == 1, "answered once"


def assert_v2(m):
    jsonschema = pytest.importorskip("jsonschema")
    from referencing import Registry, Resource

    d = Path(__file__).parents[2] / "contracts"
    docs = {
        n: json.loads((d / n).read_text(encoding="utf-8"))
        for n in ("message-v2.schema.json", "message.schema.json")
    }
    res = [(k, Resource.from_contents(v)) for k, v in docs.items()]
    res += [(v["$id"], Resource.from_contents(v)) for v in docs.values() if v.get("$id")]
    reg = Registry().with_resources(res)
    v = jsonschema.Draft202012Validator(docs["message-v2.schema.json"], registry=reg)
    m = {k: x for k, x in m.items() if k != "envelope"}
    assert [e.message for e in v.iter_errors(m)] == []


def test_a_found_ticket_opens_on_that_phone_only(proj, run, served):
    _second_phone(proj, served, "ph_other00001")
    write(proj, id="t_oldone1", key="PIL-3", title="Old supplier list", status="done", at=OLD_KEY)
    assert not phone_view._loadable(proj, phone_view.load_state(proj), "t_oldone1", PHONE)
    served.inbox.append(find_msg("supplier"))
    assert run("relay", "inbox")[0] == 0
    st = phone_view.load_state(proj)
    assert phone_view._loadable(proj, st, "t_oldone1", PHONE)
    assert not phone_view._loadable(proj, st, "t_oldone1", "ph_other00001")
    phone_view.queue_load(proj, "t_oldone1", PHONE, "m_l0adt1cket000a09")
    assert phone_view.sync_loads(proj) == ["t_oldone1"]
    # hidden since: it stays on this computer
    t = tickets.load(proj, "t_oldone1")
    t["general"] = True
    tickets.save(proj, t)
    assert not phone_view._loadable(proj, phone_view.load_state(proj), "t_oldone1", PHONE)


def test_at_most_twenty_hits_and_how_many_more(proj):
    for i in range(27):
        write(
            proj, id=f"t_fair{i:04d}", title=f"Fair {i}", status="done", at=f"2026-03-{i + 1:02d}T10:00:00Z"
        )
    got = phone_find.search(proj, "fair")
    assert len(got["hits"]) == 20 and got["more"] == 7
    assert got["hits"][0]["title"] == "Fair 26", "the newest first"


def test_a_broad_word_is_counted_only_up_to_the_limit(proj, monkeypatch):
    monkeypatch.setattr(phone_find, "CHECK_MAX", 25)
    for i in range(27):
        write(proj, id=f"t_fair{i:04d}", title=f"Fair {i}", status="done", at=OLD_KEY)
    got = phone_find.search(proj, "fair")
    assert len(got["hits"]) == 20 and got["more"] == 5


def test_a_hidden_value_is_never_confirmed_by_a_search(proj, monkeypatch):
    """Neither a hit nor the count says that a password or a saved key is in a ticket (security check)."""
    monkeypatch.setattr(phone_results, "value_hider", lambda root: hider.Hider({"SHOP": "quietmeadow77"}))
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" + "k1L2m3N4o5P6q7R8"
    write(proj, id="t_booth001", title="Booth password: hunter2blue", status="done", at=OLD_KEY)
    write(
        proj, id="t_booth002", title="Booth login", note="use quietmeadow77 there", status="done", at=OLD_KEY
    )
    write(proj, id="t_booth003", title="Booth pages", note="x" * 180 + " " + token, status="done", at=OLD_KEY)
    assert len(phone_find.search(proj, "booth")["hits"]) == 3
    for guess in ("hunter2", "booth hunter2blue", "quietmea", "booth quietmeadow77", "ghp_", "ghp_a1b2"):
        assert phone_find.matches(proj, guess), f"{guess}: the raw text does hold it"
        assert phone_find.search(proj, guess) == {"hits": []}, guess


@pytest.mark.parametrize("seen", ["quiet", "quiet ", "quiet mead", "quiet meadow ", "quiet meadow und"])
def test_a_saved_key_of_several_words_cut_by_the_index_is_never_confirmed(proj, monkeypatch, seen):
    """The index keeps 200 characters of the note; the key's first words may be the last of them."""
    monkeypatch.setattr(
        phone_results, "value_hider", lambda root: hider.Hider({"SHOP": "quiet meadow under snow"})
    )
    note = "x" * (199 - len(seen)) + " " + "quiet meadow under snow"
    assert note[:200].endswith(seen)
    write(proj, id="t_booth001", title="Booth pages", note=note, status="done", at=OLD_KEY)
    assert phone_find.search(proj, "booth")["hits"]
    assert phone_find.matches(proj, "booth quiet"), "the raw text does hold it"
    assert phone_find.search(proj, "booth quiet") == {"hits": []}


def test_a_title_that_cannot_be_shown_keeps_only_itself_off_the_list(proj, monkeypatch):
    from orch import relay

    write(proj, id="t_fairgood", title="Fair booth", status="done", at=OLD_KEY)
    write(proj, id="t_fairbad1", title="Fair secret", status="done", at=OLD_KEY)

    def scan(root, body, what):
        if "secret" in json.dumps(body):
            raise Refused("A key is in it.")

    monkeypatch.setattr(relay, "scan_outgoing", scan)
    assert [h["id"] for h in phone_find.search(proj, "fair")["hits"]] == ["t_fairgood"]


def test_without_the_hider_nothing_leaves(proj, served, monkeypatch):
    write(proj, id="t_fairgood", title="Fair booth", status="done", at=OLD_KEY)
    monkeypatch.setattr(phone_results, "value_hider", lambda root: None)
    phone_find.queue_find(proj, find_msg("fair")["body"], PHONE, "m_f1nd000000000001")
    assert phone_find.sync_finds(proj) == 0 and not answers(served)
    assert phone_view.load_state(proj)["finds"], "tried again next pull"


def test_only_the_newest_search_of_a_phone_and_never_an_old_one(proj, served):
    for n, w in enumerate(("fl", "flow", "flower")):
        phone_find.queue_find(proj, find_msg(w)["body"], PHONE, f"m_f1nd00000000000{n}")
    assert phone_find.sync_finds(proj) == 1
    assert answers(served)[-1]["reply_to"] == "m_f1nd000000000002"
    phone_find.queue_find(proj, find_msg("late")["body"], PHONE, "m_f1nd000000000009")
    assert phone_find.sync_finds(proj, now=time.time() + phone_find.FIND_AGE + 1) == 0
    assert "finds" not in phone_view.load_state(proj)


def test_a_phone_that_is_not_paired_gets_nothing(proj, served):
    phone_find.queue_find(proj, find_msg("fair")["body"], "ph_stranger01", "m_f1nd000000000001")
    assert phone_find.sync_finds(proj) == 0 and not answers(served)


@pytest.mark.parametrize("find", [None, "x", {}, {"words": " "}, {"words": 3}, {"words": "x" * 201}])
def test_a_broken_search_is_refused_and_never_a_chat_text(proj, find):
    body = {"client_id": CID, "general": True, "find": find}
    assert phone_find.queue_find(proj, body, PHONE, "m_f1nd000000000001").startswith("refused")
    assert "finds" not in phone_view.load_state(proj)


def test_a_relay_that_is_away_is_tried_again(proj, served, monkeypatch):
    from orch import onesend, relay

    def away(root, m):
        raise Refused("no answer")

    monkeypatch.setattr(onesend, "send", away)
    monkeypatch.setattr(relay, "_unreachable", lambda e: True)
    phone_find.queue_find(proj, find_msg("fair")["body"], PHONE, "m_f1nd000000000001")
    assert phone_find.sync_finds(proj) == 0
    assert phone_view.load_state(proj)["finds"]


def test_the_relay_is_told_once_and_an_older_relay_never(proj, served, monkeypatch):
    from orch import relay

    told, who = [], {"msg": chatstate.READS}
    monkeypatch.setattr(relay, "whoami", lambda root: who)
    monkeypatch.setattr(relay, "_api", lambda root, method, path, body=None, **k: told.append(body))
    st: dict = {}
    chatstate._declare(proj, st, 1000.0)
    assert told == [], "an older relay: nothing it would take for a profile edit"
    who["phone_asks"] = []  # the relay was updated
    chatstate._declare(proj, st, 1000.0 + chatstate.ASKS_EVERY - 1)
    assert told == []
    chatstate._declare(proj, st, 1000.0 + chatstate.ASKS_EVERY + 1)
    assert told == [{"phone_asks": ["find"]}], "minutes later, not after CAPS_EVERY"
    chatstate._declare(proj, st, 1000.0 + 3 * chatstate.ASKS_EVERY)
    assert len(told) == 1


def test_a_failed_word_about_searches_keeps_the_msg_declaration(proj, served, monkeypatch):
    from orch import relay

    told, who = [], {"msg": {"versions": []}, "phone_asks": []}

    def api(root, method, path, body=None, **k):
        if "phone_asks" in body:
            raise Refused("no answer")
        told.append(body)

    monkeypatch.setattr(relay, "whoami", lambda root: who)
    monkeypatch.setattr(relay, "_api", api)
    st: dict = {}
    chatstate._declare(proj, st, 1000.0)
    assert told == [{"msg": chatstate.READS}]
    assert "asks_said" not in st, "tried again later"


def test_the_words_are_the_contract(proj):
    schema = json.loads(
        (Path(__file__).parents[2] / "contracts" / "message-v2.schema.json").read_text(encoding="utf-8")
    )
    found = schema["$defs"]["found"]["properties"]["hits"]
    assert found["maxItems"] == phone_find.HITS_MAX
    assert found["items"]["properties"]["key"]["pattern"] == f"^{phone_find._KEY.pattern}$"
