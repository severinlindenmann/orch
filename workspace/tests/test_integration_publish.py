"""Optional: runs the real orch-publish server binary. ORCH_PUBLISH_BIN=<path to the built binary>."""

import hashlib
import json
import os
import random
import shutil
import socket
import subprocess
import time
import urllib.request

import pytest
from conftest import turn_on

from orch import publish

BIN = os.environ.get("ORCH_PUBLISH_BIN")
pytestmark = pytest.mark.skipif(not BIN, reason="set ORCH_PUBLISH_BIN to run against the real server")


def free_port():
    for _ in range(50):
        p = random.randint(18000, 18999)
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise RuntimeError("no free port")


def test_file_roundtrip_against_real_server(proj, run, tmp_path):
    port, aport, admin = free_port(), free_port(), "adm" + "x" * 40
    env = {
        **os.environ,
        "PUBLISH_DATA_DIR": str(tmp_path / "data"),
        "PUBLISH_ADMIN_TOKEN": admin,
        "PUBLISH_LISTEN": f"127.0.0.1:{port}",
        "PUBLISH_ADMIN_LISTEN": f"127.0.0.1:{aport}",
        "PUBLISH_PUBLIC_URL": f"http://127.0.0.1:{port}",
    }
    proc = subprocess.Popen([BIN], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(50):
            try:
                urllib.request.urlopen(base + "/health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        req = urllib.request.Request(
            f"http://127.0.0.1:{aport}/admin/api/workspaces",
            method="POST",
            data=json.dumps(
                {
                    "name": "T",
                    "description": "t",
                    "tags": [],
                    "rights": {"files": True, "apps": True, "permanent": True, "public": False},
                }
            ).encode(),
            headers={"X-Orch-Admin": admin, "Content-Type": "application/json"},
        )
        ws = json.load(urllib.request.urlopen(req))
        turn_on(proj, "publish")
        assert run("publish", "connect", base, "--workspace", ws["id"], "--token", ws["token"])[0] == 0
        (proj / "r.txt").write_bytes(b"real server roundtrip")
        res = json.loads(run("publish", "file", "r.txt", "--json")[1])
        blob = urllib.request.urlopen(f"{base}/f/{res['id']}/blob").read()
        header, content = publish.decrypt(blob, publish.b64u_decode(res["link"].split("#k=")[1]))
        assert content == b"real server roundtrip" and header["name"] == "r.txt"
        assert run("publish", "delete", res["id"])[0] == 0
    finally:
        proc.terminate()
        proc.wait(timeout=10)


ENV_APP = """import os
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = ("ok" if self.path == "/health" else os.environ.get("API_TOKEN", "-")).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a): pass
HTTPServer((os.environ["HOST"], int(os.environ["PORT"])), H).serve_forever()
"""


def test_app_variables_against_real_server(proj, run, tmp_path, monkeypatch):
    """ORCH-2484: orch publish env set reaches the running app; list and the log never show the value."""
    import io
    import sys

    port, aport, admin = free_port(), free_port(), "adm" + "x" * 40
    data = tmp_path / "data"
    env = {
        **os.environ,
        "PUBLISH_DATA_DIR": str(data),
        "PUBLISH_ADMIN_TOKEN": admin,
        "PUBLISH_LISTEN": f"127.0.0.1:{port}",
        "PUBLISH_ADMIN_LISTEN": f"127.0.0.1:{aport}",
        "PUBLISH_PUBLIC_URL": f"http://127.0.0.1:{port}",
    }
    proc = subprocess.Popen([BIN], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(50):
            try:
                urllib.request.urlopen(base + "/health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        req = urllib.request.Request(
            f"http://127.0.0.1:{aport}/admin/api/workspaces",
            method="POST",
            data=json.dumps(
                {
                    "name": "T",
                    "description": "t",
                    "tags": [],
                    "rights": {"files": True, "apps": True, "permanent": True, "public": True},
                }
            ).encode(),
            headers={"X-Orch-Admin": admin, "Content-Type": "application/json"},
        )
        ws = json.load(urllib.request.urlopen(req))
        turn_on(proj, "publish")
        code, out, err = run("publish", "connect", base, "--workspace", ws["id"], "--token", ws["token"])
        assert code == 0, out + err
        app = proj / "envdemo"
        app.mkdir()
        (app / "app.toml").write_text(
            'name = "envdemo"\nstack = "python"\nstart = "python3 main.py"\nhealth = "/health"\n'
        )
        (app / "main.py").write_text(ENV_APP)
        code, out, err = run("publish", "app", "envdemo", "--no-auth")
        assert code == 0, out + err

        class Pipe(io.StringIO):
            def isatty(self):
                return False

        secret = "tok_" + "Q7w" * 8
        monkeypatch.setattr(sys, "stdin", Pipe(secret + "\n"))
        code, out, err = run("publish", "env", "set", "envdemo", "API_TOKEN")
        assert code == 0, out + err
        assert secret not in out + err
        assert urllib.request.urlopen(f"{base}/a/envdemo/").read().decode() == secret
        code, out, _ = run("publish", "env", "list", "envdemo", "--json")
        assert code == 0 and secret not in out and "API_TOKEN" in out
        log = (data / "logs" / "envdemo.log").read_text(errors="replace")
        assert secret not in log
        assert run("publish", "env", "unset", "envdemo", "API_TOKEN")[0] == 0
        assert urllib.request.urlopen(f"{base}/a/envdemo/").read().decode() == "-"
        assert run("publish", "delete", "envdemo")[0] == 0
        assert not (data / "app-env" / "envdemo.json").exists()
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_a_150_mb_plain_link_downloads_unchanged_with_curl(proj, run, tmp_path):
    """ORCH-5069: what a print shop does. Its end and the rights: publish/tests/rawfiles.rs."""
    curl = shutil.which("curl")
    if not curl:
        pytest.skip("needs curl")
    port, aport, admin = free_port(), free_port(), "adm" + "x" * 40
    env = {
        **os.environ,
        "PUBLISH_DATA_DIR": str(tmp_path / "data"),
        "PUBLISH_ADMIN_TOKEN": admin,
        "PUBLISH_LISTEN": f"127.0.0.1:{port}",
        "PUBLISH_ADMIN_LISTEN": f"127.0.0.1:{aport}",
        "PUBLISH_PUBLIC_URL": f"http://127.0.0.1:{port}",
    }
    base, log = f"http://127.0.0.1:{port}", tmp_path / "server.log"
    with log.open("wb") as fh:
        proc = subprocess.Popen([BIN], env=env, stdout=fh, stderr=fh)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(base + "/health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        req = urllib.request.Request(
            f"http://127.0.0.1:{aport}/admin/api/workspaces",
            method="POST",
            data=json.dumps({"name": "T", "rights": {"files": True, "raw": True}}).encode(),
            headers={"X-Orch-Admin": admin, "Content-Type": "application/json"},
        )
        ws = json.load(urllib.request.urlopen(req))
        turn_on(proj, "publish")
        assert run("publish", "connect", base, "--workspace", ws["id"], "--token", ws["token"])[0] == 0
        block = random.Random(5069).randbytes(1024 * 1024)
        want = hashlib.sha256()
        with (proj / "Buch 1.pdf").open("wb") as fh:
            for i in range(150):
                piece = i.to_bytes(4, "big") + block[4:]
                fh.write(piece)
                want.update(piece)
        code, out, err = run("publish", "file", "Buch 1.pdf", "--raw", "--hours", "1", "--yes", "--json")
        assert code == 0, out + err
        res = json.loads(out)
        assert res["link"].endswith("/Buch%201.pdf")
        got = tmp_path / "got"
        got.mkdir()

        def fetch(*args):
            return subprocess.run([curl, "-fsS", *args, res["link"]], cwd=got, capture_output=True)

        # the name comes from the address, as in the simplest script; the first 40 MB, then the rest
        assert fetch("-r", "0-41943039", "-o", "part.pdf").returncode == 0
        assert fetch("-C", "-", "-o", "part.pdf").returncode == 0
        assert fetch("-OJ").returncode == 0
        for name in ("part.pdf", "Buch 1.pdf"):
            assert hashlib.sha256((got / name).read_bytes()).hexdigest() == want.hexdigest(), name
        assert run("publish", "delete", res["id"])[0] == 0
        assert fetch("-o", "gone.pdf").returncode == 22, "stopped: 404"
        assert res["id"] not in log.read_text(), "the id is the link's secret: in no log"
    finally:
        proc.terminate()
        proc.wait(timeout=10)
