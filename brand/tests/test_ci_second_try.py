"""The local check runs the failed tests of a red step once more, one after the other (ORCH-6597): real pytest runs."""

from __future__ import annotations

import importlib.util
import json
import os
import shlex
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def light(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("ci_light_again", ROOT / "scripts" / "ci_light.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    return mod


FLAKY = """
import pathlib
def test_first_red_then_green():
    seen = pathlib.Path(__file__).with_name("seen")
    first = not seen.exists()
    seen.write_text("x")
    assert not first
"""


def _run(light, tmp_path, tests, background=False, conftest="", more=()):
    d = tmp_path / "pkg" / "tests"
    d.mkdir(parents=True)
    (d / "test_a.py").write_text(tests, encoding="utf-8")
    (d / "conftest.py").write_text(conftest, encoding="utf-8")
    py = f"{shlex.quote(sys.executable)} -m pytest -q -p no:cacheprovider"
    step = {"name": "suite", "cwd": "pkg", "cmd": f"{py} tests", "again": py, "background": background}
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "ORCH_"))}
    env |= {"ORCH_CHECK_AGAIN": str(tmp_path / "again.json"), "ORCH_CHECK_FAILED": str(tmp_path / "failed.txt")}
    lines: list[str] = []
    code = light.run_group([step, *more], env, out=lines.append)
    told = tmp_path / "again.json"
    return code, lines, json.loads(told.read_text(encoding="utf-8")) if told.exists() else None


NAME = "pkg/tests/test_a.py::test_first_red_then_green"


@pytest.mark.parametrize("background", [False, True])
def test_a_test_that_passes_the_second_time_lets_the_group_go_on_and_is_named(light, tmp_path, background):
    code, lines, told = _run(light, tmp_path, FLAKY + "def test_other():\n    pass\n", background)
    assert code == 0, lines
    assert told == {"green": [NAME], "red": []}
    assert lines[-1].startswith("local check: PASS (1 steps,")
    assert lines[-1].endswith(f"passed on the second try: {NAME}")
    assert any("1 test(s) failed, once more one after the other" in x for x in lines)


def test_next_to_the_others_it_waits_for_the_step_in_front(light, tmp_path):
    front = {"name": "front", "cwd": ".", "cmd": "sleep 4; touch front-done"}
    seen = FLAKY + '    assert pathlib.Path(__file__).parents[2].joinpath("front-done").exists()\n'
    code, lines, _ = _run(light, tmp_path, seen, True, more=[front])
    assert code == 0, lines


def test_red_twice_stays_red(light, tmp_path):
    code, lines, told = _run(light, tmp_path, "def test_bad():\n    assert 0\n")
    assert code == 1 and told == {"green": [], "red": ["pkg/tests/test_a.py::test_bad"]}
    assert lines[-1].startswith("local check: FAIL at suite")
    assert (tmp_path / "failed.txt").read_text(encoding="utf-8") == "suite\n"


def test_one_real_red_beside_a_flaky_one_stays_red(light, tmp_path):
    assert _run(light, tmp_path, FLAKY + "def test_bad():\n    assert 0\n")[0] == 1


def test_skipped_the_second_time_is_not_green(light, tmp_path):
    skips = FLAKY.replace("    assert not first", "    import pytest\n    assert not first, pytest.skip\n    pytest.skip()")
    code, _, told = _run(light, tmp_path, skips)
    assert code == 1 and told["red"] == [NAME]


@pytest.mark.parametrize(
    "conftest",
    [
        "def pytest_sessionfinish(session, exitstatus):\n    session.exitstatus = 1\n",  # a guard of the suite
        None,  # a test file that does not load
    ],
)
def test_a_run_red_for_more_than_a_failed_test_is_not_tried_again(light, tmp_path, conftest):
    if conftest is None:
        (tmp_path / "pkg" / "tests").mkdir(parents=True)
        (tmp_path / "pkg" / "tests" / "test_b.py").write_text("import nothing_like_this\n", encoding="utf-8")
        light_run = _run_in_place
    else:
        light_run = _run
    code, lines, told = light_run(light, tmp_path, FLAKY, conftest=conftest or "")
    assert code != 0 and told is None and not any("once more" in x for x in lines)


def _run_in_place(light, tmp_path, tests, conftest=""):
    keep = (tmp_path / "pkg" / "tests" / "test_b.py").read_text(encoding="utf-8")
    import shutil

    shutil.rmtree(tmp_path / "pkg")
    return _run(light, tmp_path, tests + "\n" + keep, conftest=conftest)


def test_a_second_try_that_does_not_end_is_red(light, tmp_path, monkeypatch):
    monkeypatch.setattr(light, "AGAIN_SECS", 3)
    hangs = FLAKY.replace("    assert not first", "    assert not first\n    import time; time.sleep(60)")
    assert _run(light, tmp_path, hangs)[0] == 1


def test_every_pytest_step_of_the_group_set_can_run_its_failed_tests_again(light):
    files = ["workspace/tests/test_x.py", "workspace-addons/dashboard/x.py", "contracts/x.json"]
    for texts in (None, {"test_x.py": ""}):
        for s in light.group_plan(files, {"dashboard": 8}, "b", texts=texts):
            assert ("pytest" in s["cmd"]) == ("again" in s), s["name"]
            if "again" in s:
                assert "-n 0" in s["again"] and "tests" not in s["again"]
