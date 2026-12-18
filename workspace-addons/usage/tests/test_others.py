"""ORCH-4398: Codex (ChatGPT plan) and GitHub Copilot, shown only with their use. Recorded samples (tests/samples):
Codex is off and Copilot is never used in the orch dev workspace, so nothing here reads a real account."""

import json
import shutil
import sys
import textwrap
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import jrun

from orch_usage import acts, others, page, sources, store
from orch_usage import cli as usage_cli
from orch_usage.readers import chatgpt as codex
from orch_usage.readers import copilot

SAMPLES = Path(__file__).parent / "samples"


@pytest.fixture(autouse=True)
def december(monkeypatch):
    """The recorded Codex sample was read on 7 Dec 2026, before its week started again (10 Dec)."""
    monkeypatch.setattr(codex, "_clock", lambda: datetime(2026, 12, 7, 12, 0, tzinfo=UTC))


# ---------------------------------------------------------------- Codex


def _codex_home(tmp_path, *files) -> Path:
    home = tmp_path / "codex-home"
    for day, name in files:
        d = home / "sessions" / day
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy(SAMPLES / name, d / f"rollout-{day.replace('/', '-')}T10-00-00-sample.jsonl")
    return home


def test_codex_reads_the_newest_plan_window_from_its_session_logs(tmp_path):
    home = _codex_home(
        tmp_path,
        ("2025/09/20", "codex-rollout-2025-older.jsonl"),
        ("2026/12/06", "codex-rollout-2026-12.jsonl"),
    )
    use = codex.read(home)
    assert use.status == "ok" and use.label == "Codex (ChatGPT Pro Lite)"
    assert set(use.windows) == {
        "week"
    }  # the newest event: only the week window, the "premium" line is skipped
    assert use.windows["week"].pct == 98.0
    assert use.windows["week"].resets_at == "2026-12-10T16:43:50Z"  # epoch seconds as UTC
    assert use.fetched_at == "2026-12-06T19:10:32Z"
    assert use.key.startswith("x_") and use.key == codex.read(home).key  # stable


def test_codex_older_form_has_both_windows_with_resets_from_the_event_time(tmp_path):
    home = _codex_home(tmp_path, ("2025/09/20", "codex-rollout-2025-older.jsonl"))
    use = codex.read(home, now=datetime(2025, 9, 20, 8, 30, tzinfo=UTC))
    assert use.label == "Codex (ChatGPT plan)"  # no plan in the older form
    assert use.windows["5h"].pct == 41.5 and use.windows["5h"].resets_at == "2025-09-20T09:00:00Z"
    assert use.windows["week"].pct == 12.0 and use.windows["week"].resets_at == "2025-09-21T08:00:00Z"


def test_codex_not_set_up_is_none_and_no_limits_yet_is_not_readable(tmp_path):
    assert codex.read(tmp_path / "nothing") is None
    home = tmp_path / "codex-home"
    (home / "sessions" / "2026" / "12" / "01").mkdir(parents=True)
    (home / "sessions" / "2026" / "12" / "01" / "rollout-x.jsonl").write_text(
        "not json\n{}\n", encoding="utf-8"
    )
    use = codex.read(home)
    assert use.status == "not-readable" and "Start Codex once" in use.note and use.windows == {}


def test_codex_never_opens_its_sign_in_file(tmp_path, monkeypatch):
    home = _codex_home(tmp_path, ("2026/12/06", "codex-rollout-2026-12.jsonl"))
    (home / "auth.json").write_text('{"tokens": {"access_token": "secret-sample"}}', encoding="utf-8")
    opened = []
    real = Path.open

    def spy(self, *a, **k):
        opened.append(self.name)
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "open", spy)
    codex.read(home)
    assert "auth.json" not in opened


# ---------------------------------------------------------------- Copilot


def _gh(tmp_path, monkeypatch, *, out="", err="", code=0):
    """A fake GitHub command line tool: answers `api /copilot_internal/user` and logs every call."""
    d = tmp_path / "ghbin"
    d.mkdir(exist_ok=True)
    (d / "out.txt").write_text(out, encoding="utf-8")
    (d / "err.txt").write_text(err, encoding="utf-8")
    calls = d / "calls.txt"
    exe = d / "gh"
    exe.write_text(
        textwrap.dedent(f"""\
            #!{sys.executable}
            import sys
            open({str(calls)!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
            sys.stdout.write(open({str(d / "out.txt")!r}).read())
            sys.stderr.write(open({str(d / "err.txt")!r}).read())
            sys.exit({code})
            """),
        encoding="utf-8",
    )
    exe.chmod(0o755)
    monkeypatch.setenv(copilot.ENV, str(exe))
    return calls


