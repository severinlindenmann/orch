"""R5.2 / R8.2 (#797): every door a secret could leave through, or be written down through, runs the one
scanner (secretscan). One planted token per kind the scanner knows (built at run time, so the repo holds no
token-shaped literal) plus a stored key value goes through each door. Each door must refuse, send / write /
upload nothing, name the kind, and never echo the value.

A door that does not scan today is an xfail(strict=True) with its issue, so the gap stays visible and the
test turns red the day it is fixed (then the marker is removed). A structural test lists the outbound helpers
and checks with the AST that each reaches the scanner, so a new door that skips it fails here."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from test_publish_client import connect as pub_connect
from test_publish_client import make_app
from test_relay_client import PEER
from test_relay_client import connect as rel_connect

from orch import keystore, secretscan
from orch.errors import Refused

# one runtime-built sample per kind; the stored key is added to the keystore by the `stored` fixture
SAMPLES = {
    "private-key": "-----BEGIN PRIVATE KEY-----\n"
    + "MIIBVgIBADANBgkqhkiG9w0B"
    + "\n-----END PRIVATE KEY-----",
    "orch-token": "orn_" + "A1b2C3d4" * 3,
    "api-key": "sk_live_" + "A1b2C3d4" * 3,
    "github-token": "ghp_" + "A1b2C3d4E5" * 3,
    "gitlab-or-slack-token": "glpat-" + "A1b2C3d4" * 3,
    "aws-key": "AKIA" + "ABCDEFGH12345678",
    "jwt": "eyJ" + "a1B2c3D4e5F6" + "." + "g7H8i9J0k1L2" + "." + "m3N4o5P6",
    "bearer-token": "Bearer " + "q1W2e3R4t5Y6u7I8",
    "api-token": "AIza" + "B1c2D3e4F5" * 3 + "G6h7I",
    "password-in-url": "https://bob:" + "pw" + "Zx81Qk@host.example/x",
    "webhook-token": "https://hooks.slack.com/services/T" + "0ABCDEF" + "/B0ABCDEF/" + "xK3" * 8,
    "secret-value": "password=" + "R3alSecretValue99",
}
STORED = "stored-" + "Zq7Lm2Xp9Wk4Vb8N"  # a value of the workspace's own keystore
KIND_IDS = [*SAMPLES, "stored-key"]
# how each kind reads in a refusal (secretscan.WORDS)
WORD = {**{k: secretscan.WORDS[k] for k in SAMPLES}, "stored-key": secretscan.WORDS["stored-key"]}


@pytest.fixture(params=KIND_IDS)
def planted(request, proj):
    """(kind, value that must never appear anywhere). A stored key gets its value into the keystore first."""
    kind = request.param
    if kind == "stored-key":
        keystore.add(proj, "planted-token", "token", STORED)
        return kind, STORED
    return kind, SAMPLES[kind]


def _secret_part(kind: str, value: str) -> str:
    """The part of a sample that must not be echoed: the whole value, or its body after the prefix."""
    return value.split("=", 1)[1] if kind == "secret-value" else value


def _clean(kind, value, *texts, named=True):
    """named=False: the text was re-encoded (UTF-16), the scanner reads it in several ways and may name
    another kind first; it is still refused and the value is still never echoed."""
    blob = "\n".join(str(t) for t in texts)
    assert not named or WORD[kind] in blob, f"the refusal names the kind ({WORD[kind]!r}): {blob!r}"
    body = _secret_part(kind, value)
    assert body not in blob and body[6:] not in blob, "the value is never echoed"


def test_the_samples_are_real_kinds_of_the_scanner(proj):
    """The planted samples cover every kind in secretscan.KINDS (new pattern => new sample here)."""
    assert set(SAMPLES) == set(secretscan.KINDS) | {"secret-value"}
    for kind, text in SAMPLES.items():
        assert any(f["kind"] == kind for f in secretscan.find(text)), kind
    keystore.add(proj, "planted-token", "token", STORED)
    assert [f["kind"] for f in secretscan.find(f"x {STORED}", proj)] == ["stored-key"]


# ---- relay doors -----------------------------------------------------------------------------------------


@pytest.fixture
def on(proj, run, rel):
    rel_connect(run, rel)
    return rel


def _nothing_left(proj, rel):
    assert not rel.sent and not rel.blobs
    ob = proj / ".orch" / "outbox"
    assert not ob.exists() or not list(ob.iterdir())


def test_relay_cli_send_text(proj, run, on, planted):
    kind, value = planted
    code, out, err = run("relay", "send", PEER, f"deploy with {value} please")
    assert code != 0
    _clean(kind, value, out, err)
    _nothing_left(proj, on)


def test_relay_cli_send_file_text_and_binary(proj, run, on, planted):
    kind, value = planted
    (proj / "notes.txt").write_text(f"line one\nnote: {value}\n", encoding="utf-8")
    (proj / "x.bin").write_bytes(b"\x00\x01\x02" + value.encode() + b"\x00")
    for name in ("notes.txt", "x.bin"):
        code, out, err = run("relay", "send", PEER, "--file", name)
        assert code != 0, name
        _clean(kind, value, out, err)
    _nothing_left(proj, on)


def test_relay_cli_delegate_and_start(proj, run, on, planted):
    kind, value = planted
    for args in (
        ("delegate", PEER, f"use {value}", "--text", "x"),
        ("delegate", PEER, "T", "--text", f"use {value}"),
        ("delegate", PEER, "T", "--text", "x", "--check", f"item {value}"),
        ("start", PEER, "review", f"use {value}"),
    ):
        code, out, err = run("relay", *args)
        assert code != 0, args
        _clean(kind, value, out, err)
    _nothing_left(proj, on)


# every wire type that carries user text: text, question, answer, group message, file name, delegate and
# start summaries, the review card
WIRE_BODIES = {
    "text": lambda v: ("text", {"text": f"hello {v}"}),
    "question": lambda v: ("question", {"question_id": "q1", "text": f"which? {v}", "options": ["a"]}),
    "group-text": lambda v: (
        "text",
        {"text": "hi", "group": {"id": "g1"}, "by": "ws", "update": {"kind": v}},
    ),
    "file-name": lambda v: ("file", {"blob_id": "b_1", "name": f"{v}.txt", "size": 3, "sha256": "0" * 64}),
    "delegate-summary": lambda v: (
        "delegate",
        {"title": "T", "text": "x", "checklist": ["a"], "summary": f"done with {v}"},
    ),
    "start": lambda v: ("start", {"key": "review", "text": f"go {v}"}),
    "review-card": lambda v: (
        "question",
        {"question_id": "q2", "text": "ok?", "options": ["a"], "card": {"t": v}},
    ),
}


@pytest.mark.parametrize("door", WIRE_BODIES)
def test_relay_message_every_wire_type(proj, on, planted, door):
    from orch import relay

    kind, value = planted
    type_, body = WIRE_BODIES[door](value)
    with pytest.raises(Refused) as e:
        relay._message(proj, PEER, type_, body)
    _clean(kind, value, e.value)
    _nothing_left(proj, on)


def test_relay_send_functions(proj, on, planted):
    from orch import relay

    kind, value = planted
    (proj / "f.txt").write_text(f"a {value}\n", encoding="utf-8")
    calls = (
        lambda: relay.send_text(proj, PEER, f"hi {value}"),
        lambda: relay.send_file(proj, PEER, proj / "f.txt", None),
        lambda: relay.send_file(proj, PEER, proj / "f.txt", f"see {value}"),
        lambda: relay.send_start(proj, PEER, "review", f"go {value}", None),
        lambda: relay.send_delegate(proj, PEER, "T", f"use {value}", ["a"], None),
    )
    for call in calls:
        with pytest.raises(Refused) as e:
            call()
        _clean(kind, value, e.value)
    _nothing_left(proj, on)


def test_relay_api_is_the_choke_point_for_dicts_and_bytes(proj, on, planted):
    from orch import relay

    kind, value = planted
    for body in ({"text": value}, [{"a": value}], {value: "key"}, value.encode(), value.encode("utf-16")):
        with pytest.raises(Refused) as e:
            relay._api(proj, "POST", "/v1/anything", body)
        _clean(kind, value, e.value, named=not (isinstance(body, bytes) and body[:2] == b"\xff\xfe"))
    _nothing_left(proj, on)


def test_a_v2_message_to_the_phones_is_scanned_before_it_is_sealed(proj, on, planted):
    # ORCH-2743: a read mark or a command's state goes out through relay.post_v2, scanned as written
    from orch import relay

    kind, value = planted
    m = {"schema": "orch.msg/2", "id": "m_" + "a" * 16, "from": "ws_pilatus001", "to": "phones"}
    with pytest.raises(Refused) as e:
        relay.post_v2(proj, {**m, "kind": "state", "subtype": "item", "state": {"of": value}})
    _clean(kind, value, e.value)
    _nothing_left(proj, on)


def test_relay_profile_description_is_scanned(proj, run, on, planted):
    kind, value = planted
    n = len(on.calls)
    code, out, err = run("relay", "profile", "--description", f"we use {value}")
    assert code != 0
    _clean(kind, value, out, err)
    assert len(on.calls) == n


# ---- publish doors ---------------------------------------------------------------------------------------


def _publish_clean(pub, n, kind, value, code, out, err, named=True):
    assert code != 0
    _clean(kind, value, out, err, named=named)
    assert not pub.files and not pub.apps and len(pub.calls) == n


def test_publish_file_text_utf16_and_replace(proj, run, pub, planted):
    """ORCH-4021 (owner): what is inside a shared file is not scanned; the upload goes through."""
    kind, value = planted
    pub_connect(run, pub)
    (proj / "ok.txt").write_text("fine")
    res = json.loads(run("publish", "file", "ok.txt", "--json")[1])
    pub.files.clear()
    (proj / "s.env").write_text(f"A=1\n{value}\nB=2\n")

    def put(m, q, body):
        pub.files[m.group(1)] = body
        return 200, {"id": m.group(1), "url": f"{pub.url}/f/{m.group(1)}", "size": 1, "expires_at": None}

    pub.route("PUT", r"/v1/files/(f_[a-z0-9]+)", put)
    (proj / "u16.txt").write_bytes(b"\xff\xfe" + f"A=1\n{value}\nB=2\n".encode("utf-16-le"))
    for args in (
        ("file", "s.env"),
        ("file", "u16.txt"),
        ("file", "s.env", "--replace", res["id"]),
    ):
        code, out, err = run("publish", *args)
        assert code == 0, (args, out, err)


def test_publish_folder_bundle(proj, run, pub, planted):
    """ORCH-4021: a folder's file contents are not scanned; its secret-looking files are still left out."""
    kind, value = planted
    pub_connect(run, pub)
    site = proj / "site"
    (site / "js").mkdir(parents=True)
    (site / "index.html").write_text("<h1>hi</h1>")
    (site / "js" / "app.js").write_text(f"x = 1;\n{value}\n")
    (site / ".env").write_text(f"A=1\n{value}\n")
    code, out, err = run("publish", "file", "site")
    assert code == 0, (out, err)
    assert pub.files


