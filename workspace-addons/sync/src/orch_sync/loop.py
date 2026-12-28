"""The background sync loop, the automation loop's shape: one step per interval, woken early by `orch sync now` or
`orch sync set`. It ends by itself when the add-on is turned off here or sync is set to off, and after the current
pass when it is asked to stop (SIGTERM or `orch sync stop`): never in the middle of a sync.

Mode and interval come only from this machine's run/sync/settings.json (never synced, written by `orch sync set`)."""

import os
import re
import threading
import time
import traceback
from datetime import UTC, datetime

from . import orchcli, problems, repo, safecopy, service
from .settings import DEFAULTS, FILE, minutes

POLL = 2.0  # seconds: how often a waiting loop looks for a wake or a stop request from another process
RECHECK = 300.0  # seconds: while waiting, ask the core at most this often whether the add-on is still on here
INFO = "run/sync/loop.json"  # last_try, next_run, last_error of the loop itself
WAKE = "run/sync/wake"
WAKES = "run/sync/wakes"  # one empty file per `orch sync now` token, so overlapping callers never overwrite each other
ANSWERED = 32  # how many recent tokens loop.json keeps as `answered`
TOKEN = re.compile(r"[0-9a-f]{1,64}")


def iso(ts):
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def note(root, **changes):
    from .step import encoded, write

    write(root, INFO, encoded(service.read(root, INFO) | changes))


def wake_up(root, token=""):
    """Ask a running loop (another process) for one pass now. With a token, the loop adds it to loop.json's
    `answered` once a pass that started after this call has ended, so the asker can wait for it (`orch sync now`).
    Every token is its own file: callers that overlap share one pass and each sees its token answered."""
    from .step import write

    write(root, f"{WAKES}/{token}" if token else WAKE, b"")


def unsaved_error(root, result):
    """The error of a pass that ended before it could save its state (step.run_once returns it and leaves
    state.json alone), or None. Whoever ran the pass notes it in loop.json, so `orch sync status` and `orch sync
    now` name it and never show the old state as if the pass had gone well (ORCH-5340). Not an error: another
    pass was running, its own result is the one that counts."""
    from . import cli, step

    error = result.get("last_error") if isinstance(result, dict) else None
    if not error or error == step.BUSY:
        return None
    try:
        saved = cli.read(root, "state").get("last_error")
    except (ValueError, RecursionError, OSError):
        saved = None
    return None if saved == error else error


def at_home():
    """Back into the loop's working folder when it is gone. An update deletes the add-on's folder and builds it
    again; a loop left running through that sits in a folder that no longer exists, cannot name its own folder
    and fails every pass from then on (ORCH-5340). The folder of the same name is there again after the update."""
    try:
        os.getcwd()
    except OSError:
        try:
            os.chdir(orchcli.HOME)
        except OSError:
            pass  # still being rebuilt: this pass says why it failed, the next one gets here again


def answered(info, token):
    done = info.get("answered")
    return token in done if isinstance(done, list) else done == token