@pytest.mark.skipif(sys.platform == "win32", reason="shell script stub")
def test_copilot_pro_plan_shows_premium_requests_used_this_month(tmp_path, monkeypatch):
    calls = _gh(tmp_path, monkeypatch, out=(SAMPLES / "copilot-user-pro.json").read_text(encoding="utf-8"))
    use = copilot.read()
    assert use.status == "ok" and use.label == "GitHub Copilot Pro"
    assert use.windows["month"].pct == 73.3 and use.windows["month"].resets_at == "2027-01-01T00:00:00Z"
    assert "sample-user" not in json.dumps(use.__dict__, default=lambda o: o.__dict__)  # the login is dropped
    assert calls.read_text(encoding="utf-8").split() == [
        "api",
        "/copilot_internal/user",
    ]  # one read, nothing else


def test_copilot_free_plan_counts_the_fuller_of_chat_and_completions():
    use = copilot.parse(json.loads((SAMPLES / "copilot-user-free.json").read_text(encoding="utf-8")))
    assert use.label == "GitHub Copilot Free"
    assert use.windows["month"].pct == 25.0  # completions 500 of 2000; chat 10 of 50 is 20%
    assert use.windows["month"].resets_at == "2027-01-05T00:00:00Z"


@pytest.mark.parametrize(
    "answer", [[1, 2], {"login": "x"}, {"quota_snapshots": {"chat": {"unlimited": False}}}]
)
def test_copilot_unknown_answer_is_not_readable_not_a_guess(answer):
    use = copilot.parse(answer)
    assert use.status == "not-readable" and use.windows == {} and "not readable" in use.note


@pytest.mark.skipif(sys.platform == "win32", reason="shell script stub")
@pytest.mark.parametrize(
    "err,words",
    [
        ("To get started with GitHub CLI, please run:  gh auth login", "not signed in"),
        ("gh: Not Found (HTTP 404)", "no Copilot plan"),
        ("gh: Server Error (HTTP 502)", "did not answer"),
    ],
)
def test_copilot_errors_are_plain_words_never_an_exception(tmp_path, monkeypatch, err, words):
    _gh(tmp_path, monkeypatch, err=err, code=1)
    use = copilot.read()
    assert use.status == "not-readable" and words in use.note


def test_copilot_without_the_tool_is_none(tmp_path, monkeypatch):
    monkeypatch.setenv(copilot.ENV, str(tmp_path / "no-gh"))
    assert copilot.read() is None


# ---------------------------------------------------------------- shown only: CLI, page, never a start


@pytest.fixture
def readers(tmp_path, monkeypatch):
    monkeypatch.setenv(codex.ENV, str(_codex_home(tmp_path, ("2026/12/06", "codex-rollout-2026-12.jsonl"))))
    if sys.platform == "win32":
        pytest.skip("shell script stub")
    return _gh(tmp_path, monkeypatch, out=(SAMPLES / "copilot-user-pro.json").read_text(encoding="utf-8"))


def test_off_until_turned_on_then_listed_with_their_use(ws, cli, no_switcher, readers):
    code, data = jrun(cli, "list")
    assert code == 0 and data["others"] == []
    assert not readers.exists()  # off: GitHub is never asked
    code, out, _ = cli("show", "codex", "on")
    assert code == 0 and "shown on the Usage page" in out
    assert "week 98% used" in out
    cli("show", "copilot", "on")
    code, data = jrun(cli, "list")
    rows = {o["id"]: o for o in data["others"]}
    assert (
        rows["codex"]["use"]["week"]["pct"] == 98.0 and rows["codex"]["label"] == "Codex (ChatGPT Pro Lite)"
    )
    assert rows["copilot"]["use"]["month"]["pct"] == 73.3 and rows["copilot"]["status"] == "ok"
    assert data["accounts"] == []  # never a Usage account
    code, out, _ = cli("list")
    assert "Codex (ChatGPT Pro Lite) (shown only, not used for helper starts): week 98% used" in out
    assert "GitHub Copilot Pro (shown only, not used for helper starts): month 73.3% used" in out
    code, hist = jrun(cli, "history")
    assert [r["what"] for r in hist["history"]][:2] == ["shown on the Usage page", "shown on the Usage page"]
    code, data = jrun(cli, "show", "copilot", "off")
    assert data == {"name": "copilot", "shown": False, "changed": True, "row": None}


def test_copilot_answer_is_kept_a_few_minutes(ws, cli, no_switcher, readers):
    cli("show", "copilot", "on")
    n = len(readers.read_text(encoding="utf-8").splitlines())
    jrun(cli, "list")
    jrun(cli, "list")
    assert (
        len(readers.read_text(encoding="utf-8").splitlines()) == n + 1
    )  # the second list used the kept answer


def test_a_reader_that_breaks_is_a_not_readable_row(ws, cli, no_switcher, readers, monkeypatch):
    cli("show", "codex", "on")

    def boom(*a, **k):
        raise RuntimeError("broken")

    monkeypatch.setattr(codex, "read", boom)
    row = others.read_one("codex")
    assert row["status"] == "not-readable" and row["note"] == others.FAILED


