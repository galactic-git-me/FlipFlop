$ErrorActionPreference = 'Stop'

# Extract Assert-DevelopmentPrerequisites from the real launcher so the test exercises shipped code.
$launcher = Join-Path $PSScriptRoot '..\start-all-servers.ps1'
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $launcher).Path, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count -gt 0) { throw "Launcher failed to parse: $($parseErrors[0].Message)" }
$fn = $ast.FindAll({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Assert-DevelopmentPrerequisites' }, $true) | Select-Object -First 1
if (-not $fn) { throw 'Assert-DevelopmentPrerequisites not found in launcher.' }

# Stubs: every path exists unless listed missing; npm.cmd availability is controlled per case.
$script:missingPaths = @()
$script:npmAvailable = $true
function Test-Path { param([string]$LiteralPath) return -not ($script:missingPaths | Where-Object { $LiteralPath.EndsWith($_, [StringComparison]::OrdinalIgnoreCase) }) }
function Get-Command { param([string]$Name, $ErrorAction) if ($Name -eq 'npm.cmd' -and -not $script:npmAvailable) { return $null } return [pscustomobject]@{ Name = $Name } }

$projectRoot = 'C:\DEV\repo'
$storefrontRoot = 'C:\DEV\storefront'
Invoke-Expression $fn.Extent.Text

function Invoke-Case([bool]$NoBackend, [bool]$NoAdmin, [bool]$NoFrontend, [bool]$NpmAvailable, [string[]]$Missing = @()) {
    $script:npmAvailable = $NpmAvailable
    $script:missingPaths = $Missing
    try { Assert-DevelopmentPrerequisites; return 'ok' } catch { return $_.Exception.Message }
}

$failures = @()

# Frontend-only start must not require npm.cmd (storefront uses next.cmd).
$result = Invoke-Case -NoBackend $true -NoAdmin $true -NoFrontend $false -NpmAvailable $false
if ($result -ne 'ok') { $failures += "Frontend-only start without npm.cmd should pass, got: $result" }

# Admin start still requires npm.cmd.
$result = Invoke-Case -NoBackend $true -NoAdmin $false -NoFrontend $true -NpmAvailable $false
if ($result -notmatch 'npm\.cmd') { $failures += "Admin start without npm.cmd should fail on npm.cmd, got: $result" }

# Admin start with npm.cmd present passes.
$result = Invoke-Case -NoBackend $true -NoAdmin $false -NoFrontend $true -NpmAvailable $true
if ($result -ne 'ok') { $failures += "Admin start with npm.cmd should pass, got: $result" }

# Frontend start still requires next.cmd.
$result = Invoke-Case -NoBackend $true -NoAdmin $true -NoFrontend $false -NpmAvailable $false -Missing @('node_modules\.bin\next.cmd')
if ($result -notmatch 'next\.cmd') { $failures += "Frontend start without next.cmd should fail, got: $result" }

if ($failures.Count -gt 0) { throw ($failures -join "`n") }
Write-Host 'Start-all-servers prerequisite tests passed.'