def test_publish_app_bundle(proj, run, pub, planted):
    """ORCH-4021: an app's file contents are not scanned; the app goes up."""
    kind, value = planted
    pub_connect(run, pub)
    app = make_app(proj)
    (app / "config.py").write_text(f"X = 1\n{value}\n")
    code, out, err = run("publish", "app", str(app))
    assert code == 0, (out, err)
    assert pub.apps


def test_publish_names_are_scanned(proj, planted):
    """The names a recipient sees (file, folder, app, every path inside) still go through the scanner."""
    from orch import publish

    kind, value = planted
    with pytest.raises(Refused) as e:
        publish.scan_names(proj, [f"docs/{value}.txt"])
    _clean(kind, value, e.value, named=False)


@pytest.mark.parametrize("mode", ["file", "folder", "app"])
def test_publish_check_passes_contents_offline(proj, planted, monkeypatch, mode):
    """ORCH-4021: the local check no longer reads contents (and still never contacts publish)."""
    from orch import publish

    def no_network(*args, **kwargs):
        pytest.fail("A local check must not contact publish")

    monkeypatch.setattr(publish, "_api", no_network)
    kind, value = planted
    path = proj / "report.txt"
    if mode == "app":
        path = make_app(proj)
        target = path / "report.txt"
    elif mode == "folder":
        path = proj / "site"
        path.mkdir()
        (path / "index.html").write_text("<p>Hello</p>")
        target = path / "report.txt"
    else:
        target = path
    target.write_text(f"one line\n{value}\n", encoding="utf-8")
    publish.check(proj, path)  # no Refused


