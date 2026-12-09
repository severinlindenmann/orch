# Monitor's fixed read-only probe for a Windows computer (ORCH-3578). It only reads: processor, memory, every
# volume with a drive letter, and the process table (names, memory, no command lines). One JSON line on stdout.
$ErrorActionPreference = 'SilentlyContinue'
$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
$cpu = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
$vols = @(Get-Volume | Where-Object { $_.DriveLetter -and $_.Size -gt 0 } | ForEach-Object {
    @{ letter = [string]$_.DriveLetter; type = [string]$_.DriveType; label = [string]$_.FileSystemLabel;
       size = [int64]$_.Size; free = [int64]$_.SizeRemaining } })
$procs = @(Get-Process | ForEach-Object {
    @{ pid = $_.Id; name = [string]$_.ProcessName; ws = [int64]$_.WorkingSet64 } })
$out = @{
    schema = 'orch.monitor.probe.windows/1'
    cores = [int]$cs.NumberOfLogicalProcessors
    cpu_pct = $cpu
    memory_total_kb = [int64]$os.TotalVisibleMemorySize
    memory_free_kb = [int64]$os.FreePhysicalMemory
    swap_total_kb = [int64]$os.SizeStoredInPagingFiles
    swap_free_kb = [int64]$os.FreeSpaceInPagingFiles
    volumes = $vols
    procs = $procs
}
Write-Output ('@@json ' + ($out | ConvertTo-Json -Compress -Depth 4))
