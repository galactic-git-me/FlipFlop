function Resolve-ManagedDevelopmentRepositoryRoots {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ProjectRoot,

        [string[]]$ConfiguredRoots = @()
    )

    if (-not (Test-Path -LiteralPath $ProjectRoot -PathType Container)) {
        throw "Development project root does not exist: $ProjectRoot"
    }

    $managedRoots = [System.Collections.Generic.List[string]]::new()
    $projectPath = [System.IO.Path]::GetFullPath((Resolve-Path -LiteralPath $ProjectRoot).Path).TrimEnd('\')
    $managedRoots.Add($projectPath)

    foreach ($configuredRoot in $ConfiguredRoots) {
        if ([string]::IsNullOrWhiteSpace($configuredRoot) -or
            -not (Test-Path -LiteralPath $configuredRoot -PathType Container)) {
            continue
        }

        $candidatePath = [System.IO.Path]::GetFullPath((Resolve-Path -LiteralPath $configuredRoot).Path).TrimEnd('\')
        if ($managedRoots.Contains($candidatePath)) { continue }

        $origin = (& git -C $candidatePath remote get-url origin 2>$null | Out-String).Trim()
        if ($LASTEXITCODE -ne 0 -or $origin -notmatch '^(https://github\.com/galactic-git-me/FlipFlop(?:\.git)?|git@github\.com:galactic-git-me/FlipFlop(?:\.git)?|https://github\.com/galactic-git-me/FlipFlop\.shop(?:\.git)?|git@github\.com:galactic-git-me/FlipFlop\.shop(?:\.git)?)$') {
            continue
        }

        $managedRoots.Add($candidatePath)
    }

    return @($managedRoots)
}
