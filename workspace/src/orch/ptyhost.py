"""orch's own terminal host (ORCH-2483): the live terminal where there is no tmux, which is Windows.

A live helper runs in a terminal that stays when nobody looks: on a Mac and Linux that is tmux, on Windows
this host on a pseudo console (ConPTY, orch.conpty). So there is ONE code path above it, this program takes
the same commands orch gives tmux, and only those:

  python -m orch.ptyhost -L <name> new-session -d [-P -F fmt] -x 200 -y 50 -s <session> -c <dir> -e K=V
                                   -- cmd ...
  ... has-session | kill-session | kill-server | list-sessions | list-clients
  ... send-keys -t <session> [-l text | Enter | Escape | C-c ...]
  ... capture-pane [-e] [-N] [-J] [-S -n] -p -t <session>
  ... display-message -p -t <session> '#{cursor_x} ...'
  ... resize-window -t <session> -x <cols> -y <rows>
  ... -C attach-session -t <session>       (control mode: %begin/%end blocks, %output, %layout-change, %exit)
  ... attach -t <session> [-r]             (a person's own terminal; Ctrl+B then D leaves, the helper stays)

One host process per name (per workspace, as one tmux server) holds every session: the program on its pseudo
console, the screen it drew (orch.ptyscreen) and who watches. It is started by the first new-session and only
by that, once per call; it ends itself when its last session ended (or when none came within START_WAIT). A
watcher that leaves never ends the helper, and a page that joins later gets the screen as it is.

It answers on a named pipe (Windows) or a socket in a folder only this user can open (the tests on a Mac and
Linux), with JSON messages: nothing sent to it is ever run as code, only the commands above. Both sides first
prove they know the host's key, a random one per start in a file only this user can read: a program of
another account that took the pipe's name gets nothing (the environment of a new session least of all), and
one that connects is not listened to."""

from __future__ import annotations

import codecs
import json
import os
import queue
import re
import shlex
import subprocess
import sys
import threading
import time
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Connection, Listener, answer_challenge, deliver_challenge

from orch import conpty
from orch.ptyscreen import Screen

NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")
SIZE_VARS = ("COLUMNS", "LINES")  # never passed to a helper: its size is the pty's (ORCH-2554)
START_WAIT = 30.0  # a host with no session after this long ends itself
CONNECT_WAIT = 10.0  # how long new-session waits for the host it started
LISTEN_QUEUE = 128  # connections the host's socket holds until it accepts them
CLIENT_QUEUE = 4000  # chunks a watcher may fall behind before it is dropped
LAST_WAIT = 5.0  # how long the host stays for a watcher that has not taken its last lines yet
SELF = [sys.executable, "-I", "-P", "-m", "orch.ptyhost"]  # how this program is started (the host too)
_OPTS = {  # command -> (flags, options that take a value)
    "new-session": ("dP", "Fxyscen"),
    "has-session": ("", "t"),
    "kill-session": ("", "t"),
    "kill-server": ("", ""),
    "list-sessions": ("", "F"),
    "list-clients": ("", "Ft"),
    "send-keys": ("lX", "t"),
    "capture-pane": ("eNpJ", "tSE"),
    "display-message": ("p", "t"),
    "resize-window": ("", "txy"),
    "set-option": ("gu", "t"),
    "set-window-option": ("gu", "t"),
}
_KEYS = {
    "Enter": "\r", "Escape": "\x1b", "Tab": "\t", "BSpace": "\x7f", "Space": " ", "BTab": "\x1b[Z",
    "Home": "\x1b[H", "End": "\x1b[F", "PageUp": "\x1b[5~", "PPage": "\x1b[5~", "PageDown": "\x1b[6~",
    "NPage": "\x1b[6~", "DC": "\x1b[3~", "Delete": "\x1b[3~", "IC": "\x1b[2~",
}  # fmt: skip
_ARROWS = {"Up": "A", "Down": "B", "Right": "C", "Left": "D"}
_FORMAT = re.compile(r"#\{(?:\?([a-z_]+),([^,}]*),([^}]*)|([a-z_]+))\}")
_LOW = re.compile(rb"[\x00-\x1f\\]")


def address(name: str) -> str:
    if os.name == "nt":
        return rf"\\.\pipe\orch-term-{name}"
    return os.path.join(_private_dir(), f"{name}.sock")


