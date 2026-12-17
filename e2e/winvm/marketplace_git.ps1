# ORCH-4320 Marketplace B, the CLI journey (B-MKT1) on Windows. Run it on a Windows test VM with git (win-develop)
# from a Mac checkout:
#   git archive --format=zip -o orch-src.zip HEAD workspace workspace-addons marketplace contracts
#   winvm push <vm> orch-src.zip C:/Users/dev/orch-src.zip; winvm run <vm> --detach e2e/winvm/marketplace_git.ps1
# It installs orch from that zip into its own folder under %USERPROFILE%\.orch-test (fresh tool folder and orch home),
# makes a fresh outside repo from marketplace/template (a local bare repo, file:// link), then: the card without
# --yes adds nothing, one command adds it, its command answers from its own Python environment, the author pushes a
# version that talks to the network, outdated sees it, the update card marks the new permission, update, go back,
# remove, uninstall; a broken manifest, a reserved name and a missing lock file are refused. Exit 0 = all passed.
$ErrorActionPreference = 'Continue'
$src = "$env:USERPROFILE\orch-src"
if (Test-Path $src) { Remove-Item -Recurse -Force $src }
Expand-Archive "$env:USERPROFILE\orch-src.zip" $src -Force
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Write-Output "FAILED: this test needs git on the VM"; exit 1 }
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  powershell -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex" | Out-Null
  $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
$t = "$env:USERPROFILE\.orch-test\mktgit-" + (Get-Date -Format 'HHmmss')
Write-Output "folder: $t"
New-Item -ItemType Directory "$t\ws\Linked" -Force | Out-Null
$env:ORCH_HOME = "$t\orch-tool"; $env:ORCH_HOME_STRICT = '1'; $env:ORCH_REPO = $src
$env:UV_TOOL_DIR = "$t\uvtools"; $env:UV_TOOL_BIN_DIR = "$t\bin"; $env:Path = "$t\bin;$env:Path"
$env:PYTHONIOENCODING = 'utf-8'; $env:GIT_TERMINAL_PROMPT = '0'
uv tool install --python cpython-3.13-windows-x86_64-none "$src\workspace" 2>&1 | Select-Object -Last 2
# a dev install (as main.py and marketplace.ps1 write it): this test home may approve add-ons
$py = "$t\uvtools\orch-workspace\Scripts\python.exe"
& $py -c "import sys; from pathlib import Path; from orch import home as h; h.write_install_record(Path(sys.prefix), 'dev')"
$fail = @()
function G { & git -c user.name=t -c user.email=t@t -c core.autocrlf=false @args 2>&1 | Out-Null }
function Outside($name, [scriptblock]$change) {
  $d = "$t\outside-$name"
  Copy-Item -Recurse "$src\marketplace\template" "$d\src"
  Push-Location "$d\src"; G init -q -b main; G add -A; G commit -qm template
  if ($change) { & $change "$d\src"; G add -A; G commit -qm change }
  Pop-Location
  G clone -q --bare "$d\src" "$d\repo.git"
  return @{ src = "$d\src"; bare = "$d\repo.git"; link = ([System.Uri]"$d\repo.git").AbsoluteUri }
}
function Edit($file, $old, $new) {
  $x = [IO.File]::ReadAllText($file); if (-not $x.Contains($old)) { $script:fail += "no '$old' in $file" }
  [IO.File]::WriteAllText($file, $x.Replace($old, $new))
}
function Reg { $p = "$t\orch-tool\addons.json"; if (Test-Path $p) { Get-Content $p -Raw | ConvertFrom-Json } else { @() } }
$manifest = 'addons\printer\src\orch_printer\orch-addon.toml'
Set-Location "$t\ws\Linked"
orch init --yes | Out-Null
$r = Outside 'cli' $null
Write-Output "link: $($r.link)"
# no --yes: the card, then the question; an empty answer is a no (a console asks, a pipe is refused: both exit 2)
$o = '' | orch addon add $r.link 2>&1 | Out-String
if ($LASTEXITCODE -ne 2 -or $o -notmatch 'not checked by orch') { $fail += "no card without --yes (exit $LASTEXITCODE): $o" }
if ((Reg) | Where-Object name -eq 'printer') { $fail += 'added without a yes' }
$o = orch addon add $r.link --yes 2>&1 | Out-String; Write-Output $o
if ($LASTEXITCODE -ne 0) { $fail += "add exit $LASTEXITCODE" }
$e = (Reg) | Where-Object name -eq 'printer'
if (-not $e -or -not (Test-Path "$($e.env)\Scripts\python.exe")) { $fail += "no own environment: $($e.env)" }
$o = orch printer status --json 2>&1 | Out-String
if ($LASTEXITCODE -ne 0 -or $o -notmatch 'printers') { $fail += "orch printer status: $o" }
orch addon list
Edit "$($r.src)\$manifest" 'programs = ["lpstat"]' "programs = [`"lpstat`"]`nnetwork = [`"printer.local`"]"
Edit "$($r.src)\$manifest" 'version = "0.1.0"' 'version = "0.2.0"'
Push-Location $r.src; G add -A; G commit -qm network; G push -q $r.bare main; Pop-Location
$o = orch addon outdated 2>&1 | Out-String; Write-Output $o
if ($o -notmatch 'printer') { $fail += "outdated did not see it: $o" }
$o = orch addon update printer --preview 2>&1 | Out-String; Write-Output $o
if ($o -notmatch 'printer\.local \(NEW\)') { $fail += "new permission not marked: $o" }
$o = orch addon update printer --yes 2>&1 | Out-String
if ($LASTEXITCODE -ne 0 -or ((Reg) | Where-Object name -eq 'printer').version -ne '0.2.0') { $fail += "update: $o" }
orch printer status --json | Out-Null
if ($LASTEXITCODE -ne 0) { $fail += 'printer status after update' }
$o = orch addon back printer --yes 2>&1 | Out-String; Write-Output $o
if ($o -notmatch 'went back to 0\.1\.0') { $fail += "back: $o" }
orch addon remove printer | Out-Null
orch printer status 2>&1 | Out-Null
if ($LASTEXITCODE -eq 0) { $fail += 'its command still answers after remove' }
orch addon uninstall printer | Out-Null
if ((Reg) | Where-Object name -eq 'printer') { $fail += 'still installed after uninstall' }
if ($e -and (Test-Path $e.env)) { $fail += "its environment is still there: $($e.env)" }
$bad = @(
  @('broken manifest', { param($d) Edit "$d\$manifest" 'name = "printer"' 'name = "printer' }, 'cannot be read'),
  @('reserved name', { param($d) Edit "$d\$manifest" 'name = "printer"' 'name = "dashboard"' }, 'name of an add-on of orch'),
  @('no lock file', { param($d) Remove-Item "$d\addons\printer\uv.lock" }, 'no uv.lock')
)
$i = 0
foreach ($b in $bad) {
  $i++; $x = Outside "bad$i" $b[1]
  $o = orch addon add $x.link --yes 2>&1 | Out-String
  if ($LASTEXITCODE -ne 2 -or $o -notmatch [regex]::Escape($b[2])) { $fail += "$($b[0]): not refused: $o" } else { Write-Output "# refused: $($b[0])" }
}
if ((Reg) | Where-Object { $_.git }) { $fail += 'a bad repo left an add-on behind' }
orch stop --all *> $null
if ($fail.Count) { Write-Output "FAILED:"; $fail | ForEach-Object { Write-Output "  $_" }; exit 1 }
Write-Output "PASSED: added, updated (new permission marked), went back, removed; $($bad.Count) bad repos refused on Windows"
exit 0
