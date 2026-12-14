"""ORCH-3834: a failed push or fetch is not always 'offline'. Wrong sign-in, a missing repository, a push a rule
refused and a remote that took too long each get their own kind, status line and next step."""

import http.server
import shutil
import ssl
import subprocess
import sys
import threading

import pytest
from test_step import set_remote

from orch_sync import act, cli, history, loop, problems, repo, step, view

# Real git stderr (LC_ALL=C), one line set per kind, from the hosts people use.
SAMPLES = {
    "auth": [
        b"fatal: could not read Username for 'https://github.com': terminal prompts disabled\n",
        b"remote: Invalid username or token.\nfatal: Authentication failed for 'https://github.com/o/r.git/'\n",
        b"git@github.com: Permission denied (publickey).\nfatal: Could not read from remote repository.\n",
        b"fatal: unable to access 'https://h/r.git/': The requested URL returned error: 403\n",
        b"remote: HTTP Basic: Access denied\nfatal: Authentication failed for 'https://gitlab.com/o/r.git/'\n",
        b"Host key verification failed.\nfatal: Could not read from remote repository.\n",
    ],
    "not-found": [
        b"remote: Repository not found.\nfatal: repository 'https://github.com/o/missing.git/' not found\n",
        b"ERROR: Repository not found.\nfatal: Could not read from remote repository.\n",
        b"fatal: '/srv/x.git' does not appear to be a git repository\n",
        b"fatal: unable to access 'https://h/r.git/': The requested URL returned error: 404\n",
    ],
    "rejected": [
        b"remote: error: GH006: Protected branch update failed for refs/heads/orch-state.\n",
        b" ! [remote rejected] HEAD -> orch-state (pre-receive hook declined)\n",
    ],
    "offline": [
        b"fatal: unable to access 'https://h/r.git/': Could not resolve host: h\n",
        b"ssh: connect to host h port 22: Connection refused\nfatal: Could not read from remote repository.\n",
        b"fatal: unable to access 'https://127.0.0.1:9/r.git/': Failed to connect to 127.0.0.1 port 9\n",
        b"",
    ],
}


@pytest.mark.parametrize("kind,stderr", [(k, s) for k, lines in SAMPLES.items() for s in lines])
def test_classify_reads_git_stderr(kind, stderr):
    assert repo.classify(stderr) == kind


def test_every_kind_has_a_status_line_with_a_next_step_and_a_history_line():
    assert set(problems.KINDS) == {"offline", "timeout", "auth", "not-found", "rejected"}
    for p in problems.LIST.values():
        assert p.status and p.history and "git failed" not in p.status.lower()
    assert problems.status_line("offline") is None and problems.status_line("Too many files") is None
    assert (
        "sign in" in problems.status_line("auth").lower()
        and "address" in problems.status_line("not-found").lower()
    )


def failing(monkeypatch, verb, stderr=b"", code=128, raise_=None):
    """git answers `verb` (push, fetch, ls-remote) as a remote would; everything else runs for real."""
    real = subprocess.run

    def run(cmd, **kw):
        if verb in cmd:
            if raise_:
                raise raise_
            return subprocess.CompletedProcess(cmd, code, b"", stderr)
        return real(cmd, **kw)

    monkeypatch.setattr(repo.subprocess, "run", run)


def remote_on(root, monkeypatch, url="https://127.0.0.1:9/owner/private.git"):
    monkeypatch.setenv("ORCH_SYNC_REMOTE_PREVIEW", "1")
    assert set_remote(root, url) == 0
    (root / ".orch/tickets").mkdir(parents=True, exist_ok=True)


@pytest.mark.parametrize(
    "stderr,kind",
    [
        (SAMPLES["auth"][0], "auth"),
        (SAMPLES["not-found"][0], "not-found"),
        (SAMPLES["offline"][0], "offline"),
    ],
)
def test_fetch_failure_is_reported_by_kind_everywhere(root, monkeypatch, stderr, kind):
    remote_on(root, monkeypatch)
    failing(monkeypatch, "ls-remote", stderr)
    state = step.run_once(root, "test")
    assert state["last_error"] == kind
    settings = cli.DEFAULTS | cli.read(root, "settings")
    status = act.status(root, settings)
    assert status["shown"] == ("offline" if kind == "offline" else "problem")
    assert status["problem"] == problems.status_line(kind)
    page = view.build(root, settings)
    assert page["notice"] == view.clean(problems.status_line(kind) or view.STATE["offline"][0])
    assert history.read(root)[0] == {
        "at": history.read(root)[0]["at"],
        "ok": False,
        "text": problems.LIST[kind].history,
    }
    assert loop.Loop(root).delay(state, settings) == 60  # backed off like offline, never hammered


