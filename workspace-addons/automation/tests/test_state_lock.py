"""state.json is written by the loop, `script run` and the dashboard at once: no change is lost (ORCH-3789)."""

import json
import threading

from orch_automation.runner import load_state, update_state


def test_writers_in_parallel_lose_no_key(ws):
    def writer(n):
        for i in range(100):
            update_state(ws, f"t_par{n:05d}", count=i + 1)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    st = load_state(ws)
    assert {k: v["count"] for k, v in st.items()} == {f"t_par{n:05d}": 100 for n in range(4)}


def test_an_unreadable_state_file_is_kept_never_overwritten_with_one_ticket(ws, capsys):
    update_state(ws, "t_keep0001", last_run="x")
    d = ws / ".orch" / "addons" / "automation"
    (d / "state.json").write_text('{"t_keep0001": {"last_run": "x"}, "t_keep0002": ')  # cut short
    update_state(ws, "t_new00001", last_run="y")
    assert json.loads((d / "state.json").read_text()) == {"t_new00001": {"last_run": "y"}}
    assert "t_keep0002" in (d / "state.json.broken").read_text()  # the old file is there to fix by hand
    said = capsys.readouterr().err  # never moved away without a word (ORCH-5111)
    assert "state.json.broken" in said and len(said.strip().splitlines()) == 1


def test_the_lock_works_without_the_core_installed(ws, monkeypatch):
    """The add-on also runs on its own (`uv run --project automation`), where `orch` is not importable."""
    import sys

    monkeypatch.setitem(sys.modules, "orch.procs", None)  # import orch.procs -> ImportError
    update_state(ws, "t_alone001", last_run="x")
    assert load_state(ws)["t_alone001"] == {"last_run": "x"}
