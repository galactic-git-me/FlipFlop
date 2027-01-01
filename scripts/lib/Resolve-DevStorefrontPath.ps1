function Resolve-DevStorefrontPath {
    param([Parameter(Mandatory = $true)][string]$RepositoryRoot)

    $configuredPath = [Environment]::GetEnvironmentVariable('FLIPFLOP_DEV_STOREFRONT_REPO')
    $storefrontPath = if ([string]::IsNullOrWhiteSpace($configuredPath)) {
        Join-Path (Split-Path -Parent ([System.IO.Path]::GetFullPath($RepositoryRoot))) 'FlipFlop.shop'
    } else {
        $configuredPath.Trim()
    }

    $fullPath = [System.IO.Path]::GetFullPath($storefrontPath)
    return Resolve-StorefrontReparsePoint -Path $fullPath
}

# Next.js joins its paths onto the working directory, and a Windows junction
# is not a real directory for that join: use the link's target instead.
function Resolve-StorefrontReparsePoint {
    param([Parameter(Mandatory = $true)][string]$Path)

    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if (-not $item -or -not $item.LinkType -or $item.LinkType -notin @('Junction', 'SymbolicLink')) {
        return $Path
    }
    $target = @($item.Target)[0]
    if ([string]::IsNullOrWhiteSpace($target)) { return $Path }
    $target = $target -replace '^(?:\\\?\?\\|\\\\\?\\)UNC\\', '\\'
    $target = $target -replace '^(?:\\\?\?\\|\\\\\?\\)', ''
    if (-not [System.IO.Path]::IsPathRooted($target)) {
        $linkParent = [System.IO.Path]::GetDirectoryName($Path)
        $target = [System.IO.Path]::Combine($linkParent, $target)
    }
    return [System.IO.Path]::GetFullPath($target)
}
