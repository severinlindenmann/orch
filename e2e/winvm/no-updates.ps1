# Turn Windows Update off in a fresh winvm clone (ORCH-4421). Runs inside the clone as dev (winvm run), before
# run.sh sets the clone's clock. The golden image was last updated on 6 Nov 2026; while every clone booted one
# hour behind, https failed and Windows Update found nothing. Since the clock is right (ORCH-4198), each clone
# found ~45 updates and downloaded and installed them during the tests: the suite ran 3x slower, hit the 3 h
# limit, and the CLI smoke then ran beside the still running tests (develop 133a7594). A clone is thrown away
# after one run, so it never needs an update; the golden image is updated by hand.
# The same later for everything else that updates itself (ORCH-6923, a full run took 6 h instead of 70 min): the
# older the golden image, the more each clone fetches. Seen in a running clone on 31 Dec: Edge installed a new version
# (over 1 GB written), Defender updated itself and scanned what setup and the tests wrote on all cores, and Windows
# had set the Windows Update service back from Disabled to Manual.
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
# Windows switches the update service back on by itself: give it no server to ask.
$wu = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate"
try {
    foreach ($n in "WUServer", "WUStatusServer") {
        Set-ItemProperty -Path $wu -Name $n -Value "http://127.0.0.1:9" -Type String -ErrorAction Stop
    }
    Set-ItemProperty -Path $wu -Name DoNotConnectToWindowsUpdateInternetLocations -Value 1 -Type DWord -ErrorAction Stop
    Set-ItemProperty -Path $au -Name UseWUServer -Value 1 -Type DWord -ErrorAction Stop
} catch { "update server: $($_.Exception.Message)" | Write-Host }

# Edge has an updater of its own: its services, its scheduled tasks and whatever already runs.
try {
    Get-ScheduledTask -TaskName "MicrosoftEdgeUpdate*" -ErrorAction Stop |
        Disable-ScheduledTask -ErrorAction Stop | Out-Null
} catch { "Edge update tasks: $($_.Exception.Message)" | Write-Host }
foreach ($s in "edgeupdate", "edgeupdatem") {
    try { Set-Service -Name $s -StartupType Disabled -ErrorAction Stop }
    catch { "${s} start type: $($_.Exception.Message)" | Write-Host }
    try { Stop-Service -Name $s -Force -ErrorAction Stop }
    catch { "${s} stop: $($_.Exception.Message)" | Write-Host }
}
Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "*\Microsoft\EdgeUpdate\*" } |
    Stop-Process -Force -ErrorAction SilentlyContinue

# Defender: do not scan the source, the venv, the test temp files and the uv cache. GitHub's Windows runners do not
# scan theirs either. Tamper protection refuses to switch Defender off, exclusions it takes.
try {
    New-Item -ItemType Directory -Force "C:\ci" -ErrorAction Stop | Out-Null
    Add-MpPreference -ExclusionPath "C:\ci", "C:\Users" -ErrorAction Stop
} catch { "Defender exclusions: $($_.Exception.Message)" | Write-Host }
"Defender exclusions: $((Get-MpPreference -ErrorAction SilentlyContinue).ExclusionPath -join ', ')" | Write-Host

Get-Service UsoSvc, wuauserv, BITS, DoSvc, edgeupdate, edgeupdatem -ErrorAction SilentlyContinue |
    ForEach-Object { "update service $($_.Name): $($_.Status), $($_.StartType)" } | Write-Host
exit 0
