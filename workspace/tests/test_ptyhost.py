"""orch's own terminal host (ORCH-2483): the live terminal where there is no tmux (Windows, on ConPTY).

These tests run the real host on every system: on Windows on a real pseudo console, on a Mac and Linux on a
pty (the same host, so its commands are tested everywhere; live sessions there still run in tmux)."""

import os
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from orch import conpty, ptyhost, ptytty, runs_live

pytestmark = pytest.mark.skipif(not conpty.supported(), reason="no pseudo console on this machine")

PROGRAM = """
import shutil, sys
print("ready \\x1b[2mhint\\x1b[0m", flush=True)
for line in sys.stdin:
    line = line.strip()
    if line == "size":
        print("size", *shutil.get_terminal_size(), flush=True)
    elif line == "exit":
        break
    elif line:
        print("got:" + line, flush=True)
"""


class Term:
    def __init__(self, tmp_path):
        self.sock = "orch-" + secrets.token_hex(4)
        self.script = tmp_path / "program.py"
        self.script.write_text(PROGRAM, encoding="utf-8")
        self.cwd = tmp_path

    def argv(self, *args):
        return [sys.executable, "-I", "-P", "-m", "orch.ptyhost", "-L", self.sock, *args]

    def __call__(self, *args, timeout=30):
        return subprocess.run(
            self.argv(*args), capture_output=True, text=True, encoding="utf-8", timeout=timeout, check=False
        )

    def start(self, name="t_abc123", cols=100, rows=20):
        r = self(
            "new-session", "-d", "-P", "-F", "#{pane_pid}", "-x", str(cols), "-y", str(rows), "-s", name,
            "-c", str(self.cwd), "-e", "ORCH_MARK=here", "--", sys.executable, "-u", str(self.script),
            ";", "set-option", "-g", "focus-events", "on",
        )  # fmt: skip
        assert r.returncode == 0, r.stderr
        assert self.shows(name, "ready"), self("capture-pane", "-p", "-t", name).stdout
        return r

    def screen(self, name, *flags):
        return self("capture-pane", "-p", *flags, "-t", f"={name}:").stdout

    def shows(self, name, text, wait=20.0):
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if text in self.screen(name):
                return True
            time.sleep(0.1)
        return False

    def gone(self, name, wait=10.0):
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if self("has-session", "-t", name).returncode != 0:
                return True
            time.sleep(0.1)
        return False


@pytest.fixture
def term(tmp_path):
    t = Term(tmp_path)
    yield t
    t("kill-server")


def test_start_type_read_and_end(term):
    r = term.start()
    assert int(r.stdout.strip()) > 0  # the pane's process, as tmux's #{pane_pid}
    assert term("has-session", "-t", "=t_abc123:").returncode == 0
    assert term("list-sessions", "-F", "#{session_name}").stdout.split() == ["t_abc123"]
    # typed text and a separate Enter (how orch hands a notice to the helper)
    assert term("send-keys", "-t", "=t_abc123:", "-l", "hello you").returncode == 0
    assert term("send-keys", "-t", "=t_abc123:", "Enter").returncode == 0
    assert term.shows("t_abc123", "got:hello you")
    # the colours of the screen (the hint style orch reads), and the cursor in one call with the screen
    assert "\x1b[2mhint\x1b[0m" in term.screen("t_abc123", "-e")
    r = term(
        "capture-pane", "-e", "-N", "-p", "-t", "=t_abc123:", ";",
        "display-message", "-p", "-t", "=t_abc123:",
        "@@orch #{pane_in_mode} #{cursor_y} #{cursor_x} #{alternate_on} #{cursor_flag} #{pane_width}",
    )  # fmt: skip
    body, _, state = r.stdout.rpartition("@@orch ")
    f = state.split()
    assert "got:hello you" in body and f[0] == "0" and f[3:] == ["0", "1", "100"] and int(f[1]) >= 2
    assert term("kill-session", "-t", "=t_abc123:").returncode == 0
    assert term("has-session", "-t", "=t_abc123:").returncode != 0