def _private_dir() -> str:
    """A folder only this user can open, for the host's key (and on a Mac and Linux its socket)."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        d = os.path.join(base, "orch-term")  # the profile's own folder: this account, SYSTEM and admins only
        os.makedirs(d, exist_ok=True)
        return d
    import tempfile

    d = ""
    for base in (tempfile.gettempdir(), "/tmp"):
        d = os.path.join(base, f"orch-term-{os.getuid()}")
        if len(d) < 60:  # a socket path has a short limit
            break
    os.makedirs(d, mode=0o700, exist_ok=True)
    st = os.lstat(d)
    import stat

    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise OSError(f"{d} is not a folder only you can open")
    return d


def _key_path(name: str) -> str:
    return os.path.join(_private_dir(), f"{name}.key")


def _new_key(name: str) -> bytes:
    import secrets

    key = secrets.token_bytes(32)
    path = _key_path(name)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key)
    os.replace(tmp, path)
    return key


def _read_key(name: str) -> bytes | None:
    try:
        with open(_key_path(name), "rb") as f:
            key = f.read(64)
    except OSError:
        return None
    return key if len(key) == 32 else None


def _family() -> str:
    return "AF_PIPE" if os.name == "nt" else "AF_UNIX"


def _send(conn: Connection, obj) -> None:
    conn.send_bytes(json.dumps(obj).encode())


def _recv(conn: Connection):
    return json.loads(conn.recv_bytes())


def split_commands(words: list[str]) -> list[list[str]]:
    """tmux's own rule: a `;` word, or a word that ends in an unescaped `;`, ends a command; `\\;` is a
    `;`."""
    out: list[list[str]] = [[]]
    for w in words:
        if w == ";":
            out.append([])
        elif w.endswith("\\;"):
            out[-1].append(w[:-2] + ";")
        elif w.endswith(";"):
            out[-1].append(w[:-1])
            out.append([])
        else:
            out[-1].append(w)
    return [c for c in out if c]


def _is_options(letters: str, flags: str, valued: str) -> bool:
    """Flags, then at most one option that takes a value (what follows it in the word is that value)."""
    for c in letters:
        if c in valued:
            return True
        if c not in flags:
            return False
    return True


def parse(words: list[str]) -> tuple[str, dict, list[str]]:
    """(command, options, the words left). A flag is True, an option with a value its text (-e: a list)."""
    cmd = words[0]
    flags, valued = _OPTS[cmd]
    opts: dict = {}
    i = 1
    while i < len(words):
        w = words[i]
        if w == "--":
            i += 1
            break
        if len(w) < 2 or w[0] != "-" or not _is_options(w[1:], flags, valued):
            break
        for j, c in enumerate(w[1:], 1):
            if c in flags:
                opts[c] = True
                continue
            val = w[j + 1 :]
            if not val:
                i += 1
                if i >= len(words):
                    raise ValueError(f"-{c} needs a value")
                val = words[i]
            if c == "e":
                opts.setdefault("e", []).append(val)
            else:
                opts[c] = val
            break
        i += 1
    return cmd, opts, words[i:]


def escape_output(data: bytes) -> bytes:
    """Control mode's %output: every byte below 32 and the backslash as \\ooo."""
    return _LOW.sub(lambda m: b"\\%03o" % m.group()[0], data)


class Session:
    def __init__(self, host: Host, name: str, num: int, pty, cols: int, rows: int):
        self.host, self.name, self.num, self.pty = host, name, num, pty
        self.screen = Screen(cols, rows, reply=self._reply)
        self.watchers: list[Watcher] = []
        self.gone = False
        self._decode = codecs.getincrementaldecoder("utf-8")("replace")

    def _reply(self, text: str) -> None:
        try:
            self.pty.write(text.encode())
        except OSError:
            pass

    def pump(self) -> None:
        """Everything the program writes: onto the screen, then to every watcher (in that order, under the
        host's lock, so a screen read lands at an exact point of the stream)."""
        while True:
            try:
                data = self.pty.read()
            except OSError:
                data = b""
            if not data:
                break
            text = self._decode.decode(data)
            if not text:
                continue
            with self.host.lock:
                try:
                    self.screen.feed(text)
                except Exception:  # noqa: BLE001, S110 - output this screen cannot draw never ends the session
                    pass
                raw = text.encode()
                line = b"%%output %%%d %s\n" % (self.num, escape_output(raw))
                for w in list(self.watchers):
                    if not w.put(line if w.control else raw):
                        self.watchers.remove(w)
        self.host.ended(self)

    def vars(self) -> dict:
        s = self.screen
        out = {
            "session_name": self.name, "window_name": "orch", "pane_id": f"%{self.num}",
            "pane_pid": self.pty.pid,
            "pane_in_mode": 0, "cursor_x": s.cursor_x, "cursor_y": s.cy, "pane_width": s.cols,
            "pane_height": s.rows, "window_width": s.cols, "window_height": s.rows,
            "alternate_on": int(s.alt), "cursor_flag": int(s.cursor), "wrap_flag": int(s.wrap),
            "keypad_flag": int(s.keypad), "insert_flag": int(s.insert),
        }  # fmt: skip
        for name in (
            "keypad_cursor",
            "mouse_standard",
            "mouse_button",
            "mouse_all",
            "mouse_sgr",
            "bracket_paste",
        ):
            out[name + "_flag"] = int(name in s.modes)
        return out

    def resize(self, cols: int, rows: int) -> None:
        cols, rows = max(2, min(cols, 1000)), max(2, min(rows, 1000))
        if (cols, rows) == (self.screen.cols, self.screen.rows):
            return
        self.pty.resize(cols, rows)
        self.screen.resize(cols, rows)
        for w in list(self.watchers):
            if w.control:
                w.put(b"%%layout-change @%d %dx%d\n" % (self.num, cols, rows))


