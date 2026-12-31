# SPDX-License-Identifier: GPL-3.0-only
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Build,
    [Parameter(Mandatory)][string]$Install,
    [ValidateRange(0,65535)][int]$Revision=1
)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$buildDir=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Build)
$installDir=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Install)
cmake -S $root -B $buildDir -G Ninja '-DCMAKE_BUILD_TYPE=Release' "-DCMAKE_INSTALL_PREFIX=$installDir" "-DAC_BRIDGE_BUILD=$Revision" '-DBUILD_TESTING=ON'
if ($LASTEXITCODE -ne 0) { throw 'CMake configuration failed' }
cmake --build $buildDir --parallel 3
if ($LASTEXITCODE -ne 0) { throw 'Bridge compilation failed' }
ctest --test-dir $buildDir --output-on-failure
if ($LASTEXITCODE -ne 0) { throw 'ABI tests failed' }
cmake --install $buildDir
if ($LASTEXITCODE -ne 0) { throw 'Bridge staging failed' }
Get-FileHash -LiteralPath (Join-Path $installDir 'bin/AudioControlBridge.dll') -Algorithm SHA256
