# Run standard-user-flow.ps1 as a new standard (non-admin) local user, with git hidden and the execution policy at
# Windows' default (Restricted). Needs an admin shell on a THROWAWAY machine (CI runner, winvm clone): it creates a
# user, grants it "log on as a batch job" and sets the machine policy.
#   run-as-standard-user.ps1 -Ref <branch|sha> [-Installer <path to install.ps1>] [-Repo <local source folder>]
#                            [-Flows standard-user,scheduler,dashboard]   (the *-flow.ps1 scripts to run, in this order)
#                            [-EnvFile <KEY=VALUE lines>]   (set for the flows, e.g. relay settings from relay-pair.py)
#                            [-NoBlockedRun]   (skip the second pass below)
# After the standard-user flow it runs a second pass as another new user with every orch.exe on the machine blocked,
# like a company rule does (ORCH-4107): blocked-exe-flow.ps1. -BlockExe (with -User and -Flows blocked-exe) is that pass.
param([Parameter(Mandatory)] [string]$Ref, [string]$Installer = "", [string]$Repo = "",
    [string[]]$Flows = @("standard-user", "scheduler"), [int]$MaxSec = 1800, [string]$EnvFile = "",
    [string]$User = "orchsmoke", [switch]$BlockExe, [switch]$NoBlockedRun)
$ErrorActionPreference = "Stop"
# Windows PowerShell 5.1 leaves $PSScriptRoot empty in param defaults (C:\..\..\install.ps1); the body has it.
if (-not $Installer) { $Installer = "$PSScriptRoot\..\..\install.ps1" }
$Flows = @($Flows | ForEach-Object { $_ -split "," } | Where-Object { $_ })  # "-Flows a,b" also from powershell -File
$user = $User; $pass = "Smoke-$([guid]::NewGuid().ToString('N').Substring(0, 12))!"
$pw = ConvertTo-SecureString $pass -AsPlainText -Force
if (Get-LocalUser $user -ErrorAction SilentlyContinue) { Set-LocalUser $user -Password $pw } else {
    New-LocalUser $user -Password $pw -PasswordNeverExpires | Out-Null
    Add-LocalGroupMember Users $user
}
# A scheduled task is the way to start a process as another user from a non-interactive admin shell
# (Start-Process -Credential fails with 0xC0000142 there); it needs the batch logon right, which is not admin.
$sid = (Get-LocalUser $user).SID.Value
$tmp = New-Item -ItemType Directory -Force "$env:TEMP\orchsmoke-sec"
secedit /export /cfg "$tmp\sec.inf" /areas USER_RIGHTS | Out-Null
$inf = Get-Content "$tmp\sec.inf"
if (-not ($inf -match "SeBatchLogonRight.*$sid")) {
    if ($inf -match "^SeBatchLogonRight") { $inf = $inf -replace '^(SeBatchLogonRight = .*)$', "`$1,*$sid" }
    else { $inf = $inf -replace '^\[Privilege Rights\]$', "[Privilege Rights]`r`nSeBatchLogonRight = *$sid" }
    $inf | Set-Content "$tmp\sec2.inf" -Encoding Unicode
    secedit /configure /db "$tmp\sec.sdb" /cfg "$tmp\sec2.inf" /areas USER_RIGHTS | Out-Null
}
if ($BlockExe) {
    # A Software Restriction Policy rule "orch.exe" (any folder, every user): Windows then refuses to start it with
    # "This program is blocked by group policy", as on Marie-Josee's company laptop. Where Windows ignores that
    # policy, an Image File Execution Options entry with a missing debugger makes orch.exe fail to start instead.
    $safer = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\Safer\CodeIdentifiers"
    New-Item -Force "$safer\0\Paths\{4107b10c-0000-4000-8000-000000004107}" | Out-Null
    Set-ItemProperty $safer DefaultLevel 0x40000 -Type DWord
    Set-ItemProperty $safer TransparentEnabled 1 -Type DWord
    Set-ItemProperty $safer PolicyScope 0 -Type DWord
    Set-ItemProperty $safer ExecutableTypes @("BAT", "CMD", "COM", "EXE", "MSI") -Type MultiString
    Set-ItemProperty "$safer\0\Paths\{4107b10c-0000-4000-8000-000000004107}" ItemData "orch.exe" -Type ExpandString
    Set-ItemProperty "$safer\0\Paths\{4107b10c-0000-4000-8000-000000004107}" SaferFlags 0 -Type DWord
    $probeDir = New-Item -ItemType Directory -Force "$env:TEMP\orch-block-probe"
    Copy-Item "$env:WINDIR\System32\whoami.exe" "$probeDir\orch.exe" -Force
    function Starts { try { $null = & "$probeDir\orch.exe" 2>&1; return $true } catch { return $false } }
    $how = "software restriction policy"
    if (Starts) {
        $ifeo = "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\orch.exe"
        New-Item -Force $ifeo | Out-Null
        Set-ItemProperty $ifeo Debugger "C:\orch-blocked-by-test\none.exe"
        $how = "image file execution options"
    }
    if (Starts) { throw "could not block orch.exe on this machine" }
    "orch.exe is blocked on this machine ($how)"
}
# Windows' default. The admin shell's own -ExecutionPolicy Bypass makes this warn ("overridden"): not an error here.
try { Set-ExecutionPolicy Restricted -Scope LocalMachine -Force } catch { }
$pub = "C:\Users\Public\orchsmoke"; New-Item -ItemType Directory -Force $pub | Out-Null
Copy-Item -Path (@($Flows | % { "$PSScriptRoot\$_-flow.ps1" }) + $Installer) -Destination $pub -Force
Copy-Item "$PSScriptRoot\..\fixtures\generic-agent\agent.py" $pub -Force  # the fake agent (scheduler flow)
Copy-Item "$PSScriptRoot\*.mjs" $pub -Force  # node helpers of a flow (dashboard-smoke.mjs)
Copy-Item "$PSScriptRoot\..\headless.cjs" $pub -Force  # the browser start options dashboard-smoke.mjs imports (ORCH-615)
$installerName = Split-Path $Installer -Leaf
# No git for the user: PATH without any folder that holds git.exe
$path = ([Environment]::GetEnvironmentVariable("Path", "Machine") -split ";" |
    Where-Object { $_ -and -not (Test-Path (Join-Path $_ "git.exe")) }) -join ";"
