param(
    [string]$ProjectDir = (Split-Path -Parent $PSScriptRoot),
    [string]$Name = ((([char]0x6625) + ([char]0x98CE))),
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$ProjectDir = (Resolve-Path -LiteralPath $ProjectDir).Path
$launcherName = ((([char]0x542F) + ([char]0x52A8)) + $Name + ".bat")
$launcher = Join-Path $ProjectDir $launcherName
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    throw "Launcher not found: $launcher"
}
$desktop = [Environment]::GetFolderPath("Desktop")
if (-not $desktop) {
    throw "Cannot resolve the current user's Desktop folder."
}
$linkPath = Join-Path $desktop ($Name + ".lnk")
if ((Test-Path -LiteralPath $linkPath) -and -not $Force) {
    Write-Output "SHORTCUT_EXISTS $linkPath"
    exit 10
}
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($linkPath)
$shortcut.TargetPath = $launcher
$shortcut.WorkingDirectory = $ProjectDir
$shortcut.Description = "Start Chunfeng and open the local web UI; close the launcher window to stop."
$shortcut.WindowStyle = 1
$iconPath = Join-Path $ProjectDir "chunfeng_m5\web\assets\icon-spring.ico"
if (Test-Path -LiteralPath $iconPath -PathType Leaf) {
    $shortcut.IconLocation = "$iconPath,0"
}
$shortcut.Save()
if (-not (Test-Path -LiteralPath $linkPath -PathType Leaf)) {
    throw "Shortcut creation failed: $linkPath"
}
Write-Output "SHORTCUT_CREATED $linkPath"
