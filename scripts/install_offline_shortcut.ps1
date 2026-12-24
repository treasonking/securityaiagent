# Run from an installed checkout with the built UI and its own Python 3.12 venv.
$ErrorActionPreference = 'Stop'
$release = Split-Path -Parent $PSScriptRoot
$python = Join-Path $release '.venv\Scripts\pythonw.exe'
$launcher = Join-Path $PSScriptRoot 'desktop_offline_logs.py'
foreach ($path in @($python, $launcher, (Join-Path $release 'frontend\dist\index.html'))) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing file: $path" }
}
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$location = Join-Path $desktop 'SecurityLab - 오프라인 로그 분석.lnk'
if (Test-Path -LiteralPath $location) { throw "Shortcut already exists: $location" }
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($location)
$shortcut.TargetPath = $python
$shortcut.Arguments = '-I -X utf8 "' + $launcher + '"'
$shortcut.WorkingDirectory = $release
$shortcut.Description = '오프라인 로그 분석 서버를 시작하고 기본 브라우저를 엽니다.'
$shortcut.IconLocation = "$env:SystemRoot\System32\perfmon.exe,0"
$shortcut.Save()
Write-Output $location
