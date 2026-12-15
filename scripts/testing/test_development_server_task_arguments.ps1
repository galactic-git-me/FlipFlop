$ErrorActionPreference = 'Stop'

$scriptPath = 'C:\DEV\scripts\run-development-server-task.ps1'
$repoPath = 'C:\DEV\repository'
$prefix = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -RepositoryRoot "{1}" -StorefrontRepository ' -f $scriptPath, $repoPath
$expected = $prefix + '"D:\DEV\storefront" -AdminPort 4316 -StorefrontPort 4315'
$knownOlderPath = $prefix + '"C:\CodexWorktrees\FlipFlopRelease\FlipFlop.shop-dev-branch-runtime"'
$wrongScript = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\other\run.ps1" -RepositoryRoot "{0}" -StorefrontRepository "D:\DEV\storefront"' -f $repoPath
$wrongRepository = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -RepositoryRoot "C:\other" -StorefrontRepository "D:\DEV\storefront"' -f $scriptPath
$multiline = $prefix + '"D:\DEV\storefront"' + "`n" + '-Command exit'

function Test-SameVerifiedTaskCommand([string]$Actual, [string]$ExpectedPrefix) {
    return $Actual.StartsWith($ExpectedPrefix, [StringComparison]::OrdinalIgnoreCase) -and
        $Actual -notmatch '[\r\n]'
}

if (-not (Test-SameVerifiedTaskCommand $expected $prefix)) { throw 'Expected current task arguments to match.' }
if (-not (Test-SameVerifiedTaskCommand $knownOlderPath $prefix)) { throw 'Known older storefront path should be repairable.' }
if (Test-SameVerifiedTaskCommand $wrongScript $prefix) { throw 'Different task script must be rejected.' }
if (Test-SameVerifiedTaskCommand $wrongRepository $prefix) { throw 'Different repository root must be rejected.' }
if (Test-SameVerifiedTaskCommand $multiline $prefix) { throw 'Multi-line task arguments must be rejected.' }

Write-Host 'Development server task argument guard tests passed.'
