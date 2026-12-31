$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\lib\Resolve-DevServerPorts.ps1')

$adminName = 'FLIPFLOP_DEV_ADMIN_PORT'
$storefrontName = 'FLIPFLOP_DEV_STOREFRONT_PORT'
$originalAdmin = [Environment]::GetEnvironmentVariable($adminName, 'Process')
$originalStorefront = [Environment]::GetEnvironmentVariable($storefrontName, 'Process')
try {
    [Environment]::SetEnvironmentVariable($adminName, '4321', 'Process')
    [Environment]::SetEnvironmentVariable($storefrontName, '4322', 'Process')
    $ports = Resolve-DevServerPorts
    if ($ports.Admin -ne 4321 -or $ports.Storefront -ne 4322) {
        throw 'DEV port resolver did not preserve configured listener ports.'
    }
} finally {
    [Environment]::SetEnvironmentVariable($adminName, $originalAdmin, 'Process')
    [Environment]::SetEnvironmentVariable($storefrontName, $originalStorefront, 'Process')
}

$deployScript = Get-Content -LiteralPath (Join-Path $PSScriptRoot '..\deploy-development.ps1') -Raw
$resolveIndex = $deployScript.IndexOf('$developmentPorts = Resolve-DevServerPorts', [StringComparison]::Ordinal)
$migrationIndex = $deployScript.IndexOf('if ($needsRuntimeStateMigration)', [StringComparison]::Ordinal)
if ($resolveIndex -lt 0 -or $migrationIndex -lt 0 -or $resolveIndex -gt $migrationIndex) {
    throw 'DEV ports must be resolved before runtime-state migration can stop or restart services.'
}

Write-Host 'Development deployment ports resolve before runtime-state migration.'
