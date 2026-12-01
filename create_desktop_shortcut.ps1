$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$GuiScript = Join-Path $ProjectRoot "desktop_gui.py"
$Pythonw = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"

if (-not (Test-Path $GuiScript)) {
    throw "Desktop application file is missing: $GuiScript"
}
if (-not (Test-Path $Pythonw)) {
    throw "Project Python is missing. Run .\install.ps1 first."
}

$Desktop = [Environment]::GetFolderPath("DesktopDirectory")
$ShortcutPath = Join-Path $Desktop "Independent AI.lnk"
$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $Pythonw
$Shortcut.Arguments = "`"$GuiScript`""
$Shortcut.WorkingDirectory = $ProjectRoot
$Shortcut.Description = "Launch the local Independent AI desktop app"
$Shortcut.IconLocation = "$env:SystemRoot\System32\shell32.dll,167"
$Shortcut.Save()
Write-Host "Created desktop shortcut: $ShortcutPath"
