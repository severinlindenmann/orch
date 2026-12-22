"""pytest plugin (entry point pytest11 of orch-workspace): a test run takes its places in the host's test
budget first (orch.hostslots, ORCH-4007, ORCH-4864).

Only the controller acts: it caps the xdist workers to the host's budget, waits until as many places are free
as it has workers (a run with one process takes one place; one line a minute says who holds the budget), and a
run with several workers goes on at nice +10. An xdist worker, a run below a slot holder (ci_light, a test
that starts pytest), a run that only lists or helps, and runs on GitHub's own machines take no place. A
failure here only prints a line: it never fails a test run."""

from __future__ import annotations

import os
import sys

_KEY = "_orch_host_slot"  # on the config: a pytest run inside a test (pytester) keeps the outer run's slot

# collect-only, --help, --version, --markers, --fixtures: nothing heavy to wait for
_NO_TESTS = ("collectonly", "help", "version", "markers", "showfixtures", "show_fixtures_per_test")


def _workers(config) -> int:
    tx = getattr(config.option, "tx", None) or []
    n = getattr(config.option, "numprocesses", None)
    if isinstance(n, int):
        return max(n, len(tx))
    return len(tx)


def _places(config) -> int:
    """The workers this run really has: 1 without xdist (or with `--dist no`)."""
    return 1 if getattr(config.option, "dist", "no") == "no" else max(1, _workers(config))


def _cap(config, cap: int) -> bool:
    """Fewer xdist workers (xdist made one `popen` tx per worker in its pytest_cmdline_main, before this)."""
    n = _workers(config)
    if n <= cap:
        return False
    tx = list(getattr(config.option, "tx", None) or [])
    if tx:
        config.option.tx = tx[:cap]
    config.option.numprocesses = cap
    return True


def skip_reason(config) -> str | None:
    from orch import hostslots

    if hasattr(config, "workerinput") or os.environ.get("PYTEST_XDIST_WORKER"):
        return "an xdist worker"
    if hostslots.off():
        return "slots are off"
    if os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted":
        return "GitHub's own machine"
    if any(getattr(config.option, o, False) for o in _NO_TESTS):
        return "runs no tests"
    return None


def pytest_configure(config) -> None:
    try:
        from orch import hostslots

        if skip_reason(config):
            return
        d = hostslots.folder()
        lim = hostslots.limits(d)
        before = _places(config)
        if before > 1 and _cap(config, lim["workers"]):
            _say(f"orch: {before} test workers capped to {lim['workers']} (python -m orch.hostslots status)")
        setattr(config, _KEY, hostslots.acquire("tests", _tag(), say=_say, d=d, workers=_places(config)))
        if before > 1:
            hostslots.lower_priority()
    except Exception as e:  # noqa: BLE001 - never fails a test run
        _say(f"orch: host test slot not used ({e.__class__.__name__}: {e})")


def pytest_unconfigure(config) -> None:
    slot = getattr(config, _KEY, None)
    if slot is not None:
        slot.release()
        setattr(config, _KEY, None)


def _tag() -> str:
    cwd = os.getcwd()
    parts = [p for p in cwd.split(os.sep) if p]
    return "pytest " + "/".join(parts[-3:])


def _say(line: str) -> None:
    print(line, file=sys.stderr, flush=True)