def test_a_missing_session_and_a_missing_host_are_plain_failures(term):
    assert term("has-session", "-t", "=t_nothere:").returncode == 1  # no host runs: never starts one
    assert term("kill-server").returncode == 1
    term.start()
    r = term("capture-pane", "-p", "-t", "=t_other:")
    assert r.returncode == 1 and "can't find session" in r.stderr
    # a chain stops at the first command that fails (as tmux): the second never runs
    r = term("has-session", "-t", "=t_other:", ";", "kill-session", "-t", "=t_abc123:")
    assert r.returncode == 1 and term("has-session", "-t", "t_abc123").returncode == 0
    assert term("no-such-command").returncode == 1


def test_the_session_ends_with_its_program_and_the_host_with_its_last_session(term):
    term.start()
    term("send-keys", "-t", "t_abc123", "-l", "exit")
    term("send-keys", "-t", "t_abc123", "Enter")
    assert term.gone("t_abc123")
    end = time.monotonic() + 10
    while time.monotonic() < end and ptyhost._connect(term.sock) is not None:
        time.sleep(0.2)
    assert ptyhost._connect(term.sock) is None  # no session left: the host ended itself


def test_only_who_knows_the_hosts_key_is_answered(term):
    """Both sides prove they know the key in the user's private folder before anything is said: with another
    key (a program of another account) nothing is sent and nothing is answered."""
    term.start()
    path = Path(ptyhost._key_path(term.sock))
    key = path.read_bytes()
    assert len(key) == 32
    try:
        path.write_bytes(bytes(32))
        assert ptyhost._connect(term.sock) is None
        assert term("has-session", "-t", "t_abc123").returncode == 1
        path.unlink()
        assert ptyhost._connect(term.sock) is None
    finally:
        path.write_bytes(key)
    assert term("has-session", "-t", "t_abc123").returncode == 0  # the host itself was never disturbed


def test_two_sessions_live_side_by_side(term):
    term.start("t_one111")
    term.start("t_two222")
    term("send-keys", "-t", "=t_two222:", "-l", "second", ";", "send-keys", "-t", "=t_two222:", "Enter")
    assert term.shows("t_two222", "got:second") and "got:second" not in term.screen("t_one111")
    assert term("new-session", "-d", "-s", "t_one111", "--", sys.executable).returncode == 1  # a duplicate
    term("kill-session", "-t", "t_one111")
    assert term("has-session", "-t", "t_two222").returncode == 0


def test_resize_follows_and_the_program_sees_it(term):
    term.start()
    assert term("resize-window", "-t", "=t_abc123:", "-x", "61", "-y", "17", ";",
                "set-window-option", "-u", "-t", "=t_abc123:", "window-size").returncode == 0  # fmt: skip
    assert term("display-message", "-p", "-t", "t_abc123", "#{pane_width} #{pane_height}").stdout.split() == [
        "61",
        "17",
    ]
    term("send-keys", "-t", "t_abc123", "-l", "size")
    term("send-keys", "-t", "t_abc123", "Enter")
    assert term.shows("t_abc123", "size 61 17")


