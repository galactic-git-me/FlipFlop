$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\lib\Ensure-DetachedDevelopmentWorktree.ps1')

$deploymentScript = Get-Content -LiteralPath (Join-Path $PSScriptRoot '..\deploy-development.ps1') -Raw
$portsResolvedAt = $deploymentScript.IndexOf('$developmentPorts = Resolve-DevServerPorts', [StringComparison]::Ordinal)
$stateMigrationAt = $deploymentScript.IndexOf('if ($needsRuntimeStateMigration)', [StringComparison]::Ordinal)
if ($portsResolvedAt -lt 0 -or $stateMigrationAt -lt 0 -or $portsResolvedAt -gt $stateMigrationAt) {
    throw 'DEV admin and storefront ports must be resolved before runtime-state migration can stop services.'
}

$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) "flipflop-detached-worktree-$([guid]::NewGuid().ToString('N'))"
$repo = Join-Path $testRoot 'repo'
$runtime = Join-Path $testRoot 'runtime'
$tempRoot = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath()).TrimEnd('\') + '\'
$testRootFull = [System.IO.Path]::GetFullPath($testRoot).TrimEnd('\') + '\'

if (-not $testRootFull.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Test fixture path escaped the temporary directory: $testRootFull"
}

function Invoke-FixtureGit {
    param([string]$WorkingDirectory, [string[]]$Arguments)
    $output = & git -C $WorkingDirectory @Arguments 2>&1
    if ($LASTEXITCODE -ne 0) { throw "git $($Arguments -join ' ') failed: $($output -join "`n")" }
    return ($output -join "`n").Trim()
}

try {
    New-Item -ItemType Directory -Path $repo -Force | Out-Null
    Invoke-FixtureGit $repo @('init', '--initial-branch=main') | Out-Null
    Invoke-FixtureGit $repo @('config', 'user.name', 'FlipFlop test') | Out-Null
    Invoke-FixtureGit $repo @('config', 'user.email', 'flipflop-test@example.invalid') | Out-Null

    $stateFile = Join-Path $repo 'runtime-state.json'
    Set-Content -LiteralPath $stateFile -Value '{"committed":true}' -NoNewline
    Invoke-FixtureGit $repo @('add', 'runtime-state.json') | Out-Null
    Invoke-FixtureGit $repo @('commit', '-m', 'Create detached worktree fixture') | Out-Null
    $expectedCommit = Invoke-FixtureGit $repo @('rev-parse', 'HEAD')

    Invoke-FixtureGit $repo @('checkout', '--orphan', 'legacy-runtime') | Out-Null
    Set-Content -LiteralPath $stateFile -Value '{"legacy":true}' -NoNewline
    Invoke-FixtureGit $repo @('add', '--all') | Out-Null
    Invoke-FixtureGit $repo @('commit', '-m', 'Create unrelated legacy runtime history') | Out-Null
    $legacyCommit = Invoke-FixtureGit $repo @('rev-parse', 'HEAD')
    Invoke-FixtureGit $repo @('worktree', 'add', '-b', 'dev', $runtime, $legacyCommit) | Out-Null
    $cacheFile = Join-Path $runtime 'runtime-cache.json'
    Set-Content -LiteralPath $cacheFile -Value '{"runtime-cache":true}' -NoNewline

    $attachedBranch = Invoke-FixtureGit $runtime @('branch', '--show-current')
    if ($attachedBranch -cne 'dev') { throw "Fixture did not reproduce an attached dev branch: $attachedBranch" }

    Ensure-DetachedDevelopmentWorktree -RuntimePath $runtime -ExpectedCommit $expectedCommit | Out-Null

    $actualBranch = Invoke-FixtureGit $runtime @('branch', '--show-current')
    $actualHead = Invoke-FixtureGit $runtime @('rev-parse', 'HEAD')
    if (-not [string]::IsNullOrWhiteSpace($actualBranch)) { throw "Expected detached HEAD, got branch '$actualBranch'." }
    if ($legacyCommit -eq $expectedCommit) { throw 'Fixture commits unexpectedly share an identity.' }
    if ($actualHead -cne $expectedCommit) { throw "Expected cross-history checkout at $expectedCommit, got $actualHead." }
    if ((Get-Content -LiteralPath $cacheFile -Raw) -cne '{"runtime-cache":true}') { throw 'Detaching the worktree did not preserve its runtime cache file.' }

    Write-Output 'PASS: clean attached DEV worktree switched from unrelated history to the validated commit and preserved runtime cache state.'
} finally {
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force
    }
}
