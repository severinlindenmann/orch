"""ORCH-5187: install.sh, install.ps1 and `orch update` take orch's packages at the versions CI tested,
and the publish onboarding script keeps the workspace token off every command line."""

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from orch import addons, addons_tested
from orch.errors import Refused

ROOT = Path(__file__).resolve().parents[2]
LIST = ROOT / "workspace" / "tested-versions.txt"
FETCH = addons_tested._fetch_tested  # the real one; conftest replaces it in every test
SRC = "https://github.com/a/b"
posix = pytest.mark.skipif(os.name == "nt", reason="a POSIX shell script")


def _script():
    s = importlib.util.spec_from_file_location("tested_versions", ROOT / "scripts" / "tested_versions.py")
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


def test_the_list_matches_the_lock_files():
    text = LIST.read_text(encoding="utf-8")
    assert text == _script().text(), "run: python scripts/tested_versions.py"
    assert "cryptography==" in text and "hatchling==" in text
    assert all(addons_tested._TESTED_LINE.fullmatch(ln) for ln in text.splitlines())


def test_the_core_wins_and_an_undecided_package_is_left_out(tmp_path):
    def lock(folder, *pkgs):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "uv.lock").write_text(
            "".join(
                f'[[package]]\nname = "{n}"\nversion = "{v}"\nsource = {{ registry = "x" }}\n'
                for n, v in pkgs
            )
        )

    lock("workspace", ("both", "1.0"))
    lock("workspace-addons/one", ("both", "2.0"), ("only", "3.0"), ("split", "1"))
    lock("workspace-addons/two", ("split", "2"))
    assert _script().text(tmp_path).splitlines()[1:] == ["both==1.0", "only==3.0"]


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setattr(addons, "repo", lambda: SRC)
    monkeypatch.setattr(addons, "ref", lambda: "main")
    monkeypatch.setattr(addons, "_is_local", lambda r: False)
    monkeypatch.setattr(addons_tested, "_fetch_tested", lambda r, at: "pillow==1.0\n")
    monkeypatch.setattr(addons_tested, "_uv_holds_versions", lambda: True)


BUILT_IN = {"name": "focus", "source": "built-in", "version": "0"}


def test_an_update_hands_the_list_to_uv(source):
    args = addons._tool_args([BUILT_IN])
    f = args[args.index("--constraints") + 1]
    assert args[args.index("--build-constraints") + 1] == f
    assert Path(f).read_text() == "pillow==1.0\n" and Path(f).parent == addons.home()


def test_an_addon_from_elsewhere_or_an_old_uv_still_updates(source, monkeypatch, capsys):
    assert addons_tested._tested_flags([{"name": "mine", "source": "/x/mine"}]) == []
    assert "mine is not part of orch" in capsys.readouterr().out
    monkeypatch.setattr(addons_tested, "_uv_holds_versions", lambda: False)
    assert addons_tested._tested_flags([BUILT_IN]) == []
    assert "too old" in capsys.readouterr().out


def test_an_orch_without_a_list_has_none_and_no_answer_is_refused(monkeypatch):
    asked = []

    def answer(what):
        def urlopen(url, timeout):
            asked.append(url)
            raise what

        monkeypatch.setattr("urllib.request.urlopen", urlopen)

    waits = []
    monkeypatch.setattr(addons_tested.time, "sleep", waits.append)
    answer(HTTPError("u", 404, "no", {}, None))
    assert FETCH(SRC, "main") is None
    assert asked == ["https://raw.githubusercontent.com/a/b/main/workspace/tested-versions.txt"]
    assert FETCH("https://git.example/a/b", "main") is None and len(asked) == 1
    for bad in (URLError("off"), HTTPError("u", 503, "busy", {}, None)):
        answer(bad)
        waits.clear()
        with pytest.raises(Refused, match="nothing was changed"):
            FETCH(SRC, "main")
        assert waits == [2, 4, 8, 16, 32]  # as install.ps1: waits out a short outage of the host


def _install_part(tmp_path, code, helps="--build-constraints", body="pillow==1.0"):
    """The part of install.sh between tested-begin and tested-end, with a fake curl and uv."""
    part = (
        (ROOT / "install.sh").read_text(encoding="utf-8").split("# tested-begin")[1].split("# tested-end")[0]
    )
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    log = tmp_path / "log"
    (bin_ / "curl").write_text(
        '#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && echo "BODY" > "$2"; shift; done\n'.replace(
            "BODY", body
        )
        + f"printf {code}\n"
    )
    (bin_ / "uv").write_text(
        f'#!/bin/sh\nif [ "$3" = --help ]; then echo "{helps}"; exit 0; fi\necho "$*" >> "{log}"\n'
        f'while [ $# -gt 0 ]; do [ "$1" = --constraints ] && cat "$2" >> "{log}"; shift; done\nexit 0\n'
    )
    for f in bin_.iterdir():
        f.chmod(0o755)
    script = f"set -eu\nREPO={SRC}\nR=$REPO\nREF=main\nSPEC=spec\n#{part}\necho went-on\n"
    r = subprocess.run(
        ["sh", "-c", script],
        env={"PATH": f"{bin_}:/usr/bin:/bin", "TMPDIR": str(tmp_path)},
        cwd=tmp_path, capture_output=True, text=True,
    )  # fmt: skip
    return r, log.read_text() if log.exists() else ""


@posix
def test_install_sh_uses_the_list(tmp_path):
    r, log = _install_part(tmp_path, 200)
    assert r.returncode == 0 and "went-on" in r.stdout, r.stderr
    assert "--build-constraints" in log and "pillow==1.0" in log and "Note:" not in r.stdout


