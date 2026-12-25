"""An add-on with `ticket_text = true` adds up to 1 KB to a run's start text (ORCH-4728)."""

import json

import pytest
from test_addons import install, make_addon, uv_calls  # noqa: F401  (fixture)

from orch import addons, runs, tickets, tickettext
from orch.errors import Refused

MAIN = """\
import json, os, sys, time
from pathlib import Path
root = Path(os.environ["ORCH_ROOT"])
if sys.argv[1:2] == ["ticket-text"]:
    (root / "asked.json").write_text(json.dumps(sys.argv[1:]))
    text = (root / "answer.txt").read_text(encoding="utf-8")
    if text == "crash":
        sys.exit(1)
    if text == "hang":
        time.sleep(60)
    sys.stdout.buffer.write(text.encode("utf-8"))
"""


@pytest.fixture
def teller(proj, run, tmp_path, monkeypatch, request):
    request.getfixturevalue("uv_calls")
    folder = make_addon(tmp_path / "b", extra="ticket_text = true")
    (folder / "src/orch_hello/__main__.py").write_text(MAIN, encoding="utf-8")
    monkeypatch.syspath_prepend(str(folder / "src"))
    monkeypatch.setenv("PYTHONPATH", str(folder / "src"))
    monkeypatch.setattr(addons, "_entry_points", lambda: {"hello": "orch_hello"})
    assert run("init")[0] == 0
    install(run, folder)

    def answer(obj):
        (proj / "answer.txt").write_text(obj if isinstance(obj, str) else json.dumps(obj), encoding="utf-8")

    return answer


def test_the_key_is_a_boolean(tmp_path):
    assert addons.folder_manifest(make_addon(tmp_path / "a"))["ticket_text"] is False
    with pytest.raises(Refused, match="ticket_text"):
        addons.folder_manifest(make_addon(tmp_path / "b", extra='ticket_text = "yes"'))


def test_start_and_continue_carry_the_text(proj, teller):
    t = tickets.create(proj, "Make the report", "human:t")
    teller({"text": "Known here:\n- use the <blue> form\x1b[2J ü"})
    said = "Known here:\n- use the <blue> form[2J ü"
    assert said in runs.fresh_prompt(t, [], proj)
    assert json.loads((proj / "asked.json").read_text()) == ["ticket-text", "--json", t["id"]]
    assert said in runs.resume_prompt(t, [], None, "claude", proj)
    assert json.loads((proj / "asked.json").read_text())[-1] == "--again"


def test_long_text_is_cut_at_a_whole_line(proj, teller):
    t = tickets.create(proj, "Make the report", "human:t")
    teller({"text": "\n".join(f"- line {i} " + "ü" * 40 for i in range(40))})
    (got,) = tickettext.lines(proj, t["id"])
    assert len(got.encode()) <= tickettext.CAP and got.endswith("ü" * 40)


@pytest.mark.parametrize("bad", ["crash", "hang", "no json", "[]", '{"text": 3}', '{"text": "  "}'])
def test_a_bad_answer_adds_nothing(proj, teller, monkeypatch, bad):
    monkeypatch.setattr(tickettext, "TIMEOUT", 1.0 if bad == "hang" else 10.0)
    t = tickets.create(proj, "Make the report", "human:t")
    teller(bad)
    assert tickettext.lines(proj, t["id"]) == []


def test_without_such_an_addon_nothing_runs(proj, monkeypatch):
    t = tickets.create(proj, "Make the report", "human:t")
    monkeypatch.setattr(tickettext.subprocess, "run", lambda *a, **k: pytest.fail("ran a program"))
    assert tickettext.lines(proj, t["id"]) == []


def test_a_long_input_never_cuts_the_text_off(proj, teller):
    t = tickets.create(proj, "Make the report", "human:t")
    teller({"text": "Write one lesson."})
    items = [{"text": f"{i} " + "x" * 3000, "by": "human:t", "at": "2026-12-24T00:00:00Z"} for i in range(9)]
    got = runs.resume_prompt(t, items, None, "claude", proj)
    assert got.endswith("\n\nWrite one lesson.") and len(got) == 12000


def test_an_addon_from_a_link_runs_with_its_own_python_and_a_clean_env(proj, monkeypatch):
    t = tickets.create(proj, "Make the report", "human:t")
    m = {"name": "far", "run": "orch_far", "ticket_text": True, "python": "/far/bin/python", "outside": True}
    monkeypatch.setattr(addons, "active_manifests", lambda root: {"far": m})
    monkeypatch.setenv("MY_API_KEY", "x")
    seen = {}

    def ran(argv, **k):
        seen.update(argv=argv, env=k["env"])
        return tickettext.subprocess.CompletedProcess(argv, 0, b'{"text": "hi"}', b"")

    monkeypatch.setattr(tickettext.subprocess, "run", ran)
    assert tickettext.lines(proj, t["id"]) == ["hi"]
    assert seen["argv"][:4] == ["/far/bin/python", "-P", "-m", "orch_far"]
    assert "MY_API_KEY" not in seen["env"] and seen["env"]["ORCH_ROOT"] == str(proj)