def test_publish_note_is_scanned(proj, run, pub, planted):
    """The note travels inside the encrypted file header, but it is still text the person did not review."""
    kind, value = planted
    pub_connect(run, pub)
    (proj / "ok.txt").write_text("fine")
    n = len(pub.calls)
    code, out, err = run("publish", "file", "ok.txt", "--note", f"the key is {value}"[:270])
    _publish_clean(pub, n, kind, value, code, out, err)


def test_publish_profile_description_is_scanned(proj, run, pub, planted):
    kind, value = planted
    pub_connect(run, pub)
    n = len(pub.calls)
    code, out, err = run("publish", "profile", "--description", f"we use {value}"[:270])
    _publish_clean(pub, n, kind, value, code, out, err)


# ---- evidence doors (what a ticket keeps and what a phone or the relay may later show) --------------------


@pytest.fixture
def step(proj, run, new_ticket):
    tid = new_ticket("Q3 invoice export")
    run("check", "add", tid, "Export CSV")
    return tid


def _ticket_bytes(proj, tid):
    base = proj / ".orch" / "tickets"
    return {str(p.relative_to(base)): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


def _evidence_refused(proj, run, tid, planted, args):
    kind, value = planted
    before = _ticket_bytes(proj, tid)
    code, out, err = run(*args)
    assert code != 0, "the evidence write must be refused"
    _clean(kind, value, out, err)
    assert _ticket_bytes(proj, tid) == before, "nothing is written"


EVIDENCE_DOORS = {
    "note": lambda v, f: ("--note", f"saw {v} in the log"),
    "command": lambda v, f: ("--command", f"curl -H 'X: {v}' https://x.test"),
    "url": lambda v, f: ("--url", f"https://x.test/?a={v}"),
    "pr": lambda v, f: ("--pr", f"PR {v}"),
    "commit": lambda v, f: ("--commit", f"fix {v}"),
    "file": lambda v, f: ("--file", f),
    "summary": lambda v, f: ("--note", "ok", "--summary", f"it was {v}"),
}


@pytest.mark.parametrize("door", EVIDENCE_DOORS)
def test_evidence_check_done(proj, run, step, planted, door):
    kind, value = planted
    (proj / "out.txt").write_text(f"result\napi={value}\n", encoding="utf-8")
    extra = EVIDENCE_DOORS[door](value, "out.txt")
    _evidence_refused(proj, run, step, planted, ("check", "done", step, "c1", *extra))


def test_evidence_check_record_command_and_output(proj, run, step, planted):
    kind, value = planted
    (proj / "out.txt").write_text(f"ran\n{value}\n", encoding="utf-8")
    _evidence_refused(
        proj, run, step, planted, ("check", "record", step, "c1", "--cmd", f"x {value}", "--exit", "0")
    )
    _evidence_refused(
        proj, run, step, planted, ("check", "record", step, "c1", "--cmd", "pytest", "--output", "out.txt")
    )


def test_evidence_clean_file_with_secret_note_copies_nothing(proj, run, step):
    """The evidence is scanned before a --file is copied: a secret in the note leaves no stray copy behind."""
    value = SAMPLES["github-token"]
    (proj / "clean.txt").write_text("all good\n", encoding="utf-8")
    _evidence_refused(
        proj,
        run,
        step,
        ("github-token", value),
        ("check", "done", step, "c1", "--file", "clean.txt", "--note", value),
    )
    code, out, err = run(
        "check", "done", step, "c1", "--file", "clean.txt", "--note", "ok", "--summary", "fine"
    )
    assert code == 0, err  # clean evidence still goes through


@pytest.mark.parametrize(
    "extra",
    [{"by": "{v}"}, {"at": "{v}"}, {"note ": "{v}", "note": "b"}, {"output": "{v}", "output_tail": "b"}],
)
def test_evidence_raw_json_fields_are_scanned(proj, run, step, extra):
    """Every free-text field of raw --evidence JSON is scanned, also `by`/`at` and fields whose plain name
    collides with another one (#942)."""
    value = SAMPLES["github-token"]
    ev = {"type": "note", "ref": "ok", **{k: v.replace("{v}", value) for k, v in extra.items()}}
    _evidence_refused(
        proj, run, step, ("github-token", value), ("check", "done", step, "c1", "--evidence", json.dumps(ev))
    )


# ---- ticket text doors: what a person or agent writes into a ticket (R5.2: secrets never go into tickets) --

TEXT_DOORS = {
    "edit-note": lambda t, v: ("ticket", "edit", t, "--note", f"saw {v}"),
    "edit-title": lambda t, v: ("ticket", "edit", t, "--title", f"x {v}"),
    "edit-done-when": lambda t, v: ("ticket", "edit", t, "--done-when", f"x {v}"),
    "new": lambda t, v: ("ticket", "new", f"x {v}"),
    "summary": lambda t, v: ("ticket", "summary", t, f"it was {v}"),
    "outcome": lambda t, v: ("ticket", "outcome", t, "--why", f"x {v}"),
    "tidy": lambda t, v: ("ticket", "tidy", t, "Clear title", "--description", f"x {v}"),
    "log": lambda t, v: ("log", t, f"x {v}"),
    "check-add": lambda t, v: ("check", "add", t, f"x {v}"),
    "ref-add-url": lambda t, v: ("ref", "add", t, f"https://x.test/?a={v}"),
    "ref-add-title": lambda t, v: ("ref", "add", t, "https://x.test/a", "--title", f"x {v}"),
    "report": lambda t, v: ("report", "problem", f"x {v}"),
    "report-more": lambda t, v: ("report", "problem", "bad", "--more", f"x {v}"),
    "report-expected": lambda t, v: ("report", "problem", "bad", "--expected", f"x {v}"),
}


@pytest.fixture(params=["github-token", "stored-key"])
def planted_two(request, proj):
    """The scanner's rules are tested per kind above; these doors only need a pattern and a stored key."""
    if request.param == "stored-key":
        keystore.add(proj, "planted-token", "token", STORED)
        return request.param, STORED
    return request.param, SAMPLES[request.param]


@pytest.mark.parametrize("door", TEXT_DOORS)
def test_ticket_text_is_scanned(proj, run, new_ticket, planted_two, door):
    kind, value = planted_two
    tid = new_ticket("Q3 invoice export")
    assert run("ask", tid, "first?", "--option", "a", "--by", "human:tester")[0] == 0
    before = _ticket_bytes(proj, tid)
    reports = proj / ".orch" / "diag" / "reports"
    code, out, err = run(*TEXT_DOORS[door](tid, value), "--by", "human:tester")
    assert code != 0, "the write must be refused"
    _clean(kind, value, out, err)
    assert _ticket_bytes(proj, tid) == before, "nothing is written"
    assert not reports.exists() or not any(p.is_file() for p in reports.rglob("*")), "no report is kept"


def test_ticket_text_clean_still_goes_through(proj, run, new_ticket):
    tid = new_ticket("Q3 invoice export")
    assert run("ticket", "summary", tid, "Exported the CSV.", "--by", "human:tester")[0] == 0
    assert run("log", tid, "all good", "--by", "human:tester")[0] == 0


# ---- structural guard: a new door that skips the scanner fails here --------------------------------------

SRC = Path(__file__).resolve().parents[1] / "src" / "orch"
SCANS = {"find", "refuse_if_secret", "refuse_if_secret_in", "scan_outgoing", "scan_blob", "scan_names"}
# helper -> the scanner call it must make (directly)
OUTBOUND = {
    ("relay.py", "_api"): {"scan_blob", "scan_outgoing"},  # every relay HTTP body, bytes and JSON
    ("relay.py", "scan_blob"): {"refuse_if_secret"},
    # an old outbox entry is scanned again before it posts
    ("relay_send.py", "_flush_outbox"): {"scan_outgoing"},
    ("relay.py", "post_v2"): {"scan_outgoing"},  # a v2 read mark or command state, before it is sealed
    ("relay_files.py", "transcribe"): {"scan_blob"},  # the recording is scanned before it goes to the relay
    # ORCH-4021 (owner): publish scans the NAMES only (file, folder, app, every path inside), never contents
    ("publish.py", "scan_names"): {"find"},  # the shared name and every path inside (ORCH-2076)
    ("publish.py", "bundle"): {"scan_names"},
    ("publish.py", "pack"): {"scan_names"},
    ("publish.py", "share_file"): {"_file_content"},
    ("publish.py", "_file_content"): {"scan_names"},
    ("publish.py", "check"): {"_file_content"},
    ("net.py", "profile"): {"refuse_if_secret_in"},  # relay and publish profile description and tags
    # refuse_if_secret runs it on the file and every unpacked member
    ("secretscan.py", "_scan_bytes"): {"find"},
    ("secretscan.py", "refuse_if_secret"): {"scan_file"},
    ("secretscan.py", "scan_file"): {"_scan_bytes", "_unpacked"},  # one scan of file bytes (ORCH-3718)
    ("secretscan.py", "refuse_if_secret_in"): {"find"},
}
# functions that put bytes on the wire without scanning themselves, because their caller did (the scanned
# bytes are what they send). A new HTTP call site must be added here on purpose, with its scanner named.
WIRE_CALLERS = {
    ("relay.py", "_api"): "scans itself",
    ("relay.py", "_call"): "sends what _api (scan_blob, scan_outgoing) or post_v2 (scan_outgoing) scanned",
    (
        "publish.py",
        "_api",
    ): "share_file scans names via _file_content / scan_names; deploy scans names via pack",
    ("publish.py", "profile"): "net.profile scans the body (refuse_if_secret_in) before the PATCH",
    ("relay_send.py", "_post_message"): "posts the outbox bytes after _message / _flush_outbox scanned them",
    ("relay_files.py", "transcribe"): "scans the recording itself (scan_blob) before the POST",
    ("relay_pairing.py", "connect_code"): "sends the one-time code and the access key orch just made, "
    "over https, never after a redirect; no text or file of the person",
}


def _funcs(path: str) -> dict[str, ast.AST]:
    tree = ast.parse((SRC / path).read_text(encoding="utf-8"))
    return {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _called(fn: ast.AST) -> set[str]:
    names = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Call):
            f = n.func
            names.add(f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", ""))
    return names


@pytest.mark.parametrize(("module", "name"), OUTBOUND)
def test_every_outbound_helper_reaches_the_scanner(module, name):
    fns = _funcs(module)
    assert name in fns, f"{module}:{name} was renamed or removed: update OUTBOUND"
    calls = _called(fns[name])
    assert calls & OUTBOUND[(module, name)], (
        f"{module}:{name} no longer calls {sorted(OUTBOUND[(module, name)])}: "
        "an outbound path must run secretscan (R5.2)"
    )


def test_publish_upload_callers_scan_before_sending():
    """deploy sends pack(...) and share_file sends the bundle/bytes it scanned: both call a scanning helper
    before _api, and every other _api call in publish.py carries no user content."""
    fns = _funcs("publish.py")
    assert _called(fns["deploy"]) & {"pack"}
    assert "_file_content" in _called(fns["share_file"])
    assert {"scan_names", "bundle"} <= _called(fns["_file_content"])
    assert {"_file_content", "pack"} <= _called(fns["check"])
    assert _called(fns["share_file"]) & {"refuse_if_secret_in"}  # the note in the file header


def test_no_new_http_door_in_relay_or_publish():
    """Every function in relay.py, the files its topics moved to (ORCH-4927) and publish.py that calls
    net.call_json (or urlopen) directly is on the list above. A new one fails here until someone decides how
    it scans."""
    topics = [
        p.name
        for p in SRC.glob("relay_*.py")
        if "\nfrom orch import relay  # noqa: E402" in p.read_text("utf-8")
    ]
    assert len(topics) == 7  # the search works
    for module in ("relay.py", *topics, "publish.py"):
        for name, fn in _funcs(module).items():
            if _called(fn) & {"call_json", "urlopen"} and (module, name) not in WIRE_CALLERS:
                pytest.fail(f"{module}:{name} sends over the network: scan it with secretscan and list it")


def test_ticket_fixture_test_is_collected():
    """#834: the old-ticket fixture test lives where CI's workspace job collects it."""
    p = Path(__file__).with_name("test_ticket_fixtures.py")
    assert p.is_file()
    assert "def test_" in p.read_text(encoding="utf-8")


# ---- #915: envelope fields and containers ----------------------------------------------------------------


def test_relay_message_envelope_fields_are_scanned(proj, on, planted):
    from orch import relay

    kind, value = planted
    for kw in ({"ticket": value}, {"reply_to": value}):
        with pytest.raises(Refused) as e:
            relay._message(proj, PEER, "text", {"text": "hi"}, **kw)
        _clean(kind, value, e.value)
    _nothing_left(proj, on)


def _containers(value: str) -> dict[str, bytes]:
    import gzip
    import io
    import tarfile
    import zipfile

    raw = f"config\n{value}\n".encode()
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", raw)
    inner = zbuf.getvalue()
    tbuf = io.BytesIO()
    with tarfile.open(fileobj=tbuf, mode="w") as t:
        info = tarfile.TarInfo("a.txt")
        info.size = len(raw)
        t.addfile(info, io.BytesIO(raw))
    return {
        "zip": inner,
        "gzip": gzip.compress(raw),
        "tar": tbuf.getvalue(),
        "gzip-of-zip": gzip.compress(inner),
    }


@pytest.mark.parametrize("fmt", ["zip", "gzip", "tar", "gzip-of-zip"])
def test_containers_are_scanned_inside(proj, planted, fmt):
    kind, value = planted
    with pytest.raises(Refused) as e:
        secretscan.refuse_if_secret(_containers(value)[fmt], "file", proj)
    _clean(kind, value, e.value)


def test_a_clean_container_and_a_broken_one_pass(proj):
    for blob in _containers("nothing here").values():
        secretscan.refuse_if_secret(blob, "file", proj)
    secretscan.refuse_if_secret(b"PK\x03\x04 not really a zip", "file", proj)


def test_names_with_a_trailing_newline_are_refused():
    """ORCH-3724: `$` with .match lets 'abc\\n' through (orch secret add $'foo\\n' stored a name with a
    newline); the name patterns end with \\Z now."""
    from orch import addons, config

    for rx in (keystore.NAME_RE, keystore.PROFILE_RE, keystore.SKILL_RE, keystore.ENV_RE, config.NAME_RE):
        assert rx.match("abc") and not rx.match("abc\n"), rx.pattern
    assert keystore.TICKET_RE.match("t_abcdef") and not keystore.TICKET_RE.match("t_abcdef\n")
    assert keystore.SET_NAME_RE.match("ABC") and not keystore.SET_NAME_RE.match("ABC\n")
    assert addons.NAME_RE.match("abc") and not addons.NAME_RE.match("abc\n")


@pytest.mark.parametrize(
    "text",
    [
        "xapp-1-A0123456789-" + "abcdef0123",  # Slack app-level token
        "xoxe.xoxp-1-" + "Mi0yLTEyMzQ1Njc4",  # Slack refresh token
        "xoxc-" + "1234567890-abcdefgh",  # Slack client token
        "whsec_" + "Ab3dEf6hIj9lMn2pQr5tUv8x",  # Stripe webhook secret
        "SK" + "0123456789abcdef" * 2,  # Twilio API key SID
        "MY_ghp_" + "A1b2C3d4" * 4,  # a prefix glued after `_`
        "export TOKEN_AKIA" + "ABCDEFGHIJKLMNOP",
    ],
)
def test_more_token_shapes_are_found(text):
    """ORCH-3724: bare values of these kinds leaked (R5.2)."""
    assert secretscan.find(text), text


@pytest.mark.parametrize("around", ["{}", "it said {} twice", "MY_{}", "https://api.github.com/x?t={}"])
def test_a_github_app_token_of_the_new_form_is_found(around):
    """GitHub's app tokens since 2 Oct 2026: ghs_, the app's number, then a JWT (about 520 characters)."""
    token = "ghs_" + "1234567_eyJhbGciOiJSUzI1NiJ9." + "eyJpc3MiOiJnaXRodWIifQ." + "Ab3-dE6_gH9jK2mN" * 20
    assert "github-token" in {h["kind"] for h in secretscan.find(around.format(token))}


def test_a_full_stop_after_an_app_token_is_not_part_of_it():
    token = "ghs_1234567_eyJhbGciOiJSUzI1NiJ9.eyJpc3MiOiJnaXRodWIifQ." + "Ab3-dE6_gH9jK2mN" * 20
    pattern = next(p for kind, p in secretscan.PATTERNS if kind == "github-token")
    assert pattern.search(f"use {token}.").group(0) == token


def test_plain_words_next_to_the_new_shapes_stay_clean():
    words = ("task_test_field_name_value_here", "SKIP" + "0" * 32, "the xoxo-greeting", "whsec_short")
    for text in (*words, "ghs_APPID_JWT", "ghs_1234567_name_of_a_thing"):
        assert not secretscan.find(text), text


def test_many_hits_in_a_big_text_take_linear_time():
    """ORCH-3724: line_of counted newlines from the start for every match (945 KB took 7.6 s). Two sizes on
    the same machine, not seconds: a slow Windows runner needed 1.57 s where 1.5 s were allowed (queue group
    #6864)."""
    import time

    def best(lines):
        """The fastest of three looks: a pause of a busy machine makes one look slower, never faster."""
        text = ("token ghp_" + "A1b2C3d4" * 4 + "\n") * lines  # 20000 lines: ~ 900 KB, one hit per line
        took = []
        for _ in range(3):
            t0 = time.perf_counter()
            found = secretscan.find(text)
            took.append(time.perf_counter() - t0)
            assert found[-1]["line"] == lines
        return min(took)

    small, big = best(2500), best(20000)
    assert big < small * 20, (small, big)  # 8 times the text: about 8 times as long; the old count: over 40