class Control:
    """A control-mode client, as the dashboard's terminal bridge opens one."""

    def __init__(self, term, name):
        self.p = subprocess.Popen(
            term.argv("-C", "attach-session", "-f", "ignore-size", "-t", f"={name}:"),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        self.lines: list[bytes] = []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for raw in iter(self.p.stdout.readline, b""):
            self.lines.append(raw.rstrip(b"\n"))

    def has(self, part: bytes, wait=20.0):
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if any(part in ln for ln in self.lines):
                return True
            time.sleep(0.05)
        return False

    def ask(self, line: str):
        self.p.stdin.write(line.encode() + b"\n")
        self.p.stdin.flush()

    def leave(self):
        self.p.stdin.close()
        return self.p.wait(timeout=10)


def test_control_mode_gives_the_screen_then_every_byte_and_leaving_keeps_the_helper(term):
    term.start()
    pane = term("display-message", "-p", "-t", "=t_abc123:", "#{pane_id}").stdout.strip()
    assert pane.startswith("%")
    c = Control(term, "t_abc123")
    assert c.has(b"%end ")  # the attach's own block (flag 0)
    assert c.lines[0].split()[0] == b"%begin" and c.lines[0].split()[3] == b"0"
    c.ask(
        f"capture-pane -e -N -p -S -1000 -t {pane} ; "
        f'display-message -p -t {pane} "@@orch #{{cursor_x}} #{{?wrap_flag,1,0}}"'
    )
    assert c.has(b"@@orch ")
    begins = [ln for ln in c.lines if ln.startswith(b"%begin") and ln.split()[3] == b"1"]
    assert len(begins) == 2 and any(b"ready" in ln for ln in c.lines)
    # what the program writes from now on arrives as %output for this pane, control bytes as \ooo
    term("send-keys", "-t", pane, "-l", "live")
    term("send-keys", "-t", pane, "Enter")
    assert c.has(b"got:live")

    # the line end may come in a later %output block (the program's bytes arrive in pieces): read the stream
    def stream():
        outs = [ln.split(b" ", 2) for ln in list(c.lines) if ln.startswith(b"%output")]
        return b"".join(o[2] for o in outs if len(o) == 3 and o[1] == pane.encode())

    end = time.monotonic() + 20
    while b"got:live\\015\\012" not in stream() and time.monotonic() < end:
        time.sleep(0.05)
    assert b"got:live\\015\\012" in stream() and b"\r" not in stream()
    # a resize is told (the bridge reads the size again on this line)
    term("resize-window", "-t", pane, "-x", "70", "-y", "12")
    assert c.has(b"%layout-change")
    # the page leaves (its input ends): the client ends, the helper keeps running with its screen
    assert c.leave() == 0
    assert term("has-session", "-t", "=t_abc123:").returncode == 0
    assert "got:live" in term.screen("t_abc123")
    # a page that joins later (a reload) gets the same screen again
    again = Control(term, "t_abc123")
    again.ask(f"capture-pane -e -N -p -S -1000 -t {pane}")
    assert again.has(b"got:live")
    term("kill-session", "-t", "t_abc123")
    assert again.has(b"%exit") and again.p.wait(timeout=10) == 0


def test_a_persons_own_terminal_shows_the_session_types_into_it_and_leaves_with_ctrl_b_d(term):
    """`orch run attach` where orch's own host runs: the person's terminal (here a second session of the
    host, so a real terminal on every system) shows the helper's screen, its keys reach the helper, and
    Ctrl+B then D leaves while the helper keeps running. With -r (watch only) no key goes through."""
    term.start()
    for name, flags in (("t_viewer1", []), ("t_viewer2", ["-r"])):
        r = term(
            "new-session", "-d", "-x", "90", "-y", "25", "-s", name, "--",
            *term.argv("attach", "-t", "=t_abc123:", *flags),
        )  # fmt: skip
        assert r.returncode == 0, r.stderr
        assert term.shows(name, "ready"), term.screen(name)
    assert term("list-clients", "-F", "#{client_activity}").stdout.split()  # the terminals count as clients
    term("send-keys", "-t", "t_viewer2", "-l", "from the watcher")
    term("send-keys", "-t", "t_viewer2", "Enter")
    term("send-keys", "-t", "t_viewer1", "-l", "from the viewer")
    term("send-keys", "-t", "t_viewer1", "Enter")
    assert term.shows("t_abc123", "got:from the viewer")
    assert term.shows("t_viewer2", "got:from the viewer")  # every terminal on the session sees it live
    assert "from the watcher" not in term.screen("t_abc123")
    assert term("display-message", "-p", "-t", "t_abc123", "#{pane_width}").stdout.strip() == "90"
    for name in ("t_viewer1", "t_viewer2"):
        term("send-keys", "-t", name, "C-b")
        term("send-keys", "-t", name, "-l", "d")
        assert term.gone(name), term.screen(name)
    assert term("has-session", "-t", "t_abc123").returncode == 0
    assert "got:from the viewer" in term.screen("t_abc123")


def test_many_clients_at_once_all_reach_the_host(term):
    """Every call is a new connection: a page's polls, the test's own reads and a person's attach arrive at
    the same moment. A queue of one (the listener's default) refused the rest at once on a Mac (ORCH-3225:
    an attach that was refused ended the person's terminal before it showed anything)."""
    term.start()
    together, got = threading.Barrier(40), []

    def one():
        together.wait()
        got.append(ptyhost._connect(term.sock))

    threads = [threading.Thread(target=one) for _ in range(40)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=30)
    for c in got:
        if c is not None:
            c.close()
    assert len(got) == 40 and None not in got, f"{got.count(None)} of 40 connections were refused"


def test_the_command_words_are_read_as_tmux_reads_them():
    assert ptyhost.split_commands(["a", "-t", "x", ";", "b", "c;", "d\\;"]) == [
        ["a", "-t", "x"],
        ["b", "c"],
        ["d;"],
    ]
    assert ptyhost.parse(["capture-pane", "-e", "-N", "-p", "-S", "-1050", "-t", "=s:"]) == (
        "capture-pane",
        {"e": True, "N": True, "p": True, "S": "-1050", "t": "=s:"},
        [],
    )
    cmd, o, rest = ptyhost.parse(
        ["new-session", "-d", "-x200", "-e", "A=1", "-e", "B=2", "-s", "n", "--", "p", "-x"]
    )
    assert o == {"d": True, "x": "200", "e": ["A=1", "B=2"], "s": "n"} and rest == ["p", "-x"]
    assert ptyhost.parse(["send-keys", "-t", "s", "-l", "--", "-not an option"])[2] == ["-not an option"]
    assert ptyhost.parse(["send-keys", "-t", "s", "C-c"])[2] == ["C-c"]
    assert ptyhost.escape_output(b"a\x1b[0m\\\r\n\xc3\xa4") == b"a\\033[0m\\134\\015\\012\xc3\xa4"


def test_a_watcher_that_stops_reading_is_let_go_and_nothing_more_is_kept_for_it(monkeypatch):
    """The helper never waits for a page: a watcher that fell too far behind gets its end and is dropped."""
    stuck, writing = threading.Event(), threading.Event()

    class Conn:
        def send_bytes(self, data):
            writing.set()
            stuck.wait(10)

    monkeypatch.setattr(ptyhost, "CLIENT_QUEUE", 5)
    w = ptyhost.Watcher(Conn(), control=True)
    took = [w.put(b"line\n")]
    # the writer holds the first line before the queue fills: a late writer thread would otherwise take one
    # between the two counts below (seen on a loaded Windows test computer, ORCH-4550)
    assert writing.wait(30)
    took += [w.put(b"line\n") for _ in range(19)]
    assert took[0] and not took[-1] and w.dropped
    kept = w.q.qsize()
    assert not w.put(b"more\n") and w.q.qsize() == kept
    stuck.set()


def test_ending_the_last_session_answers_before_the_host_leaves(monkeypatch):
    """ORCH-3123: kill-session of the last session ends its program on another thread; under load that thread
    used to end the host before the answer went out ('the terminal host did not answer')."""
    host = ptyhost.Host("t-answer")
    host.key = b"k"
    events: list[str] = []

    class Pty:
        def kill(self):
            events.append("killed")

    s = ptyhost.Session(host, "t_abc123", 0, Pty(), 80, 24)
    host.sessions[s.name] = s

    class Conn:
        def close(self):
            events.append("closed")

    def send(conn, obj):
        for _ in range(200):  # the slow answer of a busy machine: the session's end runs first
            if "killed" in events and host.ending == 0:
                break
            time.sleep(0.01)
        events.append("answered")

    monkeypatch.setattr(ptyhost, "deliver_challenge", lambda c, k: None)
    monkeypatch.setattr(ptyhost, "answer_challenge", lambda c, k: None)
    monkeypatch.setattr(ptyhost, "_recv", lambda c: {"argv": ["kill-session", "-t", "=t_abc123:"]})
    monkeypatch.setattr(ptyhost, "_send", send)
    gone = threading.Lock()

    def leave(rc):
        # the real os._exit never returns: whoever comes second (the session's own end thread, once the
        # answer is out, on a slow machine) never runs. The fake leaves once too (winvm ORCH-4176).
        if gone.acquire(blocking=False):
            events.append("left")

    monkeypatch.setattr(ptyhost.os, "_exit", leave)
    monkeypatch.setattr(ptyhost, "_key_path", lambda name: Path(os.devnull + ".none"))
    monkeypatch.setattr(ptyhost, "address", lambda name: os.devnull + ".none")
    host._client(Conn())
    seen = list(events)
    time.sleep(1.3)  # the host's own later look (a timer) runs while os._exit is still the fake one
    assert seen[-3:] == ["answered", "closed", "left"] and seen.count("left") == 1


class _SlowPage:
    """A watcher's connection whose %exit goes out only when the test lets it (a busy machine)."""

    def __init__(self, events):
        self.events, self.go, self.done = events, threading.Event(), threading.Event()

    def send_bytes(self, data):
        if data == b"o%exit\n":
            self.go.wait(30)
        self.events.append(data)


def _host_with_a_watched_session(monkeypatch, events):
    timers: list[threading.Timer] = []

    class Timer(threading.Timer):  # the host's later looks, kept so the test can end them
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            timers.append(self)

    monkeypatch.setattr(ptyhost.threading, "Timer", Timer)
    monkeypatch.setattr(ptyhost.os, "_exit", lambda rc: events.append("left"))
    monkeypatch.setattr(ptyhost, "_key_path", lambda name: Path(os.devnull + ".none"))
    monkeypatch.setattr(ptyhost, "address", lambda name: os.devnull + ".none")
    host = ptyhost.Host("t-last")

    class Pty:
        def kill(self):
            events.append("killed")

    s = ptyhost.Session(host, "t_abc123", 0, Pty(), 80, 24)
    host.sessions[s.name] = s
    page = _SlowPage(events)

    def on_sent():  # the watcher's own thread: the test waits for it, else it calls the real os._exit later
        try:
            host._leave_if_empty()
        finally:
            page.done.set()

    s.watchers.append(ptyhost.Watcher(page, control=True, on_sent=on_sent))
    return host, s, page, timers


def _until(cond, wait=10.0):
    end = time.monotonic() + wait
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)
    return cond()


