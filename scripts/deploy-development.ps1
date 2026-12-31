param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9a-fA-F]{40}$')]
    [string]$ExpectedCommit,

    [string]$RepositoryRoot = $env:FLIPFLOP_WORKTREE_REPO,

    [ValidateSet('dev', 'main')]
    [string]$SourceBranch = 'dev'
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'lib\Resolve-DevStorefrontPath.ps1')
. (Join-Path $PSScriptRoot 'lib\Resolve-DevServerPorts.ps1')
. (Join-Path $PSScriptRoot 'lib\Preserve-DevRuntimeStateFile.ps1')

$developmentPorts = Resolve-DevServerPorts
$adminPort = $developmentPorts.Admin
$storefrontPort = $developmentPorts.Storefront

function Write-Host {
    [CmdletBinding()]
    param(
        [Parameter(Position = 0, ValueFromPipeline = $true)]
        [AllowNull()]
        [object]$Object,
        [ConsoleColor]$ForegroundColor,
        [ConsoleColor]$BackgroundColor,
        [switch]$NoNewline,
        [object]$Separator = ' '
    )
    process {
        $lines = ([string]$Object -split "`r?`n")
        foreach ($line in $lines) {
            $parameters = @{
                Object = "[$(Get-Date -Format 'yyyy-MM-ddTHH:mm:ss.fffK')] $line"
                NoNewline = $NoNewline
                Separator = $Separator
            }
            if ($PSBoundParameters.ContainsKey('ForegroundColor')) { $parameters.ForegroundColor = $ForegroundColor }
            if ($PSBoundParameters.ContainsKey('BackgroundColor')) { $parameters.BackgroundColor = $BackgroundColor }
            Microsoft.PowerShell.Utility\Write-Host @parameters
        }
    }
}

