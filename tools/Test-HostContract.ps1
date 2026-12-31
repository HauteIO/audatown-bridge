# SPDX-License-Identifier: GPL-3.0-only
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Source)
$ErrorActionPreference='Stop'
$root = Split-Path -Parent $PSScriptRoot
$hostDir = Join-Path $Source 'src/controlbridge'
$headers = @('include/ac_abi_01.h','tests/host/ac_engine_clock.h','tests/host/ac_clock.h')
foreach ($header in $headers) {
    $filename = Split-Path -Leaf $header
    $expected = [IO.File]::ReadAllText((Join-Path $root $header)) -replace '\r\n', "`n"
    $actual = [IO.File]::ReadAllText((Join-Path $hostDir $filename)) -replace '\r\n', "`n"
    if ($expected -cne $actual) {throw "Review differences with the host in $filename"}
    Write-Output "Matched $filename"
}