def _end_timers(page, timers):
    """Let the watcher's thread finish and stop the host's later looks while os._exit is still the fake one: a
    look that runs after the test ends the test worker itself (seen on a Windows runner, ORCH-3247)."""
    page.go.set()
    assert page.done.wait(30)
    for t in timers:
        t.cancel()
        t.join()


def test_the_host_stays_until_a_watcher_got_its_exit_line(monkeypatch):
    """ORCH-3121: ending the last session queued %exit for the page and left at once; when the thread that
    writes to the page ran late (a loaded Linux runner), the host was gone first and the page never read
    %exit. The host now leaves only when every watcher's last lines are out."""
    events: list = []
    host, s, page, timers = _host_with_a_watched_session(monkeypatch, events)
    try:
        host._kill(s)
        assert _until(lambda: "killed" in events and host.ending == 0)
        host._leave_if_empty()  # the look after kill-session's answer: the page's %exit is not out yet
        assert "left" not in events
        page.go.set()
        assert _until(lambda: "left" in events)
        assert events[: events.index("left")] == ["killed", b"o%exit\n", b"x"]
    finally:
        _end_timers(page, timers)


def test_a_watcher_that_never_takes_its_exit_line_holds_the_host_only_for_a_while(monkeypatch):
    events: list = []
    monkeypatch.setattr(ptyhost, "LAST_WAIT", 0.3)
    host, s, page, timers = _host_with_a_watched_session(monkeypatch, events)
    try:
        host._kill(s)
        assert _until(lambda: "left" in events)  # the limit's own look, with %exit still not taken
        assert b"o%exit\n" not in events
    finally:
        _end_timers(page, timers)


