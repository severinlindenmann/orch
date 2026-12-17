# ORCH-4321 Marketplace C, the CLI journey (C-MKT1) on Windows: a workspace makes its own add-on. Run it on a Windows
# test VM with git (win-develop) from a Mac checkout:
#   git archive --format=zip -o orch-src.zip HEAD workspace workspace-addons contracts e2e/fixtures/own-printer
#   winvm push <vm> orch-src.zip C:/Users/dev/orch-src.zip; winvm run <vm> --detach e2e/winvm/own_addon.ps1
# It installs orch from that zip into its own folder under %USERPROFILE%\.orch-test (fresh tool folder and orch home),
# makes a git workspace with a fake printer, then: a helper (CLAUDECODE=1) runs orch addon new, check refuses the
# template's words, the helper writes the add-on (e2e/fixtures/own-printer), check and try answer; the helper is
# refused to turn it on; before the yes `orch printer` is not on; the person's yes (--yes --expect) turns it on and
# its commands answer from the copy; a teammate's commit turns it off until a new yes whose card names who changed it
# and the new permission; off and uninstall. Exit 0 = all passed.
$ErrorActionPreference = 'Continue'
$src = "$env:USERPROFILE\orch-src"
if (Test-Path $src) { Remove-Item -Recurse -Force $src }
Expand-Archive "$env:USERPROFILE\orch-src.zip" $src -Force
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Write-Output "FAILED: this test needs git on the VM"; exit 1 }
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  powershell -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex" | Out-Null
  $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
