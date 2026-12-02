$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\lib\Ensure-DetachedDevelopmentWorktree.ps1')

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

    Invoke-FixtureGit $repo @('worktree', 'add', '-b', 'dev', $runtime, $expectedCommit) | Out-Null
    Set-Content -LiteralPath (Join-Path $runtime 'runtime-state.json') -Value '{"committed":false,"runtime-cache":true}' -NoNewline

    $attachedBranch = Invoke-FixtureGit $runtime @('branch', '--show-current')
    if ($attachedBranch -cne 'dev') { throw "Fixture did not reproduce an attached dev branch: $attachedBranch" }

    Ensure-DetachedDevelopmentWorktree -RuntimePath $runtime -ExpectedCommit $expectedCommit | Out-Null

    $actualBranch = Invoke-FixtureGit $runtime @('branch', '--show-current')
    $actualHead = Invoke-FixtureGit $runtime @('rev-parse', 'HEAD')
    $state = Get-Content -LiteralPath (Join-Path $runtime 'runtime-state.json') -Raw
    if (-not [string]::IsNullOrWhiteSpace($actualBranch)) { throw "Expected detached HEAD, got branch '$actualBranch'." }
    if ($actualHead -cne $expectedCommit) { throw "Expected $expectedCommit, got $actualHead." }
    if ($state -cne '{"committed":false,"runtime-cache":true}') { throw 'Detaching the worktree did not preserve its runtime cache file.' }

    Write-Output 'PASS: attached DEV worktree detached at the validated commit and preserved runtime cache state.'
} finally {
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force
    }
}
