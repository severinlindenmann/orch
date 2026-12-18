# Turn Windows Update off in a fresh winvm clone (ORCH-4421). Runs inside the clone as dev (winvm run), before
# run.sh sets the clone's clock. The golden image was last updated on 6 Nov 2026; while every clone booted one
# hour behind, https failed and Windows Update found nothing. Since the clock is right (ORCH-4198), each clone
# found ~45 updates and downloaded and installed them during the tests: the suite ran 3x slower, hit the 3 h
# limit, and the CLI smoke then ran beside the still running tests (develop 133a7594). A clone is thrown away
# after one run, so it never needs an update; the golden image is updated by hand.
# Best effort: a step Windows refuses is printed, never fatal (the run then is only slower).
$ErrorActionPreference = "Continue"

# The policy Windows Update and its repair service read: no automatic updates on this machine.
$au = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU"
try {
    New-Item -Path $au -Force -ErrorAction Stop | Out-Null
    Set-ItemProperty -Path $au -Name NoAutoUpdate -Value 1 -Type DWord -ErrorAction Stop
    Set-ItemProperty -Path $au -Name AUOptions -Value 1 -Type DWord -ErrorAction Stop
} catch { "update policy: $($_.Exception.Message)" | Write-Host }

# The scheduled scans that start the update orchestrator.
try {
    Get-ScheduledTask -TaskPath "\Microsoft\Windows\UpdateOrchestrator\" -ErrorAction Stop |
        Disable-ScheduledTask -ErrorAction Stop | Out-Null
} catch { "update tasks: $($_.Exception.Message)" | Write-Host }

# The services that look for, download and install updates.
foreach ($s in "UsoSvc", "wuauserv", "BITS", "DoSvc") {
    try { Set-Service -Name $s -StartupType Disabled -ErrorAction Stop }
    catch { "${s} start type: $($_.Exception.Message)" | Write-Host }
    try { Stop-Service -Name $s -Force -ErrorAction Stop }
    catch { "${s} stop: $($_.Exception.Message)" | Write-Host }
}
Get-Service UsoSvc, wuauserv, BITS, DoSvc -ErrorAction SilentlyContinue |
    ForEach-Object { "update service $($_.Name): $($_.Status), $($_.StartType)" } | Write-Host
exit 0
