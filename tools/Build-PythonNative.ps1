# SPDX-License-Identifier: GPL-3.0-only
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$root = Join-Path (Split-Path -Parent $PSScriptRoot) 'python\audatown'
$src = Join-Path $root '_scan.rs'
$out = Join-Path $root '_scan.dll'
rustc --edition 2021 --target x86_64-pc-windows-msvc --crate-name audatown_scan --crate-type cdylib -C opt-level=3 -C panic=abort -C strip=symbols $src -o $out
if ($LASTEXITCODE) {throw 'Failed to build the optional Rust reader.'}
Write-Output "Optional native clock reader: $out"
