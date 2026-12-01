$ErrorActionPreference = 'Stop'

$ProjectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$LogPath = Join-Path $ProjectRoot 'logs\persona-server-refresh.log'
$TaskName = 'Independent AI Server'
$Port = 8000
$ExpectedPython = Join-Path $ProjectRoot '.venv\Scripts\pythonw.exe'
$ExpectedStartScript = Join-Path $ProjectRoot 'start_background.pyw'
$ExpectedIdentity = [Security.Principal.WindowsIdentity]::GetCurrent().Name

function Write-RefreshLog([string]$Message) {
    $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
}

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $LogPath) | Out-Null
Write-RefreshLog 'Beginning project-scoped server refresh.'

$Task = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop
$TaskAction = $Task.Actions | Select-Object -First 1
if (-not $TaskAction -or
    -not [string]::Equals($TaskAction.Execute, $ExpectedPython, [StringComparison]::OrdinalIgnoreCase) -or
    -not [string]::Equals($TaskAction.WorkingDirectory, $ProjectRoot, [StringComparison]::OrdinalIgnoreCase) -or
    $TaskAction.Arguments -notmatch [regex]::Escape($ExpectedStartScript)) {
    throw 'Stopped: the scheduled task no longer matches the reviewed Persona project launcher.'
}

$RootPattern = [regex]::Escape($ProjectRoot)
$StartPattern = [regex]::Escape($ExpectedStartScript)
$PythonPattern = [regex]::Escape($ExpectedPython)
$Candidates = @(Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" | Where-Object {
    $_.CommandLine -and $_.CommandLine -match $RootPattern -and
    $_.CommandLine -match $PythonPattern -and $_.CommandLine -match $StartPattern
})

foreach ($Process in $Candidates) {
    $Owner = Invoke-CimMethod -InputObject $Process -MethodName GetOwner
    $ProcessOwner = if ($Owner.ReturnValue -eq 0) { '{0}\{1}' -f $Owner.Domain, $Owner.User } else { '' }
    if (-not [string]::Equals($ProcessOwner, $ExpectedIdentity, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Stopped: matching server PID $($Process.ProcessId) is not owned by the current account."
    }
}

foreach ($Process in $Candidates) {
    Write-RefreshLog "Stopping project server PID $($Process.ProcessId)."
    if (Get-Process -Id $Process.ProcessId -ErrorAction SilentlyContinue) {
        Stop-Process -Id $Process.ProcessId -Force -ErrorAction SilentlyContinue
    }
}

$StopDeadline = (Get-Date).AddSeconds(20)
do {
    $Listeners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
    if (-not $Listeners.Count) { break }
    Start-Sleep -Seconds 1
} while ((Get-Date) -lt $StopDeadline)
if ($Listeners.Count) {
    $ListenerIds = ($Listeners.OwningProcess | Sort-Object -Unique) -join ', '
    throw "Stopped: port $Port remains owned by PID(s) $ListenerIds; no replacement server was started."
}
Write-RefreshLog 'Verified port 8000 is free.'

$TaskStartedAt = Get-Date
Start-ScheduledTask -TaskName $TaskName
Write-RefreshLog 'Started the existing Independent AI Server scheduled task.'
$StartDeadline = (Get-Date).AddSeconds(240)
do {
    $Listeners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
    if ($Listeners.Count) {
        Write-RefreshLog 'Verified the Persona server is listening on port 8000.'
        Write-Output 'REFRESH=complete; listener=verified; desktop_window=left_open'
        exit 0
    }
    $TaskInfo = Get-ScheduledTaskInfo -TaskName $TaskName
    if ((Get-Date) -gt $TaskStartedAt.AddSeconds(20) -and
        (Get-ScheduledTask -TaskName $TaskName).State -eq 'Ready' -and
        $TaskInfo.LastTaskResult -notin @(0, 267009)) {
        throw "The scheduled server task exited before opening port $Port (result $($TaskInfo.LastTaskResult))."
    }
    Start-Sleep -Seconds 3
} while ((Get-Date) -lt $StartDeadline)

throw "The scheduled server did not listen on port $Port within four minutes. Review logs\scheduled-server.log."