def test_key_names_become_the_bytes_a_terminal_sends():
    class S:
        class screen:
            modes: set = set()

    keys = ptyhost.Host.keys
    assert keys(S, ["Enter"], False) == "\r" and keys(S, ["Escape"], False) == "\x1b"
    assert keys(S, ["C-c", "C-@", "Up", "BSpace"], False) == "\x03\x00\x1b[A\x7f"
    assert keys(S, ["Enter"], True) == "Enter"  # -l: the word itself
    S.screen.modes = {"keypad_cursor"}
    assert keys(S, ["Up"], False) == "\x1bOA"


def test_ctrl_b_d_leaves_a_persons_terminal_and_nothing_else_does():
    assert ptytty.split_keys(b"abc", False) == (b"abc", False, False)
    assert ptytty.split_keys(b"a\x02", False) == (b"a", True, False)
    assert ptytty.split_keys(b"d", True) == (b"", False, True)
    assert ptytty.split_keys(b"\x02\x02x", False) == (b"\x02x", False, False)
    assert ptytty.split_keys(b"xd", False) == (b"xd", False, False)


# ---------------------------------------------------------------- the layer: core's own tmux() calls


def test_core_reaches_the_host_through_the_same_calls_as_tmux(tmp_path, monkeypatch):
    """runs_live.tmux() is the one door to the terminal host. Where orch's own host stands in (Windows), the
    very same calls start, read, type into and end a session."""
    monkeypatch.setattr(runs_live, "tmux_bin", lambda: runs_live.BUILTIN)
    assert runs_live.host_argv()[-2:] == ["-m", "orch.ptyhost"]
    root = tmp_path / "ws with space ü"
    root.mkdir()
    script = root / "program.py"
    script.write_text(PROGRAM, encoding="utf-8")
    tid = "t_layer0001"
    try:
        r = runs_live.tmux(
            root, "new-session", "-d", "-P", "-F", "#{pane_pid}", "-x", "200", "-y", "50",
            "-s", tid, "-c", str(root), "-e", f"ORCH_ROOT={root}", "--", sys.executable, "-u", str(script),
            ";", "set-option", "-g", "focus-events", "on",
        )  # fmt: skip
        assert r.returncode == 0 and int(r.stdout.strip()) > 0, r.stderr
        assert runs_live.session_exists(root, tid)
        end = time.monotonic() + 20
        while time.monotonic() < end and "ready" not in runs_live._pane_text(root, tid):
            time.sleep(0.1)
        assert runs_live._type_line(root, tid, "über ─ box")
        end = time.monotonic() + 20
        while time.monotonic() < end and "got:über ─ box" not in runs_live._pane_text(root, tid):
            time.sleep(0.1)
        assert "got:über ─ box" in runs_live._pane_text(root, tid)  # UTF-8 both ways, whatever the code page
        assert runs_live._screen_now(root, tid) is not None
        assert runs_live._client_idle(root, tid) == float("inf")  # nobody attached
        runs_live.tmux(root, "kill-session", "-t", runs_live.target(tid))
        assert not runs_live.session_exists(root, tid)
    finally:
        runs_live.tmux(root, "kill-server")


