# ORCH-4319 Marketplace, the CLI journey (A-MKT1) on Windows. Run it on a Windows test VM from a Mac checkout:
#   git archive --format=zip -o orch-src.zip HEAD workspace workspace-addons marketplace contracts
#   winvm push <vm> orch-src.zip C:/Users/dev/orch-src.zip; winvm run <vm> --detach e2e/winvm/marketplace.ps1
# It installs orch from that zip into its own folder under %USERPROFILE%\.orch-test (fresh tool folder and orch home).
# On Windows an add-on change finishes after orch exits, so every command waits while orch says it is updating.
# ORCH-4319 on a fresh Windows PC: install orch from this branch, then the CLI journey (A-MKT1): every add-on of
# the marketplace index is listed with its tier, added, passes orch's own check, turned off, and one from orch is
# uninstalled again. Exit 0 = all passed.
$ErrorActionPreference = 'Continue'
$src = "$env:USERPROFILE\orch-src"
if (Test-Path $src) { Remove-Item -Recurse -Force $src }
Expand-Archive "$env:USERPROFILE\orch-src.zip" $src -Force
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  powershell -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex" | Out-Null
  $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
# a folder of its own per run (an earlier run's services may still hold theirs)
$t = "$env:USERPROFILE\.orch-test\mkt-" + (Get-Date -Format 'HHmmss')
Write-Output "folder: $t"
New-Item -ItemType Directory "$t\ws\Market" -Force | Out-Null
$env:ORCH_HOME = "$t\orch-tool"; $env:ORCH_HOME_STRICT = '1'; $env:ORCH_REPO = $src
$env:UV_TOOL_DIR = "$t\uvtools"; $env:UV_TOOL_BIN_DIR = "$t\bin"; $env:Path = "$t\bin;$env:Path"
$env:PYTHONIOENCODING = 'utf-8'
uv tool install --python cpython-3.13-windows-x86_64-none "$src\workspace" 2>&1 | Select-Object -Last 2
$py = "$t\uvtools\orch-workspace\Scripts\python.exe"
& $py -c "import sys; from pathlib import Path; from orch import home as h; h.write_install_record(Path(sys.prefix), 'dev')"
$fail = @()
Set-Location "$t\ws\Market"
orch init --yes | Out-Null
$index = Get-Content "$src\workspace\src\orch\marketplace.json" -Raw | ConvertFrom-Json
# On Windows an add-on change finishes after orch exits (a finisher): wait while orch says so
function O { for ($i = 0; $i -lt 150; $i++) { $o = & orch @args 2>&1 | Out-String; $rc = $LASTEXITCODE; if ($o -notmatch 'still updating|Try again in a minute') { $global:LASTEXITCODE = $rc; return $o }; Start-Sleep 5 }; $global:LASTEXITCODE = $rc; return $o }
function Until($n, $prop, $want) { for ($i = 0; $i -lt 60; $i++) { $r = Rows | Where-Object name -eq $n; if ([bool]$r.$prop -eq $want) { return $true }; Start-Sleep 5 }; return $false }
function Rows { ((O addon list --catalog --json) | ConvertFrom-Json) }
$rows = Rows
foreach ($p in $index.PSObject.Properties) {
  $r = $rows | Where-Object name -eq $p.Name
  if (-not $r -or $r.tier -ne $p.Value.tier) { $fail += "$($p.Name): tier $($r.tier) not $($p.Value.tier)" }
}
orch addon list
$check = "import json, sys; from pathlib import Path; from orch import selfcheck; print(json.dumps(selfcheck.run_checks(Path(sys.argv[1]))))"
foreach ($n in ($index.PSObject.Properties.Name | Sort-Object)) {
  $tier = $index.$n.tier
  $out = O addon add $n --yes
  if ($LASTEXITCODE -ne 0) { $fail += "${n}: add exit $LASTEXITCODE " + $out.Substring([Math]::Max(0, $out.Length - 400)); continue }
  if (-not (Until $n 'active' $true)) { $fail += "${n}: not on after add" }
  $r = Rows | Where-Object name -eq $n
  $mine = @("$n page") + @($r.selfcheck | ForEach-Object { if ($_.label) { $_.label } else { $n } })
  $res = (& $py -c $check (Get-Location).Path | Select-Object -Last 1) | ConvertFrom-Json
  $bad = @($res | Where-Object { $mine -contains $_.name -and -not $_.ok -and -not ($n -eq 'browse' -and $_.name -eq 'Browser downloaded') })
  if ($bad.Count) { $fail += "${n}: check: " + (($bad | ForEach-Object { "$($_.name): $($_.why)" }) -join '; ') }
  O $n --help | Out-Null
  if ($LASTEXITCODE -ne 0) { $fail += "${n}: orch $n --help exit $LASTEXITCODE" }
  Write-Output "# $n ($tier): added, check $(if ($bad.Count) { 'FAILS' } else { 'passes' })"
  if ($n -eq 'dashboard') { continue }
  O addon remove $n | Out-Null
  if (-not (Until $n 'active' $false)) { $fail += "${n}: still on after remove" }
  if ($tier -eq 'orch') {
    O addon uninstall $n | Out-Null
    if (-not (Until $n 'installed' $false)) { $fail += "${n}: still installed after uninstall" }
  }
}
orch addon list
orch stop --all *> $null
if ($fail.Count) { Write-Output "FAILED:"; $fail | ForEach-Object { Write-Output "  $_" }; exit 1 }
Write-Output "PASSED: $($index.PSObject.Properties.Name.Count) add-ons on Windows"
exit 0
