# SPDX-License-Identifier: GPL-3.0-only
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Build,
    [Parameter(Mandatory)][string]$Dist,
    [string]$Python = 'python'
)
$ErrorActionPreference='Stop'
$buildDir=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Build)
$distDir=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Dist)
if (Test-Path -LiteralPath (Join-Path $distDir 'AudioControl')) {
    throw 'Choose a new -Dist directory. The requested output already contains AudioControl.'
}
& $Python -I -B -c "import PyInstaller,struct; assert struct.calcsize('P') == 8; print('PyInstaller',PyInstaller.__version__)"
if ($LASTEXITCODE -ne 0) {throw 'Use 64-bit Python with PyInstaller 6.16.0.'}
$env:PYINSTALLER_CONFIG_DIR=Join-Path $buildDir 'cache'
& $Python -I -B -m PyInstaller --distpath $distDir --workpath $buildDir (Join-Path $PSScriptRoot 'AudioControl.spec')
if ($LASTEXITCODE -ne 0) {throw 'PyInstaller failed'}
$cli=Join-Path $distDir 'AudioControl/AudioControlAPI.exe'
& $cli config
if ($LASTEXITCODE -ne 0) {throw 'Client smoke test failed'}
