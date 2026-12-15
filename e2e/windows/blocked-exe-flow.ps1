# A standard Windows user whose company blocks orch.exe (ORCH-4107, the 14 Dec meeting): the one-line install must
# find the block itself, plain orch must work afterwards (in this window and in a new one), nothing may need admin,
# and the installer must say in plain words that the other way is safe. Started by run-as-standard-user.ps1
# -BlockExe, which blocks every orch.exe on the machine before this runs; never by hand.
# The last line of the log is "RESULT ok" or "RESULT fail: <what>".
$ErrorActionPreference = "Continue"
$log = "$env:USERPROFILE\orch-flow.log"
$fails = @()
function L($m) { Add-Content -Path $log -Value $m }
function Check($ok, $what) { if ($ok) { L "ok: $what" } else { L "FAIL: $what"; $script:fails += $what } }
"" | Set-Content $log
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
L "user: $(whoami)  admin: $admin  policy: $(Get-ExecutionPolicy)  ref: $env:ORCH_REF"
Check (-not $admin) "runs without admin rights"

# Path entries the person keeps as variables (a new account has %USERPROFILE%\AppData\Local\Microsoft\WindowsApps)
$envKey = "HKCU:\Environment"
$rawPath = { (Get-Item $envKey).GetValue("Path", "", "DoNotExpandEnvironmentNames") }
$varsBefore = @("$(& $rawPath)" -split ";" | Where-Object { $_ -match "%" })
L "--- install (orch.exe blocked)"
$env:ORCH_INSTALL_KIND = "test"
$inst = ""
try { $inst = Get-Content $env:ORCH_INSTALL_PS1 -Raw | Invoke-Expression *>&1 | Out-String; L $inst } catch { L "install threw: $_" }
$exe = Join-Path "$(uv tool dir --bin)" "orch.exe"
$exeRuns = $false
try { $null = & $exe --version 2>&1; $exeRuns = ($LASTEXITCODE -eq 0) } catch { L "orch.exe: $($_.Exception.Message)" }
Check (-not $exeRuns) "orch.exe itself is blocked on this machine (the test's own precondition)"
Check ($inst -match "does not let orch.exe start") "the installer found the blocked orch.exe by itself"
Check ($inst -match "This way is safe: it needs no admin rights") "the installer says in plain words that the other way is safe"
Check ($inst -match "orch is installed\.") "the add-ons step ran through Python (no 'did not finish')"
Check ($inst -notmatch "(?i)administrator|run as admin|elevat") "the installer asks for no admin rights"
Check ($inst -match '(?m)^\s+orch init\s+local tickets') "the installer's next line is plain orch"

# This window (the install ran in it, like irm | iex) and a new window (the user's Path from the registry).
$v = cmd /c "orch --version < NUL 2>&1"
L "this window: $v  ($((Get-Command orch).Source))"
Check ("$v" -match "^orch ") "plain orch works in the install window"
$fresh = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
$probe = "`$env:Path = '$($fresh.Replace("'", "''"))'; orch --version; (Get-Command orch).Source"
$ran = @(powershell -NoProfile -NonInteractive -Command $probe 2>&1 | % { "$_" })
L "new PowerShell window: $($ran -join ' | ')"
Check ("$($ran[0])" -match "^orch " -and "$($ran[-1])" -match '\\orch\.cmd$') "plain orch works in a new PowerShell window (through orch.cmd)"
$c = @(cmd /c "set `"PATH=$fresh`" && orch --version < NUL 2>&1")
L "new cmd window: $c"
Check ("$c" -match "^orch ") "plain orch works in a new Command Prompt window"

$after = "$(& $rawPath)"
L "user Path after: $after"
Check (@($varsBefore | Where-Object { ($after -split ";") -notcontains $_ }).Count -eq 0) "the user's Path keeps its %...% entries ($($varsBefore -join ', '))"
Check ((& $rawPath) -and (Get-Item $envKey).GetValueKind("Path") -eq "ExpandString") "the user's Path stays an expandable value"
L "--- first steps with plain orch"
function O { cmd /c "orch $($args -join ' ') < NUL 2>&1" }
$env:ORCH_AGENT = "claude"
$p = "$env:USERPROFILE\.orch-test\orch-blocked"; New-Item -ItemType Directory -Force $p | Out-Null; Set-Location $p
$out = O init | Out-String; $rc = $LASTEXITCODE; L $out
Remove-Item Env:ORCH_AGENT -ErrorAction SilentlyContinue
Check ($rc -eq 0 -and (Test-Path "$p\.agents\skills\orch\SKILL.md")) "orch init through plain orch"
$t = O ticket new '"Blocked exe smoke"' --json | Out-String; L $t
Check ($LASTEXITCODE -eq 0) "orch ticket new through plain orch"
$d = O doctor | Out-String; L $d
Check ($d -match "Plain orch still works" -and $d -match "safe") "orch doctor says plain orch works and that the way is safe"

if ($fails.Count) { L "RESULT fail: $($fails -join '; ')" } else { L "RESULT ok" }