def test_push_refused_by_a_rule_is_rejected_not_offline(root, monkeypatch):
    remote_on(root, monkeypatch)
    real = subprocess.run
    porcelain = b"To https://h/r.git\n!\trefs/heads/x:refs/heads/orch-state\t[remote rejected] (protected branch hook declined)\nDone\n"

    def run(cmd, **kw):
        if "ls-remote" in cmd:
            return subprocess.CompletedProcess(cmd, 2, b"", b"")  # a new empty repository
        if "push" in cmd:
            return subprocess.CompletedProcess(cmd, 1, porcelain, b"")
        return real(cmd, **kw)

    monkeypatch.setattr(repo.subprocess, "run", run)
    (root / ".orch/tickets").mkdir(exist_ok=True)
    assert step.run_once(root, "test")["last_error"] == "rejected"
    assert "orch-state" in act.status(root, cli.DEFAULTS | cli.read(root, "settings"))["problem"]


def test_a_remote_that_takes_too_long_is_timeout(root, monkeypatch):
    remote_on(root, monkeypatch)
    failing(monkeypatch, "ls-remote", raise_=subprocess.TimeoutExpired("git", 60))
    state = step.run_once(root, "test")
    assert state["last_error"] == "timeout"
    status = act.status(root, cli.DEFAULTS | cli.read(root, "settings"))
    assert status["shown"] == "offline" and "too long" in status["problem"]


def test_status_line_says_the_next_step(root, monkeypatch, capsys):
    remote_on(root, monkeypatch)
    failing(monkeypatch, "ls-remote", SAMPLES["auth"][1])
    step.run_once(root, "test")
    capsys.readouterr()
    assert cli.main(["--dir", str(root), "status"]) == 0
    assert "Problem: " + problems.status_line("auth") in capsys.readouterr().out


# --- real git against a local https server: what a private repository without a login really answers


class _Answer(http.server.BaseHTTPRequestHandler):
    status = 401

    def do_GET(self):
        self.send_response(self.status)
        if self.status == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="git"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def https_remote(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("Git for Windows checks TLS with schannel, which ignores GIT_SSL_CAINFO")
    if not shutil.which("openssl"):
        pytest.skip("openssl is needed for the local https server")
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    made = subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        capture_output=True,
        check=False,
    )
    if made.returncode:
        pytest.skip("this openssl cannot make the test TLS key pair")
    servers = []

    def start(status):
        handler = type("Answer", (_Answer,), {"status": status})
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"https://127.0.0.1:{server.server_address[1]}/owner/private.git"

    for proxy in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(proxy, raising=False)
    monkeypatch.setenv("GIT_SSL_CAINFO", str(cert))  # passed on to git (repo.ENV_PASSED)
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("status,kind", [(401, "auth"), (404, "not-found")])
def test_real_git_private_or_missing_repository(root, monkeypatch, https_remote, status, kind):
    remote_on(root, monkeypatch, https_remote(status))
    state = step.run_once(root, "test")
    assert state["last_error"] == kind
    assert act.status(root, cli.DEFAULTS | cli.read(root, "settings"))["shown"] == "problem"


def test_a_pause_or_a_running_sync_keeps_its_own_line_over_an_old_problem(root, monkeypatch):
    remote_on(root, monkeypatch)
    failing(monkeypatch, "ls-remote", SAMPLES["auth"][0])
    step.run_once(root, "test")
    settings = cli.DEFAULTS | cli.read(root, "settings")
    monkeypatch.setattr(act, "_syncing", lambda r: True)
    status = act.status(root, settings)
    assert status["shown"] == "syncing" and status["problem"] is None
    assert "sign-in" not in str(view.build(root, settings).get("notice"))