# Passed as a command, not -File: a .ps1 file would itself be refused under Restricted (irm | iex is not).
$repoSet = if ($Repo) { "`$env:ORCH_REPO = '$Repo'; " } else { "" }
if ($EnvFile) {  # values may hold tokens: they go into the task's command, never into the log
    foreach ($line in Get-Content $EnvFile) {
        if ($line -match '^([A-Z][A-Z0-9_]*)=(.*)$') { $repoSet += "`$env:$($Matches[1]) = '$($Matches[2].Replace("'", "''"))'; " }
    }
}
$cmd = "`$env:Path = '$path'; $repoSet`$env:ORCH_REF = '$Ref'; `$env:ORCH_INSTALL_PS1 = '$pub\$installerName'; " +
    (($Flows | % { "Invoke-Expression (Get-Content '$pub\$_-flow.ps1' -Raw)" }) -join "; ")
$enc = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($cmd))
$a = New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -NonInteractive -EncodedCommand $enc"
Register-ScheduledTask -TaskName orchsmoke -Action $a -User $user -Password $pass -RunLevel Limited -Force | Out-Null
# A log of an earlier run on this machine would add its RESULT lines to this one
$old = (Get-CimInstance Win32_UserProfile | Where-Object SID -eq $sid).LocalPath
if ($old) { Remove-Item (Join-Path $old "orch-flow.log") -Force -ErrorAction SilentlyContinue }
Start-ScheduledTask orchsmoke
# A Stopwatch, not the clock: a fresh clone's clock can jump hours when Windows syncs it, which ended this wait
# and the flow's own waits at once and cut the flow log short (ORCH-4185, develop 32608888).
$t0 = [Diagnostics.Stopwatch]::StartNew()
do {
    Start-Sleep 5
    $s = (Get-ScheduledTask orchsmoke).State; $r = (Get-ScheduledTaskInfo orchsmoke).LastTaskResult
} while (($s -eq "Running" -or $r -eq 267011) -and $t0.Elapsed.TotalSeconds -lt $MaxSec)
Unregister-ScheduledTask orchsmoke -Confirm:$false
# The profile folder can be C:\Users\<user>.<PC> when an old one is left over: ask Windows where it is.
$profileDir = (Get-CimInstance Win32_UserProfile | Where-Object SID -eq $sid).LocalPath
$logFile = Join-Path $profileDir "orch-flow.log"
if (-not (Test-Path $logFile)) { throw "the flow wrote no log (task state $s, result $r)" }
Get-Content $logFile
# Screenshots of a flow (dashboard) next to the scripts, where the admin side can pull them
$shots = Join-Path $profileDir "orch-shots"
if (Test-Path $shots) {
    Remove-Item "$pub\shots" -Recurse -Force -ErrorAction SilentlyContinue  # else Copy-Item nests a second run inside
    Copy-Item $shots "$pub\shots" -Recurse -Force; "Screenshots: $pub\shots"
}
# every flow ends with its own RESULT line
$results = @(Get-Content $logFile | Where-Object { $_ -match '^RESULT ' })
if ($results.Count -ne $Flows.Count -or ($results | Where-Object { $_ -ne "RESULT ok" })) { exit 1 }
if (-not $BlockExe -and -not $NoBlockedRun -and $Flows -contains "standard-user") {
    "--- then with orch.exe blocked (ORCH-4107)"
    try {
        # A new shell with its own -ExecutionPolicy Bypass: this run set the machine policy to Restricted above, so
        # "& $PSCommandPath" is refused when the caller's shell had no Bypass of its own (CI's shell: powershell).
        $ps = (Get-Process -Id $PID).Path
        $inner = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $PSCommandPath, "-Ref", $Ref, "-Installer", $Installer,
            "-Flows", "blocked-exe", "-User", "orchblock", "-BlockExe", "-MaxSec", "900")
        if ($Repo) { $inner += @("-Repo", $Repo) }
        if ($EnvFile) { $inner += @("-EnvFile", $EnvFile) }
        & $ps @inner
        $rc = $LASTEXITCODE
    } finally {  # orch.exe starts again on this machine afterwards
        Remove-Item -Force "HKLM:\SOFTWARE\Policies\Microsoft\Windows\Safer\CodeIdentifiers\0\Paths\{4107b10c-0000-4000-8000-000000004107}" -ErrorAction SilentlyContinue
        Remove-Item -Force "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\orch.exe" -ErrorAction SilentlyContinue
    }
    exit $rc
}
exit 0  # a caller's $LASTEXITCODE must not keep a native tool's code from above
