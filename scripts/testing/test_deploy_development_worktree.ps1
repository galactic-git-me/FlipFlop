$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\lib\Ensure-DetachedDevelopmentWorktree.ps1')
. (Join-Path $PSScriptRoot '..\lib\Test-PreservedDevelopmentRuntimeState.ps1')
. (Join-Path $PSScriptRoot '..\lib\Resolve-ManagedDevelopmentRepositoryRoots.ps1')
$portResolutionTest = Join-Path $PSScriptRoot 'test_development_deploy_port_resolution.ps1'
& (Join-Path $PSHOME 'pwsh.exe') -NoProfile -File $portResolutionTest
if ($LASTEXITCODE -ne 0) { throw "DEV deployment port-resolution test failed with exit code $LASTEXITCODE." }

$runtimeStateTest = Join-Path $PSScriptRoot 'test_runtime_state_deploy.ps1'
& (Join-Path $PSHOME 'pwsh.exe') -NoProfile -File $runtimeStateTest
if ($LASTEXITCODE -ne 0) { throw "Runtime-state deployment test failed with exit code $LASTEXITCODE." }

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
    Invoke-FixtureGit $repo @('remote', 'add', 'origin', 'https://github.com/galactic-git-me/FlipFlop.git') | Out-Null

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

    $unrelatedRoot = Join-Path $testRoot 'unrelated'
    New-Item -ItemType Directory -Path $unrelatedRoot -Force | Out-Null
    Invoke-FixtureGit $unrelatedRoot @('init', '--initial-branch=main') | Out-Null
    Invoke-FixtureGit $unrelatedRoot @('remote', 'add', 'origin', 'https://github.com/example/OtherRepo.git') | Out-Null
    $storefrontRoot = Join-Path $testRoot 'storefront'
    New-Item -ItemType Directory -Path $storefrontRoot -Force | Out-Null
    Invoke-FixtureGit $storefrontRoot @('init', '--initial-branch=main') | Out-Null
    Invoke-FixtureGit $storefrontRoot @('remote', 'add', 'origin', 'https://github.com/galactic-git-me/FlipFlop.shop.git') | Out-Null
    $managedRoots = Resolve-ManagedDevelopmentRepositoryRoots -ProjectRoot $testRoot `
        -ConfiguredRoots @($repo, $runtime, $storefrontRoot, $unrelatedRoot, (Join-Path $testRoot 'missing'))
    $normalizedRepo = [System.IO.Path]::GetFullPath($repo).TrimEnd('\')
    $normalizedRuntime = [System.IO.Path]::GetFullPath($runtime).TrimEnd('\')
    if ($managedRoots -notcontains $normalizedRepo -or $managedRoots -notcontains $normalizedRuntime) {
        throw "Expected the canonical checkout and isolated runtime to be recognized: $($managedRoots -join ', ')"
    }
    if ($managedRoots -notcontains [System.IO.Path]::GetFullPath($storefrontRoot).TrimEnd('\')) {
        throw 'The verified FlipFlop.shop storefront checkout must be recognized as managed.'
    }
    if ($managedRoots -contains [System.IO.Path]::GetFullPath($unrelatedRoot).TrimEnd('\')) {
        throw 'A repository with an unrelated origin must not be trusted as a managed DEV checkout.'
    }
    $deployScript = Get-Content -LiteralPath (Join-Path $PSScriptRoot '..\deploy-development.ps1') -Raw
    if ($deployScript -notmatch '\$env:FLIPFLOP_ADDITIONAL_REPOSITORY_ROOTS\s*=\s*"\$repo;\$storefront"') {
        throw 'DEV runtime migration must pass the canonical and storefront checkouts to the owned-process guard.'
    }
    $taskScript = Get-Content -LiteralPath (Join-Path $PSScriptRoot '..\run-development-server-task.ps1') -Raw
    if ($taskScript -notmatch 'FLIPFLOP_ADDITIONAL_REPOSITORY_ROOTS\s*=\s*\$storefrontRepository' -or
        $taskScript -notmatch 'RedirectStandardOutput\s+\$stdoutPath' -or
        $taskScript -notmatch 'RedirectStandardError\s+\$stderrPath') {
        throw 'Scheduled DEV startup must trust the verified storefront checkout and persist stdout/stderr logs.'
    }
    Write-Output 'PASS: DEV process ownership recognizes only configured FlipFlop repositories.'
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

    $runtimeStateDirectory = Join-Path $runtime 'flipflop-api\data\runtime-state'
    New-Item -ItemType Directory -Path $runtimeStateDirectory -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $runtimeStateDirectory 'component-manual-discovery.json') -Value '{"runtime":"cache"}' -NoNewline
    $runtimeStatePath = 'flipflop-api/data/runtime-state/component-manual-discovery.json'
    if (-not (Test-PreservedDevelopmentRuntimeState -RuntimePath $runtime -TargetCommit $expectedCommit `
            -ChangeCode '??' -ChangePath $runtimeStatePath)) {
        throw 'Expected the untracked migrated runtime cache to be preserved when the target does not own its path.'
    }
    if (Test-PreservedDevelopmentRuntimeState -RuntimePath $runtime -TargetCommit $expectedCommit `
            -ChangeCode '??' -ChangePath 'flipflop-api/data/runtime-state/unrelated.json') {
        throw 'An unrelated untracked runtime file must remain a deployment blocker.'
    }
    if (-not (Test-PreservedDevelopmentRuntimeState -RuntimePath $runtime -TargetCommit $expectedCommit `
            -ChangeCode ' M' -ChangePath 'flipflop-api/data/component-manual-discovery.json')) {
        throw 'Expected the legacy tracked runtime cache path to remain preservable.'
    }

    Invoke-FixtureGit $repo @('checkout', '-b', 'target-with-runtime-state') | Out-Null
    $targetState = Join-Path $repo $runtimeStatePath.Replace('/', '\')
    New-Item -ItemType Directory -Path (Split-Path -Parent $targetState) -Force | Out-Null
    Set-Content -LiteralPath $targetState -Value '{"source":"owns-path"}' -NoNewline
    Invoke-FixtureGit $repo @('add', '--', $runtimeStatePath) | Out-Null
    Invoke-FixtureGit $repo @('commit', '-m', 'Track runtime state path') | Out-Null
    $targetWithRuntimeState = Invoke-FixtureGit $repo @('rev-parse', 'HEAD')
    if (Test-PreservedDevelopmentRuntimeState -RuntimePath $runtime -TargetCommit $targetWithRuntimeState `
            -ChangeCode '??' -ChangePath $runtimeStatePath) {
        throw 'A runtime cache path that becomes source-owned must block deployment.'
    }

    Write-Output 'PASS: DEV runtime detachment preserves cache state and only allowlists runtime-owned cache paths.'
} finally {
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force
    }
}
