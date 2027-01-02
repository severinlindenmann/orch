# Workspace tests in a winvm clone (ORCH-1127), the same flags as the Windows job in workspace.yml.
# Runs after setup.ps1. -Part K/N runs every N-th test (ci_parts.py); default: the whole suite.
# Positional order matters: run.sh passes "<part> <workers>" (winvm quotes arguments, so names never bind).
param(
    [string]$Part = "1/1",
    [int]$Workers = 4,
    # "short" = the fixed set for a small clone (ORCH-6529): start, add-on install, processes, paths.
    [string]$Set = "full",
    [string]$Python = "cpython-3.13-windows-x86_64-none"
)
$ErrorActionPreference = "Stop"
Set-Location "C:\ci\src\workspace"
# orch's safe git refuses a python inside the project folder: keep the venv outside (ORCH-32, workspace.yml).
$env:UV_PROJECT_ENVIRONMENT = "C:\ci\venv"
# orch's per-machine folder is a throwaway one, never the real ~/.orch-tool.
$env:ORCH_HOME = "C:\ci\orch-home"; $env:ORCH_HOME_STRICT = "1"
New-Item -ItemType Directory -Force $env:ORCH_HOME | Out-Null
# Windows PowerShell 5.1 with "Stop" turns any line a program writes to stderr (progress, warnings) into a
# fatal error: run programs through Invoke-Native, which judges them by their exit code only.
function Invoke-Native {
    $ErrorActionPreference = "Continue"
    & $args[0] @($args | Select-Object -Skip 1) 2>&1 | ForEach-Object { "$_" } | Write-Host
    return $LASTEXITCODE
}
$t = [Diagnostics.Stopwatch]::StartNew()
if ((Invoke-Native uv sync --python $Python) -ne 0) { throw "uv sync failed" }
"STEP sync $([int]$t.Elapsed.TotalSeconds)s" | Write-Host
$t.Restart()
# Time limit per test: 900 s here, not the 180 s of GitHub's Windows runners (workspace.yml), which keep judging
# speed. A clone shares the Mac host with other VMs at background priority: the same suite took 55 min to 2 h 40 min,
# and on a slow host single setups took 283 s and 325 s. The hang guard kills the whole worker on Windows, so a short
# limit turned develop red with no product change (ORCH-6728 small clone, ORCH-7034 full one): slow is not broken.
$files = @()
$Limit = 900
if ($Set -eq "short") {
    # A small clone means a busy host (ORCH-6728): two workers on 2 CPU and 4 GB ran 7 times slower than usual, tests
    # hit 300 s, the limit then, and the hang guard killed their workers. So one worker here.
    $Workers = 1
    $files = @("test_init.py", "test_cli_status_start.py", "test_addons.py", "test_cli_addons_conn.py",
        "test_procs.py", "test_windows_paths.py", "test_install_path.py") | ForEach-Object { "tests/$_" }
}
$rc = Invoke-Native uv run pytest -q @files -n $Workers --part $Part --budget $Limit --timeout $Limit --timeout-method thread --junitxml C:\ci\junit.xml
"STEP pytest $([int]$t.Elapsed.TotalSeconds)s rc=$rc" | Write-Host
exit $rc
