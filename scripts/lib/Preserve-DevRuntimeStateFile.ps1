function Preserve-DevRuntimeStateFile {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)] [string]$LegacyPath,
        [Parameter(Mandatory = $true)] [string]$RuntimePath,
        [Parameter(Mandatory = $true)] [string]$BackupPath
    )

    if (-not (Test-Path -LiteralPath $LegacyPath -PathType Leaf)) { return $null }
    $runtimeDirectory = Split-Path -Parent $RuntimePath
    if (-not (Test-Path -LiteralPath $runtimeDirectory -PathType Container)) {
        New-Item -ItemType Directory -Path $runtimeDirectory -Force | Out-Null
    }

    $legacyHash = (Get-FileHash -LiteralPath $LegacyPath).Hash
    if (-not (Test-Path -LiteralPath $RuntimePath -PathType Leaf)) {
        Copy-Item -LiteralPath $LegacyPath -Destination $RuntimePath
        if ((Get-FileHash -LiteralPath $RuntimePath).Hash -cne $legacyHash) {
            throw "Runtime-state migration failed its hash check; preserving the legacy file: $LegacyPath"
        }
        return $RuntimePath
    }

    $runtimeHash = (Get-FileHash -LiteralPath $RuntimePath).Hash
    if ($legacyHash -ceq $runtimeHash) { return $RuntimePath }

    if (Test-Path -LiteralPath $BackupPath -PathType Leaf) {
        if ((Get-FileHash -LiteralPath $BackupPath).Hash -cne $legacyHash) {
            throw "A different legacy cache backup already exists; preserving both files: $BackupPath"
        }
    } else {
        $backupDirectory = Split-Path -Parent $BackupPath
        if (-not (Test-Path -LiteralPath $backupDirectory -PathType Container)) {
            New-Item -ItemType Directory -Path $backupDirectory -Force | Out-Null
        }
        Copy-Item -LiteralPath $LegacyPath -Destination $BackupPath
        if ((Get-FileHash -LiteralPath $BackupPath).Hash -cne $legacyHash) {
            throw "Legacy runtime-state backup failed its hash check; preserving both files: $LegacyPath"
        }
    }

    return $BackupPath
}
