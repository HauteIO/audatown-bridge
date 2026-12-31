# SPDX-License-Identifier: GPL-3.0-only
# Use a Visual Studio 2022 x64 Native Tools PowerShell prompt.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$Qt,
    [Parameter(Mandatory)][string]$Build,
    [Parameter(Mandatory)][string]$Install,
    [string]$Cache,
    [switch]$ApplyPathFixes,
    [ValidateRange(1,64)][int]$Jobs=5
)
$ErrorActionPreference='Stop'
function Invoke-CheckedProgram {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {throw "$Program failed with code $LASTEXITCODE"}
}
$sourceDir=(Get-Item -LiteralPath $Source).FullName
$qtDir=(Get-Item -LiteralPath $Qt).FullName
$buildDir=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Build)
$installDir=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Install)
$revision='local'
if (Test-Path -LiteralPath (Join-Path $sourceDir '.git')) {
    $revision = git -C $sourceDir rev-parse --short=8 HEAD
    if ($LASTEXITCODE) {throw 'Could not determine the editor revision.'}
}
foreach ($file in @('src/app/appfactory.cpp','muse/framework/global/CMakeLists.txt','muse_deps/prebuilt.lock')) {
    if (-not (Test-Path -LiteralPath (Join-Path $sourceDir $file))) { throw "Missing Audatown source or submodule $file" }
}
if (-not (Test-Path -LiteralPath (Join-Path $qtDir 'bin/windeployqt.exe'))) { throw 'Qt MSVC x64 deployment tools required' }
$changes=@()
if ($ApplyPathFixes) {
    $fixes=Join-Path (Split-Path -Parent $PSScriptRoot) 'compat'
    $changes+=@{Root=$sourceDir; File=(Join-Path $fixes 'audatown-project-utf8.patch')}
    $changes+=@{Root=(Join-Path $sourceDir 'muse'); File=(Join-Path $fixes 'muse-log-utf8.patch')}
}
$pending=@()
foreach ($change in $changes) {
    # The proposed host and integration branches own the SQLite filename buffer.
    # Recognize the exact patch in reverse without modifying the checkout.
    & git -C $change.Root apply --reverse --check --quiet $change.File
    if ($LASTEXITCODE -eq 0) {
        Write-Output "Already applied: $(Split-Path -Leaf $change.File)"
        continue
    }
    Invoke-CheckedProgram git @('-C',$change.Root,'apply','--check','--whitespace=error-all',$change.File)
    $pending+=$change
}
foreach ($change in $pending) {
    Invoke-CheckedProgram git @('-C',$change.Root,'apply','--whitespace=error-all',$change.File)
}
if (-not (Test-Path -LiteralPath (Join-Path $sourceDir 'src/controlbridge/controlbridge.cpp'))) {
    throw 'Select a checkout with the control bridge integration first.'
}
$env:PATH=(Join-Path $qtDir 'bin')+';'+$env:PATH
$env:QTDIR=$qtDir
$configure=@('-S',$sourceDir,'-B',$buildDir,'-G','Ninja',"-DCMAKE_PREFIX_PATH=$qtDir",
    '-DCMAKE_BUILD_TYPE=RelWithDebInfo','-DMUSE_ENABLE_UNIT_TESTS=OFF','-DMUSE_COMPILE_USE_CCACHE=OFF',
    '-DAU4_BUILD_MODE=dev','-DAU4_BUILD_CONFIGURATION=app',"-DCMAKE_INSTALL_PREFIX=$installDir",
    "-DAU4_REVISION=$revision",'-DCMAKE_BUILD_NUMBER=1','-DAU_BUILD_CONTROL_BRIDGE=ON')
if ($Cache) {
    $env:EXTDEPS_CACHE=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Cache).Replace('\','/')
    $configure += "-DEXTDEPS_CACHE=$env:EXTDEPS_CACHE"
}
Invoke-CheckedProgram cmake $configure
if ($pending.Count -gt 0) {
    # A localized MSVC /showIncludes can miss the dependency of a generated
    # Unity source on the logger. Invalidate just that generated translation unit.
    $generated=Join-Path $buildDir 'muse/framework/global/CMakeFiles/muse_global.dir/Unity'
    if (Test-Path -LiteralPath $generated -PathType Container) {
        Get-ChildItem -LiteralPath $generated -Filter '*.cxx' -File | ForEach-Object {
            if (Select-String -LiteralPath $_.FullName -Pattern '/kors_logger/src/logdefdest.cpp' -SimpleMatch -Quiet) {
                $_.LastWriteTime = Get-Date
            }
        }
    }
}
Invoke-CheckedProgram cmake @('--build',$buildDir,'--target','audatown','translations','--parallel',"$Jobs")
Invoke-CheckedProgram cmake @('--install',$buildDir,'--config','RelWithDebInfo')
Write-Output "Integrated editor ready in $installDir. Install the separate bridge DLL alongside Audatown4.exe."
