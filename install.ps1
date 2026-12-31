param([string]$InstallKind = "normal")
if ($env:ORCH_INSTALL_KIND -and $PSBoundParameters.Count -eq 0) { $InstallKind = $env:ORCH_INSTALL_KIND }
if ($InstallKind -notin @("normal","dev","test")) { throw "InstallKind must be normal, dev or test." }
# orch installer (Windows): installs uv if missing, then orch.
# ORCH_REPO / ORCH_REF override the source (default: GitHub main).
# To leave: `orch uninstall` in a project (your tickets stay), then `uv tool uninstall orch-workspace`.
# -InstallKind test|dev (given by the person running this installer) marks a test or dev install; default normal.
# Plain Python via uv is the whole install. No installer .exe or app is downloaded or required by orch itself.
# Works for a standard user: no admin rights, no git, no change to the execution policy.
# When a company rule blocks orch.exe, plain orch starts orch through its own Python (an orch.cmd of this user).
# Not "Stop": Windows PowerShell turns a native tool's stderr (uv's progress lines) into errors when the output is
# redirected, which would abort the install. Every native call is checked by its exit code instead.
$ErrorActionPreference = "Continue"
# One install at a time per user (ORCH-4182): two installs at once swapped orch's files under each other and left an
# orch.exe that printed a traceback. The lock is a file this user holds open exclusively (any window, any session,
# also over SSH); Windows frees it when this install ends or dies. A second install waits for the first.
$lockBase = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } elseif ($env:USERPROFILE) { $env:USERPROFILE } else { [IO.Path]::GetTempPath() }
$lockDir = Join-Path $lockBase "orch"
$lockFile = Join-Path $lockDir "install.lock"
$installLock = $null
$uvRetries = $env:UV_HTTP_RETRIES  # as it was: this window stays the person's
$lockEnd = (Get-Date).AddMinutes(10)
$lockTold = $false
while (-not $installLock) {
    try {
        New-Item -ItemType Directory -Force -Path $lockDir | Out-Null
        $installLock = [IO.File]::Open($lockFile, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    } catch [System.IO.IOException] {
        if ((Get-Date) -gt $lockEnd) {
            throw "Another orch install is still running for this user, and it did not end in 10 minutes. Next: wait for it to end (or close its window), then run the install line again."
        }
        if (-not $lockTold) { Write-Host "Another orch install is running for this user. Waiting for it to end (up to 10 minutes) ..."; $lockTold = $true }
        Start-Sleep -Seconds 2
    }
}
try {
# A background finish of orch (after an update) replaces the same files: not while it runs. Same marker as orch_entry.py.
$finishHome = if ($env:ORCH_HOME) { $env:ORCH_HOME } else { Join-Path $env:USERPROFILE ".orch-tool" }
$finishMark = Join-Path $finishHome "finish.updating"
if (Test-Path -LiteralPath $finishMark -PathType Leaf) {
    $markFile = Get-Item -LiteralPath $finishMark -Force
    $markPid = 0
    try { $markPid = [int](Get-Content -LiteralPath $finishMark -TotalCount 1 -ErrorAction Stop) } catch { $markPid = 0 }
    if ($markPid -gt 1 -and ((Get-Date) - $markFile.LastWriteTime).TotalSeconds -lt 2100 -and (Get-Process -Id $markPid -ErrorAction SilentlyContinue)) {
        throw "orch is still updating in the background (progress: $(Join-Path $finishHome 'finish.log')). Next: wait a few minutes for it to end, then run the install line again."
    }
}
# One download as text. A lost connection, 408, 429 and 5xx pass by themselves: it asks again after 2, 4, 8 ... 64
# seconds and says so (ORCH-6496). Any other answer, such as 404, or a site this computer does not trust counts at once.
function Get-Download([string]$url) {
    for ($wait = 2; ; $wait *= 2) {
        try { return [string](Invoke-RestMethod -Uri $url -ErrorAction Stop) }
        catch {
            $code = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
            $passes = $code -in @(0, 408, 429) -or $code -ge 500
            if (-not $passes -or "$($_.Exception.Status)" -eq "TrustFailure" -or $wait -gt 64) { throw }
            Write-Host "$(([Uri]$url).Host) does not answer right now ($($_.Exception.Message)). Trying again in $wait seconds ..."
            Start-Sleep -Seconds $wait
        }
    }
}
# uv's own downloads (Python, orch, its packages): 7 tries again, about 2 minutes, not 3 in a few seconds.
if (-not $uvRetries) { $env:UV_HTTP_RETRIES = "7" }
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Installing uv ..."
    $uvStop = "Next: install uv yourself from https://docs.astral.sh/uv/getting-started/installation/, then run the install line again in a new PowerShell window."
    $env:ORCH_UV_SETUP = [IO.Path]::GetTempFileName()
    try { [IO.File]::WriteAllText($env:ORCH_UV_SETUP, (Get-Download "https://astral.sh/uv/install.ps1")) }
    catch {
        Remove-Item -LiteralPath $env:ORCH_UV_SETUP -Force -ErrorAction SilentlyContinue
        throw "orch install stopped while setting up uv, the tool that installs orch (astral.sh: $($_.Exception.Message)). $uvStop"
    }
    # uv's installer downloads uv with one try per address. Only a failed download is tried again, never a 404.
    for ($wait = 2; ; $wait *= 2) {
        # A fresh Windows refuses scripts (execution policy Restricted); allow them for this one process only.
        $said = powershell -NoProfile -ExecutionPolicy Bypass -Command 'iex ([IO.File]::ReadAllText($env:ORCH_UV_SETUP))' 2>&1 | ForEach-Object { Write-Host $_; "$_" } | Out-String
        $uvExit = $LASTEXITCODE
        if ($uvExit -eq 0 -or $wait -gt 64 -or $said -notmatch "failed to download" -or $said -match "\(404\)") { break }
        Write-Host "uv could not be downloaded right now. Trying again in $wait seconds ..."
        Start-Sleep -Seconds $wait
    }
    Remove-Item -LiteralPath $env:ORCH_UV_SETUP -Force -ErrorAction SilentlyContinue
    $env:ORCH_UV_SETUP = $null
    # Name the step that stopped and one thing to try; uv's own messages stay above, its exit code stays in the text.
    if ($uvExit -ne 0) {
        throw "orch install stopped while setting up uv, the tool that installs orch (exit code $uvExit; its details are above). $uvStop"
    }
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
$repo = if ($env:ORCH_REPO) { $env:ORCH_REPO } else { "https://github.com/severinlindenmann/orch" }
$ref = if ($env:ORCH_REF) { $env:ORCH_REF } else { "main" }
$r = $repo -replace '\.git$',''
# A ref is a plain git ref name: in a zip URL a '../' or '#' could reach another repository or folder.
if ($ref -notmatch '\A[A-Za-z0-9._/-]+\z' -or $ref -match '\.\.' -or $ref -match '^[-/]' -or $ref -match '(\.lock|/)$') {
    throw "'$ref' is not a branch, tag or commit name (check ORCH_REF)."
}
if (-not (Test-Path $repo) -and $r -match '[\s"''#?]') { throw "'$r' is not a repository address (check ORCH_REPO)." }
if (Test-Path $repo) {
    $spec = Join-Path $repo "workspace"
} elseif ($r -like "https://github.com/*") {
    $spec = "$r/archive/$ref.zip#subdirectory=workspace"  # a zip download: no git needed
} else {
    $spec = "git+$r@$ref#subdirectory=workspace"
}
# orch runs on a uv-managed x64 Python 3.13 on every Windows: cryptography ships no ARM64 Windows build, and an x64
# Python runs it through Windows' built-in emulation there.
$pyRequest = "cpython-3.13-windows-x86_64-none"
# uv also makes a link folder (cpython-3.13-...) that points to the newest 3.13.x. A standard user's link is
# "untrusted" for programs started over SSH: Windows then refuses to go through it (os error 448), so uv stops
# and a Python reached through the link cannot start. orch is therefore pointed at the real 3.13.x folder.
# This exit code is not checked: uv may stop at the link after the Python itself is in place; the folder check
# below names the real failure.
# uv's lines are held back: when the Python is in place anyway, the link error is not shown as an "error:" line.
$pyOut = & uv python install $pyRequest 2>&1
$pyExit = $LASTEXITCODE
$pyRoot = (uv python dir)
$pyHome = $null
if ($pyRoot -and (Test-Path -LiteralPath $pyRoot)) {
    $pyHome = Get-ChildItem -LiteralPath $pyRoot -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^cpython-3\.13\.(\d+)-windows-x86_64-none$' -and -not $_.LinkType -and (Test-Path -LiteralPath (Join-Path $_.FullName "python.exe")) } |
        Sort-Object { [int]($_.Name -replace '^cpython-3\.13\.(\d+)-.*$', '$1') } -Descending | Select-Object -First 1
}
if (-not $pyHome -or $pyExit -eq 0) { $pyOut | ForEach-Object { Write-Host $_ } }
if (-not $pyHome) {
    throw "orch install stopped while installing Python with uv (exit code $pyExit; its details are above). Next: check the internet connection, then run the install line again."
}
if ($pyExit -ne 0) {
    Write-Host "Python is in place (uv could not make its shortcut folder over SSH, which orch does not need). The install goes on."
}
$pyLink = Join-Path $pyRoot $pyRequest
$link = Get-Item -LiteralPath $pyLink -Force -ErrorAction SilentlyContinue
# Only a link this window cannot go through is taken away (it is of no use here); Directory.Delete removes the
# link itself, never the Python it points to. A working link stays for the person's other uv projects.
if ($link -and $link.LinkType -and -not (Test-Path -LiteralPath (Join-Path $pyLink "python.exe"))) {
    [IO.Directory]::Delete($pyLink)
}
# orch's packages come at the versions orch was tested with, not the newest on PyPI (ORCH-5187). An older orch has no
# such list, and an older uv can not read it: then uv picks the versions, and one line says so.
$tested = $null
$testedTmp = $null
if (Test-Path $repo) {
    $local = Join-Path (Join-Path $repo "workspace") "tested-versions.txt"
    if (Test-Path -LiteralPath $local -PathType Leaf) { $tested = $local }
} elseif ($r -like "https://github.com/*") {
    $testedUrl = "https://raw.githubusercontent.com/" + $r.Substring("https://github.com/".Length) + "/$ref/workspace/tested-versions.txt"
    $testedTmp = [IO.Path]::GetTempFileName()
    try {
        $list = Get-Download $testedUrl
        # a sign-in page of a network answers too: only a real list counts
        if (@($list -split "`r?`n" | Where-Object { $_ -notmatch '^(#.*|[a-z0-9._-]+==[A-Za-z0-9.+!]+)?$' }).Count) { throw "the answer is not the list" }
        [IO.File]::WriteAllText($testedTmp, $list)
        $tested = $testedTmp
    } catch {
        if (-not ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 404)) {
            Remove-Item -LiteralPath $testedTmp -Force -ErrorAction SilentlyContinue
            throw "orch install stopped: the list of tested package versions could not be downloaded from raw.githubusercontent.com ($($_.Exception.Message)). Next: check the internet connection, then run the install line again."
        }
    }
}
if ($tested -and -not ((uv tool install --help 2>&1 | Out-String) -match "--build-constraints")) { $tested = $null }
$hold = @()
if ($tested) { $hold = @("--constraints", $tested, "--build-constraints", $tested) }
else { Write-Host "Note: no list of tested package versions could be used, so uv picks the newest ones." }
# Compiled now, not at the first start: a fresh PC compiled while the new dashboard built its first view (ORCH-6518).
# uv gives compiling 60 seconds, then takes the whole install back: a slow computer gets ten minutes (ORCH-6621).
$ownLimit = -not $env:UV_COMPILE_BYTECODE_TIMEOUT
if ($ownLimit) { $env:UV_COMPILE_BYTECODE_TIMEOUT = "600" }
uv tool install --reinstall --refresh --compile-bytecode @hold --python (Join-Path $pyHome.FullName "python.exe") $spec
if ($ownLimit) { Remove-Item Env:UV_COMPILE_BYTECODE_TIMEOUT }  # this window stays as it was
if ($testedTmp) { Remove-Item -LiteralPath $testedTmp -Force -ErrorAction SilentlyContinue }
if ($LASTEXITCODE -ne 0) {
    throw "orch install stopped while installing orch with uv (exit code $LASTEXITCODE; its details are above). Next: read uv's lines above for the reason, then run the install line again; if they say 'untrusted mount point' (os error 448), run it once in a PowerShell window on this computer's own screen instead of over SSH."
}
# The install record is written here, by this installer, into orch's own tool environment (no orch command does).
$toolDir = Join-Path (uv tool dir) "orch-workspace"
$record = [ordered]@{ kind = $InstallKind; root = (Resolve-Path $toolDir).Path; schema = "orch.install/1" } | ConvertTo-Json -Compress
[System.IO.File]::WriteAllText((Join-Path $toolDir "orch-install.json"), $record + "`n")
if ($InstallKind -ne "normal") { Write-Host "*** $($InstallKind.ToUpper()) INSTALL: this orch is marked as a $InstallKind install. ***" }
# uv's bin folder holds the orch just installed; UV_TOOL_BIN_DIR can move it away from ~\.local\bin.
$toolBin = (uv tool dir --bin)
if ($LASTEXITCODE -ne 0 -or -not $toolBin) { throw "uv tool dir failed" }
$orchExe = [IO.Path]::GetFullPath((Join-Path $toolBin "orch.exe"))
if (-not (Test-Path -LiteralPath $orchExe -PathType Leaf)) {
    throw "orch install stopped: uv finished, but $orchExe is missing. Next: run the install line again."
}
# The person's own Path (HKCU\Environment, no admin), read and written as Windows keeps it: entries such as
# %USERPROFILE%\... stay as they are (REG_EXPAND_SZ). -Front moves $dir to the front, -Remove takes it away; else $dir
# is added at the end when it is missing. Open windows learn of the change from the notice a user variable sends.
function Set-UserPath([string]$dir, [switch]$Front, [switch]$Remove) {
    $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey("Environment")
    try {
        $old = [string]$key.GetValue("Path", "", [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        $same = { param($e) [Environment]::ExpandEnvironmentVariables($e).TrimEnd("\") -ieq $dir.TrimEnd("\") }
        $parts = @($old -split ";" | Where-Object { $_ })
        if (-not $Front -and -not $Remove -and @($parts | Where-Object { & $same $_ }).Count) { return }
        $parts = @($parts | Where-Object { -not (& $same $_) })
        if ($Front) { $parts = @($dir) + $parts } elseif (-not $Remove) { $parts += $dir }
        $new = $parts -join ";"
        if ($new -eq $old) { return }
        $key.SetValue("Path", $new, [Microsoft.Win32.RegistryValueKind]::ExpandString)
    } finally { $key.Close() }
    [Environment]::SetEnvironmentVariable("ORCH_PATH_CHANGED", "1", "User")  # sends Windows' settings-changed notice
    [Environment]::SetEnvironmentVariable("ORCH_PATH_CHANGED", $null, "User")
}
# The same for this window, which an `irm | iex` install shares with the person.
function Set-WindowPath([string]$dir, [switch]$Front, [switch]$Remove) {
    $parts = @($env:Path -split ";" | Where-Object { $_ })
    $has = @($parts | Where-Object { $_.TrimEnd("\") -ieq $dir.TrimEnd("\") }).Count -gt 0
    if (-not $Front -and -not $Remove) { if (-not $has) { $env:Path = "$dir;$env:Path" }; return }
    $parts = @($parts | Where-Object { $_.TrimEnd("\") -ine $dir.TrimEnd("\") })
    if ($Front) { $parts = @($dir) + $parts }
    $env:Path = $parts -join ";"
}
# A company rule may block orch.exe (Marie-Josee, 14 Dec). orch itself is plain Python (ORCH-2138), so a blocked exe is
# found here and plain orch is pointed at orch's own Python instead: an orch.cmd in a folder of this user, put ahead
# of uv's folder on the user's own Path. A .cmd file runs under every execution policy; no admin, nothing else changes.
# When orch.exe starts again (the rule was lifted), that orch.cmd and its Path entry are taken away.
$toolPy = Join-Path $toolDir "Scripts\python.exe"
$exeBlocked = $false
try { $null = & $orchExe --version 2>&1; if ($LASTEXITCODE -ne 0) { $exeBlocked = $true } } catch { $exeBlocked = $true }
# Only Windows has LOCALAPPDATA and blocks an exe; elsewhere (the POSIX test stubs) none of this runs.
$shimDir = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA "orch\bin" } else { $null }
$shim = if ($shimDir) { Join-Path $shimDir "orch.cmd" } else { $null }
if ($exeBlocked -and $shim) {
    # -I -P: no PYTHON* variables, no code from the current folder (a planted orch.py there never runs). The path is
    # kept short and plain for cmd: %% for a literal %, then the user's own folders as cmd variables.
    $py = $toolPy.Replace("%", "%%")
    foreach ($v in @("LOCALAPPDATA", "APPDATA", "USERPROFILE")) {
        $base = [Environment]::GetEnvironmentVariable($v)
        if ($base -and $toolPy.StartsWith("$($base.TrimEnd('\'))\", [StringComparison]::OrdinalIgnoreCase)) {
            $py = "%$v%" + $toolPy.Substring($base.TrimEnd('\').Length).Replace("%", "%%"); break
        }
    }
    New-Item -ItemType Directory -Force -Path $shimDir | Out-Null
    $oem = [Text.Encoding]::GetEncoding([Globalization.CultureInfo]::CurrentCulture.TextInfo.OEMCodePage)
    [IO.File]::WriteAllText($shim, "@echo off`r`n`"$py`" -I -P -m orch %*`r`nexit /b %ERRORLEVEL%`r`n", $oem)
    $null = & $shim --version 2>&1
    if ($LASTEXITCODE -ne 0) {
        Remove-Item -LiteralPath $shim -Force -ErrorAction SilentlyContinue
        throw "orch install stopped: orch.exe does not start on this computer, and orch's own Python ($toolPy) does not start either. Next: ask your IT team to allow that Python, then run the install line again."
    }
    Set-UserPath $shimDir -Front
    Set-WindowPath $shimDir -Front
    Write-Host "This computer does not let orch.exe start (a company rule for .exe files). orch does not need it: plain orch now starts the same orch through its own Python, which this computer allows."
    Write-Host "This way is safe: it needs no admin rights and changes no settings of the computer. Only your own Path got one orch folder in front: $shimDir"
} elseif ($shim -and (Test-Path -LiteralPath $shim)) {
    Remove-Item -LiteralPath $shim -Force
    Set-UserPath $shimDir -Remove
    Set-WindowPath $shimDir -Remove
}
$orchRun = if ($exeBlocked -and $shim) { $shim } else { $orchExe }
# Put back the add-ons this machine had (the reinstall above drops them); nothing happens on a first install.
& $orchRun update --after-install
$restoreFailed = $LASTEXITCODE -ne 0
# The last word is a real start: orch --version must run and answer. A half-replaced install (the console script
# present, orch's files missing) prints a traceback there; it is caught here, not found by the person later.
$versionText = ""
$versionOk = $false
try { $versionText = (& $orchRun --version 2>&1 | Out-String).Trim(); $versionOk = ($LASTEXITCODE -eq 0 -and $versionText -ne "" -and $versionText -notmatch 'Traceback|ModuleNotFoundError') } catch { $versionOk = $false }
if (-not $versionOk) {
    $shown = ($versionText -split "`r?`n" | Select-Object -Last 3) -join " "
    throw "orch is not installed completely: '$orchRun --version' did not start orch ($shown). Next: close other PowerShell windows that are installing orch, then run the install line again."
}
if ($restoreFailed) {
    # orch itself is in place; only putting the add-ons back stopped (orch's own reason is above, on stderr).
    Write-Host "orch is installed, but putting your add-ons back did not finish (the reason is above)."
} else {
    Write-Host "orch is installed."
}
# Does plain `orch` in this window start the copy just installed? (Path order, an older orch, an alias ...)
$found = Get-Command orch -ErrorAction SilentlyContinue | Select-Object -First 1
$foundPath = if ($found -and $found.CommandType -in @("Application", "ExternalScript")) { [IO.Path]::GetFullPath($found.Path) }
# Same folder and name; the extension is left out (orch.exe here, a plain orch file in the POSIX test stubs).
if ($foundPath -and [IO.Path]::ChangeExtension($foundPath, $null) -ieq [IO.Path]::ChangeExtension($orchRun, $null)) {
    $run = "orch"
    $go = "Open a new terminal, go to your project folder and run"
} else {
    if ($found) {
        $what = if ($foundPath) { "starts another orch ($foundPath)" } else { "starts a PowerShell $("$($found.CommandType)".ToLower()) named orch" }
        Write-Host "Typing orch in this window $what, not the one just installed: $orchRun"
        Write-Host "Start it by its full path, as below: that is safe, works in any PowerShell window and changes nothing on this computer."
        Write-Host "Typing just orch keeps starting the other one until your Path lists $(Split-Path $orchRun) before any other orch."
    } else {
        # uv was here before orch and its folder is not on the Path (ORCH-6915): the one command that puts it there.
        # The person runs it, never this installer.
        Write-Host "To start it by typing just orch, run this once:"
        Write-Host "  uv tool update-shell"
        Write-Host "Then open a new window."
        Write-Host "Or start it by its full path, which changes nothing here."
    }
    # A single-quoted path keeps spaces, umlauts and `$ as typed; every kind of apostrophe in it is doubled.
    $run = "& '" + [Management.Automation.Language.CodeGeneration]::EscapeSingleQuotedStringContent($orchRun) + "'"
    $go = "Go to your project folder and run"
}
if ($restoreFailed) {
    # A returning person already has a project: the one next step is the update there, never a fresh init.
    Write-Host "$go this to put your add-ons back:"
    Write-Host "  $run update"
} else {
    Write-Host "$go one of these:"
    Write-Host "  $run init                  local tickets: enough to start"
    Write-Host "  $run init --recommended    the same, plus the dashboard (optional; asks first)"
}
} finally {
    $env:UV_HTTP_RETRIES = $uvRetries
    $installLock.Dispose()
}
