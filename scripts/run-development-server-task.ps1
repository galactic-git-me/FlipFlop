param(
    [Parameter(Mandatory = $true)]
    [string]$RepositoryRoot,

    [Parameter(Mandatory = $true)]
    [string]$StorefrontRepository,

    [Parameter(Mandatory = $true)]
    [ValidateRange(1024, 65535)]
    [int]$AdminPort,

    [Parameter(Mandatory = $true)]
    [ValidateRange(1024, 65535)]
    [int]$StorefrontPort
)

$ErrorActionPreference = 'Stop'
$runtimeRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$repositoryRoot = (Resolve-Path -LiteralPath $RepositoryRoot).Path
$storefrontRepository = (Resolve-Path -LiteralPath $StorefrontRepository).Path
$expectedCommit = (& git -C $runtimeRoot rev-parse HEAD 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $expectedCommit -notmatch '^[0-9a-f]{40}$') {
    throw 'Could not determine the detached DEV runtime source commit.'
}

$env:STOREFRONT_BUSINESS_DETAILS_PATH = Join-Path $repositoryRoot 'flipflop-api/data/storefront-business-details.json'
$env:STOREFRONT_POLICIES_PATH = Join-Path $repositoryRoot 'flipflop-api/data/storefront-policies.json'
$env:BUILD_ASSETS_DIR = Join-Path $repositoryRoot 'builds'
$env:FLIPFLOP_EXPECTED_SOURCE_COMMIT = $expectedCommit
$env:FLIPFLOP_WORKTREE_REPO = $repositoryRoot
$env:FLIPFLOP_DEV_STOREFRONT_REPO = $storefrontRepository
$env:FLIPFLOP_DEV_ADMIN_PORT = [string]$AdminPort
$env:FLIPFLOP_DEV_STOREFRONT_PORT = [string]$StorefrontPort

$launcher = Join-Path $runtimeRoot 'scripts/start-all-servers.ps1'
& (Join-Path $PSHOME 'pwsh.exe') -NoProfile -NonInteractive -ExecutionPolicy Bypass `
    -File $launcher -AllowDetachedDev
if ($LASTEXITCODE -ne 0) {
    throw "DEV server launcher exited with code $LASTEXITCODE."
}
