"""ORCH-5832: before anything leaves, Backup asks the core's own check too: a password line, an address with a login
and a Bearer token pause it. Secret-looking values are built at run time."""

import json
from types import SimpleNamespace

import pytest
from test_hiding import everything
from test_step import ART, NOW, TICKET, configure, run, save, success, ticket, tracked
from test_two_machines import both, edit, machines  # noqa: F401 - a fixture

from orch_sync import needs, pause, repo, scan, step

VALUE = "Kx9" + "hunter2pq"
TEXTS = {
    "password line": f"DB_PASSWORD={VALUE}",
    "address login": f"postgres://app:{VALUE}@db.example/orders",
    "bearer": f"Authorization: Bearer {VALUE}aB3dE5",
}


@pytest.fixture(params=TEXTS)
def text(request):
    return TEXTS[request.param]


def test_a_ticket_with_one_of_the_three_pauses_and_does_not_leave(machines, text):  # noqa: F811
    a, _, bare = both(machines)
    edit(a, note=f"first line\n{text}")
    state = run(a)
    assert state["paused"]["files"] == [TICKET]
    assert state["last_error"] == f"Not synced: {TICKET}: secret"
    assert VALUE not in str(state) and VALUE.encode() not in everything(bare)
    row = next(r for r in needs.rows(a) if r["kind"] == "sync:secret")
    assert "may contain a password or access key" in row["text"]
    edit(a, note="first line")
    pause.ask_look_again(a)
    success(a)
    assert VALUE.encode() not in everything(bare)


def test_a_file_of_a_ticket_pauses_and_can_be_left_out(machines, text):  # noqa: F811
    a, _, bare = both(machines)
    save(a, ART, f"notes\n{text}\n".encode())
    assert run(a)["paused"]["files"] == [ART]
    pause.leave_out(a, ART, SimpleNamespace(by=None), now=NOW)
    success(a)
    assert ART not in tracked(a) and VALUE.encode() not in everything(bare)


def test_every_new_file_with_a_hit_is_named_at_once(machines):  # noqa: F811
    a, _, _ = both(machines)
    names = [f"{ART}.{n}.txt" for n in range(3)]
    for n in names:
        save(a, n, TEXTS["password line"].encode())
    assert sorted(run(a)["paused"]["files"]) == names


def test_the_first_send_to_an_address_checks_everything(machines):  # noqa: F811
    a, _, bare = machines
    save(a, value=dict(ticket(), note=TEXTS["password line"]))
    assert run(a)["paused"]["files"] == [TICKET]
    assert VALUE.encode() not in everything(bare)


def test_what_the_remote_has_already_pauses_nothing(machines, monkeypatch):  # noqa: F811
    """A workspace that synced before the update goes on, also when it changes something else in that ticket."""
    a, b, _ = machines
    with monkeypatch.context() as m:
        m.setattr(step, "check_unsent", lambda *k: None)  # an older orch
        save(a, value=dict(ticket(), note=TEXTS["password line"]))
        save(a, ART, TEXTS["password line"].encode() + b"\nold\n")
        success(a)
        success(b)
    success(a)
    edit(a, title="Another title")
    success(a)
    edit(b, done_when="It is done")
    success(b)
    edit(a, note=TEXTS["password line"] + "4")  # another text in the same field
    save(a, ART, TEXTS["password line"].encode() + b"\nnew\n")  # a changed file is read whole
    assert run(a)["paused"]["files"] == [TICKET, ART]


def test_a_changed_file_is_read_whole():
    """A new value under a label that was sent before: the check needs both."""
    assert scan.core_finds(ART, f"password:\n{VALUE}\nend\n".encode(), b"password:\nask Anna\nend\n")


def _with(*texts):
    return json.dumps(dict(ticket(), summary=list(texts))).encode()


@pytest.mark.parametrize(
    ("sent", "now", "found"),
    [
        (["password:", "ask Anna"], ["password:", VALUE], True),  # a new value under an old label
        ([VALUE, "password:"], ["password:", VALUE], True),  # both old, now next to each other
        (["password:", VALUE], ["password:", VALUE, "a new line"], False),  # it left before, side by side
        ([TEXTS["password line"]], ["new", TEXTS["password line"], "new too"], False),
        ([TEXTS["password line"]], [TEXTS["password line"] + "4"], True),
    ],
)
def test_a_ticket_is_asked_only_for_what_is_new(sent, now, found):
    assert scan.core_finds(TICKET, _with(*now), _with(*sent)) is found
    assert scan.core_finds(TICKET, _with(*now)) is True  # nothing left yet: all of it is read


def _ext(**names):
    return json.dumps(dict(ticket(), ext={"shop": {"login": names}})).encode()


@pytest.mark.parametrize("name", ["db_password", "apiToken", "client_secret", "api_key"])
def test_a_value_under_a_telling_name_of_an_add_on_pauses(name):
    """#6790: only the text was read, not the name it is stored under."""
    assert scan.core_finds(TICKET, _ext(**{name: VALUE}))
    assert scan.core_finds(TICKET, _ext(**{name: ["none", VALUE]}))
    assert not scan.core_finds(TICKET, _ext(**{name: VALUE}), _ext(**{name: VALUE})), "it left before"
    assert scan.core_finds(TICKET, _ext(**{name: VALUE + "4"}), _ext(**{name: VALUE}))
    assert scan.core_finds(TICKET, _ext(**{name: VALUE}), _ext(note=VALUE)), "an old text under a new name"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("key", "ORCH-12"),
        ("thread_key", "t_abc123"),
        ("session_id", "0b8f6c1e-5a9e-4f3a-9d55-1c2b7a9e4f10"),
        ("tokens", "12 k"),
        ("password", ""),
        ("api_token", "SHOP_API_TOKEN"),
        ("token", "<your-token>"),
    ],
)
def test_plain_facts_of_an_add_on_pause_nothing(name, value):
    assert not scan.core_finds(TICKET, _ext(**{name: value}))


def test_nothing_is_asked_while_nothing_leaves(tmp_path):
    root = tmp_path / "w"
    (root / ".orch").mkdir(parents=True)
    configure(root)
    save(root, value=dict(ticket(), note=TEXTS["password line"]))
    success(root)


def test_plain_files_pass(machines):  # noqa: F811
    a, _, _ = both(machines)
    save(a, ART, b"The password is asked at the door. See https://example.org/login?next=1\n")
    edit(a, note="Set DB_PASSWORD in your own settings.")
    success(a)
    assert repo.safe(a, ART).is_file() and ART in tracked(a)
