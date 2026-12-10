"""install.ps1 points orch at uv's real Python folder, never at uv's minor-version link (ORCH-3629).

A standard user's link is untrusted for programs started over SSH on Windows 11 (os error 448): uv stops at it and
a Python reached through it cannot start. Checked by hand on the Windows VM; this guards the script's shape."""

from pathlib import Path

PS = (Path(__file__).resolve().parents[2] / "install.ps1").read_text(encoding="utf-8")


def test_orch_is_installed_on_the_versioned_python_folder():
    assert 'uv python install $pyRequest' in PS
    assert '--python (Join-Path $pyHome.FullName "python.exe")' in PS
    # the link folder itself is never the --python
    assert '--python", "cpython-3.13-windows-x86_64-none"' not in PS
    assert "-not $_.LinkType" in PS


def test_only_a_link_this_window_cannot_use_is_taken_away():
    assert "$link.LinkType -and -not (Test-Path -LiteralPath (Join-Path $pyLink \"python.exe\"))" in PS
    assert "[IO.Directory]::Delete($pyLink)" in PS
    assert "Remove-Item" not in PS.split("$pyLink = ")[1].split("uv tool install")[0]


def test_a_448_failure_names_the_way_out():
    assert "os error 448" in PS and "instead of over SSH" in PS