def test_starts_never_read_or_route_to_them(ws, cli, no_switcher, readers, monkeypatch):
    cli("show", "codex", "on")
    cli("show", "copilot", "on")

    def never(*a, **k):
        raise AssertionError("a start read Codex or Copilot")

    monkeypatch.setattr(codex, "read", never)
    monkeypatch.setattr(copilot, "read", never)
    assert "others" not in usage_cli.gather(ws)  # every before-start answer builds on gather()
    assert store.load(ws)["accounts"] == []  # never written into accounts.json
    assert sources.from_rows(usage_cli.gather(ws)["accounts"]) == []


def test_page_shows_tiles_and_the_ones_that_can_be_turned_on(ws, cli, no_switcher, readers):
    cli("show", "codex", "on")
    data = usage_cli.gather(ws)
    data["others"] = others.read_all(ws)
    view = page.build(data, ws)["others"]
    assert [t["id"] for t in view["tiles"]] == ["codex"]
    bar = view["tiles"][0]["bars"][0]
    assert bar == {
        "period": "week",
        "label": "This week",
        "unit": "%",
        "used": 98.0,
        "resets_at": "2026-12-10T16:43:50Z",
    }
    assert view["can_show"] == [{"id": "copilot", "label": "GitHub Copilot"}]


def test_page_click_becomes_the_show_command(ws):
    assert acts.argv_for(ws, "show", "copilot:on", "human:o") == ["show", "copilot", "on", "--by", "human:o"]
    with pytest.raises(Exception, match="not something Usage can change"):
        acts.argv_for(ws, "show", "claude:on", None)


def test_unknown_name_is_refused(ws, cli):
    code, out, err = cli("show", "gemini", "on")
    assert code != 0 and "not a subscription Usage can show" in out + err
    with pytest.raises(Exception, match="not a subscription Usage can show"):
        others.set_shown(ws, "gemini", True, "human:o")


def test_a_window_that_started_again_is_dropped_not_shown_as_current(tmp_path):
    home = _codex_home(tmp_path, ("2026/12/06", "codex-rollout-2026-12.jsonl"))
    use = codex.read(home, now=datetime(2026, 12, 18, tzinfo=UTC))
    assert use.status == "ok" and use.windows == {} and use.note == codex.STARTED_AGAIN


@pytest.mark.parametrize(
    "rl",
    [
        {"primary": {"used_percent": float("nan"), "window_minutes": 300}},
        {"primary": {"used_percent": 5, "window_minutes": float("inf")}},
        {"primary": {"used_percent": 5, "window_minutes": 300, "resets_at": 1e300}},
        {"primary": "odd"},
    ],
)
def test_an_odd_codex_line_is_skipped_and_the_older_one_used(tmp_path, rl):
    home = _codex_home(tmp_path, ("2026/12/06", "codex-rollout-2026-12.jsonl"))
    log = next((home / "sessions").rglob("*.jsonl"))
    odd = {
        "timestamp": "2026-12-06T20:00:00Z",
        "type": "event_msg",
        "payload": {"type": "token_count", "rate_limits": rl},
    }
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(odd) + "\n")
    use = codex.read(home)
    assert use.status == "ok" and use.windows["week"].pct == 98.0


def test_copilot_all_unlimited_shows_a_note_not_a_made_up_number():
    use = copilot.parse({"login": "x", "quota_snapshots": {"chat": {"unlimited": True}}})
    assert use.status == "ok" and use.windows == {} and use.note == "No monthly limit on this plan."


@pytest.mark.skipif(sys.platform == "win32", reason="shell script stub")
def test_copilot_403_is_not_called_no_plan(tmp_path, monkeypatch):
    _gh(tmp_path, monkeypatch, err="gh: Forbidden (HTTP 403)", code=1)
    assert copilot.read().note == copilot.NOT_READ


def test_broken_settings_or_cache_show_nothing_never_an_error(ws, cli, no_switcher, readers):
    cli("show", "codex", "on")
    others._cache(ws).write_text("{broken", encoding="utf-8")
    assert [o["id"] for o in others.read_all(ws)] == ["codex"]
    others._settings(ws).write_text('{"show": [1]}', encoding="utf-8")
    assert others.read_all(ws) == []


def test_the_chatgpt_plan_row_is_named_by_its_adapter():
    from orch import agentsdata

    name = codex.tool()["name"]
    assert agentsdata.load()["adapters"][name]["provider"] == "openai"
    assert others.names() == (name, "copilot")


def test_without_the_core_only_copilot_is_offered(monkeypatch):
    from orch import agentsdata

    def gone():
        raise ModuleNotFoundError("No module named 'orch'")  # as in a bare Usage process

    monkeypatch.setattr(agentsdata, "load", gone)
    codex.tool.cache_clear()
    others.readers.cache_clear()
    try:
        assert codex.tool() is None and others.names() == ("copilot",)
    finally:
        monkeypatch.undo()
        codex.tool.cache_clear()
        others.readers.cache_clear()
    assert len(others.names()) == 2
