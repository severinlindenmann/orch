"""Settings > Computers, "In a customer's network" (ORCH-5235): the reach.* ops run `orch network-reach` for the signed-in
person only, with their one-time grant, and the page's reads are the owner's."""

import base64
import json
import os
import subprocess
from pathlib import Path

import pytest

from orch_dashboard import actions, reachops

from .test_owner_only import _password
from .test_token_login import live, req  # noqa: F401  (live is a fixture)

OK = {
    "customer": "Muster AG", "from": "Petra Keller", "date": "2026-12-02", "until": "2027-12-01",
    "addresses": ["db.intern:5432", "wiki.intern:443"],
    "file": {"name": "../ok für: uns.pdf", "data": base64.b64encode(b"We agree.").decode()},
}  # fmt: skip


@pytest.fixture
def calls(monkeypatch):
    """What would run, and what the picked file held at that moment."""
    seen = []

    def fake(cmd, **kw):
        i = cmd.index("network-reach")
        ok = [c.removeprefix("--ok=") for c in cmd if c.startswith("--ok=")]
        assert cmd[i + 2 : i + 4] == [
            "--by",
            "human:Anna Muster",
        ]  # the add-on and the customer hear who it was
        seen.append(([cmd[i + 1], *cmd[i + 4 :]], Path(ok[0]).read_bytes() if ok else None, kw))
        return subprocess.CompletedProcess(cmd, *fake.answer)

    fake.answer = (0, '{"code": "rj_1", "relay": "https://r", "computer": "ph_1"}', "")
    fake.seen = seen
    monkeypatch.setattr(actions, "_run", fake)
    monkeypatch.setattr(actions, "_person_env", lambda *a, **k: ({}, ()))
    monkeypatch.setattr(actions, "actor", lambda root: "human:Anna Muster")
    return fake


def run(root, op, args, session=True):
    return actions.run_op(root, "/x/orch", op, args, session=session)


def test_a_new_customer_goes_to_the_add_on_with_the_file_and_the_file_is_gone_after(ws, calls):
    status, _, out = run(ws, "reach.add", OK)
    assert status == 200 and out["code"] == "rj_1"
    words, data, _kw = calls.seen[0]
    path = next(w for w in words if w.startswith("--ok=")).removeprefix("--ok=")
    assert data == b"We agree." and os.path.basename(path) == "ok für uns.pdf" and not os.path.exists(path)
    assert [w for w in words if not w.startswith("--ok=")] == [
        "add", "--json", "--from=Petra Keller", "--date=2026-12-02", "--until=2027-12-01",
        "--address=db.intern:5432", "--address=wiki.intern:443", "--", "Muster AG",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("op", "args", "words"),
    [
        ("reach.end", {"ticket": "t_abc123"}, ["end", "--json", "--", "t_abc123"]),
        ("reach.code", {"customer": "--json"}, ["code", "--json", "--", "--json"]),
        ("reach.check", {"code": "123 456"}, ["check", "--json", "--", "123 456"]),
        ("reach.remove", {"customer": "Muster AG"}, ["remove", "--json", "--", "Muster AG"]),
        (
            "reach.allow",
            {"ticket": "--days=9", "customer": "Muster AG"},
            ["allow", "--json", "--", "--days=9", "Muster AG"],
        ),
    ],
)
def test_every_value_is_one_word_and_never_an_option(ws, calls, op, args, words):
    assert run(ws, op, args)[0] == 200
    assert calls.seen[0][0] == words


@pytest.mark.parametrize(
    ("op", "args"),
    [
        ("reach.add", {**OK, "addresses": []}),
        ("reach.add", {**OK, "file": {"name": "a.pdf", "data": "%"}}),
        ("reach.add", {**OK, "file": {"name": "a.pdf", "data": ""}}),
        ("reach.add", {**OK, "more": 1}),
        ("reach.ok", {**OK, "from": "a\nb"}),
        ("reach.check", {}),
        ("reach.end", {"ticket": 5}),
        ("reach.allow", {"customer": "Muster AG"}),
        ("reach.allow", {"customer": "Muster AG", "ticket": "t_abc123", "days": 90}),
    ],
)
def test_a_wrong_shape_is_refused_before_a_grant_is_made(ws, calls, monkeypatch, op, args):
    monkeypatch.setattr(actions, "_person_env", lambda *a, **k: pytest.fail("a grant was made"))
    with pytest.raises(actions.BadRequest):
        run(ws, op, args)
    assert calls.seen == []


@pytest.mark.parametrize("op", sorted(reachops.OPS))
def test_a_watch_only_request_changes_nothing(ws, calls, op):
    with pytest.raises(actions.NeedsPerson):
        run(ws, op, OK, session=False)
    assert calls.seen == []


def test_what_sets_reach_up_needs_the_persons_grant():
    assert reachops.GRANT_OPS <= actions.PERSON_GRANT_OPS and "reach.end" not in actions.PERSON_GRANT_OPS


def test_the_add_ons_own_sentence_says_why_not(ws, calls):
    calls.answer = (2, "", 'warning\n{"error": "The code does not match."}\n')
    assert run(ws, "reach.check", {"code": "1"})[:2] == (422, "The code does not match.")
    calls.answer = (1, "", "Traceback: /secret/path")
    assert run(ws, "reach.check", {"code": "1"})[:2] == (422, "That did not work.")


@pytest.mark.parametrize("owner", [True, False])
def test_only_the_owner_reads_the_list_and_the_letter(live, monkeypatch, owner):  # noqa: F811
    root, start, _calls = live
    letter = root / ".orch" / "local" / "network-reach" / "ok" / "x.pdf"
    letter.parent.mkdir(parents=True)
    letter.write_bytes(b"We agree.")
    said = {"status": {"customers": []}, "ok-file": {"path": str(letter), "name": "ok.pdf"}}
    monkeypatch.setattr(reachops, "read", lambda _bin, _root, what, *_: said[what])
    port = start()
    cookie, page = _password(monkeypatch, owner=owner)
    st, _, body = req(port, "GET", "/api/reach", cookie=cookie, page=page)
    assert st == 200 and ("customers" in json.loads(body)) is owner
    st, _, body = req(port, "GET", "/api/reach/ok?customer=Muster%20AG", cookie=cookie, page=page)
    assert (b"We agree." in body) is owner
    if owner:  # a path outside the add-on's folder is never read, whatever the answer says
        said["ok-file"]["path"] = str(root / "secret.txt")
        (root / "secret.txt").write_text("x")
        assert req(port, "GET", "/api/reach/ok?customer=M", cookie=cookie, page=page)[0] == 404
        said["status"] = None  # not read: never "none yet"
        assert req(port, "GET", "/api/reach", cookie=cookie, page=page)[0] == 503
