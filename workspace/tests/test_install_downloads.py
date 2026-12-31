"""ORCH-6496: every download of install.sh and install.ps1 waits out a short outage, says so, and takes a 404
at once. Both ask a real server on this computer; the pauses are only counted."""

import http.server
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SH = (ROOT / "install.sh").read_text(encoding="utf-8")
PS = (ROOT / "install.ps1").read_text(encoding="utf-8")
posix = pytest.mark.skipif(os.name == "nt", reason="install.sh is a POSIX shell script")


@pytest.fixture
def host():
    """A server that gives the answers in `host.answers` one after the other, the last one for ever. 0: it
    drops the connection without an answer."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            srv.asked += 1
            code = srv.answers.pop(0) if len(srv.answers) > 1 else srv.answers[0]
            if code:
                self.send_response(code)
                self.send_header("Content-Length", "4")
                self.end_headers()
                self.wfile.write(b"body")
            self.close_connection = True

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.asked, srv.answers = 0, [200]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    t.join()


def _sh(tmp_path, script: str, path=""):
    part = SH.split("# fetch-begin", 1)[1].split("# fetch-end", 1)[0]
    pauses = f'sleep() {{ echo "$1" >> "{tmp_path}/pauses"; }}\n'
    r = subprocess.run(
        ["sh", "-c", f"set -eu\n#{part}\n{pauses}{script}\necho went-on"],
        env={"PATH": f"{path}/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path)},
        capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    f = tmp_path / "pauses"
    return r, [int(n) for n in f.read_text().split()] if f.exists() else []


@posix
@pytest.mark.parametrize(
    "answers, code, pauses",
    [
        ([200], "200", []),
        ([404], "404", []),
        ([403], "403", []),
        ([503, 200], "200", [2]),
        ([429, 520, 0, 200], "200", [2, 4, 8]),
        ([503], "503", [2, 4, 8, 16, 32, 64]),
        ([503, 404], "404", [2]),
    ],
    ids=str,
)
def test_install_sh_asks_again_only_when_it_can_help(tmp_path, host, answers, code, pauses):
    host.answers = list(answers)
    out = tmp_path / "out"
    r, waited = _sh(tmp_path, f'fetch "http://127.0.0.1:{host.server_port}/x" "{out}"\necho "CODE=$CODE"')
    assert f"CODE={code}\nwent-on" in r.stdout, r.stderr
    assert waited == pauses and host.asked == len(pauses) + 1
    assert r.stderr.count("Trying again in") == len(pauses)
    if code == "200":
        assert out.read_text() == "body"


@posix
def test_install_sh_waits_out_a_lost_connection_too(tmp_path, host):
    port = host.server_port
    host.shutdown()
    host.server_close()  # nothing listens there any more
    r, waited = _sh(tmp_path, f'fetch "http://127.0.0.1:{port}/x" "{tmp_path}/out"\necho "CODE=$CODE"')
    assert "CODE=000" in r.stdout and waited == [2, 4, 8, 16, 32, 64], r.stderr
    assert "does not answer right now (answer 000)" in r.stderr


def _uv_setup(tmp_path, installer: str, code=200):
    """The uv part of install.sh; curl gives `installer` as uv's own installer."""
    (tmp_path / "installer").write_text(installer)
    curl = tmp_path / "curl"
    curl.write_text(
        '#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && '
        f'cp "{tmp_path}/installer" "$2"; shift; done\nprintf {code}\n'
    )
    curl.chmod(0o755)
    part = SH.split("# uv-begin", 1)[1].split("# uv-end", 1)[0]
    return _sh(tmp_path, f"#{part}", path=f"{tmp_path}:")


@posix
def test_install_sh_runs_uvs_installer_again_after_a_failed_download(tmp_path):
    once = f'[ -e "{tmp_path}/n" ] || {{ : > "{tmp_path}/n"; echo "failed to download x" >&2; exit 1; }}\n'
    r, waited = _uv_setup(tmp_path, once + "echo uv-set-up\n")
    assert r.returncode == 0 and r.stdout.split() == ["uv-set-up", "went-on"], r.stderr
    assert waited == [2] and "uv could not be downloaded right now. Trying again in 2 seconds" in r.stderr
    assert not list(tmp_path.glob("tmp.*"))


