$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\lib\Preserve-DevRuntimeStateFile.ps1')

$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) "flipflop-runtime-state-$([guid]::NewGuid().ToString('N'))"
$tempRoot = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath()).TrimEnd('\') + '\'
$testRootFull = [System.IO.Path]::GetFullPath($testRoot).TrimEnd('\') + '\'
if (-not $testRootFull.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Test fixture path escaped the temporary directory: $testRootFull"
}

try {
    $data = Join-Path $testRoot 'data'
    $runtimeState = Join-Path $data 'runtime-state'
    New-Item -ItemType Directory -Path $runtimeState -Force | Out-Null
    $legacy = Join-Path $data 'cache.json'
    $current = Join-Path $runtimeState 'cache.json'
    $backup = Join-Path $runtimeState 'migration-backups\test-commit\legacy-cache.json'
    Set-Content -LiteralPath $legacy -Value '{"version":"legacy"}' -NoNewline
    Set-Content -LiteralPath $current -Value '{"version":"runtime"}' -NoNewline

    $preserved = Preserve-DevRuntimeStateFile -LegacyPath $legacy -RuntimePath $current -BackupPath $backup
    if ($preserved -cne $backup) { throw "Expected differing legacy state to be archived at $backup, got $preserved" }
    if ((Get-Content -LiteralPath $current -Raw) -cne '{"version":"runtime"}') { throw 'Active runtime state changed during archival.' }
    if ((Get-Content -LiteralPath $backup -Raw) -cne '{"version":"legacy"}') { throw 'Legacy state was not preserved exactly.' }
    if ((Preserve-DevRuntimeStateFile -LegacyPath $legacy -RuntimePath $current -BackupPath $backup) -cne $backup) {
        throw 'Repeated archival was not idempotent.'
    }

    $uncopiedLegacy = Join-Path $data 'second-cache.json'
    $uncopiedRuntime = Join-Path $runtimeState 'second-cache.json'
    Set-Content -LiteralPath $uncopiedLegacy -Value '{"version":"only-legacy"}' -NoNewline
    $result = Preserve-DevRuntimeStateFile -LegacyPath $uncopiedLegacy -RuntimePath $uncopiedRuntime -BackupPath (Join-Path $runtimeState 'migration-backups\test-commit\legacy-second-cache.json')
    if ($result -cne $uncopiedRuntime -or (Get-Content -LiteralPath $uncopiedRuntime -Raw) -cne '{"version":"only-legacy"}') {
        throw 'A missing runtime-state file was not initialized from the legacy file.'
    }

    Write-Output 'PASS: differing legacy data is archived losslessly, active runtime data is retained, and migration is idempotent.'
} finally {
    if (Test-Path -LiteralPath $testRoot) { Remove-Item -LiteralPath $testRoot -Recurse -Force }
}
