$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\lib\Resolve-DevStorefrontPath.ps1')

$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) "flipflop-storefront-path-$([guid]::NewGuid().ToString('N'))"
$repository = Join-Path $testRoot 'FlipFlop'
$defaultStorefront = Join-Path $testRoot 'FlipFlop.shop'
$configuredStorefront = Join-Path $testRoot 'separate\FlipFlop.shop'
$originalOverride = [Environment]::GetEnvironmentVariable('FLIPFLOP_DEV_STOREFRONT_REPO')
$tempRoot = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath()).TrimEnd('\') + '\'
$testRootFull = [System.IO.Path]::GetFullPath($testRoot).TrimEnd('\') + '\'
if (-not $testRootFull.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Test fixture path escaped the temporary directory: $testRootFull"
}

try {
    New-Item -ItemType Directory -Path $repository, $defaultStorefront, $configuredStorefront -Force | Out-Null

    [Environment]::SetEnvironmentVariable('FLIPFLOP_DEV_STOREFRONT_REPO', $configuredStorefront)
    $actualOverride = Resolve-DevStorefrontPath -RepositoryRoot $repository
    if ($actualOverride -ine (Resolve-Path $configuredStorefront).Path) {
        throw "Configured storefront override was not selected: $actualOverride"
    }

    [Environment]::SetEnvironmentVariable('FLIPFLOP_DEV_STOREFRONT_REPO', $null)
    $actualDefault = Resolve-DevStorefrontPath -RepositoryRoot $repository
    if ($actualDefault -ine (Resolve-Path $defaultStorefront).Path) {
        throw "Sibling storefront fallback changed: $actualDefault"
    }

    # A junction must resolve to its real target: Next.js joins its paths onto
    # the cwd, so a junction path produced C:\...\FlipFlop.shop\D:\... 500s.
    $realStorefront = Join-Path $testRoot 'real\FlipFlop.shop'
    $junctionStorefront = Join-Path $testRoot 'junction\FlipFlop.shop'
    New-Item -ItemType Directory -Path $realStorefront, (Split-Path -Parent $junctionStorefront) -Force | Out-Null
    New-Item -ItemType Junction -Path $junctionStorefront -Target $realStorefront | Out-Null
    [Environment]::SetEnvironmentVariable('FLIPFLOP_DEV_STOREFRONT_REPO', $junctionStorefront)
    $actualJunction = Resolve-DevStorefrontPath -RepositoryRoot $repository
    if ($actualJunction -ine (Resolve-Path $realStorefront).Path) {
        throw "Junctioned storefront did not resolve to its real target: $actualJunction"
    }
    if ($actualJunction -match '\\\?\?\\|^\\\\\?\\') {
        throw "Resolved storefront path kept a reparse-point prefix: $actualJunction"
    }

    Write-Output 'PASS: DEV storefront resolver selects its configured checkout, preserves the sibling default and resolves junctions to their target.'
} finally {
    [Environment]::SetEnvironmentVariable('FLIPFLOP_DEV_STOREFRONT_REPO', $originalOverride)
    if (Test-Path -LiteralPath $testRoot) { Remove-Item -LiteralPath $testRoot -Recurse -Force }
}

# Supply raw targets to exercise both Windows UNC encodings without a network
# share and relative symlinks without requiring symlink creation privileges.
& {
    function Get-Item {
        param($LiteralPath, [switch]$Force, $ErrorAction)
        [pscustomobject]@{ LinkType = 'SymbolicLink'; Target = $case.Target }
    }

    $linkPath = Join-Path $testRoot 'links\FlipFlop.shop'
    $cases = @(
        @{ Target = '..\real\FlipFlop.shop'; Expected = $realStorefront }
        @{ Target = '\??\UNC\server\share\FlipFlop.shop'; Expected = '\\server\share\FlipFlop.shop' }
        @{ Target = '\\?\UNC\server\share\FlipFlop.shop'; Expected = '\\server\share\FlipFlop.shop' }
    )
    $failures = foreach ($case in $cases) {
        $actual = Resolve-StorefrontReparsePoint -Path $linkPath
        if ($actual -cne $case.Expected) {
            "Target '$($case.Target)' resolved to '$actual', expected '$($case.Expected)'"
        }
    }
    if ($failures) { throw ($failures -join [Environment]::NewLine) }
    Write-Output 'PASS: relative symlinks and both Windows UNC target prefixes resolve correctly.'
}
