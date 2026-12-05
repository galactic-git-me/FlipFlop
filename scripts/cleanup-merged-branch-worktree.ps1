param(
    [Parameter(Mandatory = $true)]
    [string]$RepositoryRoot,

    [Parameter(Mandatory = $true)]
    [ValidateSet('dev', 'main')]
    [string]$TargetBranch,

    [Parameter(Mandatory = $true)]
    [string]$SourceBranch,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9a-fA-F]{40}$')]
    [string]$SourceSha,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9a-fA-F]{40}$')]
    [string]$MergeCommitSha
)

$ErrorActionPreference = 'Stop'

$repoPath = [System.IO.Path]::GetFullPath($RepositoryRoot).TrimEnd('\')
$cleanupRoot = [System.IO.Path]::GetFullPath((Split-Path -Parent $repoPath)).TrimEnd('\')
if (-not (Test-Path -LiteralPath $repoPath -PathType Container)) {
    throw "Configured FlipFlop repository does not exist: $repoPath"
}

$gitRoot = (& git -C $repoPath rev-parse --show-toplevel 2>$null)
if ($LASTEXITCODE -ne 0 -or [System.IO.Path]::GetFullPath($gitRoot).TrimEnd('\') -ne $repoPath) {
    throw "Configured path is not the FlipFlop Git repository root: $repoPath"
}

$targetRef = "refs/remotes/origin/$TargetBranch"
& git -C $repoPath fetch --quiet --no-tags origin "+refs/heads/${TargetBranch}:$targetRef"
if ($LASTEXITCODE -ne 0) {
    throw "Could not refresh origin/$TargetBranch before cleanup; preserving all worktrees."
}
& git -C $repoPath merge-base --is-ancestor $MergeCommitSha $targetRef
if ($LASTEXITCODE -ne 0) {
    throw "Merge commit $MergeCommitSha is not reachable from origin/$TargetBranch; preserving all worktrees."
}

if ([string]::IsNullOrWhiteSpace($SourceBranch) -or $SourceBranch -cin @('dev', 'main')) {
    Write-Output "Skipping protected or empty source branch '$SourceBranch'."
    exit 0
}

$expectedBranch = "refs/heads/$SourceBranch"
$worktrees = (& git -C $repoPath worktree list --porcelain 2>$null)
if ($LASTEXITCODE -ne 0) {
    throw 'Could not enumerate registered FlipFlop worktrees.'
}

$records = [System.Collections.Generic.List[object]]::new()
$record = @{}
foreach ($line in $worktrees) {
    if ([string]::IsNullOrWhiteSpace($line)) {
        if ($record.ContainsKey('worktree')) { $records.Add([pscustomobject]$record) }
        $record = @{}
        continue
    }
    $key, $value = $line -split ' ', 2
    if ($key -in @('worktree', 'HEAD', 'branch')) { $record[$key] = $value }
}
if ($record.ContainsKey('worktree')) { $records.Add([pscustomobject]$record) }

$branchWorktrees = @($records | Where-Object { $_.branch -ceq $expectedBranch })
$matches = @($branchWorktrees | Where-Object { $_.HEAD -ieq $SourceSha })
if ($matches.Count -eq 0) {
    Write-Output "No registered worktree matches $expectedBranch at $SourceSha; nothing removed."
    exit 0
}
if ($matches.Count -ne 1) {
    throw "Found $($matches.Count) matching worktrees; refusing ambiguous cleanup."
}
if ($branchWorktrees.Count -ne 1) {
    throw "Found $($branchWorktrees.Count) worktrees for $SourceBranch; refusing branch cleanup."
}

$targetPath = [System.IO.Path]::GetFullPath($matches[0].worktree).TrimEnd('\')
if ($targetPath -eq $repoPath) {
    Write-Output 'The matching branch is the primary checkout; preserving it.'
    exit 0
}

$allowedRoots = @(
    $cleanupRoot
    [System.IO.Path]::GetFullPath('D:\CodexWorktrees\FlipFlop').TrimEnd('\')
)
$isAllowedPath = $false
foreach ($allowedRoot in $allowedRoots) {
    $prefix = $allowedRoot.TrimEnd('\') + '\'
    if ($targetPath.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        $isAllowedPath = $true
        break
    }
}
if (-not $isAllowedPath) {
    throw "Matching worktree is outside the approved CODING or D:\CodexWorktrees\FlipFlop roots; refusing removal: $targetPath"
}
$targetItem = Get-Item -LiteralPath $targetPath -Force
if (($targetItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
    throw "Matching worktree path is a junction or reparse point; refusing removal: $targetPath"
}

$worktreeBranch = (& git -C $targetPath branch --show-current 2>$null).Trim()
$worktreeHead = (& git -C $targetPath rev-parse HEAD 2>$null).Trim()
if ($LASTEXITCODE -ne 0 -or $worktreeBranch -cne $SourceBranch -or $worktreeHead -ine $SourceSha) {
    throw "Worktree identity changed during cleanup; preserving $targetPath"
}

$changes = @(& git -C $targetPath status --porcelain --untracked-files=all --ignored=matching 2>$null)
if ($LASTEXITCODE -ne 0) {
    throw "Could not verify worktree status; preserving $targetPath"
}
if ($changes.Count -gt 0) {
    Write-Warning "Worktree has local or ignored files; preserving $targetPath"
    exit 0
}
$activeProcesses = @(Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and $_.CommandLine -and $_.CommandLine.Contains($targetPath)
})
if ($activeProcesses.Count -gt 0) {
    Write-Warning "A process still references the worktree; preserving $targetPath"
    exit 0
}

# Deliberately omit --force: Git must refuse removal if it detects local data.
& git -C $repoPath worktree remove -- $targetPath
if ($LASTEXITCODE -ne 0) {
    throw "Git refused to remove the worktree; it was preserved: $targetPath"
}

$currentBranchHead = (& git -C $repoPath rev-parse $expectedBranch 2>$null).Trim()
if ($LASTEXITCODE -eq 0 -and $currentBranchHead -ieq $SourceSha) {
    # The merge commit is verified on the target branch above; delete only this exact local ref value.
    & git -C $repoPath update-ref -d $expectedBranch $SourceSha
    if ($LASTEXITCODE -ne 0) {
        throw "The clean worktree was removed, but Git preserved local branch $SourceBranch because its ref changed."
    }
} elseif ($LASTEXITCODE -eq 0) {
    throw "The clean worktree was removed, but local branch $SourceBranch moved to $currentBranchHead and was preserved."
}

Write-Output "Removed merged $TargetBranch worktree and exact local branch $SourceBranch at $targetPath."