trap {
    Write-Host "[ERROR] $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

if ([string]::IsNullOrWhiteSpace($RepositoryRoot)) {
    $RepositoryRoot = Join-Path $env:USERPROFILE 'CODING\FlipFlop'
}
$repo = [System.IO.Path]::GetFullPath($RepositoryRoot).TrimEnd('\')
$runtime = Join-Path (Split-Path -Parent $repo) 'FlipFlop-dev-runtime'
if (-not (Test-Path -LiteralPath $repo -PathType Container)) { throw "DEV repository does not exist: $repo" }
Write-Host "[DEV] Push received for commit $ExpectedCommit; validating exact origin/$SourceBranch source."

function Invoke-Git([string[]]$Arguments, [string]$WorkingDirectory = $repo) {
    $output = & git -C $WorkingDirectory @Arguments 2>&1
    if ($LASTEXITCODE -ne 0) { throw "git $($Arguments -join ' ') failed in $WorkingDirectory`: $($output -join "`n")" }
    # Preserve leading spaces: `git status --porcelain` encodes the first
    # status column there, and the runtime-cache allowlist parses both columns.
    return ($output -join "`n").TrimEnd()
}

if ([System.IO.Path]::GetFullPath((Invoke-Git @('rev-parse', '--show-toplevel'))).TrimEnd('\') -ine $repo) {
    throw "Configured path is not the FlipFlop repository root: $repo"
}
Invoke-Git @('fetch', '--quiet', 'origin', "${SourceBranch}:refs/remotes/origin/${SourceBranch}") | Out-Null
$remoteTip = Invoke-Git @('rev-parse', "origin/$SourceBranch")
if ($remoteTip -cne $ExpectedCommit) { throw "Validated commit $ExpectedCommit is no longer origin/$SourceBranch ($remoteTip); refusing stale deployment." }
Invoke-Git @('cat-file', '-e', "$ExpectedCommit^{commit}") | Out-Null
Write-Host "[DEV] Commit $ExpectedCommit is present at origin/$SourceBranch. Preparing the isolated runtime checkout."

# Use one reusable detached worktree so deployments never touch the developer's
# primary checkout or create a new branch for every deployment.
if (-not (Test-Path -LiteralPath $runtime)) {
    Invoke-Git @('worktree', 'add', '--detach', $runtime, $ExpectedCommit) | Write-Host
} else {
    $registeredWorktrees = Invoke-Git @('worktree', 'list', '--porcelain')
    $runtimeFullPath = [System.IO.Path]::GetFullPath($runtime).TrimEnd([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar)
    $runtimeIsRegistered = $false
    foreach ($line in ($registeredWorktrees -split "`r?`n")) {
        if (-not $line.StartsWith('worktree ', [StringComparison]::Ordinal)) { continue }
        $registeredPath = $line.Substring('worktree '.Length)
        $registeredFullPath = [System.IO.Path]::GetFullPath($registeredPath).TrimEnd([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar)
        if ([string]::Equals($registeredFullPath, $runtimeFullPath, [StringComparison]::OrdinalIgnoreCase)) {
            $runtimeIsRegistered = $true
            break
        }
    }
    if (-not $runtimeIsRegistered) { throw "Runtime path exists but is not a registered worktree; refusing to modify it: $runtime" }
    $legacyRuntimeStatePaths = @(
        'flipflop-api/data/component-manual-discovery.json'
        'flipflop-api/data/ai_generated_builds.json'
    )
    $runtimeStateDirectory = Join-Path $runtime 'flipflop-api\data\runtime-state'
    . (Join-Path $PSScriptRoot 'lib\Test-PreservedDevelopmentRuntimeState.ps1')
    $runtimeStatus = Invoke-Git @('status', '--porcelain', '--untracked-files=all') $runtime
    $unexpectedRuntimeChanges = @()
    $changedRuntimeStatePaths = @()
    $matchingTargetSourcePaths = @()
    $needsRuntimeStateMigration = $false
    foreach ($legacyPath in $legacyRuntimeStatePaths) {
        $legacyFile = Join-Path $runtime ($legacyPath.Replace('/', '\'))
        if (-not (Test-Path -LiteralPath $legacyFile -PathType Leaf)) { continue }
        $runtimeFile = Join-Path $runtimeStateDirectory (Split-Path -Leaf $legacyFile)
        & git -C $runtime cat-file -e "${ExpectedCommit}:$legacyPath" 2>$null
        if ($LASTEXITCODE -ne 0) { $needsRuntimeStateMigration = $true }
        if (-not (Test-Path -LiteralPath $runtimeFile -PathType Leaf)) {
            $needsRuntimeStateMigration = $true
        } elseif ((Get-FileHash -LiteralPath $legacyFile).Hash -cne (Get-FileHash -LiteralPath $runtimeFile).Hash) {
            # runtime_state_path uses the runtime-state copy whenever present.
            # Archive the legacy version before Git removes its tracked path.
            $needsRuntimeStateMigration = $true
        }
    }
    foreach ($entry in ($runtimeStatus -split "`r?`n")) {
        if ([string]::IsNullOrWhiteSpace($entry)) { continue }
        if ($entry.Length -lt 4) { $unexpectedRuntimeChanges += $entry; continue }
        $changeCode = $entry.Substring(0, 2)
        $changePath = $entry.Substring(3).Trim('"')
        if (Test-PreservedDevelopmentRuntimeState -RuntimePath $runtime -TargetCommit $ExpectedCommit `
                -ChangeCode $changeCode -ChangePath $changePath) {
            if ($changeCode -ceq ' M') { $changedRuntimeStatePaths += $changePath }
            continue
        }
        if ($changeCode -ceq ' M') {
            $targetRevision = '{0}:{1}' -f $ExpectedCommit, $changePath
            $targetBlobOutput = & git -C $runtime rev-parse --verify $targetRevision 2>$null
            if ($LASTEXITCODE -eq 0) {
                $targetBlob = ($targetBlobOutput -join "`n").Trim()
                $changedPath = Join-Path $runtime $changePath
                if (Test-Path -LiteralPath $changedPath -PathType Leaf) {
                    $currentBlob = Invoke-Git @('hash-object', "--path=$changePath", $changedPath) $runtime
                    if ($currentBlob -ceq $targetBlob) {
                        Invoke-Git @('add', '--', $changePath) $runtime | Out-Null
                        $indexedBlob = Invoke-Git @('rev-parse', ":$changePath") $runtime
                        if ($indexedBlob -cne $targetBlob) {
                            throw "Runtime edit '$changePath' matched the target on disk but could not be reconciled to the target index blob."
                        }
                        $matchingTargetSourcePaths += $changePath
                        continue
                    }
                }
            }
        }
        $unexpectedRuntimeChanges += $entry
    }
    if ($unexpectedRuntimeChanges.Count -gt 0) {
        throw "DEV runtime worktree has local changes; preserving them and refusing deployment: $runtime"
    }
    $runtimeHead = Invoke-Git @('rev-parse', 'HEAD') $runtime
    foreach ($runtimeStatePath in $changedRuntimeStatePaths) {
        $currentStateBlob = Invoke-Git @('rev-parse', "HEAD:$runtimeStatePath") $runtime
        $targetStateOutput = & git -C $runtime rev-parse --verify "$($ExpectedCommit):$runtimeStatePath" 2>$null
        if ($LASTEXITCODE -ne 0) { continue }
        $targetStateBlob = ($targetStateOutput -join "`n").Trim()
        if ($currentStateBlob -cne $targetStateBlob) {
            throw "DEV runtime cache '$runtimeStatePath' has local changes and the target commit changes its source blob; preserving the cache and refusing deployment."
        }
    }
    # The runtime is a dedicated detached deploy checkout. Local edits were refused above and
    # runtime-state caches were preserved, so it can move to any validated commit (including
    # a dev tip after a main deploy, or after a force-push), not only a fast-forward.

    if ($needsRuntimeStateMigration) {
        $env:FLIPFLOP_WORKTREE_REPO = $runtime
        # DEV services may still be running from the canonical checkout while
        # the isolated runtime is migrated. The stop helper validates each
        # allowed root's FlipFlop origin before stopping any process tree.
        $env:FLIPFLOP_ADDITIONAL_REPOSITORY_ROOTS = "$repo;$storefront"
        $env:FLIPFLOP_DEV_ADMIN_PORT = [string]$adminPort
        $env:FLIPFLOP_DEV_STOREFRONT_PORT = [string]$storefrontPort
        $stopLauncher = Join-Path $PSScriptRoot 'start-all-servers.ps1'
        $stopResult = & (Join-Path $PSHOME 'pwsh.exe') -NoProfile -ExecutionPolicy Bypass -File $stopLauncher -StopOnly
        if ($LASTEXITCODE -ne 0) { throw "Could not stop DEV services before runtime-state migration: $($stopResult -join "`n")" }
        $env:FLIPFLOP_WORKTREE_REPO = $repo

        foreach ($legacyPath in $legacyRuntimeStatePaths) {
            $legacyFile = Join-Path $runtime ($legacyPath.Replace('/', '\'))
            if (-not (Test-Path -LiteralPath $legacyFile -PathType Leaf)) { continue }
            $runtimeFile = Join-Path $runtimeStateDirectory (Split-Path -Leaf $legacyFile)
            $backupPath = Join-Path $runtimeStateDirectory ("migration-backups\{0}\legacy-{1}" -f $ExpectedCommit, (Split-Path -Leaf $legacyFile))
            $preservedPath = Preserve-DevRuntimeStateFile -LegacyPath $legacyFile -RuntimePath $runtimeFile -BackupPath $backupPath
            $tracked = & git -C $runtime ls-files --error-unmatch -- $legacyPath 2>$null
            if ($LASTEXITCODE -eq 0 -and $tracked) {
                $restoreOutput = & git -C $runtime restore --source=HEAD --staged --worktree -- $legacyPath 2>&1
                if ($LASTEXITCODE -ne 0) {
                    throw "Could not restore the legacy tracked cache after preserving it: $($restoreOutput -join "`n")"
                }
            }
            Write-Host "[DEV] Preserved legacy runtime state at $preservedPath; active cache is $runtimeFile."
        }
    }
    foreach ($matchingTargetSourcePath in $matchingTargetSourcePaths) {
        Write-Host "[DEV] Reconciled runtime edit '$matchingTargetSourcePath' to the validated target blob before checkout."
    }
    if ($runtimeHead -cne $ExpectedCommit) {
        Write-Host "[DEV] Clean runtime is at $runtimeHead; checking out the validated DEV commit $ExpectedCommit."
    }
    . (Join-Path $PSScriptRoot 'lib\Ensure-DetachedDevelopmentWorktree.ps1')
    Ensure-DetachedDevelopmentWorktree -RuntimePath $runtime -ExpectedCommit $ExpectedCommit | Write-Host
}

function Ensure-Junction([string]$Target, [string]$Source) {
    if (-not (Test-Path -LiteralPath $Source)) { throw "Required shared dependency is missing: $Source" }
    if (Test-Path -LiteralPath $Target) {
        $item = Get-Item -LiteralPath $Target -Force
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -eq 0 -or $item.Target -ne $Source) {
            throw "Runtime dependency path exists and is not the expected junction: $Target"
        }
        return
    }
    New-Item -ItemType Junction -Path $Target -Target $Source | Out-Null
}

Ensure-Junction (Join-Path $runtime 'flipflop-api\.venv') (Join-Path $repo 'flipflop-api\.venv')
Ensure-Junction (Join-Path $runtime 'flipflop-admin\node_modules') (Join-Path $repo 'flipflop-admin\node_modules')
$adminEnv = Join-Path $repo 'flipflop-admin\.env.local'
$runtimeAdminEnv = Join-Path $runtime 'flipflop-admin\.env.local'
if (-not (Test-Path -LiteralPath $adminEnv -PathType Leaf)) { throw 'Primary checkout flipflop-admin/.env.local is required for DEV admin configuration.' }
if (-not (Test-Path -LiteralPath $runtimeAdminEnv)) { New-Item -ItemType HardLink -Path $runtimeAdminEnv -Target $adminEnv | Out-Null }
elseif ((Get-FileHash -LiteralPath $runtimeAdminEnv).Hash -cne (Get-FileHash -LiteralPath $adminEnv).Hash) { throw 'Runtime admin .env.local differs from the primary checkout; refusing to overwrite either file.' }
$sourceEnv = Join-Path $repo 'flipflop-api\.env.local'
$targetEnv = Join-Path $runtime 'flipflop-api\.env.local'
if (-not (Test-Path -LiteralPath $sourceEnv -PathType Leaf)) { throw 'Primary checkout flipflop-api/.env.local is required for DEV runtime configuration.' }
if (-not (Test-Path -LiteralPath $targetEnv)) { New-Item -ItemType HardLink -Path $targetEnv -Target $sourceEnv | Out-Null }
elseif ((Get-FileHash -LiteralPath $targetEnv).Hash -cne (Get-FileHash -LiteralPath $sourceEnv).Hash) { throw 'Runtime .env.local differs from the primary checkout; refusing to overwrite either file.' }
$sourceEnvBase = Join-Path $repo 'flipflop-api\.env'
if (Test-Path -LiteralPath $sourceEnvBase -PathType Leaf) {
    $targetEnvBase = Join-Path $runtime 'flipflop-api\.env'
    if (-not (Test-Path -LiteralPath $targetEnvBase)) { New-Item -ItemType HardLink -Path $targetEnvBase -Target $sourceEnvBase | Out-Null }
    elseif ((Get-FileHash -LiteralPath $targetEnvBase).Hash -cne (Get-FileHash -LiteralPath $sourceEnvBase).Hash) { throw 'Runtime .env differs from the primary checkout; refusing to overwrite either file.' }
}

$storefront = Resolve-DevStorefrontPath -RepositoryRoot $repo
if (-not (Test-Path -LiteralPath $storefront -PathType Container) -or -not (Test-Path -LiteralPath (Join-Path $storefront '.git'))) { throw "DEV storefront checkout is missing or not a Git checkout: $storefront" }
$storefrontOrigin = Invoke-Git @('remote', 'get-url', 'origin') $storefront
if ($storefrontOrigin -notmatch '^(https://github\.com/galactic-git-me/FlipFlop\.shop(?:\.git)?|git@github\.com:galactic-git-me/FlipFlop\.shop(?:\.git)?)$') {
    throw "DEV storefront origin is not the FlipFlop.shop repository: $storefrontOrigin"
}
$storefrontDefault = 'dev'
if ((Invoke-Git @('branch', '--show-current') $storefront) -cne $storefrontDefault -or
    -not [string]::IsNullOrWhiteSpace((Invoke-Git @('status', '--porcelain', '--untracked-files=all') $storefront))) {
    throw 'DEV storefront must be clean and on origin/dev; preserving existing changes.'
}
Invoke-Git @('fetch', '--quiet', 'origin', "${storefrontDefault}:refs/remotes/origin/${storefrontDefault}") $storefront | Out-Null
if ((Invoke-Git @('rev-parse', 'HEAD') $storefront) -cne (Invoke-Git @('rev-parse', "origin/$storefrontDefault") $storefront)) { throw 'DEV storefront is stale; refusing deployment.' }
Write-Host "[DEV] Runtime source and storefront prerequisites are ready for commit $ExpectedCommit."

$launcher = Join-Path $runtime 'scripts\start-all-servers.ps1'
$pwsh = Join-Path $PSHOME 'pwsh.exe'
if (-not (Test-Path -LiteralPath $launcher) -or -not (Test-Path -LiteralPath $pwsh)) { throw 'DEV launcher or PowerShell executable is unavailable.' }

# Keep mutable trader/policy settings and build assets on the primary DEV data
# paths rather than losing them whenever the detached source worktree changes.
$env:STOREFRONT_BUSINESS_DETAILS_PATH = Join-Path $repo 'flipflop-api/data/storefront-business-details.json'
$env:STOREFRONT_POLICIES_PATH = Join-Path $repo 'flipflop-api/data/storefront-policies.json'
$env:BUILD_ASSETS_DIR = Join-Path $repo 'builds'
$env:FLIPFLOP_EXPECTED_SOURCE_COMMIT = $ExpectedCommit
$env:FLIPFLOP_WORKTREE_REPO = $repo
$env:FLIPFLOP_DEV_STOREFRONT_REPO = $storefront
$env:FLIPFLOP_DEV_ADMIN_PORT = [string]$adminPort
$env:FLIPFLOP_DEV_STOREFRONT_PORT = [string]$storefrontPort
Write-Host '[DEV] Checking launcher prerequisites.'
& $pwsh -NoProfile -ExecutionPolicy Bypass -File $launcher -AllowDetachedDev -CheckOnly
if ($LASTEXITCODE -ne 0) { throw "DEV launcher preflight failed with exit code $LASTEXITCODE; ports were not intentionally changed." }

$taskStarter = Join-Path $PSScriptRoot 'lib\Start-DevelopmentServerTask.ps1'
. $taskStarter
$storefrontCommit = Invoke-Git @('rev-parse', 'HEAD') $storefront
$verified = $false
try {
    $api = Invoke-RestMethod -Uri 'http://127.0.0.1:4311/health' -TimeoutSec 5
    $admin = Invoke-RestMethod -Uri "http://127.0.0.1:$adminPort/build-info" -TimeoutSec 5
    $storeResponse = Invoke-RestMethod -Uri "http://127.0.0.1:$storefrontPort/build-info" -TimeoutSec 5
    $verified = $api.status -eq 'ok' -and $api.source_commit -ceq $ExpectedCommit -and
        $admin.source_commit -ceq $ExpectedCommit -and $storeResponse.source_commit -ceq $storefrontCommit
} catch { }

if ($verified) {
    Write-Host "[DEV] Shared DEV services already report API/admin $ExpectedCommit and storefront $storefrontCommit; keeping them running for verification."
} else {
    Write-Host "[DEV] Starting shared DEV services for commit $ExpectedCommit outside the GitHub Actions process tree."
    Start-DevelopmentServerTask -RuntimePath $runtime -RepositoryRoot $repo -StorefrontRepository $storefront `
        -AdminPort $adminPort -StorefrontPort $storefrontPort
    $deadline = [DateTime]::UtcNow.AddMinutes(12)
    do {
        try {
            $api = Invoke-RestMethod -Uri 'http://127.0.0.1:4311/health' -TimeoutSec 5
            $admin = Invoke-RestMethod -Uri "http://127.0.0.1:$adminPort/build-info" -TimeoutSec 5
            $storeResponse = Invoke-RestMethod -Uri "http://127.0.0.1:$storefrontPort/build-info" -TimeoutSec 5
            if ($api.status -eq 'ok' -and $api.source_commit -ceq $ExpectedCommit -and
                $admin.source_commit -ceq $ExpectedCommit -and $storeResponse.source_commit -ceq $storefrontCommit) { $verified = $true; break }
        } catch { }
        Start-Sleep -Seconds 5
    } while ([DateTime]::UtcNow -lt $deadline)
}
if (-not $verified) { throw "DEV runtime did not report API/admin source $ExpectedCommit and a healthy storefront before timeout. Inspect Task Scheduler task 'FlipFlop Development Servers' and the runtime .run-logs." }
& node (Join-Path $storefront 'scripts/verify-storefront-readiness.mjs') "http://127.0.0.1:$storefrontPort" 'http://127.0.0.1:4311' $storefrontCommit $ExpectedCommit
if ($LASTEXITCODE -ne 0) { throw 'DEV storefront policy/product/media verification failed.' }
Write-Host "[DEV] Deployment verified: API and admin report $ExpectedCommit; admin uses port $adminPort and storefront uses port $storefrontPort."
