"""install.ps1 points orch at uv's real Python folder, never at uv's minor-version link (ORCH-3629).

A standard user's link is untrusted for programs started over SSH on Windows 11 (os error 448): uv stops
at it and a Python reached through it cannot start. Checked by hand on the Windows VM; this guards the
script's shape."""

from pathlib import Path

PS = (Path(__file__).resolve().parents[2] / "install.ps1").read_text(encoding="utf-8")


def test_orch_is_installed_on_the_versioned_python_folder():
    assert "uv python install $pyRequest" in PS
    assert '--python (Join-Path $pyHome.FullName "python.exe")' in PS
    # the link folder itself is never the --python
    assert '--python", "cpython-3.13-windows-x86_64-none"' not in PS
    assert "-not $_.LinkType" in PS


def test_only_a_link_this_window_cannot_use_is_taken_away():
    assert '$link.LinkType -and -not (Test-Path -LiteralPath (Join-Path $pyLink "python.exe"))' in PS
    assert "[IO.Directory]::Delete($pyLink)" in PS
    assert "Remove-Item" not in PS.split("$pyLink = ")[1].split("uv tool install")[0]


def test_a_448_failure_names_the_way_out():
    assert "os error 448" in PS and "instead of over SSH" in PS


# ORCH-4107: a blocked orch.exe is found by the installer; plain orch then starts orch's own Python
INSTALL = PS


def test_a_blocked_exe_is_found_and_plain_orch_goes_through_python():
    assert "try { $null = & $orchExe --version 2>&1" in INSTALL and "$exeBlocked = $true" in INSTALL
    assert '$shim = if ($shimDir) { Join-Path $shimDir "orch.cmd" }' in INSTALL
    assert "-I -P -m orch %*" in INSTALL  # no code from the current folder, every argument passed on
    assert "$orchRun = if ($exeBlocked -and $shim) { $shim } else { $orchExe }" in INSTALL
    assert "& $orchRun update --after-install" in INSTALL and "& $orchExe update" not in INSTALL
    # the shim folder goes first on the person's own Path and in this window, and away once the exe starts
    assert "Set-UserPath $shimDir -Front" in INSTALL and "Set-WindowPath $shimDir -Front" in INSTALL
    assert "Set-UserPath $shimDir -Remove" in INSTALL and "Remove-Item -LiteralPath $shim -Force" in INSTALL
    assert (
        "$null = & $shim --version" in INSTALL
    )  # the orch.cmd itself must start before anything says it works


def test_the_users_path_keeps_its_variables():
    assert "DoNotExpandEnvironmentNames" in INSTALL and "RegistryValueKind]::ExpandString" in INSTALL
    assert '.Replace("%", "%%")' in INSTALL


def test_the_installer_never_needs_admin():
    for word in ("RunAs", "Set-ExecutionPolicy", "HKLM:", '"Machine")', "Start-Process", "LocalMachine"):
        assert word not in INSTALL, word
    assert INSTALL.count('.SetValue("Path"') == 1 and "[Microsoft.Win32.Registry]::CurrentUser" in INSTALL
    assert all('"User")' in line for line in INSTALL.splitlines() if "SetEnvironmentVariable(" in line)


def test_the_blocked_message_says_it_is_safe_in_plain_words():
    assert "orch does not need it: plain orch now starts the same orch through its own Python" in INSTALL
    assert "This way is safe: it needs no admin rights" in INSTALL


def test_a_good_install_shows_no_uv_error_line():
    # ORCH-4183 (r12 #31): uv's output is held back and shown only when the Python is not in place or uv was happy
    assert "$pyOut = & uv python install $pyRequest 2>&1" in PS
    assert "if (-not $pyHome -or $pyExit -eq 0) { $pyOut" in PS