@posix
@pytest.mark.parametrize(
    "says",
    ["curl: (22) The requested URL returned error: 404\nfailed to download x", "no such platform"],
    ids=["a 404", "another fault"],
)
def test_install_sh_does_not_repeat_what_can_not_help(tmp_path, says):
    r, waited = _uv_setup(tmp_path, f"echo '{says}' >&2; exit 1\n")
    assert r.returncode == 1 and "stopped while setting up uv" in r.stderr and says in r.stderr
    assert waited == [] and "went-on" not in r.stdout


def _ps(tmp_path, body: str) -> str:
    pwsh = shutil.which("pwsh")
    if not pwsh:
        pytest.skip("needs PowerShell 7 (pwsh)")
    get = "function Get-Download" + PS.split("function Get-Download", 1)[1].split("\n}\n", 1)[0] + "\n}\n"
    f = tmp_path / "part.ps1"
    pauses = "$script:waits = @()\nfunction Start-Sleep { param($Seconds) $script:waits += $Seconds }\n"
    end = "\nWrite-Host \"waits=$($script:waits -join ',')\"\n"
    f.write_text(pauses + get + body + end, encoding="utf-8")
    r = subprocess.run([pwsh, "-NoProfile", "-File", str(f)], capture_output=True, text=True, timeout=120)
    return r.stdout + r.stderr


@pytest.mark.parametrize(
    "answers, code, pauses",
    [
        ([200], "body", ""),
        ([404], "404", ""),
        ([403], "403", ""),
        ([429, 520, 200], "body", "2,4"),
        ([503], "503", "2,4,8,16,32,64"),
    ],
    ids=str,
)
def test_install_ps1_asks_again_only_when_it_can_help(tmp_path, host, answers, code, pauses):
    host.answers = list(answers)
    out = _ps(
        tmp_path,
        f'try {{ $got = Get-Download "http://127.0.0.1:{host.server_port}/x" }}\n'
        "catch { $got = [int]$_.Exception.Response.StatusCode }\n"
        'Write-Host "got=$got"\n',
    )
    assert f"got={code}\n" in out.replace("\r\n", "\n") and f"waits={pauses}\n" in out.replace(
        "\r\n", "\n"
    ), out
    assert out.count("Trying again in") == host.asked - 1 == len([p for p in pauses.split(",") if p])


def test_install_ps1_waits_out_a_lost_connection_too(tmp_path, host):
    port = host.server_port
    host.shutdown()
    host.server_close()  # nothing listens there any more
    ask = f'Get-Download "http://127.0.0.1:{port}/x"'
    out = _ps(tmp_path, f'try {{ {ask} }} catch {{ Write-Host "gave up" }}\n')
    assert "gave up" in out and "waits=2,4,8,16,32,64" in out, out


@pytest.mark.parametrize(
    "says, pauses, installs",
    [
        ("failed to download from x (503)", "2", True),
        ("failed to download from x (404) Not Found", "", False),
        ("another fault", "", False),
    ],
)
def test_install_ps1_runs_uvs_installer_again_only_after_an_outage(tmp_path, says, pauses, installs):
    part = PS.split("# uv's own downloads", 1)[1].split("$repo = if", 1)[0]
    out = _ps(
        tmp_path,
        "function Invoke-RestMethod { 'the installer' }\n$script:n = 0\n"
        "function Get-Command { }\n"
        "function powershell { $script:n++; if ($script:n -gt 1) { $global:LASTEXITCODE = 0; 'done' }"
        f" else {{ $global:LASTEXITCODE = 1; '{says}' }} }}\n"
        f'try {{\n#{part}\n}} catch {{ Write-Host "THROWN $($_.Exception.Message)" }}\n',
    ).replace("\r\n", "\n")
    assert f"waits={pauses}\n" in out and says in out, out
    assert ("THROWN orch install stopped while setting up uv" in out) is not installs, out


def test_uv_itself_tries_longer_and_the_window_stays_as_it_was():
    assert 'UV_HTTP_RETRIES="${UV_HTTP_RETRIES:-7}"\nexport UV_HTTP_RETRIES' in SH
    assert 'if (-not $uvRetries) { $env:UV_HTTP_RETRIES = "7" }' in PS
    assert "$env:UV_HTTP_RETRIES = $uvRetries" in PS.split("} finally {")[-1]


def test_no_download_goes_past_the_one_that_tries_again():
    code = [ln for ln in SH.splitlines() if not ln.lstrip().startswith("#")]
    assert sum("curl " in ln for ln in code) == 1
    assert sum("Invoke-RestMethod" in ln for ln in PS.splitlines()) == 1
    assert "irm https" not in PS
