function Resolve-DevStorefrontPath {
    param([Parameter(Mandatory = $true)][string]$RepositoryRoot)

    $configuredPath = [Environment]::GetEnvironmentVariable('FLIPFLOP_DEV_STOREFRONT_REPO')
    $storefrontPath = if ([string]::IsNullOrWhiteSpace($configuredPath)) {
        Join-Path (Split-Path -Parent ([System.IO.Path]::GetFullPath($RepositoryRoot))) 'FlipFlop.shop'
    } else {
        $configuredPath.Trim()
    }

    return [System.IO.Path]::GetFullPath($storefrontPath)
}