class Watcher:
    """One open connection that gets a session's output: a control client (the dashboard) or a terminal."""

    def __init__(self, conn: Connection, control: bool, on_sent=None):
        self.conn, self.control, self.on_sent = conn, control, on_sent
        self.q: queue.Queue = queue.Queue()
        self.activity = time.time()
        self.dropped = False
        self.sent = False  # everything queued for it went out (or it can take no more)
        threading.Thread(target=self._write, daemon=True).start()

    def put(self, data: bytes | None) -> bool:
        """Queue this for the watcher; False once it is let go (it stopped reading: the helper never waits
        for a watcher, and nothing more is kept for it)."""
        if self.dropped:
            return False
        if data is None or self.q.qsize() > CLIENT_QUEUE:
            self.dropped = True
            self.q.put(None)
            return False
        self.q.put(data)
        return True

    def _write(self) -> None:
        try:
            while (data := self.q.get()) is not None:
                self.conn.send_bytes(b"o" + data)
            self.conn.send_bytes(b"x")
        except (OSError, ValueError, EOFError):
            pass
        finally:
            self.sent = True
            if self.on_sent:
                self.on_sent()


class Host:
    def __init__(self, name: str):
        self.name = name
        self.lock = threading.RLock()
        self.sessions: dict[str, Session] = {}
        self.count = 0
        self.blocks = 0
        self.had_session = False
        self.ending = 0  # sessions being ended right now: the host waits for them before it leaves
        self.answering = 0  # commands whose answer is not sent yet: the host never leaves before it answers
        self.last: dict[Watcher, float] = {}  # watchers of an ended session, until their last lines are out

    # ------------------------------------------------------------ life

    def serve(self) -> int:
        addr = address(self.name)
        if _connect(self.name) is not None:
            return 0  # another host answers under this name already
        if os.name != "nt" and os.path.exists(addr):
            os.unlink(addr)  # left behind by a host that was killed
        try:
            # a queue for connections that arrive at once (a page's polls, a person's attach): the default of
            # one refused the rest on a Mac, and a refused attach ended the person's terminal (ORCH-3225)
            listener = Listener(addr, family=_family(), backlog=LISTEN_QUEUE)
        except OSError:
            return 0  # another host took the name first
        self.key = _new_key(self.name)  # only now: the key file always belongs to the host that listens
        t = threading.Timer(START_WAIT, self._leave_if_empty, [True])
        t.daemon = True
        t.start()
        while True:
            try:
                conn = listener.accept()
            except (OSError, EOFError):
                time.sleep(0.05)
                continue
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _leave_if_empty(self, first: bool = False) -> None:
        with self.lock:
            if self.sessions or self.ending or self.answering or (first and self.had_session):
                return
            now = time.monotonic()
            if any(not w.sent and now < end for w, end in self.last.items()):
                return  # a watcher's %exit is still on its way: its end, or the limit, calls this again
            for left in ([address(self.name)] if os.name != "nt" else []) + [_key_path(self.name)]:
                try:
                    os.unlink(left)  # its socket and its key go with it
                except OSError:
                    pass
            os._exit(0)

    def ended(self, s: Session) -> None:
        """The session's program ended (or was ended): its watchers hear it; the last one ends the host."""
        with self.lock:
            if s.gone:
                return
            s.gone = True
            if self.sessions.get(s.name) is s:
                del self.sessions[s.name]
            # the watchers get their last lines first: the host stays until each one's are out (ORCH-3121); a
            # watcher that does not take them holds it for LAST_WAIT at most
            now = time.monotonic()
            self.last = {w: end for w, end in self.last.items() if not w.sent and now < end}
            for w in s.watchers:
                if w.control:
                    w.put(b"%exit\n")
                w.put(None)
                self.last[w] = now + LAST_WAIT
            waits = [1.0, LAST_WAIT + 0.1] if s.watchers else [1.0]
            s.watchers.clear()
            empty = not self.sessions
        if empty:
            for wait in waits:
                t = threading.Timer(wait, self._leave_if_empty)
                t.daemon = True
                t.start()

    def _kill(self, s: Session) -> None:
        def end() -> None:
            try:
                s.pty.kill()
            finally:
                with self.lock:
                    self.ending -= 1
                self._leave_if_empty()

        with self.lock:
            self.ending += 1
        self.ended(s)
        threading.Thread(target=end, daemon=True).start()

    # ------------------------------------------------------------ commands

    def _client(self, conn: Connection) -> None:
        answering, cmd = False, None
        try:
            deliver_challenge(conn, self.key)  # who talks to this host knows its key ...
            answer_challenge(conn, self.key)  # ... and hears that this host knows it too
            msg = _recv(conn)
            if not isinstance(msg, dict):
                return
            if "attach" in msg:
                self._attach(conn, msg)
                return
            cmd = (msg.get("argv") or [None])[0]
            with self.lock:
                self.answering += 1  # a kill of the last session must not end the host before this answer
            answering = True
            _send(conn, self.run(msg.get("argv") or [], msg))
            if cmd == "kill-server":
                time.sleep(0.2)
        except (OSError, EOFError, ValueError, AuthenticationError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
            if answering:
                with self.lock:
                    self.answering -= 1
                if cmd in ("kill-session", "kill-server"):
                    self._leave_if_empty()  # the answer is out: now the host may go

    def run(self, words: list[str], msg: dict | None = None) -> dict:
        out, err, rc = "", "", 0
        for cmd in split_commands([str(w) for w in words]):
            try:
                with self.lock:
                    text = self.command(cmd, msg or {})
            except Exception as e:  # noqa: BLE001 - whatever went wrong is the command's answer, never silence
                err, rc = f"{e}\n", 1
                break
            out += text
        return {"rc": rc, "out": out, "err": err}

    def find(self, target: str | None) -> Session:
        t = target or ""
        if t.startswith("%") or t.startswith("@"):
            got = next((s for s in self.sessions.values() if str(s.num) == t[1:]), None)
        else:
            got = self.sessions.get(t.removeprefix("=").split(":")[0])
            if got is None and not t and len(self.sessions) == 1:
                got = next(iter(self.sessions.values()))
        if got is None:
            raise ValueError(f"can't find session: {t}")
        return got

    def expand(self, fmt: str, s: Session | None, extra: dict | None = None) -> str:
        v = {**(s.vars() if s else {}), **(extra or {})}

        def one(m: re.Match) -> str:
            if m.group(4):
                return str(v.get(m.group(4), ""))
            return m.group(2) if v.get(m.group(1)) not in (None, "", 0, "0") else m.group(3)

        return _FORMAT.sub(one, fmt)

    def command(self, words: list[str], msg: dict) -> str:
        if words[0] not in _OPTS:
            raise ValueError(f"unknown command: {words[0]}")
        cmd, o, rest = parse(words)
        if cmd == "new-session":
            return self._new(o, rest, msg)
        if cmd == "kill-server":
            for s in list(self.sessions.values()):
                self._kill(s)
            return ""
        if cmd == "list-sessions":
            fmt = o.get("F", "#{session_name}")
            return "".join(self.expand(fmt, s) + "\n" for s in self.sessions.values())
        if cmd == "list-clients":
            ws = [w for s in self.sessions.values() for w in s.watchers if not w.control]
            fmt = o.get("F", "#{client_activity}")
            return "".join(self.expand(fmt, None, {"client_activity": int(w.activity)}) + "\n" for w in ws)
        if cmd in ("set-option", "set-window-option"):
            return ""  # tmux settings: nothing here depends on one
        if cmd == "display-message" and "t" not in o:
            return self.expand(" ".join(rest), None) + "\n"
        s = self.find(o.get("t"))
        if cmd == "has-session":
            return ""
        if cmd == "kill-session":
            self._kill(s)
            return ""
        if cmd == "display-message":
            return self.expand(" ".join(rest), s) + "\n"
        if cmd == "capture-pane":
            back = 0
            if "S" in o:
                back = max(0, -int(o["S"])) if o["S"] != "-" else 10**9
            return s.screen.capture(esc="e" in o, trailing="N" in o, join="J" in o, back=back)
        if cmd == "resize-window":
            s.resize(int(o.get("x", s.screen.cols)), int(o.get("y", s.screen.rows)))
            return ""
        if cmd == "send-keys":
            if "X" in o:
                return ""  # a copy mode command: this host has no copy mode
            s.pty.write(self.keys(s, rest, "l" in o).encode())
            return ""
        raise ValueError(f"unknown command: {cmd}")

    @staticmethod
    def keys(s: Session, words: list[str], literal: bool) -> str:
        out = ""
        for w in words:
            if literal:
                out += w
            elif w in _KEYS:
                out += _KEYS[w]
            elif w in _ARROWS:
                out += ("\x1bO" if "keypad_cursor" in s.screen.modes else "\x1b[") + _ARROWS[w]
            elif len(w) == 3 and w[:2] == "C-":
                out += "\x00" if w[2] in "@ " else chr(ord(w[2].upper()) & 0x1F)
            elif len(w) == 3 and w[:2] == "M-":
                out += "\x1b" + w[2]
            else:
                out += w
        return out

    def _new(self, o: dict, argv: list[str], msg: dict) -> str:
        name = o.get("s") or f"{self.count}"
        if not NAME.fullmatch(name):
            raise ValueError(f"bad session name: {name}")
        if name in self.sessions:
            raise ValueError(f"duplicate session: {name}")
        if not argv:
            raise ValueError("new-session needs the program to run")
        # a terminal's size lives in its pty: a COLUMNS/LINES from the caller (GitHub's runners set 80x24)
        # would win over it in most programs and stay stale after every resize, so the helper never gets them
        # (ORCH-2554)
        env = {str(k): str(v) for k, v in (msg.get("env") or os.environ).items() if k not in SIZE_VARS}
        for pair in o.get("e", []):
            k, _, v = pair.partition("=")
            env[k] = v
        env.setdefault("TERM", "xterm-256color")
        cols, rows = int(o.get("x", 80)), int(o.get("y", 24))
        pty = conpty.spawn(argv, o.get("c") or msg.get("cwd") or None, env, cols, rows)
        s = Session(self, name, self.count, pty, cols, rows)
        self.count += 1
        self.sessions[name] = s
        self.had_session = True
        threading.Thread(target=s.pump, name=f"pty-{name}", daemon=True).start()
        return self.expand(o["F"], s) + "\n" if "P" in o and "F" in o else ""

    # ------------------------------------------------------------ watching

    def _block(self, text: str, ok: bool = True, flag: int = 1) -> bytes:
        self.blocks += 1
        head = f"{int(time.time())} {self.blocks} {flag}"
        return f"%begin {head}\n{text}{'%end' if ok else '%error'} {head}\n".encode()

    def _attach(self, conn: Connection, msg: dict) -> None:
        control = bool(msg.get("control"))
        with self.lock:
            try:
                s = self.find(msg.get("attach"))
            except ValueError as e:
                conn.send_bytes(b"e" + str(e).encode())
                return
            w = Watcher(conn, control, on_sent=self._leave_if_empty)
            if control:
                w.put(self._block("", flag=0))
            else:
                size = msg.get("size")
                if not msg.get("ro") and isinstance(size, list) and len(size) == 2:
                    s.resize(int(size[0]), int(size[1]))
                w.put(s.screen.replay(back=200).encode())
            s.watchers.append(w)
        try:
            while True:
                data = conn.recv_bytes()
                kind, body = data[:1], data[1:]
                if kind == b"l":  # a control client's command line; an empty one leaves
                    line = body.decode(errors="replace").strip()
                    if not line:
                        break
                    with self.lock:
                        try:
                            cmds = split_commands(shlex.split(line))
                        except ValueError as e:
                            w.put(self._block(f"{e}\n", ok=False))
                            continue
                        for c in cmds:
                            try:
                                w.put(self._block(self.command(c, {})))
                            except Exception as e:  # noqa: BLE001 - the error is this command's answer
                                w.put(self._block(f"{e}\n", ok=False))
                elif kind == b"i" and not control and not msg.get("ro"):
                    w.activity = time.time()
                    with self.lock:
                        if not s.gone:
                            s.pty.write(body)
                elif kind == b"r" and not control and not msg.get("ro"):
                    cols, rows = json.loads(body)
                    with self.lock:
                        if not s.gone:
                            s.resize(int(cols), int(rows))
                elif kind == b"q":
                    break
        except (OSError, EOFError, ValueError):
            pass
        finally:
            with self.lock:
                if w in s.watchers:
                    s.watchers.remove(w)
            w.put(None)
            time.sleep(0.2)  # its last lines go out before the connection closes


# ---------------------------------------------------------------- the command (what orch calls like tmux)


def _connect(name: str) -> Connection | None:
    """A connection to this name's host, or None: none runs, or what answers does not know the host's key
    (then nothing was sent to it)."""
    try:
        key = _read_key(name)
        if key is None:
            return None
        return Client(address(name), family=_family(), authkey=key)
    except (OSError, EOFError, AuthenticationError):
        return None


def _start_host(name: str) -> Connection | None:
    """Start this name's host (once) and wait until it answers. Only new-session calls this."""
    from orch import procs

    subprocess.Popen(
        [*SELF, "--serve", name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **procs.background_popen_kwargs(),
    )
    end = time.monotonic() + CONNECT_WAIT
    while time.monotonic() < end:
        conn = _connect(name)
        if conn is not None:
            return conn
        time.sleep(0.05)
    return None


def _write(stream, text: str) -> None:
    buf = getattr(stream, "buffer", None)
    if buf is not None:
        buf.write(text.encode("utf-8"))
        buf.flush()
    else:
        stream.write(text)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--serve"] and len(args) == 2 and NAME.fullmatch(args[1]):
        return Host(args[1]).serve()
    name, control = None, False
    while args and args[0] in ("-L", "-C"):
        if args[0] == "-C":
            control = True
            args = args[1:]
        else:
            name, args = (args[1] if len(args) > 1 else None), args[2:]
    if not name or not NAME.fullmatch(name) or not args:
        _write(sys.stderr, "usage: orch.ptyhost -L <name> <command> ...\n")
        return 1
    if args[0] in ("attach", "attach-session"):
        return _attach_client(name, args, control)
    conn = _connect(name)
    if conn is None and args[0] == "new-session":
        conn = _start_host(name)
    if conn is None:
        _write(sys.stderr, f"no terminal host running for {name}\n")
        return 1
    msg: dict = {"argv": args}
    if args[0] == "new-session":
        msg.update(env=dict(os.environ), cwd=os.getcwd())
    try:
        _send(conn, msg)
        got = _recv(conn)
    except (OSError, EOFError, ValueError):
        _write(sys.stderr, "the terminal host did not answer\n")
        return 1
    _write(sys.stdout, got.get("out", ""))
    _write(sys.stderr, got.get("err", ""))
    return int(got.get("rc", 1))


def _attach_client(name: str, args: list[str], control: bool) -> int:
    target, ro, i = None, False, 1
    while i < len(args):
        if args[i] == "-t" and i + 1 < len(args):
            target, i = args[i + 1], i + 1
        elif args[i] == "-r":
            ro = True
        elif args[i] == "-f":
            i += 1  # client flags (ignore-size): a control client never sizes the window here anyway
        i += 1
    conn = _connect(name)
    if conn is None:
        _write(sys.stderr, f"no terminal host running for {name}\n")
        return 1
    out = sys.stdout.buffer
    if control:
        _send(conn, {"attach": target, "control": True})

        def lines() -> None:
            try:
                for raw in iter(sys.stdin.buffer.readline, b""):
                    conn.send_bytes(b"l" + raw)
                conn.send_bytes(b"l")
            except (OSError, ValueError):
                pass

        threading.Thread(target=lines, daemon=True).start()
        rc = _relay(conn, out)
        out.flush()
        os._exit(rc)  # the thread above may still wait for a line: a normal exit would trip over it
    from orch import ptytty

    return ptytty.attach(conn, target, ro, _relay)


def _relay(conn: Connection, out) -> int:
    """Write what the host sends until the session ends or this client left."""
    try:
        while True:
            data = conn.recv_bytes()
            if data[:1] == b"o":
                out.write(data[1:])
                out.flush()
            elif data[:1] == b"e":
                _write(sys.stderr, data[1:].decode(errors="replace") + "\n")
                return 1
            else:
                return 0
    except (OSError, EOFError, ValueError):
        return 0


if __name__ == "__main__":
    sys.exit(main())
