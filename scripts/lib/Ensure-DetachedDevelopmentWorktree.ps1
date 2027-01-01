function Ensure-DetachedDevelopmentWorktree {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$RuntimePath,

        [Parameter(Mandatory = $true)]
        [ValidatePattern('^[0-9a-fA-F]{40}$')]
        [string]$ExpectedCommit
    )

    $currentBranch = & git -C $RuntimePath branch --show-current 2>&1
    if ($LASTEXITCODE -ne 0) { throw "Could not inspect DEV runtime worktree branch: $($currentBranch -join "`n")" }

    $currentHead = & git -C $RuntimePath rev-parse HEAD 2>&1
    if ($LASTEXITCODE -ne 0) { throw "Could not inspect DEV runtime worktree HEAD: $($currentHead -join "`n")" }
    $currentHead = ($currentHead -join "`n").Trim()

    if ($currentHead -cne $ExpectedCommit -or -not [string]::IsNullOrWhiteSpace(($currentBranch -join "`n"))) {
        $checkoutOutput = & git -C $RuntimePath checkout --detach $ExpectedCommit 2>&1
        if ($LASTEXITCODE -ne 0) { throw "Could not detach DEV runtime worktree at $ExpectedCommit`: $($checkoutOutput -join "`n")" }
        $checkoutOutput
    }

    $verifiedBranch = & git -C $RuntimePath branch --show-current 2>&1
    if ($LASTEXITCODE -ne 0 -or -not [string]::IsNullOrWhiteSpace(($verifiedBranch -join "`n"))) {
        throw 'DEV runtime worktree did not enter detached HEAD state.'
    }

    $verifiedHead = & git -C $RuntimePath rev-parse HEAD 2>&1
    if ($LASTEXITCODE -ne 0 -or ($verifiedHead -join "`n").Trim() -cne $ExpectedCommit) {
        throw "DEV runtime worktree is not at the validated commit $ExpectedCommit."
    }
}