@posix
@pytest.mark.parametrize("code, helps", [(404, "--build-constraints"), (200, "an older uv")])
def test_install_sh_without_a_list_or_with_an_old_uv_says_so_and_goes_on(tmp_path, code, helps):
    r, log = _install_part(tmp_path, code, helps)
    assert r.returncode == 0 and "Note: no list" in r.stdout, r.stderr
    assert "--constraints" not in log and "tool install" in log


@posix
@pytest.mark.parametrize("code, body", [(503, "busy"), (200, "<html>Sign in</html>")])
def test_install_sh_stops_when_the_list_can_not_be_downloaded(tmp_path, code, body):
    r, log = _install_part(tmp_path, code, body=body)
    assert r.returncode == 1 and "tested package versions could not be downloaded" in r.stderr and not log


def test_install_ps1_hands_the_list_to_uv(tmp_path):
    pwsh = shutil.which("pwsh")
    text = (ROOT / "install.ps1").read_text(encoding="utf-8")
    assert "/$ref/workspace/tested-versions.txt" in text
    if not pwsh:
        pytest.skip("needs PowerShell 7 (pwsh)")
    part = text.split("$tested = $null", 1)[1].split("if ($LASTEXITCODE -ne 0)")[0]
    stub = (
        "$repo = 'https://github.com/a/b'; $r = $repo; $ref = 'main'; $spec = 'spec'\n"
        "$pyHome = [pscustomobject]@{ FullName = 'py' }\n"
        'function Invoke-RestMethod { param($Uri) "pillow==1.0`n" }\n'
        "function uv { if ($args -contains '--help') { '--build-constraints' } else { \"CALL $args\";"
        " Get-Content $args[$args.IndexOf('--constraints') + 1] } }\n"
    )
    f = tmp_path / "part.ps1"
    f.write_text(stub + "$tested = $null" + part, encoding="utf-8")
    r = subprocess.run([pwsh, "-NoProfile", "-File", str(f)], capture_output=True, text=True, timeout=120)
    assert "--build-constraints" in r.stdout and "pillow==1.0" in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("fails, installs", [(5, True), (99, False)])
def test_install_ps1_waits_out_a_short_download_outage(tmp_path, fails, installs):
    """raw.githubusercontent.com answered 503 for more than a few seconds: the install stopped (ORCH-6359)."""
    pwsh = shutil.which("pwsh")
    if not pwsh:
        pytest.skip("needs PowerShell 7 (pwsh)")
    text = (ROOT / "install.ps1").read_text(encoding="utf-8")
    part = text.split("$tested = $null", 1)[1].split("if ($LASTEXITCODE -ne 0)")[0]
    stub = (
        "$repo = 'https://github.com/a/b'; $r = $repo; $ref = 'main'; $spec = 'spec'\n"
        "$pyHome = [pscustomobject]@{ FullName = 'py' }\n"
        "$script:asked = 0; $script:waited = 0\n"
        "function Start-Sleep { param($Seconds) $script:waited += $Seconds }\n"
        "function Invoke-RestMethod { param($Uri) $script:asked++;"
        f" if ($script:asked -le {fails}) {{ throw '503 Server Unavailable' }}; \"pillow==1.0`n\" }}\n"
        "function uv { if ($args -contains '--help') { '--build-constraints' } else { \"CALL $args\" } }\n"
    )
    f = tmp_path / "part.ps1"
    f.write_text(
        stub + "try { $tested = $null" + part + '} finally { Write-Host "asked=$asked waited=$waited" }\n',
        encoding="utf-8",
    )
    r = subprocess.run([pwsh, "-NoProfile", "-File", str(f)], capture_output=True, text=True, timeout=120)
    out = r.stdout + r.stderr
    assert "asked=6 waited=62" in out, out
    assert ("--build-constraints" in out) is installs, out
    assert ("orch install stopped" in out) is not installs, out  # PowerShell wraps the rest of the line


@posix
def test_publish_onboarding_hands_the_token_over_on_standard_input(tmp_path):
    log = tmp_path / "log"
    orch = tmp_path / "orch"
    orch.write_text(
        f'#!/bin/sh\nexec >> "{log}"\necho "args: $*"\n[ "$2" = connect ] && sed "s/^/stdin: /"\nexit 0\n'
    )
    orch.chmod(0o755)
    r = subprocess.run(
        ["sh", str(ROOT / "publish/onboarding/onboarding.sh"), "--workspace", "ws_a"],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin", "ORCH_PUBLISH_TOKEN": "orp_secret"},
        cwd=tmp_path, capture_output=True, text=True, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    lines = log.read_text().splitlines()
    assert "stdin: orp_secret" in lines
    assert not [ln for ln in lines if ln.startswith("args:") and "orp_" in ln]


@posix
@pytest.mark.parametrize("sh", ["sh", "dash"])
@pytest.mark.parametrize("server", ["publish", "relay"])
def test_onboarding_without_a_terminal_says_what_is_missing(tmp_path, server, sh):
    if not shutil.which(sh):
        pytest.skip(f"no {sh}")
    r = subprocess.run(
        [sh, str(ROOT / server / "onboarding/onboarding.sh"), "--workspace", "ws_a"],
        env={"PATH": "/usr/bin:/bin"}, cwd=tmp_path, capture_output=True, text=True,
        stdin=subprocess.DEVNULL, start_new_session=True,
    )  # fmt: skip
    assert r.returncode == 2 and "No token given" in r.stderr