def test_which_host_runs_where(monkeypatch):
    monkeypatch.setattr(runs_live.shutil, "which", lambda n, *a, **k: None)
    monkeypatch.setattr(runs_live.os, "name", "posix")
    assert runs_live.tmux_bin() is None and runs_live.host_argv() == ["tmux"]  # a Mac or Linux: tmux only
    monkeypatch.setattr(runs_live.os, "name", "nt")
    monkeypatch.setattr(runs_live, "builtin_host", lambda: True)
    assert runs_live.tmux_bin() == runs_live.BUILTIN
    assert runs_live.host_argv() == [sys.executable, "-I", "-P", "-m", "orch.ptyhost"]
    live = {"live": {"fresh": ["x"]}, "capabilities": {"interactive_tmux": True}}
    assert runs_live.available(live) and runs_live.tmux_missing(Path(".")) is None
    monkeypatch.setattr(runs_live, "builtin_host", lambda: False)  # a Windows before the pseudo console
    assert runs_live.tmux_bin() is None and not runs_live.available(live)
    monkeypatch.setattr(runs_live.shutil, "which", lambda n, *a, **k: "/x/tmux")
    assert runs_live.host_argv() == ["tmux"]  # a tmux on PATH is used as it is, on every system


@pytest.mark.skipif(os.name != "nt", reason="the pseudo console is Windows'")
def test_windows_has_the_live_terminal():
    assert runs_live.builtin_host() and runs_live.tmux_bin() in (
        runs_live.BUILTIN,
        runs_live.shutil.which("tmux"),
    )
