"""pytest plugin of the merge queue's local check (scripts/ci_light.py --group, ORCH-6597): it writes down which tests
failed and which passed, so a red step can run just its failed tests once more. Nothing without ORCH_AGAIN_FILE.

`only_tests` is False when the run is red for more than a failed test: a test file that does not load, or a guard of
the suite (a conftest that sets session.exitstatus: programs left running, the real home changed). Such a run is
never tried again, else the second try would hide it."""

import json
import os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
# for this process alone: what the tests start (another pytest too) sees neither the file nor this folder
OUT = os.environ.pop("ORCH_AGAIN_FILE", None)
_path = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p and os.path.abspath(p) != HERE]
if _path:
    os.environ["PYTHONPATH"] = os.pathsep.join(_path)
else:
    os.environ.pop("PYTHONPATH", None)

FAILED: dict[str, None] = {}
PASSED: dict[str, None] = {}
SKIPPED: dict[str, None] = {}
OTHER: list[str] = []


def pytest_runtest_logreport(report):
    if report.failed:  # also a failed setup or clean-up
        FAILED[report.nodeid] = None
    elif report.skipped:  # an expected failure too: neither proves anything
        SKIPPED[report.nodeid] = None
    elif report.when == "call":
        PASSED[report.nodeid] = None


def pytest_collectreport(report):
    if report.failed:
        OTHER.append(str(report.nodeid))


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_sessionfinish(session):
    if not OUT:
        return (yield)
    code = session.exitstatus
    session.exitstatus = 0  # a guard that sets it now is seen, also when a test failed as well
    try:
        return (yield)
    finally:
        guard = int(session.exitstatus)
        session.exitstatus = guard or code
        root, start = session.config.rootpath, session.config.invocation_params.dir

        def named(ids):  # as they are typed in the folder the run was started in
            out = []
            for nodeid in ids:
                file, sep, rest = nodeid.partition("::")
                out.append(os.path.relpath(root / file, start).replace(os.sep, "/") + sep + rest)
            return out

        got = {
            "only_tests": not guard and not OTHER and int(code) in (0, 1),
            "failed": named(FAILED),
            "passed": named(x for x in PASSED if x not in FAILED and x not in SKIPPED),
        }
        with open(OUT, "w", encoding="utf-8") as fh:
            json.dump(got, fh)
