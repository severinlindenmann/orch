"""Sheets F (ORCH-3174): the travel budget walkthrough end to end, on a real publish server started here.

Optional, like workspace/tests/test_integration_publish.py: set ORCH_PUBLISH_BIN to a built orch-publish binary
(`cargo build --release` in publish/). The server runs on 127.0.0.1 with its data in the test's temp folder: a
throwaway server, never production. The orch CLI the add-on calls (`orch publish ...`, `orch ref add`) is this
repo's orch in a test home (ORCH_HOME in the temp folder). The publish server installs the shared sheet's engine
with `uv`, so uv and the network must be there.

Run (from workspace-addons/sheets, in an isolated home as AGENTS.md section 3 says):
    ORCH_PUBLISH_BIN=<repo>/publish/target/release/orch-publish \
        uv run --with cryptography --with jsonschema python -m pytest -q tests/test_e2e_publish.py

The walkthrough (draft ORCH-3163): a helper fills a travel budget on a ticket and draws its chart; the person shares
it; a partner opens the link, types a name and changes a cell; the helper reads that with --remote and writes back;
a view-only link can only look; new links close the old ones; the partner's change comes here with who made it;
stop sharing closes every link."""

import json
import os
import random
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

BIN = os.environ.get("ORCH_PUBLISH_BIN")
pytestmark = pytest.mark.skipif(not BIN, reason="set ORCH_PUBLISH_BIN to run against a real publish server")

SRC = Path(__file__).resolve().parents[3] / "workspace" / "src"


def free_port():
    for _ in range(50):
        p = random.randint(18000, 18999)
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise RuntimeError("no free port")


def call(url, key=None, body=None):
    """(status, parsed JSON or bytes) of one request to the shared sheet, the way the partner page sends it."""
    headers = {"Authorization": "Bearer " + key} if key else {}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw, code, ctype = r.read(), r.status, r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        raw, code, ctype = e.read(), e.code, e.headers.get("Content-Type", "")
    return code, (json.loads(raw) if "json" in ctype else raw)


def opened(link):
    """A partner's browser opening the link: publish redirects to the secret address; the key is after #k=."""
    base, _, key = link.partition("#k=")
    with urllib.request.urlopen(base, timeout=60) as r:
        return r.geturl(), key


def status_of(url):
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


