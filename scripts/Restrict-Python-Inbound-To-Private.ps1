#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $env:LOCALAPPDATA 'Python\PythonCore-3.15-64\python.exe'
$personaPythonw = Join-Path $projectRoot '.venv\independent-ai-runtime\pythonw.exe'
$expectedPrograms = @((Resolve-Path $pythonExe).Path, (Resolve-Path $personaPythonw).Path)

$wifi = Get-NetConnectionProfile | Where-Object InterfaceAlias -eq 'Wi-Fi'
if (-not $wifi -or $wifi.NetworkCategory -ne 'Private') {
    throw 'The Wi-Fi profile is not Private. No firewall rules were changed.'
}

$rules = @(Get-NetFirewallRule -Enabled True -Direction Inbound -Action Allow |
    Where-Object { $_.DisplayName -in @('python.exe', 'pythonw.exe') -and $_.Profile.ToString() -match 'Public' })
if ($rules.Count -ne 4) {
    throw "Expected exactly four generic Python rules with Public access; found $($rules.Count). No changes were made."
}

$captured = @()
foreach ($rule in $rules) {
    $app = Get-NetFirewallApplicationFilter -AssociatedNetFirewallRule $rule
    $port = Get-NetFirewallPortFilter -AssociatedNetFirewallRule $rule
    $address = Get-NetFirewallAddressFilter -AssociatedNetFirewallRule $rule
    if ($app.Program -notin $expectedPrograms -or
        $port.Protocol -notin @('TCP', 'UDP') -or
        $port.LocalPort -notcontains 'Any' -or
        $address.RemoteAddress -notcontains 'Any') {
        throw "Rule '$($rule.Name)' differs from the reviewed scope. No rules were changed."
    }
    $captured += [pscustomobject]@{
        Name = $rule.Name
        DisplayName = $rule.DisplayName
        Profile = $rule.Profile.ToString()
        Program = $app.Program
        Protocol = $port.Protocol
        LocalPort = @($port.LocalPort)
        RemoteAddress = @($address.RemoteAddress)
    }
}

$phoneRules = @(Get-NetFirewallRule -Enabled True -Direction Inbound -Action Allow |
    Where-Object { $_.DisplayName -in @('Independent AI Phone Access (Wi-Fi)', 'Independent AI Phone Access (Wi-Fi - Background)') })
if ($phoneRules.Count -ne 2) {
    throw 'The two dedicated phone-access rules were not found. No firewall rules were changed.'
}
foreach ($rule in $phoneRules) {
    $port = Get-NetFirewallPortFilter -AssociatedNetFirewallRule $rule
    $address = Get-NetFirewallAddressFilter -AssociatedNetFirewallRule $rule
    if ($rule.Profile.ToString() -ne 'Private' -or $port.LocalPort -notcontains '8000' -or
        $address.RemoteAddress -notcontains '192.168.1.0/255.255.255.0') {
        throw "Dedicated phone rule '$($rule.DisplayName)' differs from its approved private subnet scope. No changes were made."
    }
}

$backupDir = Join-Path $projectRoot 'backups'
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backupPath = Join-Path $backupDir "python-firewall-before-private-only-$stamp.json"
$captured | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $backupPath -Encoding utf8

try {
    foreach ($item in $captured) {
        Set-NetFirewallRule -Name $item.Name -Profile Private
    }
    $verified = @(Get-NetFirewallRule -Name $captured.Name)
    if ($verified.Count -ne 4 -or ($verified | Where-Object { $_.Profile.ToString() -ne 'Private' })) {
        throw 'Read-back verification failed after applying the Private-only scope.'
    }
    $result = "SUCCESS: restricted $($verified.Count) generic Python inbound rules to Private only. Dedicated phone rules remain Private, TCP 8000, home subnet only. Backup: $backupPath"
    Write-Host $result
    Set-Content -LiteralPath ($backupPath -replace '\.json$', '.result.txt') -Value $result -Encoding utf8
}
catch {
    foreach ($item in $captured) {
        Set-NetFirewallRule -Name $item.Name -Profile ($item.Profile -split ',\s*')
    }
    throw
}