$t = "$env:USERPROFILE\.orch-test\own-" + (Get-Date -Format 'HHmmss')
Write-Output "folder: $t"
$ws = "$t\ws\Office"
New-Item -ItemType Directory "$ws\fake-printer", "$ws\.agents\skills\printing" -Force | Out-Null
$env:ORCH_HOME = "$t\orch-tool"; $env:ORCH_HOME_STRICT = '1'; $env:ORCH_REPO = $src
$env:UV_TOOL_DIR = "$t\uvtools"; $env:UV_TOOL_BIN_DIR = "$t\bin"; $env:Path = "$t\bin;$env:Path"
$env:PYTHONIOENCODING = 'utf-8'; $env:GIT_TERMINAL_PROMPT = '0'
Remove-Item Env:CLAUDECODE -ErrorAction SilentlyContinue
uv tool install --python cpython-3.13-windows-x86_64-none "$src\workspace" 2>&1 | Select-Object -Last 2
# a dev install (as main.py and marketplace.ps1 write it): this test home may turn add-ons on
$py = "$t\uvtools\orch-workspace\Scripts\python.exe"
& $py -c "import sys; from pathlib import Path; from orch import home as h; h.write_install_record(Path(sys.prefix), 'dev')"
$fail = @()
function G($who) { & git -c "user.name=$who" -c user.email=t@example.invalid -c core.autocrlf=false @args 2>&1 | Out-Null }
function Helper { $env:CLAUDECODE = '1'; $o = & orch @args 2>&1 | Out-String; $c = $LASTEXITCODE; Remove-Item Env:CLAUDECODE; $script:rc = $c; return $o }
function Person { $o = & orch @args 2>&1 | Out-String; $script:rc = $LASTEXITCODE; return $o }
function Edit($file, $old, $new) {
  $x = [IO.File]::ReadAllText($file); if (-not $x.Contains($old)) { $script:fail += "no '$old' in $file" }
  [IO.File]::WriteAllText($file, $x.Replace($old, $new))
}
$fix = "$src\e2e\fixtures\own-printer"
Copy-Item "$fix\printer.json" "$ws\fake-printer\printer.json"
Set-Content "$ws\.agents\skills\printing\SKILL.md" "---`nname: printing`ndescription: Use for the office printer.`n---`n# printing`n" -Encoding utf8
Set-Location $ws
& git init -q -b main 2>&1 | Out-Null
orch init --yes | Out-Null
# the helper makes it from the template with the maker skill's steps
$o = Helper addon new printer --from-skill printing --title 'Ink watch'; Write-Output $o
if ($rc -ne 0) { $fail += "new exit ${rc}: $o" }
$o = Helper addon check ./.orch/own-addons/printer
if ($rc -ne 1 -or $o -notmatch "template's") { $fail += "check let the template's words pass (exit $rc): $o" }
foreach ($f in 'main.py', 'orch-addon.toml', 'skill\SKILL.md', 'skill\AGENTS-block.md') { Copy-Item "$fix\$f" "$ws\.orch\own-addons\printer\$f" -Force }
$o = Helper addon check ./.orch/own-addons/printer; Write-Output $o
if ($rc -ne 0 -or $o -notmatch 'orch ask') { $fail += "check (exit $rc): $o" }
foreach ($c in 'status', 'jobs', 'levels', 'card', 'view') {
  $o = Helper addon try printer $c --json
  if ($rc -ne 0 -or $o -notmatch 'It answered as it should') { $fail += "try ${c} (exit $rc): $o" } else { Write-Output "# try $c answered" }
}
G 'Helper Claude' add -A; G 'Helper Claude' commit -qm 'Ink watch: an add-on for the office printer'
$h = (Person addon add printer --preview --json | ConvertFrom-Json).hash
$o = Helper addon add printer --yes --expect $h
if ($rc -ne 2 -or $o -notmatch 'Only a person turns on') { $fail += "a helper turned it on (exit $rc): $o" }
$o = Person printer status
if ($rc -ne 2 -or $o -notmatch 'Made here') { $fail += "it answered before the yes (exit $rc): $o" }
$o = '' | orch addon add printer 2>&1 | Out-String
if ($LASTEXITCODE -ne 2 -or $o -notmatch 'Made in this workspace' -or $o -notmatch 'Helper Claude') { $fail += "no card without --yes: $o" }
$o = Person addon add printer --yes --expect $h; Write-Output $o
if ($rc -ne 0) { $fail += "the person's yes (exit $rc): $o" }
$o = Person printer status; Write-Output $o
if ($rc -ne 0 -or $o -notmatch 'HP OfficeJet Pro 9010: ready') { $fail += "orch printer status: $o" }
$o = Person printer levels --json
if ($rc -ne 0 -or ($o | ConvertFrom-Json).cyan -ne 18) { $fail += "orch printer levels: $o" }
$o = Person printer card --json
if ($rc -ne 0 -or $o -notmatch 'flyer-fr-v3.pdf') { $fail += "orch printer card: $o" }
orch addon list
# a teammate changes it: off here until a new yes that shows who and the new permission
Edit "$ws\.orch\own-addons\printer\orch-addon.toml" 'reads = ["fake-printer/printer.json"]' "reads = [`"fake-printer/printer.json`"]`nnetwork = [`"printer.local`"]"
Edit "$ws\.orch\own-addons\printer\main.py" '_view(_blocks(5))' '_view(_blocks(8))'
G 'Ben Huber' commit -qam 'Ink watch: show 8 documents'
$o = Person printer status
if ($rc -ne 2 -or $o -notmatch 'changed in this workspace') { $fail += "a changed add-on still ran (exit $rc): $o" }
$o = Person addon add printer --preview; Write-Output $o
foreach ($w in 'Last changed by Ben Huber', 'NEW permission: network: printer.local', '_blocks(8)') { if ($o -notmatch [regex]::Escape($w)) { $fail += "the new card lacks '$w'" } }
$h2 = (Person addon add printer --preview --json | ConvertFrom-Json).hash
$o = Person addon add printer --yes --expect $h2
if ($rc -ne 0) { $fail += "the new yes (exit $rc): $o" }
$o = Person printer status
if ($rc -ne 0) { $fail += "after the new yes: $o" }
$o = Person addon remove printer; $o = Person addon uninstall printer
if ($rc -ne 0) { $fail += "uninstall (exit $rc): $o" }
$o = Person addon list
if ($o -notmatch 'Made here, ready to turn on') { $fail += "not listed again after uninstall: $o" }
orch stop --all *> $null
if ($fail.Count) { Write-Output "FAILED:"; $fail | ForEach-Object { Write-Output "  $_" }; exit 1 }
Write-Output "PASSED: made by a helper, checked, tried; a helper refused; turned on by the person; a teammate's change needed a new yes; uninstalled on Windows"
exit 0