class Loop:
    def __init__(self, root, clock=time.time):
        self.root = root
        self.clock = clock
        self.wake = threading.Event()
        self.failures = 0  # offline passes in a row
        self.stopping = False
        self.logged = None  # the last problem written to loop.log (not repeated while it lasts)
        self.tokens = []  # the wake tokens of the pass to come: added to `answered` when it has ended

    def stop(self):
        """SIGTERM: finish the current pass, then end."""
        self.stopping = True
        self.wake.set()

    def stop_asked(self):
        if not self.stopping:
            try:
                self.stopping = repo.safe(self.root, service.STOP).is_file()  # `orch sync stop`, on every OS
            except (OSError, ValueError):
                pass
        return self.stopping

    def settings(self):
        return DEFAULTS | service.read(self.root, FILE)  # unreadable = off

    def ended(self):
        """Why the loop ends now (one plain line for loop.log), or None."""
        if not repo.is_there(self.root):
            return "the workspace folder was moved or removed"
        if self.stop_asked():
            return "stopped on request"
        raw = service.read(self.root, FILE)
        if safecopy.is_on(self.root):
            pass  # the encrypted copy needs the loop, also with sync itself off
        elif not raw:
            return "no readable sync settings here (counted as off)"
        elif (DEFAULTS | raw).get("mode") not in ("local", "remote"):
            return "sync is set to off here"
        if orchcli.is_active(self.root) is False:
            return "the sync add-on is turned off here"
        return None

    def log(self, line, detail=""):
        """One line (and a traceback) to loop.log; not again while the same problem repeats, so the log stays small."""
        if line != self.logged:
            self.logged = line
            print(line + (f"\n{detail.rstrip()}" if detail else ""), flush=True)

    def delay(self, result, settings):
        """Seconds to the next pass. Remote failed (offline, sign-in, address ...): 1, 2, 4 ... minutes, never longer
        than the interval; reset on success."""
        base = minutes(settings) * 60
        if isinstance(result, dict) and problems.of(result.get("last_error")):
            self.failures += 1
            return min(60 * 2 ** min(self.failures - 1, 10), base)
        self.failures = 0
        return base

    def tick(self):
        """One step; nothing while a pause waits for the person, unless they asked to look again."""
        from . import cli, pause, step

        if self.settings().get("mode") not in ("local", "remote"):
            return None  # only the encrypted copy is on
        if pause.verified_pause(self.root, cli.read(self.root, "state")) and not pause.look_again_asked(
            self.root
        ):
            return None
        note(self.root, last_try=iso(self.clock()))
        return step.run_once(self.root, "timer")

    def safe_copy(self):
        """The daily encrypted copy, when it is due. Its problems are its own (orch sync copy status, Needs): they
        never hold up sync, and a paused sync never holds up the copy."""
        try:
            if safecopy.due(self.root, self.clock()):
                safecopy.run(self.root, self.clock(), stop=self.stop_asked)
        except safecopy.Stopped:
            pass
        except Exception as e:  # noqa: BLE001 - kept in its state file; the loop goes on
            self.log(f"sync: the encrypted copy failed ({type(e).__name__})")

    def woken(self):
        found = False
        try:
            p = repo.safe(self.root, WAKE)
            if p.is_file():
                p.unlink()
                found = True
        except (OSError, ValueError):
            pass
        try:
            for p in repo.safe(self.root, WAKES).iterdir():
                if TOKEN.fullmatch(p.name):
                    p.unlink(missing_ok=True)
                    if p.name not in self.tokens:
                        self.tokens.append(p.name)
                    found = True
        except (OSError, ValueError):
            pass
        return found

    def sleep(self, secs):
        now = time.monotonic()
        end, check = now + secs, now + RECHECK
        while not self.stop_asked() and (left := end - time.monotonic()) > 0:
            if self.wake.wait(min(left, POLL)) or self.woken() or not repo.is_there(self.root):
                return
            if time.monotonic() >= check:
                check = time.monotonic() + RECHECK
                if orchcli.is_active(self.root) is False:
                    return  # turned off here: the next round ends the loop

    def run_forever(self, once=False, wait=None):
        """Passes until the loop ends; returns why (one line for loop.log)."""
        from . import step

        wait = wait or self.sleep
        while True:
            if why := self.ended():
                return why
            settings = self.settings()
            self.wake.clear()
            tokens, self.tokens = self.tokens, []
            try:
                at_home()
                result, error = self.tick(), None
                if error := unsaved_error(self.root, result):
                    self.log(f"sync: this pass failed: {error}")
            except Exception as e:  # noqa: BLE001 - like the step's catch-all: a failing pass never ends the loop
                result, error = None, f"Sync stopped: {type(e).__name__}"
                self.log(f"sync: {error}", traceback.format_exc())
            self.safe_copy()
            secs = self.delay(result, settings)
            try:
                busy = (
                    isinstance(result, dict) and result.get("last_error") == step.BUSY
                )  # for `orch sync now`
                changes = {"last_error": error, "busy": busy, "next_run": iso(self.clock() + secs)}
                if tokens:
                    old = service.read(self.root, INFO).get("answered")
                    old = old if isinstance(old, list) else []
                    changes["answered"] = ([t for t in old if t not in tokens] + tokens)[-ANSWERED:]
                note(self.root, **changes)
                if error is None:
                    self.logged = None
            except Exception as e:  # noqa: BLE001 - a status file that can't be written never ends the loop
                self.log(f"sync: the loop status was not saved ({type(e).__name__})", traceback.format_exc())
            if once:
                return "one pass done"
            wait(secs)
