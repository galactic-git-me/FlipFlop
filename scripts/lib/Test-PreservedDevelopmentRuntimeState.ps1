function Test-PreservedDevelopmentRuntimeState {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$RuntimePath,

        [Parameter(Mandatory = $true)]
        [string]$TargetCommit,

        [Parameter(Mandatory = $true)]
        [string]$ChangeCode,

        [Parameter(Mandatory = $true)]
        [string]$ChangePath
    )

    $normalizedPath = $ChangePath.Replace('\', '/')
    $trackedRuntimeStatePaths = @(
        'flipflop-api/data/component-manual-discovery.json'
        'flipflop-api/data/ai_generated_builds.json'
    )
    if ($ChangeCode -ceq ' M' -and $trackedRuntimeStatePaths -ccontains $normalizedPath) {
        return $true
    }

    $untrackedRuntimeStatePaths = @(
        'flipflop-api/data/runtime-state/component-manual-discovery.json'
        'flipflop-api/data/runtime-state/ai_generated_builds.json'
    )
    if ($ChangeCode -cne '??' -or $untrackedRuntimeStatePaths -cnotcontains $normalizedPath) {
        return $false
    }

    # Runtime-owned state is safe to retain only while the validated source
    # does not claim the same path. Git's checkout guard is a second barrier.
    & git -C $RuntimePath cat-file -e "${TargetCommit}:$normalizedPath" 2>$null
    return $LASTEXITCODE -ne 0
}