@pytest.fixture
def server(tmp_path):
    if not Path(BIN).is_file():
        pytest.skip(f"ORCH_PUBLISH_BIN is not a file: {BIN}")
    port = free_port()
    aport = next(p for p in iter(free_port, None) if p != port)
    admin = "adm" + "x" * 40
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path / "pubhome"),
        "UV_CACHE_DIR": os.environ.get("UV_CACHE_DIR") or str(tmp_path / "uvcache"),
        "PUBLISH_DATA_DIR": str(tmp_path / "pubdata"),
        "PUBLISH_ADMIN_TOKEN": admin,
        "PUBLISH_LISTEN": f"127.0.0.1:{port}",
        "PUBLISH_ADMIN_LISTEN": f"127.0.0.1:{aport}",
        "PUBLISH_PUBLIC_URL": f"http://127.0.0.1:{port}",
    }
    (tmp_path / "pubhome").mkdir()
    log = open(tmp_path / "publish.log", "wb")  # noqa: SIM115 (closed in finally)
    proc = subprocess.Popen([BIN], env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            if proc.poll() is not None:
                break
            try:
                urllib.request.urlopen(base + "/health", timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        else:
            proc.kill()
            proc.wait(timeout=10)
        if proc.poll() is not None:
            log.flush()
            pytest.fail("the publish server did not start: " + (tmp_path / "publish.log").read_text()[-2000:])
        req = urllib.request.Request(
            f"http://127.0.0.1:{aport}/admin/api/workspaces",
            method="POST",
            data=json.dumps(
                {
                    "name": "Sheets e2e",
                    "description": "throwaway",
                    "tags": [],
                    "rights": {"files": True, "apps": True, "permanent": False, "public": False},
                }
            ).encode(),
            headers={"X-Orch-Admin": admin, "Content-Type": "application/json"},
        )
        ws = json.load(urllib.request.urlopen(req, timeout=10))
        yield {"base": base, "id": ws["id"], "token": ws["token"], "data": tmp_path / "pubdata"}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
        log.close()


@pytest.fixture
def orch(ws, monkeypatch):
    """This repo's orch as the `orch` the add-on calls, in a test home; returns a runner for the test's own calls."""
    # the test guard (conftest) gave this test a fake home with ORCH_HOME under it; the orch the add-on starts
    # takes that fake home as the account's home, like the guard does for orch in this process
    import pwd

    home = Path(os.environ["HOME"]).resolve()
    assert home != Path(pwd.getpwuid(os.getuid()).pw_dir).resolve(), "the test guard did not fake HOME"
    assert home.is_relative_to(Path(tempfile.gettempdir()).resolve())
    assert Path(os.environ["ORCH_HOME"]).resolve().is_relative_to(home)
    entry = home / "orch_entry.py"
    entry.write_text(
        f"import os, runpy, sys\nfrom pathlib import Path\nsys.path.insert(0, {str(SRC)!r})\n"
        "import orch.addons\norch.addons.real_home = lambda: Path(os.environ['HOME'])\nsys.argv[0] = 'orch'\n"
        "runpy.run_module('orch', run_name='__main__', alter_sys=True)\n"
    )
    wrapper = home / "orch"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{entry}" "$@"\n')
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("ORCH_BIN", str(wrapper))
    monkeypatch.setenv("ORCH_ROOT", str(ws))

    def run(*args, stdin=""):
        p = subprocess.run(
            [str(wrapper), *args],
            check=False,
            cwd=ws,
            capture_output=True,
            text=True,
            input=stdin,
            timeout=300,
        )
        assert p.returncode == 0, f"orch {' '.join(args)}: {p.stdout}\n{p.stderr}"
        return p.stdout

    # .orch exists from the ws fixture; init makes it a full workspace
    run("init", "--yes", "--no-starter", "--code", "TB")
    return run


@pytest.fixture
def cli(ws, capsys):
    from orch_sheets.cli import main

    def run(*argv):
        code = main(["--dir", str(ws), *argv, "--json"])
        out = capsys.readouterr().out
        return code, json.loads(out)

    return run


def test_travel_budget_walkthrough_on_a_real_publish_server(ws, server, orch, cli, tmp_path):
    # the workspace is connected to the throwaway publish server
    orch("addon", "add", "publish", "--yes")
    orch("publish", "connect", server["base"], "--workspace", server["id"], "--token", server["token"])
    ticket = json.loads(orch("ticket", "new", "Plan the trip budget", "--json"))
    tid = ticket.get("id") or ticket["ticket"]["id"]

    # 1. a helper fills the travel budget on its ticket and draws its chart
    code, out = cli("link", tid, "travel-budget")
    assert code == 0, out
    code, before = cli("range", "travel-budget", "A1:I7")
    assert code == 0 and before["cells"][0][0] == "Country"
    rev = before["revision"]
    code, out = cli("set", "travel-budget", "B3", "5", "--if-revision", str(rev), "--by", "agent:standin")
    assert code == 0, out
    code, out = cli(
        "chart",
        "travel-budget",
        "--kind",
        "bar",
        "--title",
        "Cost by country",
        "--labels",
        "A2:A6",
        "--values",
        "I2:I6",
        "--unit",
        "CHF",
    )
    assert code == 0, out
    png = tmp_path / "cost.png"
    code, out = cli("chart", "travel-budget", "cost-by-country", "--png", str(png))
    assert code == 0, out
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    # 2. the person shares it: a private link with the key after #, the ticket gets the address without the key
    code, shared = cli("share", "travel-budget")
    assert code == 0, shared
    link = shared["link"]
    assert link.startswith(server["base"] + "/a/") and "?token=" in link and "#k=" in link
    key_part = link.partition("#k=")[2]
    assert shared.get("ticket")
    refs = orch("ticket", "show", tid, "--json")
    assert f"/a/{shared['app']}/" in refs and key_part not in refs and "token=" not in refs
    assert key_part not in (ws / ".orch" / "addons" / "sheets" / "sheets.json").read_text()
    # the real server holds the keys only as the app's variables (app-env), never in the uploaded app
    code_files = [
        p
        for p in server["data"].rglob("*")
        if p.is_file() and not {".venv", "app-env", "logs"} & set(p.relative_to(server["data"]).parts)
    ]
    assert any(p.name == "main.py" for p in code_files)
    assert not any(key_part.encode() in p.read_bytes() for p in code_files)

    # 3. the partner opens the link, types a name once and changes a cell
    url, key = opened(link)
    assert "/~" in url
    code, sheet = call(url + "api/sheet", key)
    assert code == 200 and sheet["role"] == "edit" and sheet["rows"][0][0]["v"] == "Country"
    code, err = call(url + "api/set", key, {"cells": {"E3": "600"}, "rev": sheet["rev"]})
    assert code == 400 and "name" in err["error"]
    code, res = call(url + "api/set", key, {"cells": {"E3": "600"}, "rev": sheet["rev"], "name": "Mara"})
    assert code == 200 and res["changed"] == ["E3"], res
    # the partner page itself loads behind the secret address
    code, page = call(url)
    assert code == 200 and b"<html" in page.lower()

    # 4. the helper reads it with --remote; a local write is refused; a write from an old look is refused
    code, got = cli("get", "travel-budget", "E3", "--remote")
    assert code == 0 and got["value"] == 600 and got["revision"] == res["rev"], got
    code, err = cli("set", "travel-budget", "F3", "650")
    assert code == 2 and err["code"] == "shared"
    code, err = cli("set", "travel-budget", "F3", "650", "--remote", "--if-revision", str(sheet["rev"]))
    assert code == 2 and err["code"] == "conflict"
    code, wrote = cli("set", "travel-budget", "F3", "650", "--remote", "--if-revision", str(res["rev"]))
    assert code == 0 and wrote["changed"] == ["F3"], wrote

    # 5. a view-only link can look but never write
    code, view = cli("share", "travel-budget", "--view-only")
    assert code == 0 and view["can"] == "look", view
    vurl, vkey = opened(view["link"])
    code, vsheet = call(vurl + "api/sheet", vkey)
    assert code == 200 and vsheet["role"] == "view"
    code, _ = call(vurl + "api/set", vkey, {"cells": {"A1": "x"}, "rev": vsheet["rev"], "name": "Eve"})
    assert code in (401, 403)

    # 6. new links: every old one stops working, also at the secret address it led to
    code, fresh = cli("share", "travel-budget", "--reset")
    assert code == 0, fresh
    assert status_of(view["link"].partition("#")[0]) in (401, 403, 404)
    assert call(url + "api/sheet", key)[0] in (401, 403, 404)
    assert call(vurl + "api/sheet", vkey)[0] in (401, 403, 404)
    furl, fkey = opened(fresh["link"])
    code, fsheet = call(furl + "api/sheet", fkey)
    assert code == 200 and fsheet["rows"][2][4]["v"] in (600, "600")

    # 7. the partner's change comes here with the typed name
    code, pulled = cli("pull", "travel-budget")
    assert code == 0 and pulled["changes"] >= 1, pulled
    code, hist = cli("history", "travel-budget")
    assert code == 0
    assert any("Mara" in json.dumps(h) and h.get("ref") == "E3" for h in hist["changes"]), hist

    # 8. stop sharing: the shared copy comes back first, the app is gone, every link stops
    code, stopped = cli("unshare", "travel-budget")
    assert code == 0 and stopped["stopped"] is True, stopped
    assert status_of(fresh["link"].partition("#")[0]) in (401, 403, 404)
    assert call(furl + "api/sheet", fkey)[0] in (401, 403, 404)
    assert shared["app"] not in orch("publish", "list", "--json")
    code, local = cli("range", "travel-budget", "E3:F3")
    assert code == 0 and local["cells"][0] == [600, 650], local
    code, out = cli("set", "travel-budget", "G3", "400")
    assert code == 0, out
