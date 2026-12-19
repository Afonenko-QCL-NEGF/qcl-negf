# Read-only Windows worker sample. Send stdout to a private, local JSON file.
param(
    [Parameter(Mandatory=$true)][string]$Machine,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-zA-Z]$')][string]$DriveLetter,
    [ValidateRange(1,3600)][int]$Seconds = 60
)
$ErrorActionPreference = 'Stop'
if ($Machine.Split('.')[0] -ne $env:COMPUTERNAME) { throw 'Wrong worker' }

function Read-JuliaCpu {
    $usage = @{}
    Get-Process -Name julia -ErrorAction SilentlyContinue | ForEach-Object {
        if ($null -ne $_.StartTime -and $null -ne $_.CPU) {
            $usage["$($_.Id)-$($_.StartTime.Ticks)"] = $_.CPU
        }
    }
    return $usage
}

$first = Read-JuliaCpu
$timer = [System.Diagnostics.Stopwatch]::StartNew()
Start-Sleep -Seconds $Seconds
$last = Read-JuliaCpu
$elapsed = $timer.Elapsed.TotalSeconds
$total = 0
$count = 0
foreach ($key in $last.Keys) {
    if ($first.ContainsKey($key)) {
        $total += $last[$key] - $first[$key]
        $count++
    }
}
$os = Get-CimInstance Win32_OperatingSystem
$volume = Get-Volume -DriveLetter $DriveLetter -ErrorAction SilentlyContinue
@{
    machine = $Machine
    measured_at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
    julia_processes = $last.Count
    julia_processes_both_samples = $count
    julia_cpu = $total / $elapsed
    seconds = $elapsed
    vm_total_mib = [math]::Floor($os.TotalVisibleMemorySize / 1024)
    vm_available_mib = [math]::Floor($os.FreePhysicalMemory / 1024)
    storage_ok = ($null -ne $volume -and $volume.HealthStatus -eq 'Healthy')
    disk_available_kib = [math]::Floor($volume.SizeRemaining / 1024)
} | ConvertTo-Json -Compress
