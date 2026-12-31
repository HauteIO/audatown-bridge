# SPDX-License-Identifier: GPL-3.0-only
# Stage a local test copy. For redistribution, add the relevant third-party notices and sources.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Editor,
    [Parameter(Mandatory)][string]$Bridge,
    [Parameter(Mandatory)][string]$Clients,
    [Parameter(Mandatory)][string]$Output,
    [ValidateSet('off','read','transport')][string]$DefaultAccess='off'
)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$target=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
if (Test-Path -LiteralPath $target) {throw 'Use a new empty destination.'}
foreach ($file in @((Join-Path $Editor 'bin/Audatown4.exe'),
                     (Join-Path $Editor 'bin/Qt6Core.dll'),
                     (Join-Path $Bridge 'bin/AudioControlBridge.dll'),
                     (Join-Path $Bridge 'bin/AudioClockProbe.exe'),
                     (Join-Path $Bridge 'bin/AudioClockSurvey.exe'),
                     (Join-Path $Clients 'AudioControlAPI.exe'),
                     (Join-Path $Clients '_internal/mcp-tools.json'))) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing $file" }
}
New-Item -ItemType Directory -Path $target | Out-Null
foreach ($source in @($Editor,$Clients)) {
    Get-ChildItem -LiteralPath $source -Force | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $target -Recurse
    }
}
Copy-Item -LiteralPath (Join-Path $Bridge 'bin/AudioControlBridge.dll') -Destination (Join-Path $target 'bin')
$dll=Join-Path $target 'bin/AudioControlBridge.dll'
$settings=[ordered]@{
    format=1
    defaultAccess=$DefaultAccess
    bridgeSha256=(Get-FileHash -LiteralPath $dll -Algorithm SHA256).Hash.ToLowerInvariant()
}
$settings | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $target 'bin/AudioControl.json') -Encoding ascii
foreach ($name in @('AudioClockProbe.exe','AudioClockSurvey.exe')) {
    Copy-Item -LiteralPath (Join-Path $Bridge "bin/$name") -Destination $target
}
Copy-Item -LiteralPath (Join-Path $root 'LICENSE.txt') -Destination (Join-Path $target 'LICENSE-AudioControl.txt')
Write-Output "Open $target\bin\Audatown4.exe. Automatic bridge access is $DefaultAccess on a fresh profile."
