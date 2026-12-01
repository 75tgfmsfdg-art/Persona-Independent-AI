#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'

$keyPath = 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\OpenAL'
$nativeKey = 'HKLM\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\OpenAL'
$installer = 'C:\Program Files (x86)\OpenAL\oalinst.exe'
$projectRoot = Split-Path -Parent $PSScriptRoot

if (-not (Test-Path $keyPath) -or -not (Test-Path $installer)) {
    throw 'The expected OpenAL uninstall record or installer file was not found. No change made.'
}
$entry = Get-ItemProperty $keyPath
if ($entry.DisplayName -ne 'OpenAL' -or
    $entry.UninstallString -notmatch 'OpenAL\\oalinst\.exe.*\/U') {
    throw 'The OpenAL uninstall record does not match the inspected product. No change made.'
}
if (-not [string]::IsNullOrWhiteSpace([string]$entry.DisplayVersion)) {
    throw "OpenAL already has DisplayVersion '$($entry.DisplayVersion)'. No change made."
}

$signature = Get-AuthenticodeSignature $installer
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Creative Labs Inc') {
    throw 'The installed OpenAL executable does not have the expected valid Creative Labs signature. No change made.'
}

$backupDir = Join-Path $projectRoot 'backups'
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = Join-Path $backupDir "openal-uninstall-key-before-version-fix-$stamp.reg"
& reg.exe export $nativeKey $backup /y | Out-Null
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $backup)) {
    throw 'Could not export the OpenAL registry key. No change made.'
}

New-ItemProperty -LiteralPath $keyPath -Name DisplayVersion -Value '1.1' -PropertyType String -Force | Out-Null
$verified = Get-ItemProperty $keyPath
if ($verified.DisplayVersion -ne '1.1') {
    throw 'Registry read-back failed. Restore the exported key if needed.'
}
$result = "SUCCESS: added OpenAL DisplayVersion 1.1 to the matching uninstall record. Backup: $backup"
Write-Host $result
Set-Content -LiteralPath ($backup -replace '\.reg$', '.result.txt') -Value $result -Encoding utf8
